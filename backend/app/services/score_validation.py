"""Out-of-sample score validation (Qlib-style rolling comparison,
without the Qlib dependency).

Question: do the board's score add-ons (news / volume / financial /
institution) contribute anything beyond simply ranking by the day's
pct change? Method: for every stored board date in range (latest
version per date), take the SAME pool (that day's board items) and
form two equal-weight top-N cohorts — by score and by pct only —
then compare their 1/5/20 trading-day forward returns (via
picks_history.board_performance, same calendar/basis/benchmark
rules) against each other and the benchmark, with coverage and a
round-trip cost assumption stated.

Honesty gates: fewer than `min_cohorts` board dates with usable
horizon data -> status insufficient_data and NO conclusion (raw
counts still shown). The pool is board-selected, not the full
market, so this validates ranking within the board, not stock
selection from the universe; that limitation is in the response.
"""
from .. import database
from . import picks_history

MIN_COHORTS = 20
DEFAULT_TOP_N = 10
DEFAULT_COST_BPS = 15  # per side; round trip = 2x


def _cohort_codes(items, key, top_n):
    ranked = sorted(
        items or [],
        key=lambda it: (-(it.get(key) or 0), str(it.get("code"))))
    return [it.get("code") for it in ranked[:top_n] if it.get("code")]


