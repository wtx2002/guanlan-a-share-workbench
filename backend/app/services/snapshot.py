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
    """Validate identity completeness; returns a report dict.

    ok=False means: do not publish, keep the previous complete
    snapshot. Reasons are machine-readable strings."""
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
    prev_qt = _parse_time(prev_quote_time)

    reasons = []
    expected_n = len(expected_set) if expected_set else (expected_total or 0)
    if missing:
        reasons.append(f"missing_batch:{len(missing)}")
    if duplicates:
        reasons.append(f"duplicate_symbols:{sum(duplicates.values())}")
    if extra:
        reasons.append(f"extra_symbols:{len(extra)}")
    if not received_set:
        reasons.append("empty_snapshot")
    if quote_time and prev_qt and quote_time < prev_qt:
        reasons.append("quote_time_regression")
    if quote_time and (quote_time - collected).total_seconds() > 300:
        reasons.append("quote_time_in_future")

    snapshot_id = hashlib.sha256(
        ("|".join(sorted(received_set)) + "@"
         + (quote_time.isoformat() if quote_time else "")).encode()
    ).hexdigest()[:16]
    return {
        "ok": not reasons,
        "completeness": "complete" if not reasons else "rejected",
        "reasons": reasons,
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
        "quote_time": quote_time.isoformat() if quote_time else None,
        "collected_at": collected.isoformat(),
        "trading_phase": trading_phase(collected),
    }
