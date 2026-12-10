"""Unified market-snapshot contract (PR1).

Every full-market consumer (collector publish, AI picks, price
alerts) validates through here. A partial batch must never pose as
the whole market: identity sets are compared against the expected
symbol universe (never a hard-coded count), reported per exchange
(沪/深/北), and a rejected snapshot must not overwrite the last
complete one. Quote time, collection time and trading phase are
kept separate so stale quotes never get a fresh timestamp.
"""
import hashlib
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")
EXCHANGES = ("sh", "sz", "bj")
# Per-quote freshness (shared with price alerts): a quote older
# than this at collection/evaluation time is stale for that stock,
# however fresh the newest quote in the batch is. A small future
# skew is tolerated (source clock), beyond it the quote is invalid.
MAX_QUOTE_AGE_S = 900
MAX_QUOTE_FUTURE_S = 300
# Zero tolerance when the expected universe is known: 95/100 is a
# missing batch, not a full market. Any missing/duplicate/extra
# identity rejects the snapshot; the previous complete snapshot and
# its market time / ranking basis stay in force (no degraded
# full-market publish). A stale symbol cache is refreshed via the
# paginated fallback instead of widening this gate.


def exchange_of(symbol):
    s = str(symbol or "").lower()
    if s[:2] in EXCHANGES:
        return s[:2]
    code = s[-6:]
    if code.startswith(("920", "4", "8")):
        return "bj"
    if code.startswith(("6", "9")):
        return "sh"
    return "sz"


def trading_phase(dt):
    """pre_open/morning/lunch/afternoon/closed/weekend/holiday
    (Asia/Shanghai; holiday = weekday XSHG non-session)."""
    if dt.weekday() >= 5:
        return "weekend"
    from . import trading_calendar
    if not trading_calendar.is_trading_day(dt):
        return "holiday"
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    if secs < 9 * 3600 + 30 * 60:
        return "pre_open"
    if secs <= 11 * 3600 + 30 * 60:
        return "morning"
    if secs < 13 * 3600:
        return "lunch"
    if secs <= 15 * 3600:
        return "afternoon"
    return "closed"


