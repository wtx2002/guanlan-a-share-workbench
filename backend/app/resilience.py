"""Data-source resilience: error classification, circuit breakers,
and upstream contract validation (Gemini engineering upgrade,
2026-12-04).

Design rules:
- A contract drift (upstream changed shape) is a first-class error
  type, distinct from a transient timeout: it opens the breaker
  immediately with a long cooldown, because retrying a changed
  payload shape only hammers the source and risks parsing garbage
  as data.
- Breakers are per source name, in-process, thread-safe. State
  machine: CLOSED -> OPEN (3 consecutive failures, or a single
  drift / HTTP 403 / HTTP 429) -> HALF_OPEN after cooldown (one
  probe only) -> CLOSED on probe success, OPEN again (escalated
  cooldown 60s -> 180s -> 600s; drift always 1800s) on failure.
- Validators never fabricate or repair data: they either pass the
  payload through unchanged or raise ContractDriftError / return a
  degraded verdict the caller must label.
"""
import json
import re
import threading
import time

# ---- error classification ----

ERROR_TIMEOUT = "timeout"
ERROR_REMOTE_PROTOCOL = "remote_protocol"
ERROR_CONTRACT_DRIFT = "contract_drift"
ERROR_CIRCUIT_OPEN = "circuit_open"
ERROR_TRANSPORT = "transport"
ERROR_UNKNOWN = "unknown"


def truncate_sample(payload, limit=200):
    """Truncated payload preview for health diagnostics; never
    dump a whole upstream body into health output."""
    if payload is None:
        return ""
    text = payload if isinstance(payload, str) else repr(payload)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "..."


class ContractDriftError(RuntimeError):
    """Upstream payload no longer matches the verified contract."""

    def __init__(self, message, sample=""):
        super().__init__(message)
        self.sample_payload_head = truncate_sample(sample)


class CircuitOpenError(RuntimeError):
    """Raised / labelled when a source breaker is OPEN."""


def http_status_of(exc):
    """HTTP status from httpx/urllib style exceptions, else None."""
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None)
    if isinstance(status, int):
        return status
    code = getattr(exc, "code", None)  # urllib.error.HTTPError
    if isinstance(code, int) and 100 <= code <= 599:
        return code
    return None


def classify_error(exc):
    """Exception -> stable error_type string for health output."""
    if isinstance(exc, ContractDriftError):
        return ERROR_CONTRACT_DRIFT
    if isinstance(exc, CircuitOpenError):
        return ERROR_CIRCUIT_OPEN
    status = http_status_of(exc)
    if status is not None:
        return f"http_{status}"
    name = type(exc).__name__
    if name in ("TimeoutException", "ConnectTimeout", "ReadTimeout",
                "WriteTimeout", "PoolTimeout", "TimeoutError",
                "timeout") or isinstance(exc, TimeoutError):
        return ERROR_TIMEOUT
    if name == "RemoteProtocolError":
        return ERROR_REMOTE_PROTOCOL
    if name in ("ConnectError", "ReadError", "WriteError",
                "NetworkError", "TransportError", "URLError",
                "ConnectionError", "ConnectionResetError",
                "BrokenPipeError", "OSError"):
        # URLError wrapping a timeout keeps the timeout type.
        reason = getattr(exc, "reason", None)
        if isinstance(reason, TimeoutError) or \
                type(reason).__name__ in ("timeout", "TimeoutError"):
            return ERROR_TIMEOUT
        return ERROR_TRANSPORT
    return ERROR_UNKNOWN


def classify_error_text(text):
    """Best-effort error_type from a stored last_error string
    (health rows persisted before breakers existed)."""
    t = str(text or "")
    if not t:
        return None
    if "ContractDrift" in t or "contract" in t.lower() \
            and "drift" in t.lower():
        return ERROR_CONTRACT_DRIFT
    if "CircuitOpen" in t or "circuit_open" in t:
        return ERROR_CIRCUIT_OPEN
    m = re.search(r"\b(401|403|404|429|500|501|502|503|504)\b", t)
    if m:
        return f"http_{m.group(1)}"
    if "RemoteProtocol" in t:
        return ERROR_REMOTE_PROTOCOL
    if "Timeout" in t or "timed out" in t.lower():
        return ERROR_TIMEOUT
    return ERROR_UNKNOWN


