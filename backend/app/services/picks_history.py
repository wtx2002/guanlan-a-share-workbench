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
    saved = {}
    for board in BOARDS:
        items = picks.get(board) or []
        database.save_picks_snapshot(date, board, items, **meta)
        saved[board] = len(items)
    return {"date": date, "saved": saved, **meta}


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


def compare(board, date_from, date_to):
    before = database.get_picks_snapshot(date_from, board)
    after = database.get_picks_snapshot(date_to, board)
    if before is None or after is None:
        return None
    return {"board": board, "from": date_from, "to": date_to,
            **compare_items(before, after)}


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

PERFORMANCE_HORIZONS = (1, 5, 20)
PERFORMANCE_METHOD = (
    "entry price = price recorded on the board (entry day); "
    "prices[i] = close i+1 trading days after entry (entry day not "
    "included); return_pct = price/entry-1; relative_return_pct = "
    "return_pct - benchmark_return_pct (percentage points, arithmetic "
    "excess, not a ratio); a horizon with a missing/non-positive "
    "price or benchmark leg is insufficient_data, never interpolated "
    "or carried forward")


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


def compute_performance(entry_price, prices, benchmark_entry_price=None,
                        benchmark_prices=None,
                        horizons=PERFORMANCE_HORIZONS):
    """1/5/20 trading-day absolute + benchmark-relative return.

    prices / benchmark_prices are subsequent trading-day closes in
    order (first element = entry day +1). Returns per-horizon dicts
    keyed by str(horizon); insufficient legs are explicit."""
    entry = _positive(entry_price)
    series = _series(prices)
    bench_entry = _positive(benchmark_entry_price)
    bench = _series(benchmark_prices)
    out = {}
    for h in horizons:
        row = {"horizon_days": h, "status": "insufficient_data",
               "price": None, "return_pct": None,
               "benchmark_price": None, "benchmark_return_pct": None,
               "relative_return_pct": None, "reason": None}
        price = series[h - 1] if len(series) >= h else None
        bench_price = bench[h - 1] if len(bench) >= h else None
        if entry is None:
            row["reason"] = "invalid_entry_price"
        elif price is None:
            row["reason"] = (f"need {h} subsequent trading-day prices,"
                             f" have {len(series)} usable positions")
        elif bench_entry is None or bench_price is None:
            row["price"] = price
            row["return_pct"] = round((price / entry - 1) * 100, 4)
            row["reason"] = "benchmark_missing"
        else:
            row["status"] = "ok"
            row["price"] = price
            row["return_pct"] = round((price / entry - 1) * 100, 4)
            row["benchmark_price"] = bench_price
            row["benchmark_return_pct"] = round(
                (bench_price / bench_entry - 1) * 100, 4)
            row["relative_return_pct"] = round(
                row["return_pct"] - row["benchmark_return_pct"], 4)
        out[str(h)] = row
    return {"entry_price": entry, "horizons": out,
            "method": PERFORMANCE_METHOD}


def _stored_price_series(board, date, codes):
    """Post-entry prices derived from later stored snapshots of the
    same board: one position per later snapshot date (assumed trading
    days), None where the stock was not on that day's board. A stock
    dropping off the board therefore yields insufficient_data rather
    than a silently shortened series."""
    later = [s for s in database.list_picks_snapshots(board)
             if s["date"] > date]
    series = {c: [] for c in codes}
    for snap in later:
        by_code = {it.get("code"): it for it in snap["items"]}
        for code in codes:
            item = by_code.get(code) or {}
            series[code].append(_positive(item.get("price")))
    return series, [s["date"] for s in later]


def board_performance(board, date, prices_by_code=None,
                      benchmark_entry_price=None, benchmark_prices=None):
    """Performance of one stored board (date+board), or None if absent.

    prices_by_code: optional {code: [subsequent closes]} supplied by
    the caller; when omitted, prices are derived from later stored
    snapshots of the same board (see _stored_price_series) and the
    benchmark must still be supplied explicitly -- no benchmark series
    is stored, so without one relative returns are insufficient_data
    with reason benchmark_missing."""
    snap = database.get_picks_snapshot_meta(date, board)
    if snap is None:
        return None
    items = snap["items"]
    codes = [it.get("code") for it in items]
    if prices_by_code is not None:
        series = {c: (prices_by_code.get(c) or []) for c in codes}
        source, later_dates = "provided_prices", []
    else:
        series, later_dates = _stored_price_series(board, date, codes)
        source = "stored_snapshots"
    rows = []
    for rank, item in enumerate(items, 1):
        perf = compute_performance(
            item.get("price"), series.get(item.get("code")),
            benchmark_entry_price=benchmark_entry_price,
            benchmark_prices=benchmark_prices)
        rows.append({"rank": rank, "code": item.get("code"),
                     "symbol": item.get("symbol", ""),
                     "name": item.get("name", ""),
                     "score": item.get("score"),
                     "entry_price": perf["entry_price"],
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
    return {"date": date, "board": board,
            "score_version": snap["score_version"],
            "snapshot_id": snap["snapshot_id"],
            "research_as_of": snap["research_as_of"],
            "price_source": source, "later_snapshot_dates": later_dates,
            "benchmark_provided": bool(
                _positive(benchmark_entry_price) and benchmark_prices),
            "method": PERFORMANCE_METHOD,
            "items": rows, "summary": summary}