def _parse_time(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(str(value)[:19], fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    return None


parse_quote_time = _parse_time

_SUSPENDED_VALUES = {"suspended", "halted", "停牌", "暂停交易"}


def is_suspended(row):
    """True only on an explicit suspension marker on the row.

    Zero volume, price == prev_close, an old quote_time or a name
    suffix never imply suspension: without a marker a stale quote
    stays a stale quote (possible collection fault), it is not
    excused by guessing."""
    if not isinstance(row, dict):
        return False
    for key in ("suspended", "is_suspended", "halted", "is_halted"):
        value = row.get(key)
        if value is True or value == 1 or (
                isinstance(value, str)
                and value.strip().lower() in ("1", "true", "yes")
                or isinstance(value, str)
                and value.strip() in _SUSPENDED_VALUES):
            return True
    for key in ("trade_status", "trading_status", "status"):
        value = row.get(key)
        if isinstance(value, str) and (
                value.strip().lower() in _SUSPENDED_VALUES
                or value.strip() in _SUSPENDED_VALUES):
            return True
    return False


def quote_freshness(row, reference):
    """Per-stock freshness at `reference` (datetime or parseable).

    Returns "fresh" / "stale" / "missing_time" / "future" /
    "suspended". Suspended (explicit marker only) is reported
    separately so it is not counted as a collection fault; it is
    still not a fresh quote and must not trigger alerts."""
    if is_suspended(row):
        return "suspended"
    qt = _parse_time((row or {}).get("quote_time"))
    if qt is None:
        return "missing_time"
    ref = _parse_time(reference) or datetime.now(TZ)
    age = (ref - qt).total_seconds()
    if age > MAX_QUOTE_AGE_S:
        return "stale"
    if age < -MAX_QUOTE_FUTURE_S:
        return "future"
    return "fresh"


def dedupe_rows(rows):
    seen, out = set(), []
    for r in rows or []:
        sym = str(r.get("symbol") or "")
        if sym and sym not in seen:
            seen.add(sym)
            out.append(r)
    return out


def validate_snapshot(rows, expected_symbols=None, expected_total=None,
                      prev_quote_time=None, collected_at=None):
    """Validate a snapshot; returns a report dict.

    Two separate verdicts, never conflated:
    - identity completeness ("completeness"/"identity_ok"): were
      all expected codes received exactly once? This (plus batch
      quote-time regression/future) gates publishing: ok=False
      means do not publish, keep the previous complete snapshot.
    - per-quote freshness ("quote_freshness"/"quote_fresh_ok" and
      the fresh/stale/missing_time/future/suspended counts): is
      each stock's own quote_time recent at collection time? The
      newest quote in the batch says nothing about the rest:
      99 yesterday-close quotes + 1 fresh quote is identity-
      complete and publishable for display, but NOT fresh.
      Stale / no-time quotes may be displayed; consumers that act
      on a price (alerts) must check that stock's own freshness.
      Explicitly suspended rows are counted separately and do
      not count as a freshness fault.
    Reasons are machine-readable strings; freshness problems are
    in "quote_freshness_reasons", not in the publish "reasons"."""
    rows = list(rows or [])
    collected = _parse_time(collected_at) or datetime.now(TZ)
    symbols = [str(r.get("symbol") or "") for r in rows if r.get("symbol")]
    counts = Counter(symbols)
    received_set = set(symbols)
    duplicates = {s: c - 1 for s, c in counts.items() if c > 1}
    expected_set = None
    if expected_symbols:
        expected_set = {str(s.get("symbol") if isinstance(s, dict) else s)
                        for s in expected_symbols}
        expected_set.discard("")
    missing = sorted(expected_set - received_set) if expected_set else []
    extra = sorted(received_set - expected_set) if expected_set else []
    if expected_total and not expected_set:
        # Count-only universe (paginated source): shortfall = missing.
        shortfall = max(0, int(expected_total) - len(received_set))
        missing = [f"<unknown:{i}>" for i in range(shortfall)]

    by_exchange = {}
    for ex in EXCHANGES:
        exp = {s for s in (expected_set or set()) if exchange_of(s) == ex}
        rec = {s for s in received_set if exchange_of(s) == ex}
        by_exchange[ex] = {
            "expected": len(exp) if expected_set else None,
            "received": len(rec),
            "missing": len(exp - rec) if expected_set else None,
            "duplicate": sum(c for s, c in duplicates.items()
                             if exchange_of(s) == ex),
            "extra": len(rec - exp) if expected_set else None,
        }

    quote_times = [t for t in (_parse_time(r.get("quote_time"))
                               for r in rows) if t]
    quote_time = max(quote_times) if quote_times else None
    oldest_quote_time = min(quote_times) if quote_times else None
    prev_qt = _parse_time(prev_quote_time)

    # Freshness per received identity (first row wins, as in the
    # published deduped stocks), judged against collection time.
    freshness = {}
    for r in dedupe_rows(rows):
        freshness[str(r.get("symbol"))] = quote_freshness(r, collected)
    fresh_counts = Counter(freshness.values())
    for ex in EXCHANGES:
        ex_counts = Counter(v for s, v in freshness.items()
                            if exchange_of(s) == ex)
        by_exchange[ex].update({
            "fresh": ex_counts["fresh"], "stale": ex_counts["stale"],
            "missing_time": ex_counts["missing_time"],
            "future": ex_counts["future"],
            "suspended": ex_counts["suspended"],
        })
    freshness_reasons = []
    if fresh_counts["stale"]:
        freshness_reasons.append(f"stale_quotes:{fresh_counts['stale']}")
    if fresh_counts["missing_time"]:
        freshness_reasons.append(
            f"missing_quote_time:{fresh_counts['missing_time']}")
    if fresh_counts["future"]:
        freshness_reasons.append(f"future_quotes:{fresh_counts['future']}")
    if not received_set:
        freshness_status = "empty"
    elif fresh_counts["stale"] or fresh_counts["future"]:
        freshness_status = "stale"
    elif fresh_counts["missing_time"]:
        freshness_status = "unknown"
    elif not fresh_counts["fresh"]:
        freshness_status = "suspended"
    else:
        freshness_status = "fresh"
    # Fresh enough to act on = at least one fresh quote and every
    # non-suspended quote is fresh. Suspended rows are exempt from
    # the fault count, not promoted to fresh (an all-suspended
    # batch is "suspended", not fresh).
    quote_fresh_ok = bool(fresh_counts["fresh"]) and not freshness_reasons

    identity_reasons = []
    expected_n = len(expected_set) if expected_set else (expected_total or 0)
    if missing:
        identity_reasons.append(f"missing_batch:{len(missing)}")
    if duplicates:
        identity_reasons.append(
            f"duplicate_symbols:{sum(duplicates.values())}")
    if extra:
        identity_reasons.append(f"extra_symbols:{len(extra)}")
    if not received_set:
        identity_reasons.append("empty_snapshot")
    reasons = list(identity_reasons)
    if quote_time and prev_qt and quote_time < prev_qt:
        reasons.append("quote_time_regression")
    if quote_time and (quote_time - collected).total_seconds() \
            > MAX_QUOTE_FUTURE_S:
        reasons.append("quote_time_in_future")

    snapshot_id = hashlib.sha256(
        ("|".join(sorted(received_set)) + "@"
         + (quote_time.isoformat() if quote_time else "")).encode()
    ).hexdigest()[:16]
    return {
        # ok = publishable (identity-complete, no batch time
        # regression/future). It does NOT mean quotes are fresh;
        # see quote_fresh_ok / quote_freshness.
        "ok": not reasons,
        "identity_ok": not identity_reasons,
        "completeness": "complete" if not identity_reasons else "rejected",
        "reasons": reasons,
        "quote_fresh_ok": quote_fresh_ok,
        "quote_freshness": freshness_status,
        "quote_freshness_reasons": freshness_reasons,
        "fresh_quotes": fresh_counts["fresh"],
        "stale_quotes": fresh_counts["stale"],
        "missing_quote_time": fresh_counts["missing_time"],
        "future_quotes": fresh_counts["future"],
        "suspended_quotes": fresh_counts["suspended"],
        "stale_sample": sorted(
            s for s, v in freshness.items() if v == "stale")[:20],
        "missing_quote_time_sample": sorted(
            s for s, v in freshness.items()
            if v == "missing_time")[:20],
        "suspended_sample": sorted(
            s for s, v in freshness.items() if v == "suspended")[:20],
        "snapshot_id": snapshot_id,
        "expected": expected_n or None,
        "received": len(received_set),
        "raw_rows": len(rows),
        "missing": len(missing),
        "missing_sample": missing[:20],
        "duplicate": sum(duplicates.values()),
        "extra": len(extra),
        "extra_sample": extra[:20],
        "by_exchange": by_exchange,
        # quote_time is the NEWEST quote in the batch only; pair it
        # with oldest_quote_time / the freshness counts above.
        "quote_time": quote_time.isoformat() if quote_time else None,
        "oldest_quote_time": (oldest_quote_time.isoformat()
                              if oldest_quote_time else None),
        "collected_at": collected.isoformat(),
        "trading_phase": trading_phase(collected),
    }