def evaluate(board="short", date_from="", date_to="",
             top_n=DEFAULT_TOP_N, cost_bps=DEFAULT_COST_BPS,
             min_cohorts=MIN_COHORTS, daily_fetcher=None,
             benchmark_symbol=picks_history.DEFAULT_BENCHMARK_SYMBOL):
    """Score-vs-pct-vs-benchmark forward-return comparison.

    Returns a report dict; status insufficient_data (with counts,
    no conclusion) when usable cohorts < min_cohorts."""
    if board not in picks_history.BOARDS:
        raise ValueError("unknown board")
    top_n = max(1, int(top_n))
    cost_pct = 2 * float(cost_bps) / 100.0  # round trip, pp
    snapshots = database.list_picks_snapshots(
        board, date_from=date_from or "", date_to=date_to or "")
    latest_by_date = {}
    for snap in snapshots:  # ascending version: last wins per date
        latest_by_date[snap["date"]] = snap
    dates = sorted(latest_by_date)

    # horizon -> strategy -> list of (return, relative, bench)
    agg = {h: {"score": [], "pct_only": []}
           for h in picks_history.PERFORMANCE_HORIZONS}
    cohorts = []
    for date in dates:
        snap = latest_by_date[date]
        perf = picks_history.board_performance(
            board, date, version=snap.get("version"),
            daily_fetcher=daily_fetcher,
            benchmark_symbol=benchmark_symbol)
        if perf is None:
            continue
        by_code = {r["code"]: r for r in perf["items"]}
        picks = {
            "score": _cohort_codes(snap["items"], "score", top_n),
            "pct_only": _cohort_codes(snap["items"], "pct", top_n),
        }
        cohorts.append({"date": date, "version": snap.get("version"),
                        "pool_size": len(snap["items"]),
                        "score_codes": picks["score"],
                        "pct_only_codes": picks["pct_only"]})
        for h in picks_history.PERFORMANCE_HORIZONS:
            for strategy, codes in picks.items():
                rows = [by_code[c]["horizons"][str(h)]
                        for c in codes if c in by_code]
                ok = [r for r in rows if r["status"] == "ok"]
                if ok:
                    agg[h][strategy].append({
                        "date": date,
                        "count_ok": len(ok),
                        "count_total": len(codes),
                        "avg_return_pct": round(
                            sum(r["return_pct"] for r in ok)
                            / len(ok), 4),
                        "avg_relative_return_pct": round(
                            sum(r["relative_return_pct"] for r in ok)
                            / len(ok), 4),
                        "benchmark_return_pct": round(
                            sum(r["benchmark_return_pct"] for r in ok)
                            / len(ok), 4),
                    })

    horizons = {}
    for h in picks_history.PERFORMANCE_HORIZONS:
        entry = {"horizon_days": h}
        for strategy in ("score", "pct_only"):
            rows = agg[h][strategy]
            total = sum(r["count_total"] for r in rows)
            ok_count = sum(r["count_ok"] for r in rows)
            if rows:
                gross = round(sum(r["avg_return_pct"] for r in rows)
                              / len(rows), 4)
                rel = round(
                    sum(r["avg_relative_return_pct"] for r in rows)
                    / len(rows), 4)
                bench = round(
                    sum(r["benchmark_return_pct"] for r in rows)
                    / len(rows), 4)
            else:
                gross = rel = bench = None
            entry[strategy] = {
                "cohorts": len(rows),
                "coverage": (round(ok_count / total, 4)
                             if total else None),
                "count_ok": ok_count, "count_total": total,
                "avg_return_pct": gross,
                "avg_net_return_pct": (
                    round(gross - cost_pct, 4)
                    if gross is not None else None),
                "avg_relative_return_pct": rel,
                "avg_net_relative_return_pct": (
                    round(rel - cost_pct, 4)
                    if rel is not None else None),
                "benchmark_return_pct": bench,
            }
        score_rel = entry["score"]["avg_net_relative_return_pct"]
        pct_rel = entry["pct_only"]["avg_net_relative_return_pct"]
        entry["score_minus_pct_net_relative_pp"] = (
            round(score_rel - pct_rel, 4)
            if score_rel is not None and pct_rel is not None else None)
        entry["status"] = (
            "ok" if entry["score"]["cohorts"] >= min_cohorts
            and entry["pct_only"]["cohorts"] >= min_cohorts
            else "insufficient_data")
        horizons[str(h)] = entry

    sufficient = any(horizons[str(h)]["status"] == "ok"
                     for h in picks_history.PERFORMANCE_HORIZONS)
    conclusion = None
    if sufficient:
        parts = []
        for h in picks_history.PERFORMANCE_HORIZONS:
            e = horizons[str(h)]
            if e["status"] != "ok":
                continue
            diff = e["score_minus_pct_net_relative_pp"]
            parts.append(
                f"{h}日：评分组合净超额"
                f"{e['score']['avg_net_relative_return_pct']}pp，"
                f"只按涨幅{e['pct_only']['avg_net_relative_return_pct']}"
                f"pp，差{diff}pp")
        conclusion = ("样本外对照（同池、同成本）："
                      + "；".join(parts)
                      + "。差为正才说明评分加分项有贡献，"
                        "样本期与覆盖率见各期限。")
    return {
        "board": board,
        "date_from": dates[0] if dates else (date_from or None),
        "date_to": dates[-1] if dates else (date_to or None),
        "board_dates": dates,
        "cohorts_total": len(cohorts),
        "cohorts": cohorts,
        "top_n": top_n,
        "cost_bps_per_side": float(cost_bps),
        "round_trip_cost_pp": round(cost_pct, 4),
        "min_cohorts": int(min_cohorts),
        "benchmark_symbol": benchmark_symbol,
        "sample_progress": {
            "cohort_days": len(cohorts),
            "target_days": int(min_cohorts),
            "remaining_days": max(0, int(min_cohorts) - len(cohorts)),
            "ready_for_weight_review": len(cohorts) >= int(min_cohorts),
            "note": ("样本未满20个交易日，不下调权结论"
                     if len(cohorts) < int(min_cohorts) else
                     "样本已满20个交易日，可复核结论")},
        "status": "ok" if sufficient else "insufficient_data",
        "horizons": horizons,
        "conclusion": conclusion,
        "method": (
            "each stored board date (latest version) is one cohort; "
            "same pool ranked by score vs by pct only, equal-weight "
            f"top{top_n}; forward 1/5/20 trading-day returns via "
            "board_performance (XSHG calendar, one price basis, "
            "benchmark-relative); net = gross - round-trip cost "
            f"({cost_bps}bps/side); coverage = usable/total picks; "
            f"fewer than {min_cohorts} usable cohorts per horizon "
            "is insufficient_data with no conclusion"),
        "limitations": [
            "pool is the stored board (already score-selected), "
            "not the full market: validates ranking within the "
            "board, not universe selection",
            "overlapping cohorts/horizons are correlated; "
            "no significance test is claimed",
            "cost is a flat bps assumption, no slippage/impact/"
            "limit-up unfilled modelling",
        ],
    }
