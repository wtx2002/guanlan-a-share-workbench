"""Pick win-rate self-calibration by signal dimension.

Reuses stored picks snapshots + picks_history.board_performance
(trading calendar, one price basis, dropped names still tracked
via independent daily bars). For each dimension
(market/news/institution/volume) items are bucketed by that
dimension's score (low <40, mid 40-65, high >=65; missing data
excluded, never imputed) and 1/5/20 trading-day win rate / mean
return / mean benchmark-relative return are reported.

Weight suggestions are advisory only: this module never changes
scoring weights. Buckets below MIN_SAMPLE are labelled
insufficient_data and produce no suggestion.
"""
from .. import database
from . import picks_history

DIMENSIONS = ("market", "news", "institution", "volume")
DIMENSION_LABELS = {"market": "行情", "news": "新闻",
                    "institution": "机构", "volume": "量价"}
BUCKETS = ("low", "mid", "high")
MIN_SAMPLE = 20


def _bucket(score):
    if score is None:
        return None
    if score < 40:
        return "low"
    if score < 65:
        return "mid"
    return "high"


def _dimension_score(item, dimension):
    part = ((item.get("breakdown") or {}).get(dimension) or {})
    if part.get("missing"):
        return None
    score = part.get("score")
    return float(score) if isinstance(score, (int, float)) else None


def evaluate(board="short", date_from="", date_to="",
             daily_fetcher=None, min_sample=MIN_SAMPLE):
    if board not in picks_history.BOARDS:
        raise ValueError("unknown board")
    snapshots = database.list_picks_snapshots(
        board, date_from=date_from or "", date_to=date_to or "")
    latest = {}
    for snap in snapshots:
        latest[snap["date"]] = snap
    # dim -> horizon -> bucket -> [(return, relative)]
    agg = {d: {h: {b: [] for b in BUCKETS}
               for h in picks_history.PERFORMANCE_HORIZONS}
           for d in DIMENSIONS}
    overall = {h: [] for h in picks_history.PERFORMANCE_HORIZONS}
    cohorts = 0
    for date in sorted(latest):
        snap = latest[date]
        perf = picks_history.board_performance(
            board, date, version=snap.get("version"),
            daily_fetcher=daily_fetcher)
        if perf is None:
            continue
        cohorts += 1
        by_code = {r["code"]: r for r in perf["items"]}
        for item in snap["items"]:
            row = by_code.get(item.get("code"))
            if not row:
                continue
            for h in picks_history.PERFORMANCE_HORIZONS:
                horizon = row["horizons"][str(h)]
                if horizon["status"] != "ok":
                    continue
                pair = (horizon["return_pct"],
                        horizon.get("relative_return_pct"))
                overall[h].append(pair)
                for dim in DIMENSIONS:
                    bucket = _bucket(_dimension_score(item, dim))
                    if bucket:
                        agg[dim][h][bucket].append(pair)

    def stats(pairs):
        if not pairs:
            return {"count": 0, "status": "insufficient_data",
                    "win_rate_pct": None, "avg_return_pct": None,
                    "avg_relative_return_pct": None}
        rel = [p[1] for p in pairs if p[1] is not None]
        return {
            "count": len(pairs),
            "status": "ok" if len(pairs) >= min_sample
            else "insufficient_data",
            "win_rate_pct": round(
                sum(1 for p in pairs if p[0] > 0) / len(pairs) * 100, 2),
            "avg_return_pct": round(
                sum(p[0] for p in pairs) / len(pairs), 4),
            "avg_relative_return_pct": (
                round(sum(rel) / len(rel), 4) if rel else None),
        }

    dimensions = {}
    suggestions = []
    for dim in DIMENSIONS:
        horizons = {}
        for h in picks_history.PERFORMANCE_HORIZONS:
            horizons[str(h)] = {b: stats(agg[dim][h][b])
                                for b in BUCKETS}
        dimensions[dim] = {"label": DIMENSION_LABELS[dim],
                           "horizons": horizons}
        # Suggestion from the 5-day horizon when both tails have
        # enough samples; +-5pp advisory step, never auto-applied.
        high = horizons["5"]["high"]
        low = horizons["5"]["low"]
        if high["status"] == "ok" and low["status"] == "ok" \
                and high["avg_relative_return_pct"] is not None \
                and low["avg_relative_return_pct"] is not None:
            diff = round(high["avg_relative_return_pct"]
                         - low["avg_relative_return_pct"], 4)
            if diff >= 1.0:
                suggestions.append({
                    "dimension": dim, "action": "consider_increase",
                    "step_pp": 5, "basis_horizon_days": 5,
                    "high_minus_low_relative_pp": diff,
                    "text": f"{DIMENSION_LABELS[dim]}高分段5日超额"
                            f"领先低分段{diff}pp，可考虑权重+5pp"
                            "（仅建议，未自动调整）"})
            elif diff <= -1.0:
                suggestions.append({
                    "dimension": dim, "action": "consider_decrease",
                    "step_pp": -5, "basis_horizon_days": 5,
                    "high_minus_low_relative_pp": diff,
                    "text": f"{DIMENSION_LABELS[dim]}高分段5日超额"
                            f"落后低分段{abs(diff)}pp，可考虑权重-5pp"
                            "（仅建议，未自动调整）"})
    return {
        "board": board, "cohorts": cohorts,
        "dates": sorted(latest),
        "min_sample": min_sample,
        "bucket_rule": "dimension score low<40, mid 40-65, high>=65; "
                       "missing dimension excluded",
        "overall": {str(h): stats(overall[h])
                    for h in picks_history.PERFORMANCE_HORIZONS},
        "dimensions": dimensions,
        "suggestions": suggestions,
        "status": "ok" if suggestions or any(
            stats(overall[h])["status"] == "ok"
            for h in overall) else "insufficient_data",
        "method": "stored picks snapshots (latest version per date); "
                  "1/5/20 trading-day returns via board_performance "
                  "(XSHG calendar, single price basis, dropped names "
                  "tracked by independent daily bars)",
        "limitations": [
            "pool is the stored board, not the full market",
            "overlapping cohorts are correlated; no significance "
            "test claimed",
            "suggestions are advisory only; weights are never "
            "changed automatically",
        ],
    }