# ---- circuit breaker ----

CLOSED = "CLOSED"
OPEN = "OPEN"
HALF_OPEN = "HALF_OPEN"

FAILURE_THRESHOLD = 3
COOLDOWNS = (60, 180, 600)      # escalating per consecutive opening
DRIFT_COOLDOWN = 1800           # contract drift: long quarantine
IMMEDIATE_OPEN_TYPES = {ERROR_CONTRACT_DRIFT, "http_403", "http_429"}


class CircuitBreaker:
    """One source's breaker. Clock injectable for tests."""

    def __init__(self, name, clock=time.time):
        self.name = name
        self._clock = clock
        self._lock = threading.Lock()
        self.state = CLOSED
        self.consecutive_failures = 0
        self.open_count = 0
        self.opened_at = None
        self.cooldown = 0
        self.last_error_type = None
        self.last_error = ""
        self.sample_payload_head = ""
        self._probe_in_flight = False

    def _open_locked(self, error_type, error=""):
        self.state = OPEN
        self.open_count += 1
        self.opened_at = self._clock()
        if error_type == ERROR_CONTRACT_DRIFT:
            self.cooldown = DRIFT_COOLDOWN
        else:
            idx = min(self.open_count - 1, len(COOLDOWNS) - 1)
            self.cooldown = COOLDOWNS[idx]
        self.last_error_type = error_type
        self.last_error = str(error or "")[:300]
        self._probe_in_flight = False

    def allow(self):
        """True if a call may proceed. OPEN -> HALF_OPEN after the
        cooldown, admitting exactly one probe."""
        with self._lock:
            if self.state == CLOSED:
                return True
            if self.state == OPEN:
                if self.opened_at is not None and \
                        self._clock() - self.opened_at >= self.cooldown:
                    self.state = HALF_OPEN
                    self._probe_in_flight = True
                    return True
                return False
            # HALF_OPEN: single probe only.
            if self._probe_in_flight:
                return False
            self._probe_in_flight = True
            return True

    def record_success(self):
        with self._lock:
            self.state = CLOSED
            self.consecutive_failures = 0
            self.open_count = 0
            self.opened_at = None
            self.cooldown = 0
            self.last_error_type = None
            self.last_error = ""
            self.sample_payload_head = ""
            self._probe_in_flight = False

    def record_failure(self, exc_or_type, error=""):
        """Record one failure; returns the resulting state."""
        if isinstance(exc_or_type, BaseException):
            error_type = classify_error(exc_or_type)
            error = error or f"{type(exc_or_type).__name__}: {exc_or_type}"
        else:
            error_type = str(exc_or_type)
        with self._lock:
            self.last_error_type = error_type
            self.last_error = str(error or "")[:300]
            self.sample_payload_head = truncate_sample(
                getattr(exc_or_type, "sample_payload_head", ""))
            self._probe_in_flight = False
            if error_type == ERROR_CIRCUIT_OPEN:
                return self.state  # already open; do not escalate
            self.consecutive_failures += 1
            if self.state == HALF_OPEN or \
                    error_type in IMMEDIATE_OPEN_TYPES or \
                    self.consecutive_failures >= FAILURE_THRESHOLD:
                self._open_locked(error_type, error)
            return self.state

    def snapshot(self):
        with self._lock:
            retry_after = None
            if self.state == OPEN and self.opened_at is not None:
                retry_after = max(
                    0, int(self.cooldown
                           - (self._clock() - self.opened_at)))
            return {
                "breaker_state": self.state,
                "error_type": self.last_error_type,
                "consecutive_failures": self.consecutive_failures,
                "cooldown_secs": self.cooldown if self.state != CLOSED
                else 0,
                "retry_after_secs": retry_after,
                "cooldown_remaining_sec": retry_after or 0,
                "sample_payload_head": self.sample_payload_head,
            }


_breakers = {}
_breakers_lock = threading.Lock()


def get_breaker(name):
    with _breakers_lock:
        breaker = _breakers.get(name)
        if breaker is None:
            breaker = CircuitBreaker(name)
            _breakers[name] = breaker
        return breaker


