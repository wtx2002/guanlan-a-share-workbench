"""Pick win-rate self-calibration by signal dimension.

Bucketing (fixed 2026-12-07): continuous dimensions
(market/news/institution) use sample tertiles (33/66 percentiles of
the evaluated pool) instead of fixed 40/65 cuts that mismatched each
dimension's scale; volume is categorical （进场/低吸/中性/撤离 from
the volume evidence kind) because its score only takes -7/0/3/5.
Missing dimensions are excluded and counted; buckets below
MIN_SAMPLE are labelled insufficient_data and yield no suggestion.
Weight suggestions are advisory only, never auto-applied.
"""
import statistics

from .. import database
from . import picks_history

DIMENSIONS = ("market", "news", "institution", "volume")
DIMENSION_LABELS = {"market": "行情", "news": "新闻",
                    "institution": "机构", "volume": "量价"}
BUCKETS = ("low", "mid", "high")
BUCKET_LABELS = {"low": "低分段（≤33分位）", "mid": "中分段",
                 "high": "高分段（≥66分位）",
                 "entry": "主力进场", "dip": "低吸",
                 "neutral": "中性/未确认", "exit": "主力撤离"}
VOLUME_BUCKETS = ("entry", "dip", "neutral", "exit")
MIN_SAMPLE = 20
TARGET_COHORT_DAYS = 20


def _dimension_score(item, dimension):
    part = ((item.get("breakdown") or {}).get(dimension) or {})
    if part.get("missing"):
        return None
    score = part.get("score")
    return float(score) if isinstance(score, (int, float)) else None


def volume_category(item):
    part = ((item.get("breakdown") or {}).get("volume") or {})
    if part.get("missing"):
        return None
    for ev in part.get("evidence") or []:
        kind = ev.get("kind") or ""
        signal = str(ev.get("signal") or "")
        if kind == "main_entry" or "主力进场" in signal:
            return "entry"
        if kind == "dip_buy" or "低吸" in signal:
            return "dip"
        if kind == "main_exit" or "撤离" in signal:
            return "exit"
    score = part.get("score")
    if isinstance(score, (int, float)):
        if score >= 5:
            return "entry"
        if score >= 3:
            return "dip"
        if score <= -7:
            return "exit"
    return "neutral"


def _tertile_thresholds(scores):
    if len(scores) < 3:
        return None
    ordered = sorted(scores)
    def pct(p):
        idx = min(len(ordered) - 1,
                  max(0, round(p * (len(ordered) - 1))))
        return ordered[idx]
    return pct(1 / 3), pct(2 / 3)


def _bucket(score, thresholds):
    if score is None or thresholds is None:
        return None
    t1, t2 = thresholds
    if t1 == t2:
        return "mid"
    if score <= t1:
        return "low"
    if score >= t2:
        return "high"
    return "mid"


def _stats(pairs, min_sample):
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


