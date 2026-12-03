"""A-share trading calendar (exchange_calendars XSHG).

Single source of truth for "is this a trading day" across collector
scheduling, snapshot trading_phase, historical replay and picks
1/5/20-day performance targets.

Primary: exchange_calendars' XSHG (Shanghai) calendar when the
package is installed. Fallback: a builtin weekday-holiday table
generated from exchange_calendars 4.13.4 XSHG sessions
(2024-01-01..2026-12-31 from exchange_calendars, extended
through 2027-12-31 from the State Council 2027 holiday notice
国办发明电〔2026〕10号, 2026-11-05; exchange-specific 2027
closures beyond that notice remain 待交易所公告核对), so the workbench
keeps correct holiday behaviour even without the (heavy: pandas)
dependency. Coverage ends 2027-12-31: scheduling (is_trading_day)
falls back to Mon-Fri outside coverage so collection does not die,
but return/performance target dates (next_trading_day /
trading_days_after) never extrapolate past coverage -- they stop
and callers report calendar_uncovered （日历未覆盖） instead of
guessing holidays.

Exchange notes: exchange_calendars has no XSHE (Shenzhen) calendar
and its XBSE (Beijing) calendar marks e.g. 2026-10-01 as a session,
which contradicts the unified A-share holiday schedule. SSE, SZSE
and BSE share the same public-holiday closures in practice, so
XSHG governs all three here; per-exchange differences (none known
for regular sessions) would need an authoritative source.
"""
import logging
from datetime import date, datetime, timedelta

logger = logging.getLogger(__name__)

CALENDAR_NAME = "XSHG"
GENERATED_FROM = "exchange_calendars 4.13.4 XSHG"
BUILTIN_FROM = "2024-01-01"
BUILTIN_TO = "2027-12-31"

# Weekday non-sessions of XSHG, generated from exchange_calendars
# 4.13.4 (see module docstring). Regenerate on dependency upgrade.
BUILTIN_HOLIDAYS = frozenset([
    "2024-01-01", "2024-02-09", "2024-02-12", "2024-02-13",
    "2024-02-14", "2024-02-15", "2024-02-16", "2024-04-04",
    "2024-04-05", "2024-05-01", "2024-05-02", "2024-05-03",
    "2024-06-10", "2024-09-16", "2024-09-17", "2024-10-01",
    "2024-10-02", "2024-10-03", "2024-10-04", "2024-10-07",
    "2025-01-01", "2025-01-28", "2025-01-29", "2025-01-30",
    "2025-01-31", "2025-02-03", "2025-02-04", "2025-04-04",
    "2025-05-01", "2025-05-02", "2025-05-05", "2025-06-02",
    "2025-10-01", "2025-10-02", "2025-10-03", "2025-10-06",
    "2025-10-07", "2025-10-08",
    "2026-01-01", "2026-01-02", "2026-02-16", "2026-02-17",
    "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-23",
    "2026-04-06", "2026-05-01", "2026-05-04", "2026-05-05",
    "2026-06-19", "2026-09-25", "2026-10-01", "2026-10-02",
    "2026-10-05", "2026-10-06", "2026-10-07",
    # 2027 weekday closures per 国务院办公厅 2027年部分节假日安排
    # (国办发明电〔2026〕10号): 元旦1/1, 春节2/5+2/8-2/12,
    # 清明4/5, 劳动节5/3-5/5, 端午6/9, 中秋9/15, 国庆10/1+10/4-10/7.
    # Make-up workdays (调休) are weekends: exchanges stay closed.
    "2027-01-01", "2027-02-05", "2027-02-08", "2027-02-09",
    "2027-02-10", "2027-02-11", "2027-02-12", "2027-04-05",
    "2027-05-03", "2027-05-04", "2027-05-05", "2027-06-09",
    "2027-09-15", "2027-10-01", "2027-10-04", "2027-10-05",
    "2027-10-06", "2027-10-07",
])

_calendar = None
_calendar_tried = False