def breaker_snapshot(name):
    """Snapshot without creating state for unknown sources."""
    with _breakers_lock:
        breaker = _breakers.get(name)
    if breaker is None:
        return {"breaker_state": CLOSED, "error_type": None,
                "consecutive_failures": 0, "cooldown_secs": 0,
                "retry_after_secs": None,
                "cooldown_remaining_sec": 0,
                "sample_payload_head": ""}
    return breaker.snapshot()


def all_breaker_snapshots():
    with _breakers_lock:
        items = list(_breakers.items())
    return {name: b.snapshot() for name, b in items}


def reset_breakers_for_tests():
    with _breakers_lock:
        _breakers.clear()


# ---- contract validation ----

_SINA_LINE_RE = re.compile(r'var hq_str_([a-z]{2})(\d+)="(.*)";?$')
SINA_MIN_FIELDS = 32
SINA_MIN_VALID_PRICE_RATIO = 0.95
# Ratio is only meaningful on a real batch; a handful of matched
# symbols (stock search) can legitimately include a suspended name.
SINA_RATIO_MIN_ROWS = 20


def _is_number(v):
    try:
        return v is not None and v != "" and v != "-" \
            and float(v) == float(v)  # NaN != itself
    except (TypeError, ValueError):
        return False


class ContractValidator:
    """Upstream payload contracts, verified against live shapes
    2026-12-02/03. Drift raises ContractDriftError (Sina/Tencent)
    or returns a degraded verdict (Eastmoney H5, whose caller
    already degrades to stale/empty sections)."""

    @staticmethod
    def validate_sina_hq_batch(text, expected_symbols=None):
        """hq.sinajs.cn batch: sh/sz/bj prefix per line, >=32 comma
        fields per row, >=95% rows with a valid (>0) price on real
        batches. Returns {rows, valid_price_ratio}."""
        lines = [ln.strip() for ln in str(text or "").splitlines()
                 if ln.strip()]
        if not lines:
            raise ContractDriftError("sina hq batch: empty payload")
        valid_price = 0
        seen = []
        for line in lines:
            m = _SINA_LINE_RE.match(line)
            if not m:
                raise ContractDriftError(
                    f"sina hq batch: unrecognised line prefix: "
                    f"{line[:60]!r}", sample=text)
            prefix, code, body = m.group(1), m.group(2), m.group(3)
            if prefix not in ("sh", "sz", "bj"):
                raise ContractDriftError(
                    f"sina hq batch: bad symbol prefix {prefix!r}")
            seen.append(prefix + code)
            parts = body.split(",")
            if len(parts) < SINA_MIN_FIELDS:
                raise ContractDriftError(
                    f"sina hq batch: {prefix}{code} has "
                    f"{len(parts)} fields (<{SINA_MIN_FIELDS})",
                    sample=text)
            if _is_number(parts[3]) and float(parts[3]) > 0:
                valid_price += 1
        ratio = valid_price / len(lines)
        if len(lines) >= SINA_RATIO_MIN_ROWS and \
                ratio < SINA_MIN_VALID_PRICE_RATIO:
            raise ContractDriftError(
                f"sina hq batch: valid price ratio {ratio:.3f} "
                f"(<{SINA_MIN_VALID_PRICE_RATIO}) over "
                f"{len(lines)} rows")
        if expected_symbols:
            missing = [s for s in expected_symbols if s not in seen]
            if missing:
                raise ContractDriftError(
                    f"sina hq batch: missing symbols {missing[:5]}")
        return {"rows": len(lines), "valid_price_ratio": ratio,
                "symbols": seen}

    @staticmethod
    def validate_tencent_kline(payload, symbol, adjusted=True):
        """Tencent fqkline: data.<symbol>.qfqday|day is a non-empty
        list of [date, open, close, high, low, volume, ...] rows
        with numeric OHLCV. Accepts raw text or parsed dict."""
        if isinstance(payload, (str, bytes)):
            try:
                payload = json.loads(payload)
            except (ValueError, TypeError) as e:
                raise ContractDriftError(
                    f"tencent kline: payload not JSON: {e}") from e
        if not isinstance(payload, dict):
            raise ContractDriftError("tencent kline: payload not object")
        node = (payload.get("data") or {}).get(symbol)
        if not isinstance(node, dict):
            raise ContractDriftError(
                f"tencent kline: data.{symbol} missing")
        key = "qfqday" if adjusted else "day"
        rows = node.get(key)
        if not isinstance(rows, list) or not rows:
            raise ContractDriftError(
                f"tencent kline: {key} missing/empty for {symbol}")
        for r in rows:
            if not isinstance(r, (list, tuple)) or len(r) < 6:
                raise ContractDriftError(
                    f"tencent kline: row shape drift: {str(r)[:60]!r}")
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(r[0])):
                raise ContractDriftError(
                    f"tencent kline: bad bar date {r[0]!r}")
            if not all(_is_number(r[i]) for i in range(1, 6)):
                raise ContractDriftError(
                    f"tencent kline: non-numeric OHLCV in row "
                    f"{str(r)[:60]!r}")
        return {"rows": len(rows), "key": key}

    @staticmethod
    def validate_eastmoney_h5(payload):
        """Eastmoney H5 fund flow: returns a verdict instead of
        raising; ok=False means the caller must degrade (stale /
        empty section, labelled), never present rows as full."""
        reasons = []
        if not isinstance(payload, dict):
            return {"ok": False, "degraded": True,
                    "reasons": ["payload_not_object"], "total": 0,
                    "rows": 0}
        data = payload.get("data")
        if not isinstance(data, dict):
            reasons.append("data_missing")
            data = {}
        total = data.get("total")
        if not _is_number(total) or float(total) <= 0:
            reasons.append("total_missing_or_zero")
            total = 0
        diff = data.get("diff")
        if isinstance(diff, dict):
            diff_rows = list(diff.values())
        elif isinstance(diff, list):
            diff_rows = diff
        else:
            reasons.append("diff_missing")
            diff_rows = []
        if not diff_rows:
            reasons.append("diff_empty")
        coded = [r for r in diff_rows
                 if isinstance(r, dict) and str(r.get("f12") or "")]
        if diff_rows and not coded:
            reasons.append("no_coded_rows")
        elif len(coded) < len(diff_rows):
            # Partial shape drift: usable rows remain, but the page
            # is degraded and must be labelled as such.
            reasons.append("some_rows_missing_f12")
        ok = not reasons
        return {"ok": ok, "degraded": not ok, "reasons": reasons,
                "total": int(float(total)) if _is_number(total) else 0,
                "rows": len(coded)}


