"""Picks snapshot history: save daily short/long boards, compare two
dates, and render a daily bulletin (new entries / dropouts / rank moves).
Merged concept from the turn21 package; implemented against this
package's picks payload and SQLite layer.
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database

BOARDS = ("short", "long")
BOARD_LABEL = {"short": "短线榜", "long": "长线榜"}


def today_str():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


def _meta_value(value):
    value = str(value).strip() if value is not None else ""
    return value or "unknown"


def picks_metadata(picks):
    """Scoring provenance of a picks payload.

    Reads top-level scoring_version / snapshot_id / as_of first (the
    contract for new payloads), then the nested snapshot report /
    updated_at that current payloads carry. Anything absent is
    'unknown', never inferred from the date or board contents."""
    picks = picks or {}
    snapshot = picks.get("snapshot") or {}
    return {
        "score_version": _meta_value(
            picks.get("scoring_version") or picks.get("score_version")),
        "snapshot_id": _meta_value(
            picks.get("snapshot_id") or snapshot.get("snapshot_id")),
        "research_as_of": _meta_value(
            picks.get("as_of") or picks.get("research_as_of")
            or picks.get("updated_at")
            or snapshot.get("quote_time")),
    }


def save_all(picks, date=None):
    date = date or today_str()
    meta = picks_metadata(picks)
    saved, versions = {}, {}
    from . import evidence_archive
    for board in BOARDS:
        items = picks.get(board) or []
        board_meta = {**meta,
                      "config_version": evidence_archive.CONFIG_VERSION,
                      "evidence_hash": evidence_archive.evidence_hash(
                          {"board": board, "date": date,
                           "items": items, **meta})}
        ver = database.save_picks_snapshot(
            date, board, items, **board_meta)
        saved[board] = len(items)
        versions[board] = ver
    return {"date": date, "saved": saved, "versions": versions,
            **meta}


def _ranked(items):
    return {it.get("code"): (i + 1, it) for i, it in enumerate(items or [])
            if it.get("code")}


def compare_items(before, after):
    b, a = _ranked(before), _ranked(after)
    new = [{"code": c, "name": a[c][1].get("name"), "rank": a[c][0],
            "score": a[c][1].get("score")} for c in a if c not in b]
    dropped = [{"code": c, "name": b[c][1].get("name"), "rank": b[c][0],
                "score": b[c][1].get("score")} for c in b if c not in a]
    moved = [{"code": c, "name": a[c][1].get("name"),
              "from_rank": b[c][0], "to_rank": a[c][0],
              "score": a[c][1].get("score"),
              "score_delta": round((a[c][1].get("score") or 0)
                                   - (b[c][1].get("score") or 0), 1)}
             for c in a if c in b and a[c][0] != b[c][0]]
    new.sort(key=lambda x: x["rank"])
    dropped.sort(key=lambda x: x["rank"])
    moved.sort(key=lambda x: x["to_rank"])
    return {"new": new, "dropped": dropped, "moved": moved}


def compare(board, date_from, date_to, version_from=None,
            version_to=None):
    """Compare two boards; same-day intraday versions compare via
    version_from/version_to (default: latest version of each date)."""
    before_meta = database.get_picks_snapshot_meta(
        date_from, board, version=version_from)
    after_meta = database.get_picks_snapshot_meta(
        date_to, board, version=version_to)
    if before_meta is None or after_meta is None:
        return None
    return {"board": board, "from": date_from, "to": date_to,
            "version_from": before_meta["version"],
            "version_to": after_meta["version"],
            **compare_items(before_meta["items"],
                            after_meta["items"])}


def bulletin(date=None):
    dates = database.picks_dates(limit=60)
    if not dates:
        return None
    date = date or dates[0]
    if date not in dates:
        return None
    idx = dates.index(date)
    prev = dates[idx + 1] if idx + 1 < len(dates) else None
    lines = [f"观澜每日选股播报 {date}"]
    boards = {}
    for board in BOARDS:
        items = database.get_picks_snapshot(date, board) or []
        boards[board] = items
        lines.append(f"\n【{BOARD_LABEL[board]}】前5：")
        for i, it in enumerate(items[:5], 1):
            lines.append(f"{i}. {it.get('name')}({it.get('code')}) "
                         f"分{it.get('score')} 涨跌{it.get('pct')}%")
        if prev:
            diff = compare_items(
                database.get_picks_snapshot(prev, board) or [], items)
            if diff["new"]:
                lines.append("新进榜：" + "、".join(
                    f"{x['name']}({x['code']})#{x['rank']}"
                    for x in diff["new"][:8]))
            if diff["dropped"]:
                lines.append("跌出榜：" + "、".join(
                    f"{x['name']}({x['code']})" for x in diff["dropped"][:8]))
            big = [x for x in diff["moved"]
                   if abs(x["from_rank"] - x["to_rank"]) >= 3]
            if big:
                lines.append("名次大变：" + "、".join(
                    f"{x['name']} {x['from_rank']}->{x['to_rank']}"
                    for x in big[:8]))
    if not prev:
        lines.append("\n（首个快照日，无上一期可比）")
    lines.append("\n注：规则评分榜单，非投资建议；传闻类催化已标注未证实，"
                 "澄清否认不作利好。")
    return {"date": date, "prev_date": prev, "text": "\n".join(lines),
            "boards": boards, "generated_at": int(time.time())}


# ---- board performance: 1/5/20 trading-day return vs benchmark ----
#
# Alignment contract (fix for missing-snapshot shifting / dropouts):
# * Trading calendar = exchange_calendars XSHG sessions (see
#   services/trading_calendar.py; builtin holiday table generated
#   from exchange_calendars 4.13.4 when the package is absent).
#   Caller-injected known_holidays still apply on top.
# * Primary prices are independent daily bars (default
#   backtest.fetch_daily, injectable via daily_fetcher). A bar's date
#   is the actual trading day: the horizon price is the bar dated
#   exactly entry+h trading days, so a stock that dropped off the
#   board keeps being tracked and a missing board snapshot cannot
#   shift the series.
# * If daily bars are unavailable for a stock (fetch error, or no bar
#   on any target date), fall back to stored snapshots aligned to the
#   same calendar target dates: a missing snapshot date is a None
#   placeholder marked gap / missing_snapshot_dates, never shifted
#   to the next stored snapshot.
# * Caller-provided prices keep the legacy positional contract
#   (prices[i] = close i+1 trading days after entry).
# * Benchmark: caller-provided entry+prices keep the originalbasis;
#   when neither is provided, index daily bars (default sh000001
#   上证指数) are used and the source is named in the response.

import re as _re
from datetime import date as _date_cls
from datetime import timedelta as _timedelta

PERFORMANCE_HORIZONS = (1, 5, 20)
KNOWN_HOLIDAYS = frozenset()
KNOWN_HOLIDAYS_COVERAGE = (
    "exchange_calendars XSHG sessions (builtin holiday table "
    "generated from exchange_calendars 4.13.4, 2024-2026, when the "
    "package is not installed); SSE/SZSE/BSE share holiday "
    "closures, XSHG governs all; target dates past coverage end "
    "(2026-12-31) are calendar_uncovered （日历未覆盖） and their "
    "returns are paused as insufficient_data, never extrapolated "
    "Mon-Fri")
DEFAULT_BENCHMARK_SYMBOL = "sh000001"
_BENCHMARK_SYMBOL_RE = _re.compile(r"^(sh|sz|bj)\d{6}$")
PERFORMANCE_METHOD = (
    "entry price = price recorded on the board (entry day); "
    "horizon h price = close on the h-th trading day after entry "
    "(entry day not included), where trading days are XSHG "
    "exchange-calendar sessions minus caller known_holidays "
    "(calendar: " + KNOWN_HOLIDAYS_COVERAGE + "; exact-date "
    "matching yields a gap/insufficient_data for a missing date "
    "instead of shifting to a later price; horizons whose target "
    "date falls past calendar coverage end are calendar_uncovered "
    "（日历未覆盖） insufficient_data); "
    "primary price source is independent daily bars "
    "(backtest.fetch_daily by default, bar date = actual trading "
    "day, exact-date match, dropped-off-board stocks still "
    "tracked); if daily bars are unavailable for a stock, stored "
    "board snapshots aligned to the same calendar dates are the "
    "fallback, with a missing snapshot date left as a None gap "
    "(gap/missing_snapshot_dates), never shifted to the next "
    "snapshot; caller-provided prices keep the positional contract "
    "prices[i] = close i+1 trading days after entry; "
    "prices are compared on one basis only: raw (unadjusted) "
    "horizon close vs the raw board entry price, or qfq-adjusted "
    "horizon close vs the qfq entry-date close when both exist "
    "(price_basis names which); a qfq-only horizon price with no "
    "qfq entry price is insufficient_data, never divided by the "
    "raw entry price; "
    "return_pct = price/entry-1; relative_return_pct = return_pct "
    "- benchmark_return_pct (percentage points, arithmetic excess, "
    "not a ratio); benchmark is caller-provided when supplied, "
    "otherwise index daily bars (see benchmark_source); a horizon "
    "with a missing/non-positive price or benchmark leg is "
    "insufficient_data, never interpolated or carried forward")


def _positive(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _series(values):
    """Normalise a price series to floats/None, preserving positions
    (a gap stays a gap so trading-day alignment is not shifted)."""
    out = []
    for v in values or []:
        if isinstance(v, dict):
            v = v.get("price", v.get("close"))
        out.append(_positive(v))
    return out


def _parse_date(value):
    try:
        return _date_cls.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _holiday_set(known_holidays):
    if known_holidays is None:
        return set(KNOWN_HOLIDAYS)
    return {str(h)[:10] for h in known_holidays}


def is_trading_day(value, known_holidays=None):
    """XSHG exchange-calendar session (holidays excluded), plus any
    caller-injected known_holidays."""
    from . import trading_calendar
    return trading_calendar.is_trading_day(
        value, _holiday_set(known_holidays) or None)


def trading_days_after(entry_date, count=max(PERFORMANCE_HORIZONS),
                       known_holidays=None):
    """Next `count` XSHG trading-day dates (ISO strings) after
    entry_date, skipping weekends, exchange holidays and any
    caller-injected known_holidays."""
    from . import trading_calendar
    return trading_calendar.trading_days_after(
        entry_date, count, _holiday_set(known_holidays) or None)


def compute_performance(entry_price, prices, benchmark_entry_price=None,
                        benchmark_prices=None,
                        horizons=PERFORMANCE_HORIZONS,
                        target_dates=None, gap_dates=None,
                        entry_prices=None, price_bases=None,
                        price_reasons=None):
    """1/5/20 trading-day absolute + benchmark-relative return.

    prices / benchmark_prices are subsequent trading-day closes in
    order (first element = entry day +1); a None position is a gap
    for that trading day and is never shifted. target_dates, when
    given, labels each position with its calendar trading date;
    gap_dates marks positions whose None is a missing-snapshot gap.
    Insufficient legs are explicit."""
    entry = _positive(entry_price)
    series = _series(prices)
    # Per-horizon entry price / basis: qfq horizons divide by the
    # qfq entry close, raw horizons by the raw board price; the two
    # bases are never mixed in one return.
    entry_by_h = {}
    if isinstance(entry_prices, dict):
        entry_by_h = {int(k): _positive(v)
                      for k, v in entry_prices.items()}
    elif entry_prices:
        entry_by_h = {i + 1: _positive(v)
                      for i, v in enumerate(entry_prices)}
    bench_entry = _positive(benchmark_entry_price)
    bench = _series(benchmark_prices)
    gaps = {str(g)[:10] for g in (gap_dates or [])}
    out = {}
    for h in horizons:
        target = (target_dates[h - 1]
                  if target_dates and len(target_dates) >= h else None)
        price = series[h - 1] if len(series) >= h else None
        bench_price = bench[h - 1] if len(bench) >= h else None
        h_entry = entry_by_h.get(h, entry)
        basis = (price_bases[h - 1]
                 if price_bases and len(price_bases) >= h else None)
        row = {"horizon_days": h, "status": "insufficient_data",
               "date": target, "gap": bool(target and target in gaps
                                            and price is None),
               "price": None, "price_basis": basis,
               "entry_price": h_entry, "return_pct": None,
               "benchmark_date": target,
               "benchmark_price": None, "benchmark_return_pct": None,
               "relative_return_pct": None, "reason": None}
        if h_entry is None:
            row["reason"] = "invalid_entry_price"
        elif price is None and price_reasons \
                and len(price_reasons) >= h and price_reasons[h - 1]:
            row["reason"] = price_reasons[h - 1]
        elif price is None:
            if row["gap"]:
                row["reason"] = (
                    f"missing_snapshot_gap: no stored snapshot for "
                    f"{target}; None placeholder, not shifted to the "
                    f"next snapshot")
            elif len(series) < h:
                row["reason"] = (
                    f"need {h} subsequent trading-day prices, "
                    f"have {len(series)} usable positions")
            elif target:
                row["reason"] = (
                    f"price_missing_on_{target}: no price on that "
                    f"trading day, not shifted or interpolated")
            else:
                row["reason"] = "price_missing"
        elif bench_entry is None or bench_price is None:
            row["price"] = price
            row["return_pct"] = round((price / h_entry - 1) * 100, 4)
            row["reason"] = "benchmark_missing"
        else:
            row["status"] = "ok"
            row["price"] = price
            row["return_pct"] = round((price / h_entry - 1) * 100, 4)
            row["benchmark_price"] = bench_price
            row["benchmark_return_pct"] = round(
                (bench_price / bench_entry - 1) * 100, 4)
            row["relative_return_pct"] = round(
                row["return_pct"] - row["benchmark_return_pct"], 4)
        out[str(h)] = row
    return {"entry_price": entry, "horizons": out,
            "method": PERFORMANCE_METHOD}


def _default_daily_fetcher(symbol, count):
    from . import backtest
    return backtest.fetch_daily(symbol, count)


def _daily_count(entry_date):
    """Bars to request so the window reaches back to entry: the
    daily feed returns the latest `count` bars, so an entry older
    than the window yields no target-date bars and the caller falls
    back / reports gaps instead of shifting."""
    entry = _parse_date(entry_date)
    today = _parse_date(today_str())
    if entry is None or today is None:
        return 320
    return min(2000, max(60, (today - entry).days + 60))


def _fetch_daily_by_date(fetcher, symbol, count):
    """fetcher(symbol, count) -> (symbol, bars, source) like
    backtest.fetch_daily, or a bare bars list. Returns
    ({date: {"raw": raw_close|None, "adjusted": qfq_close|None}},
    source). A bar flagged adjusted (qfq series) contributes only
    its adjusted close; raw_close is the unadjusted leg. Plain
    close-only bars (injected fixtures / Sina raw series, where
    close == raw_close) count as raw. The two bases are kept apart
    so a qfq-only horizon price is never divided by a raw entry."""
    result = fetcher(symbol, count)
    if isinstance(result, (tuple, list)) and len(result) == 3 \
            and isinstance(result[1], (list, tuple)):
        bars, source = result[1], str(result[2])
    elif isinstance(result, (list, tuple)):
        bars, source = result, "injected_daily_fetcher"
    elif isinstance(result, dict) and isinstance(
            result.get("bars"), (list, tuple)):
        bars = result["bars"]
        source = str(result.get("source") or "injected_daily_fetcher")
    else:
        raise ValueError(f"daily fetcher returned no bars for {symbol}")
    by_date = {}
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        day = str(bar.get("date") or bar.get("day") or "")[:10]
        if _parse_date(day) is None:
            continue
        raw = _positive(bar.get("raw_close"))
        close = _positive(bar.get("close"))
        if bar.get("adjusted"):
            adjusted = close
            if raw is None:
                raw = None
        elif raw is not None:
            # Merged raw+qfq bar without the flag: close is qfq.
            adjusted = close if close != raw else None
        else:
            raw, adjusted = close, None
        if raw is not None or adjusted is not None:
            by_date[day] = {"raw": raw, "adjusted": adjusted}
    return by_date, source


def _basis_series(by_date, entry_date, target_dates, board_entry):
    """(prices, entry_prices, bases, reasons) aligned to targets.

    Raw horizon vs raw board entry preferred; else qfq horizon vs
    qfq entry-date close; a qfq-only horizon with no qfq entry is
    None with a basis-mismatch reason (insufficient_data)."""
    entry_bar = by_date.get(str(entry_date)[:10]) or {}
    prices, entries, bases, reasons = [], [], [], []
    # Ex-rights continuity: when both qfq legs exist, qfq/qfq is
    # the economically correct return (raw/raw fakes a crash across
    # a split/dividend). Board entry (raw, intraday) is converted
    # to the entry-date qfq basis via that day's factor.
    entry_factor = None
    if entry_bar.get("raw") and entry_bar.get("adjusted"):
        entry_factor = entry_bar["adjusted"] / entry_bar["raw"]
    for day in target_dates:
        bar = by_date.get(day) or {}
        if bar.get("adjusted") is not None and entry_factor \
                and _positive(board_entry):
            prices.append(bar["adjusted"])
            entries.append(_positive(board_entry) * entry_factor)
            bases.append("qfq_adjusted")
            reasons.append(None)
        elif bar.get("raw") is not None:
            prices.append(bar["raw"])
            entries.append(_positive(board_entry))
            bases.append("raw_unadjusted")
            reasons.append(None)
        elif bar.get("adjusted") is not None \
                and entry_bar.get("adjusted") is not None:
            prices.append(bar["adjusted"])
            entries.append(entry_bar["adjusted"])
            bases.append("qfq_adjusted")
            reasons.append(None)
        elif bar.get("adjusted") is not None:
            prices.append(None)
            entries.append(_positive(board_entry))
            bases.append("qfq_adjusted_only")
            reasons.append(
                "price_basis_mismatch: horizon price is qfq-adjusted "
                "only and no qfq entry-date price exists; not "
                "divided by the raw entry price "
                "(insufficient_data)")
        else:
            prices.append(None)
            entries.append(_positive(board_entry))
            bases.append(None)
            reasons.append(None)
    return prices, entries, bases, reasons


def _stored_price_series(board, date, codes, target_dates):
    """Fallback prices from stored snapshots of the same board,
    aligned to calendar target_dates: one position per target
    trading day, None where that date's snapshot is missing (gap)
    or the stock was not on that day's board. The next stored
    snapshot is never shifted into a missing date's position.
    Snapshots dated on non-target days (e.g. weekends) do not fill
    any position. missing_snapshot_dates only counts target dates
    up to the latest stored snapshot (later targets are simply not
    stored yet, not provenmissing)."""
    later = [s for s in database.list_picks_snapshots(board)
             if s["date"] > date]
    by_date = {s["date"]: {it.get("code"): it for it in s["items"]}
               for s in later}
    series = {}
    for code in codes:
        series[code] = [
            _positive((by_date.get(day, {}).get(code) or {})
                      .get("price"))
            for day in target_dates]
    latest = later[-1]["date"] if later else None
    missing = [day for day in target_dates
               if day not in by_date and latest and day <= latest]
    return series, [s["date"] for s in later], missing


def board_performance(board, date, prices_by_code=None,
                      benchmark_entry_price=None, benchmark_prices=None,
                      daily_fetcher=None,
                      benchmark_symbol=DEFAULT_BENCHMARK_SYMBOL,
                      known_holidays=None, version=None):
    """Performance of one stored board (date+board), or None if absent.

    `version` binds the calculation to that same-day board version
    (intraday before/after comparison); omitted = latest version.
    The response names the version/version_id actually used.

    prices_by_code: optional {code: [subsequent closes]} supplied by
    the caller (legacy positional contract, kept compatible). When
    omitted, each entry stock is tracked by independent daily bars
    (daily_fetcher(symbol, count), default backtest.fetch_daily;
    injectable for tests) matched by exact trading date, so stocks
    that dropped off the board are still tracked; a stock whose
    daily bars are unavailable falls back to calendar-aligned
    stored snapshots with missing dates as None gaps.

    Benchmark: supplied entry+prices keep the originalbasis; when
    neither is supplied, index daily bars for benchmark_symbol
    (default sh000001 上证指数) supply entry/target closes and
    benchmark_source names that origin. A partially supplied
    benchmark is not mixed with index bars."""
    if not _BENCHMARK_SYMBOL_RE.match(str(benchmark_symbol or "")):
        raise ValueError(
            "benchmark_symbol must carry an exchange prefix, "
            "e.g. sh000001")
    snap = database.get_picks_snapshot_meta(date, board,
                                            version=version)
    if snap is None:
        return None
    items = snap["items"]
    codes = [it.get("code") for it in items]
    holidays = _holiday_set(known_holidays)
    target_dates = trading_days_after(
        date, max(PERFORMANCE_HORIZONS), holidays)
    fetcher = daily_fetcher or _default_daily_fetcher
    count = _daily_count(date)

    item_source, item_detail, item_fallback = {}, {}, {}
    item_entries, item_bases, item_reasons = {}, {}, {}
    if prices_by_code is not None:
        series = {c: (prices_by_code.get(c) or []) for c in codes}
        source, later_dates, missing = "provided_prices", [], []
        for c in codes:
            item_source[c] = "provided_prices"
            item_detail[c] = "caller-supplied positional series"
            item_bases[c] = ["provided_same_basis_as_entry"] * \
                len(target_dates)
    else:
        stored, later_dates, missing = _stored_price_series(
            board, date, codes, target_dates)
        series = {}
        for item in items:
            code = item.get("code")
            symbol = item.get("symbol") or code
            try:
                by_date, daily_source = _fetch_daily_by_date(
                    fetcher, symbol, count)
                daily, entries, bases, reasons = _basis_series(
                    by_date, date, target_dates, item.get("price"))
                if not any(p is not None for p in daily) \
                        and not any(reasons):
                    raise ValueError(
                        "no daily bar on any target trading date")
                series[code] = daily
                item_entries[code] = entries
                item_bases[code] = bases
                item_reasons[code] = reasons
                item_source[code] = "daily_bars"
                item_detail[code] = daily_source
            except Exception as e:  # daily unavailable -> fallback
                series[code] = stored.get(code) or \
                    [None] * len(target_dates)
                item_bases[code] = ["raw_unadjusted"] * \
                    len(target_dates)
                item_source[code] = "stored_snapshots"
                item_detail[code] = "calendar-aligned stored snapshots"
                item_fallback[code] = (
                    f"daily bars unavailable for {symbol}: {e}")[:300]
        used = {item_source[c] for c in codes}
        if used == {"daily_bars"}:
            source = "daily_bars"
        elif "daily_bars" in used:
            source = "daily_bars+stored_snapshots_fallback"
        else:
            source = "stored_snapshots"

    benchmark_provided = bool(
        _positive(benchmark_entry_price) and benchmark_prices)
    if benchmark_entry_price is not None \
            or benchmark_prices is not None:
        bench_entry, bench_prices = benchmark_entry_price, \
            benchmark_prices
        benchmark_source = "provided" if benchmark_provided \
            else "provided_partial"
        benchmark_available = benchmark_provided
    else:
        bench_entry, bench_prices = None, None
        benchmark_available = False
        try:
            by_date, daily_source = _fetch_daily_by_date(
                fetcher, benchmark_symbol, count)
            entry_bar = by_date.get(str(date)[:10]) or {}
            bench_entry = entry_bar.get("raw") \
                or entry_bar.get("adjusted")
            if bench_entry is None:
                raise ValueError(
                    f"no index bar on entry date {date}")
            bench_basis = "raw" if entry_bar.get("raw") else "adjusted"
            bench_prices = [
                (by_date.get(day) or {}).get(bench_basis)
                for day in target_dates]
            benchmark_source = (
                f"index_daily:{benchmark_symbol}:{daily_source}")
            benchmark_available = True
        except Exception as e:
            bench_entry, bench_prices = None, None
            benchmark_source = (
                f"index_daily_unavailable:{benchmark_symbol}: {e}"
            )[:300]

    # Calendar coverage gate: horizons whose target date would fall
    # past coverage end （日历未覆盖） pause as insufficient_data;
    # covered horizons still compute. Series are padded with None
    # (never Mon-Fri extrapolated dates/prices).
    from . import trading_calendar as _tc
    _lo, coverage_end = _tc.coverage_bounds()
    covered_targets = list(target_dates)
    calendar_uncovered = len(covered_targets) < max(
        PERFORMANCE_HORIZONS)
    if calendar_uncovered:
        pad = max(PERFORMANCE_HORIZONS) - len(covered_targets)
        reason = (f"calendar_uncovered: 日历未覆盖（覆盖至"
                  f"{coverage_end}），该期限收益暂停计算")
        for c in codes:
            seq = list(series.get(c) or [])[:len(covered_targets)]
            series[c] = seq + [None] * pad
            reasons = list(item_reasons.get(c) or [])
            reasons += [None] * (len(covered_targets) - len(reasons))
            item_reasons[c] = reasons + [reason] * pad
        if bench_prices is not None:
            bench_prices = (list(bench_prices)[:len(covered_targets)]
                            + [None] * pad)
        target_dates = covered_targets + [None] * pad

    rows = []
    for rank, item in enumerate(items, 1):
        code = item.get("code")
        perf = compute_performance(
            item.get("price"), series.get(code),
            benchmark_entry_price=bench_entry,
            benchmark_prices=bench_prices,
            target_dates=target_dates or None,
            gap_dates=(missing if item_source.get(code)
                       == "stored_snapshots" else None),
            entry_prices=item_entries.get(code),
            price_bases=item_bases.get(code),
            price_reasons=item_reasons.get(code))
        rows.append({"rank": rank, "code": code,
                     "symbol": item.get("symbol", ""),
                     "name": item.get("name", ""),
                     "score": item.get("score"),
                     "entry_price": perf["entry_price"],
                     "price_source": item_source.get(code),
                     "price_source_detail": item_detail.get(code),
                     "fallback_reason": item_fallback.get(code),
                     "horizons": perf["horizons"]})
    summary = {}
    for h in PERFORMANCE_HORIZONS:
        ok = [r["horizons"][str(h)] for r in rows
              if r["horizons"][str(h)]["status"] == "ok"]
        summary[str(h)] = {
            "horizon_days": h,
            "status": "ok" if ok else "insufficient_data",
            "count_ok": len(ok), "count_total": len(rows),
            "avg_return_pct": (round(sum(r["return_pct"] for r in ok)
                                     / len(ok), 4) if ok else None),
            "avg_relative_return_pct": (
                round(sum(r["relative_return_pct"] for r in ok)
                      / len(ok), 4) if ok else None),
        }
    calendar = {
        "basis": "exchange_calendars_XSHG_sessions",
        "known_holidays": sorted(holidays),
        "known_holiday_coverage": KNOWN_HOLIDAYS_COVERAGE,
        "coverage_end": coverage_end,
        "calendar_uncovered": calendar_uncovered,
        "status": ("日历未覆盖" if calendar_uncovered else "ok"),
        "limitation": (
            "XSHG calendar coverage ends 2026-12-31 in "
            "exchange_calendars 4.13.4; horizons targeting later "
            "dates are calendar_uncovered （日历未覆盖） and paused "
            "as insufficient_data until the dependency/table is "
            "upgraded, never extrapolated Mon-Fri; exact-date "
            "matching reports gap/insufficient_data rather than "
            "shifting a later price into a date"),
        "entry_date": date,
        "target_dates": {str(h): target_dates[h - 1]
                         for h in PERFORMANCE_HORIZONS
                         if len(target_dates) >= h
                         and target_dates[h - 1]},
        "trading_dates": target_dates,
        "missing_snapshot_dates": missing,
    }
    return {"date": date, "board": board,
            "version": snap.get("version"),
            "version_id": snap.get("version_id"),
            "version_created_at": snap.get("created_at"),
            "score_version": snap["score_version"],
            "snapshot_id": snap["snapshot_id"],
            "research_as_of": snap["research_as_of"],
            "price_source": source, "later_snapshot_dates": later_dates,
            "missing_snapshot_dates": missing,
            "benchmark_provided": benchmark_provided,
            "benchmark_available": benchmark_available,
            "benchmark_source": benchmark_source,
            "benchmark_symbol": (None if benchmark_source.startswith(
                "provided") else benchmark_symbol),
            "benchmark_entry_price": _positive(bench_entry),
            "calendar": calendar,
            "method": PERFORMANCE_METHOD,
            "items": rows, "summary": summary}