def _exchange_calendar():
    global _calendar, _calendar_tried
    if not _calendar_tried:
        _calendar_tried = True
        try:
            import exchange_calendars
            _calendar = exchange_calendars.get_calendar(CALENDAR_NAME)
        except Exception:
            logger.info("exchange_calendars unavailable; using "
                        "builtin XSHG holiday table (%s)",
                        GENERATED_FROM)
            _calendar = None
    return _calendar


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def is_trading_day(value, extra_holidays=None):
    """True when `value` is an A-share trading day (XSHG session).

    extra_holidays: caller-injected additional closed dates, honoured
    on top of the calendar. Out-of-calendar-range dates use the
    Mon-Fri rule (see calendar_info for the limitation)."""
    d = _as_date(value)
    if d is None:
        return False
    if extra_holidays and d.isoformat() in {
            str(h)[:10] for h in extra_holidays}:
        return False
    cal = _exchange_calendar()
    if cal is not None and d.isoformat() <= "2026-12-31":
        try:
            return bool(cal.is_session(d.isoformat()))
        except Exception:
            pass  # out of bounds -> builtin/weekday below
    if BUILTIN_FROM <= d.isoformat() <= BUILTIN_TO:
        return d.weekday() < 5 and d.isoformat() not in BUILTIN_HOLIDAYS
    return d.weekday() < 5


def coverage_bounds():
    """(from_iso, to_iso) dates the calendar actually covers."""
    cal = _exchange_calendar()
    if cal is not None:
        try:
            # Builtin table extends past the package bounds (2027
            # State Council schedule); coverage is the union.
            return (min(str(cal.first_session)[:10], BUILTIN_FROM),
                    max(str(cal.last_session)[:10], BUILTIN_TO))
        except Exception:
            pass
    return BUILTIN_FROM, BUILTIN_TO


def is_covered(value):
    """True when `value` lies inside calendar coverage."""
    d = _as_date(value)
    if d is None:
        return False
    lo, hi = coverage_bounds()
    return lo <= d.isoformat() <= hi


def next_trading_day(value, extra_holidays=None):
    """First trading day strictly after `value` (ISO date string).

    Strict about coverage: returns None when the next session would
    fall outside calendar coverage （日历未覆盖） rather than
    extrapolating Mon-Fri past the calendar end."""
    d = _as_date(value)
    if d is None or not is_covered(d):
        return None
    cur = d
    for _ in range(370):
        cur += timedelta(days=1)
        if not is_covered(cur):
            return None
        if is_trading_day(cur, extra_holidays):
            return cur.isoformat()
    return None


def trading_days_after(value, count, extra_holidays=None):
    """Next `count` trading-day ISO dates after `value`.

    Shorter than `count` when coverage ends first; callers must
    treat the missing tail as calendar_uncovered, never shift."""
    out, cur = [], _as_date(value)
    if cur is None:
        return out
    while len(out) < count:
        nxt = next_trading_day(cur, extra_holidays)
        if nxt is None:
            break
        out.append(nxt)
        cur = _as_date(nxt)
    return out


def calendar_info():
    cal = _exchange_calendar()
    return {
        "calendar": CALENDAR_NAME,
        "basis": ("exchange_calendars XSHG sessions" if cal is not None
                  else "builtin XSHG holiday table"),
        "generated_from": GENERATED_FROM,
        "builtin_coverage": f"{BUILTIN_FROM}..{BUILTIN_TO}",
        "coverage": "..".join(coverage_bounds()),
        "coverage_end": coverage_bounds()[1],
        "uncovered_label": "日历未覆盖",
        "note": ("SSE/SZSE/BSE share public-holiday closures; "
                 "exchange_calendars has no XSHE calendar and its "
                 "XBSE calendar disagrees with the unified schedule "
                 "(marks 2026-10-01 a session), so XSHG governs all. "
                 "Dates outside calendar coverage: scheduling "
                 "falls back to Mon-Fri, but performance target "
                 "dates stop at coverage end and report "
                 "calendar_uncovered （日历未覆盖）."),
    }