# ---- registry / execute_with_resilience (kit example, adapted) ----
# The uploaded example wraps calls as
#   data, meta = default_registry.execute_with_resilience(
#       source, fetch_fn, validator=..., fallback_fn=...)
# Adapted to this codebase: breakers are the same per-source
# registry above (no second competing registry), validators may
# raise ContractDriftError or return a result/dict with ok=False,
# and a raising fallback propagates (collector round failure
# handling stays authoritative) instead of being swallowed.

class ContractValidationResult:
    """Result-style validator verdict (kit-compatible shape)."""

    def __init__(self, ok, error_type=None, reason="", metrics=None,
                 sample_payload_head=""):
        self.ok = bool(ok)
        self.error_type = error_type or (
            None if ok else ERROR_CONTRACT_DRIFT)
        self.reason = reason
        self.metrics = metrics or {}
        self.sample_payload_head = truncate_sample(sample_payload_head)

    def __repr__(self):
        return (f"ContractValidationResult(ok={self.ok}, "
                f"error_type={self.error_type!r}, "
                f"reason={self.reason!r})")


def _result_from(fn, *args, **kwargs):
    try:
        out = fn(*args, **kwargs)
    except ContractDriftError as e:
        return ContractValidationResult(
            False, ERROR_CONTRACT_DRIFT, str(e),
            sample_payload_head=e.sample_payload_head)
    if isinstance(out, dict):
        return ContractValidationResult(
            out.get("ok", True),
            None if out.get("ok", True) else ERROR_CONTRACT_DRIFT,
            ",".join(out.get("reasons") or []), metrics=out)
    return ContractValidationResult(True, metrics={"result": out})