def evaluate(board="short", date_from="", date_to="",
             daily_fetcher=None, min_sample=MIN_SAMPLE):
    if board not in picks_history.BOARDS:
        raise ValueError("unknown board")
    snapshots = database.list_picks_snapshots(
        board, date_from=date_from or "", date_to=date_to or "")
    latest = {}
    for snap in snapshots:
        latest[snap["date"]] = snap
    records = []  # (item, {horizon: (return, relative)})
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
            horizons = {}
            for h in picks_history.PERFORMANCE_HORIZONS:
                horizon = row["horizons"][str(h)]
                if horizon["status"] == "ok":
                    horizons[h] = (horizon["return_pct"],
                                   horizon.get("relative_return_pct"))
            if horizons:
                records.append((item, horizons))
    thresholds, missing = {}, {}
    for dim in DIMENSIONS:
        if dim == "volume":
            missing[dim] = sum(1 for item, _ in records
                               if volume_category(item) is None)
            thresholds[dim] = None
        else:
            scores = [_dimension_score(item, dim) for item, _ in records]
            missing[dim] = sum(1 for s in scores if s is None)
            thresholds[dim] = _tertile_thresholds(
                [s for s in scores if s is not None])
    agg = {}
    overall = {h: [] for h in picks_history.PERFORMANCE_HORIZONS}
    for dim in DIMENSIONS:
        buckets = VOLUME_BUCKETS if dim == "volume" else BUCKETS
        agg[dim] = {h: {b: [] for b in buckets}
                    for h in picks_history.PERFORMANCE_HORIZONS}
    for item, horizons in records:
        for h, pair in horizons.items():
            overall[h].append(pair)
            for dim in DIMENSIONS:
                bucket = (volume_category(item) if dim == "volume"
                          else _bucket(_dimension_score(item, dim),
                                       thresholds[dim]))
                if bucket:
                    agg[dim][h][bucket].append(pair)
    dimensions, suggestions = {}, []
    for dim in DIMENSIONS:
        buckets = VOLUME_BUCKETS if dim == "volume" else BUCKETS
        horizons = {str(h): {b: _stats(agg[dim][h][b], min_sample)
                             for b in buckets}
                    for h in picks_history.PERFORMANCE_HORIZONS}
        t = thresholds[dim]
        dimensions[dim] = {
            "label": DIMENSION_LABELS[dim], "horizons": horizons,
            "bucket_labels": {b: BUCKET_LABELS[b] for b in buckets},
            "missing_count": missing[dim],
            "sample_count": len(records) - missing[dim],
            "thresholds": ({"p33": t[0], "p66": t[1]} if t else None),
            "bucket_rule": ("按量价信号类别分桶：进场/低吸/中性/撤离"
                            if dim == "volume" else
                            "按样本33/66分位数三分位分桶"
                            + ("" if t else "；样本不足3个，无法分桶")),
        }
        hi_key, lo_key = (("entry", "exit") if dim == "volume"
                          else ("high", "low"))
        high, low = horizons["5"][hi_key], horizons["5"][lo_key]
        if high["status"] == "ok" and low["status"] == "ok" \
                and high["avg_relative_return_pct"] is not None \
                and low["avg_relative_return_pct"] is not None:
            diff = round(high["avg_relative_return_pct"]
                         - low["avg_relative_return_pct"], 4)
            if abs(diff) >= 1.0 and cohorts >= TARGET_COHORT_DAYS:
                increase = diff > 0
                suggestions.append({
                    "dimension": dim,
                    "action": ("consider_increase" if increase
                               else "consider_decrease"),
                    "step_pp": 5 if increase else -5,
                    "basis_horizon_days": 5,
                    "high_minus_low_relative_pp": diff,
                    "text": f"{DIMENSION_LABELS[dim]}"
                            f"{BUCKET_LABELS[hi_key]}5日超额"
                            f"{'领先' if increase else '落后'}"
                            f"{BUCKET_LABELS[lo_key]}{abs(diff)}pp，"
                            f"可考虑权重{'+5' if increase else '-5'}pp"
                            "（仅建议，未自动调整）"})
    return {
        "board": board, "cohorts": cohorts, "dates": sorted(latest),
        "min_sample": min_sample, "records": len(records),
        "bucket_rule": "连续维度（行情/新闻/机构）按样本33/66分位数"
                       "三分位；量价按进场/低吸/中性/撤离类别；"
                       "缺失维度排除并计数；样本不足明示",
        "overall": {str(h): _stats(overall[h], min_sample)
                    for h in picks_history.PERFORMANCE_HORIZONS},
        "dimensions": dimensions, "suggestions": suggestions,
        "sample_progress": {
            "cohort_days": cohorts,
            "target_days": TARGET_COHORT_DAYS,
            "remaining_days": max(0, TARGET_COHORT_DAYS - cohorts),
            "ready_for_weight_review":
                cohorts >= TARGET_COHORT_DAYS,
            "note": ("样本未满20个交易日，不给调权建议"
                     if cohorts < TARGET_COHORT_DAYS else
                     "样本已满20个交易日，可复核调权建议")},
        "discipline_attribution": discipline_attribution(),
        "status": "ok" if suggestions or any(
            _stats(overall[h], min_sample)["status"] == "ok"
            for h in overall) else "insufficient_data",
        "method": "stored picks snapshots (latest version per date); "
                  "1/5/20 trading-day returns via board_performance",
        "limitations": [
            "样本为已落库榜单，非全市场",
            "重叠批次相关，未做显著性检验",
            "权重建议仅供参考，永不自动调整",
            "并列分数不强行拆桶，桶样本量可能不均",
        ],
    }


def discipline_attribution(min_sample=5):
    """已平仓纪律交易归因：按平仓原因/计划来源分组（样本不足明示）。"""
    try:
        closed = database.list_positions(status="closed")
    except Exception:  # noqa: BLE001 - DB not ready in some unit paths
        closed = []
    def group(key_fn):
        groups = {}
        for pos in closed:
            if pos.get("realized_pct") is None:
                continue
            # Normalize at bucketing time: a None key mixed with str
            # keys makes sorted(groups.items()) raise TypeError.
            groups.setdefault(key_fn(pos) or "未标注", []).append(pos)
        out = []
        for name, rows in sorted(groups.items()):
            pcts = [r["realized_pct"] for r in rows]
            out.append({
                "group": name, "count": len(rows),
                "status": "ok" if len(rows) >= min_sample
                else "insufficient_data",
                "win_rate_pct": round(
                    sum(1 for p in pcts if p > 0) / len(pcts) * 100, 1),
                "avg_realized_pct": round(statistics.mean(pcts), 2),
                "total_pnl": round(sum(r.get("realized_pnl") or 0
                                       for r in rows), 2)})
        return out
    return {
        "closed_count": len(closed), "min_sample": min_sample,
        "by_close_reason": group(lambda p: p.get("close_reason")),
        "by_plan_source": group(lambda p: p.get("plan_source")),
        "note": "已实现盈亏未含交易费用；样本不足"
                f"{min_sample}笔的分组只展示不下结论",
    }
