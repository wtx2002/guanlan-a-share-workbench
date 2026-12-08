"""涨停复盘闭环: yesterday's limit-up cohort, today's outcome.

Sample = the most recent stored sentiment day strictly before today
(its limit_up_codes). If that day is not the previous trading day the
gap is labelled, never silently called 昨日. 打板收益 is an explicit
approximation: buy at yesterday's limit price, sell at today's current
price; queue fills, fees and slippage are NOT modelled.
"""
import statistics
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .. import database
from . import trading_calendar
from .anomaly import calc_limit_prices
from .sentiment import _prev_trading_day

TZ = ZoneInfo("Asia/Shanghai")
SOURCE_NOTE = ("数据来源：样本股来自本地落库的涨停集合；"
               "后面的表现来自全市场行情快照。没有备用源硬凑，"
               "缺了就标空缺。")

BASIS = {
    "sample": "样本=最近一个已落库交易日（严格早于今日）的涨停集合；"
              "非上一交易日时标注间隔，不冒称昨日",
    "promotion_rate": "晋级率=今日仍涨停家数/样本中今日有行情家数",
    "red_rate": "收红率=今日涨幅>0家数/样本中今日有行情家数",
    "board_trade_return": "打板近似收益=今日现价/昨日涨停价-1，"
                          "假设昨日涨停价买入、今日现价卖出；"
                          "不代表涨停排队真实成交，不含费用滑点，"
                          "盘中为盘中口径",
    "ladder": "连板天数由逐日涨停集合交集推导，历史缺交易日即截断并标注",
    "broken": "炸板=日内高点触及涨停价但现价低于涨停价（快照近似）",
}


def _is_limit_up(stock):
    up, _ = calc_limit_prices(stock.get("prev_close"),
                              str(stock.get("code") or ""),
                              stock.get("name"))
    if up is None:
        return False, None
    return float(stock.get("price") or 0) >= up - 0.001, up


def _height(code, today_codes, history, anchor=None):
    """Consecutive limit-up days ending today for one code.

    history: [(date, set)] newest first, strictly before today.
    Returns (height, truncated) where truncated means a missing
    trading day stopped the count (height is a lower bound)."""
    if code not in today_codes:
        return 0, False
    height, truncated = 1, False
    expected = _prev_trading_day(anchor) if anchor else None
    for day_str, codes in history:
        day = date.fromisoformat(day_str)
        if expected is not None and day != expected:
            truncated = True
            break
        if code not in codes:
            break
        height += 1
        expected = _prev_trading_day(day)
    else:
        if history:
            truncated = True
    return height, truncated