# Result-style aliases matching the kit example's names; the
# raising validators above remain canonical for existing callers.
ContractValidator.validate_sina_quotes_payload = staticmethod(
    lambda text, **kw: _result_from(
        ContractValidator.validate_sina_hq_batch, text))
ContractValidator.validate_tencent_kline_payload = staticmethod(
    lambda payload, symbol, **kw: _result_from(
        ContractValidator.validate_tencent_kline, payload, symbol,
        adjusted=kw.get("adjusted", True)))
ContractValidator.validate_eastmoney_fund_flow_payload = staticmethod(
    lambda payload, **kw: _result_from(
        ContractValidator.validate_eastmoney_h5, payload))


def _validate_news_items(items, channel=""):
    """News channel contract: a list whose items carry non-empty
    text (this codebase's field; the kit example assumed title).
    Empty list is a quiet channel, not drift."""
    if not isinstance(items, list):
        return ContractValidationResult(
            False, ERROR_CONTRACT_DRIFT,
            f"news channel {channel!r} did not return a list",
            sample_payload_head=repr(items))
    bad = [it for it in items
           if not isinstance(it, dict)
           or not str(it.get("text") or "").strip()]
    if items and len(bad) == len(items):
        return ContractValidationResult(
            False, ERROR_CONTRACT_DRIFT,
            f"news channel {channel!r} items missing text",
            metrics={"count": len(items)},
            sample_payload_head=repr(items[0]))
    return ContractValidationResult(
        True, metrics={"count": len(items)})


ContractValidator.validate_news_channel_items = staticmethod(
    _validate_news_items)


class SourceHealthRegistry:
    """Facade over the module breaker registry (single source of
    truth); execute_with_resilience + selftest_report."""

    def get_breaker(self, source):
        return get_breaker(source)

    def execute_with_resilience(self, source, fetch_fn, *,
                                validator=None, fallback_fn=None):
        breaker = get_breaker(source)
        if not breaker.allow():
            snap = breaker.snapshot()
            data = fallback_fn() if fallback_fn is not None else None
            return data, {
                "source": source, "degraded": True,
                "short_circuited": True,
                "breaker_state": snap["breaker_state"],
                "error_type": snap["error_type"],
                "cooldown_remaining_sec":
                    snap["cooldown_remaining_sec"],
                "sample_payload_head": snap["sample_payload_head"]}
        try:
            data = fetch_fn()
            if validator is not None:
                verdict = validator(data)
                ok = getattr(verdict, "ok", None)
                if ok is None and isinstance(verdict, dict):
                    ok = verdict.get("ok", True)
                if ok is False:
                    raise ContractDriftError(
                        getattr(verdict, "reason", "")
                        or f"{source} contract drift",
                        sample=getattr(
                            verdict, "sample_payload_head", ""))
        except Exception as exc:
            breaker.record_failure(exc)
            snap = breaker.snapshot()
            if fallback_fn is None:
                raise
            return fallback_fn(), {
                "source": source, "degraded": True,
                "short_circuited": False,
                "breaker_state": snap["breaker_state"],
                "error_type": snap["error_type"],
                "cooldown_remaining_sec":
                    snap["cooldown_remaining_sec"],
                "sample_payload_head": snap["sample_payload_head"],
                "reason": f"{type(exc).__name__}: {exc}"}
        breaker.record_success()
        return data, {
            "source": source, "degraded": False,
            "short_circuited": False, "breaker_state": CLOSED,
            "error_type": None, "cooldown_remaining_sec": 0,
            "sample_payload_head": ""}

    def selftest_report(self):
        sources = {}
        for name, snap in all_breaker_snapshots().items():
            sources[name] = {"source": name, **snap}
        degraded = [name for name, snap in sources.items()
                    if snap["breaker_state"] != CLOSED
                    or snap["consecutive_failures"]]
        warnings = [
            f"{name}: breaker {sources[name]['breaker_state']}"
            f" error_type={sources[name]['error_type']}"
            f" cooldown_remaining_sec="
            f"{sources[name]['cooldown_remaining_sec']}"
            for name in degraded]
        return {"healthy": not degraded,
                "degraded_sources": degraded,
                "sources": sources, "warnings": warnings}


default_registry = SourceHealthRegistry()
