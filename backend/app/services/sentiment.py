"""Daily sentiment temperature history.

Computed from the validated full-market snapshot each minute and
upserted per trading day (the close-time row is the day's record).
Definitions, all labelled in the API response:
- limit_up/down: price at the board-aware limit price
  (anomaly.calc_limit_prices), not a flat pct threshold.
- broken_board: intraday high touched the limit price but the
  current price is below it (approximation from snapshot fields;
  no tick-level seal history).
- max_consecutive: longest run of successive stored trading
  days whose limit-up set contains a common code (history starts
  when this feature landed; earlier days are not backfilled).
- temperature 0-100 composite: 40*breadth(up/(up+down)) +
  25*min(limit_up/100,1) + 20*(1-broken_rate) +
  15*clamp((median_pct+3)/6,0,1). A documented heuristic, not a
  probability. Percentile is versus stored history only.
"""
import statistics
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .. import database
from . import trading_calendar
from .anomaly import calc_limit_prices

TZ = ZoneInfo("Asia/Shanghai")
BASIS = ("涨跌停按板块涨跌停价判定；炸板=日内高点触及涨停价但现价"
         "低于涨停价（快照近似，无逐笔封单史）；连板高度由逐日"
         "涨停集合交集推导（功能上线前不回填）；温度为文档化"
         "启发式合成，非概率")


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _prev_trading_day(day):
    """Most recent A-share trading day before `day`."""
    cur = day - timedelta(days=1)
    for _ in range(31):
        if trading_calendar.is_covered(cur):
            if trading_calendar.is_trading_day(cur):
                return cur
        elif cur.weekday() < 5:
            return cur
        cur -= timedelta(days=1)
    return day - timedelta(days=1)


def compute(stocks, date_str, prev_code_sets=(), updated_at=None):
    rows = [s for s in (stocks or {}).values()
            if float(s.get("price") or 0) > 0]
    limit_up_codes, limit_down, broken = [], 0, 0
    for s in rows:
        up_price, down_price = calc_limit_prices(
            s.get("prev_close"), str(s.get("code") or ""),
            s.get("name"))
        price = float(s["price"])
        if up_price is not None and price >= up_price - 0.001:
            limit_up_codes.append(str(s["code"]))
        elif up_price is not None and float(s.get("high") or 0) \
                >= up_price - 0.001:
            broken += 1
        if down_price is not None and price <= down_price + 0.001:
            limit_down += 1
    up = sum(1 for s in rows if float(s.get("pct") or 0) > 0)
    down = sum(1 for s in rows if float(s.get("pct") or 0) < 0)
    flat = len(rows) - up - down
    touched = len(limit_up_codes) + broken
    broken_rate = broken / touched * 100 if touched else None
    # Consecutive height: extend today's set backwards while a
    # common code survives each previous stored day.
    height = 1 if limit_up_codes else 0
    survivors = set(limit_up_codes)
    try:
        expected_prev = _prev_trading_day(
            date.fromisoformat(str(date_str)[:10]))
    except ValueError:
        expected_prev = None
    for prev_date_str, codes in prev_code_sets:
        try:
            prev_d = date.fromisoformat(str(prev_date_str)[:10])
        except ValueError:
            break
        if prev_d != expected_prev:
            # Missing stored trading day (e.g. collector downtime):
            # truncate instead of stitching across the gap.
            break
        survivors &= set(codes)
        if not survivors:
            break
        height += 1
        expected_prev = _prev_trading_day(prev_d)
    median_pct = round(statistics.median(
        [float(s.get("pct") or 0) for s in rows]), 2) if rows else None
    breadth = up / (up + down) if (up + down) else 0.5
    temperature = round(
        40 * breadth
        + 25 * min(len(limit_up_codes) / 100, 1)
        + 20 * (1 - (broken_rate or 0) / 100)
        + 15 * _clamp(((median_pct or 0) + 3) / 6), 2)
    return {
        "date": date_str, "limit_up": len(limit_up_codes),
        "limit_down": limit_down, "broken_board": broken,
        "broken_rate_pct": round(broken_rate, 2)
        if broken_rate is not None else None,
        "max_consecutive": height, "up": up, "down": down,
        "flat": flat,
        "total_amount": sum(float(s.get("amount") or 0) for s in rows),
        "median_pct": median_pct, "temperature": temperature,
        "limit_up_codes": sorted(limit_up_codes),
        "updated_at": updated_at or datetime.now(TZ).isoformat(
            timespec="seconds"),
    }


def record(stocks, now=None):
    now = now or datetime.now(TZ)
    date_str = now.strftime("%Y-%m-%d")
    prev = database.sentiment_limit_codes_before(date_str)
    row = compute(stocks, date_str, prev,
                  updated_at=now.isoformat(timespec="seconds"))
    database.save_sentiment_daily(row)
    return row


def label(temperature):
    if temperature >= 80:
        return "沸腾"
    if temperature >= 60:
        return "偏热"
    if temperature >= 40:
        return "中性"
    if temperature >= 20:
        return "偏冷"
    return "冰点"


def history(days=60):
    items = database.sentiment_history(days)
    for item in items:
        item["label"] = label(item["temperature"])
    percentile = None
    if len(items) >= 5:
        current = items[-1]["temperature"]
        percentile = round(
            sum(1 for i in items if i["temperature"] <= current)
            / len(items) * 100, 1)
    return {"items": items, "basis": BASIS,
            "current_percentile": percentile,
            "percentile_note": (
                "分位仅对已落库历史计算" if percentile is not None
                else "历史不足5日，分位无数据"),
            "temperature_formula":
                "40*涨家占比+25*min(涨停/100,1)+20*(1-炸板率)"
                "+15*clamp((中位数涨幅+3)/6)"}