def build_review(stocks, history_rows, today=None, snapshot_at=None):
    """Pure core. history_rows: sentiment rows with codes, oldest first,
    excluding today. stocks: code -> quote row (current snapshot).

    snapshot_at is the quote snapshot's own time (not fetch time):
    on a non-trading day / before today's snapshot lands it still
    points at the last trading day, and the payload must say so
    instead of calling that data 今天的."""
    today = today or datetime.now(TZ).date()
    snapshot_at = str(snapshot_at or "") or None
    snapshot_date = snapshot_at[:10] if snapshot_at else None
    is_trading = trading_calendar.is_trading_day(today)
    data_notes = []
    if not is_trading:
        data_notes.append(
            f"今天（{today.isoformat()}）不是交易日，没有今天的新行情；"
            "下面看的是最近一次行情快照，不要当成今天的数据。")
    if snapshot_date and snapshot_date != today.isoformat():
        data_notes.append(
            f"行情实际数据日期是{snapshot_date}，不是今天"
            f"（{today.isoformat()}）；涨停梯队和样本股表现都按"
            f"{snapshot_date}的行情算。")
    elif not snapshot_date:
        data_notes.append(
            "行情快照没有时间标注，无法确认是不是今天的数据；"
            "下面按快照原样算，请谨慎看。")
    stocks = stocks or {}
    rows = [r for r in (history_rows or [])
            if str(r.get("date") or "")[:10] < today.isoformat()]
    today_limit = {code for code, s in stocks.items()
                   if _is_limit_up(s)[0]}
    hist_sets = [(str(r["date"])[:10], set(r.get("limit_up_codes") or []))
                 for r in reversed(rows)]
    # Ladder for today's limit-up stocks.
    ladder = {}
    for code in sorted(today_limit):
        height, truncated = _height(code, today_limit, hist_sets, anchor=today)
        s = stocks.get(code) or {}
        ladder.setdefault(str(height), []).append({
            "code": code, "name": s.get("name") or "",
            "pct": s.get("pct"), "height": height,
            "height_truncated": truncated})
    out = {"basis": BASIS, "today": today.isoformat(),
           "is_trading_day_today": is_trading,
           "snapshot_at": snapshot_at,
           "snapshot_date": snapshot_date,
           "actual_data_date": snapshot_date,
           "source_note": SOURCE_NOTE,
           "data_notes": data_notes,
           "sample_date": None, "sample_count": None,
           "matched_count": None, "missing_count": None,
           "missing_codes": [], "complete": False,
           "today_limit_up": len(today_limit),
           "ladder": [{"height": int(h), "count": len(v), "stocks": v}
                      for h, v in sorted(ladder.items(),
                                         key=lambda kv: -int(kv[0]))],
           "history_days": len(rows)}
    if not rows:
        out.update(status="insufficient_data",
                   detail="无历史涨停集合落库（情绪历史自功能上线起累积，"
                          "不回填），样本与赚钱效应无数据；"
                          "梯队仅能算1板下限")
        out["data_notes"] = data_notes + [
            "结果不完整：没有历史样本，样本股表现和赚钱效应是空缺，"
            "不是0。"]
        return out
    sample_row = rows[-1]
    sample_date = str(sample_row["date"])[:10]
    sample_codes = list(sample_row.get("limit_up_codes") or [])
    prev_td = _prev_trading_day(today)
    gap = sample_date != prev_td.isoformat()
    # Yesterday height per sample code (for grouped promotion).
    yday_sets = hist_sets[1:]
    matched, missing = [], []
    for code in sample_codes:
        s = stocks.get(code)
        if not s or not float(s.get("price") or 0):
            missing.append(code)
            continue
        limit_today, up_price = _is_limit_up(s)
        _, down_price = calc_limit_prices(
            s.get("prev_close"), code, s.get("name"))
        price = float(s["price"])
        prev_close = float(s.get("prev_close") or 0)
        broken = bool(up_price and float(s.get("high") or 0)
                      >= up_price - 0.001 and not limit_today)
        height_y, trunc_y = _height(code, set(sample_codes), yday_sets, anchor=date.fromisoformat(sample_date))
        matched.append({
            "code": code, "name": s.get("name") or "",
            "pct": round(float(s.get("pct") or 0), 2),
            "open_pct": (round((float(s["open"]) / prev_close - 1) * 100, 2)
                         if prev_close and s.get("open") else None),
            "high_pct": (round((float(s["high"]) / prev_close - 1) * 100, 2)
                         if prev_close and s.get("high") else None),
            "limit_up_today": limit_today, "broken_today": broken,
            "limit_down_today": bool(
                down_price and price <= down_price + 0.001),
            "yesterday_height": height_y,
            "height_truncated": trunc_y,
            # 昨日涨停价≈昨日收盘价=今日昨收（涨停收盘时成立；
            # 炸板回封等情形为近似，已在 basis 标注）
            "board_trade_return_pct": (
                round((price / prev_close - 1) * 100, 2)
                if prev_close else None),
            "amount": s.get("amount")})
    matched.sort(key=lambda r: -r["pct"])
    n = len(matched)
    pcts = [r["pct"] for r in matched]
    returns = [r["board_trade_return_pct"] for r in matched
               if r["board_trade_return_pct"] is not None]
    promoted = sum(1 for r in matched if r["limit_up_today"])
    grouped = {}
    for r in matched:
        g = grouped.setdefault(str(r["yesterday_height"]),
                               {"height": r["yesterday_height"],
                                "sample": 0, "promoted": 0})
        g["sample"] += 1
        g["promoted"] += 1 if r["limit_up_today"] else 0
    for g in grouped.values():
        g["promotion_rate_pct"] = round(
            g["promoted"] / g["sample"] * 100, 1) if g["sample"] else None
    out.update(
        status="ok" if n else "insufficient_data",
        sample_date=sample_date,
        sample_is_prev_trading_day=not gap,
        sample_gap_note=(None if not gap else
                         f"样本日{sample_date}不是上一交易日"
                         f"{prev_td.isoformat()}（落库缺口），"
                         "以下为该样本日涨停股今日表现，非严格昨日口径"),
        sample_count=len(sample_codes), matched_count=n,
        missing_count=len(missing),
        missing_codes=missing,
        complete=bool(n) and not missing,
        money_effect={
            "avg_pct": round(statistics.mean(pcts), 2) if pcts else None,
            "median_pct": (round(statistics.median(pcts), 2)
                           if pcts else None),
            "red_rate_pct": (round(sum(1 for p in pcts if p > 0) / n * 100, 1)
                             if n else None),
            "promotion_rate_pct": (round(promoted / n * 100, 1)
                                   if n else None),
            "promoted": promoted,
            "broken_today": sum(1 for r in matched if r["broken_today"]),
            "limit_down_today": sum(
                1 for r in matched if r["limit_down_today"]),
            "board_trade_avg_return_pct": (
                round(statistics.mean(returns), 2) if returns else None),
            "board_trade_win_rate_pct": (
                round(sum(1 for r in returns if r > 0)
                      / len(returns) * 100, 1) if returns else None),
            "open_avg_pct": (
                round(statistics.mean(
                    [r["open_pct"] for r in matched
                     if r["open_pct"] is not None]), 2)
                if any(r["open_pct"] is not None for r in matched)
                else None),
        },
        promotion_by_height=sorted(grouped.values(),
                                   key=lambda g: -g["height"]),
        cohort=matched)
    if missing:
        out["data_notes"] = data_notes + [
            f"结果不完整：样本{len(sample_codes)}只里有{len(missing)}只"
            f"没有行情（{'、'.join(missing)}），下面的比例只按有行情的"
            f"{n}只算，缺的没有编数。"]
    if not n:
        out["detail"] = "样本股行情全部缺失（快照未就绪或停牌），无数据"
    return out


def get_review(stocks, today=None, snapshot_at=None):
    rows = database.sentiment_rows_with_codes(days=60)
    return build_review(stocks, rows, today=today,
                        snapshot_at=snapshot_at)
