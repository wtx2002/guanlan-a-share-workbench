"""价格预警（turn32 合并，按本包架构适配）：只提醒，不下单。

把「大白话总结」里的支撑/压力位（日内低点/高点）变成可触发的
提醒：用户在个股页一键创建（跌破支撑 down / 突破压力 up），
采集器每轮报价后 evaluate 判定（GET 查询只读，不落触发状态）；
触发一次即落 triggered_at，不重复播报。无任何下单路径。
"""
import math
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database
from . import snapshot as snap

TZ = ZoneInfo("Asia/Shanghai")
DIRECTIONS = ("down", "up")
_ALIASES = {"down": "down", "up": "up", "跌破": "down", "突破": "up",
            "below": "down", "above": "up"}
DISCLAIMER = "价格预警只提醒，不自动下单、不构成买卖指令。"
MODES = ("touch", "cross")  # 触及 / 穿越
_prev_price = {}  # code -> last evaluated price (for cross mode)
MAX_QUOTE_AGE_S = snap.MAX_QUOTE_AGE_S


def normalize_direction(value):
    direction = _ALIASES.get(str(value or "").strip().lower())
    if direction is None:
        raise ValueError("direction must be down/up（跌破/突破）")
    return direction


def normalize_symbol(value):
    """Accept sh600519 / 600519 -> (symbol, code); raise on garbage.

    Index symbols (sh000001/sz399001) are rejected: alerts,
    positions and watchlist are per-stock, and sh000001's code
    collides with sz000001 the stock."""
    raw = str(value or "").strip().lower()
    from .symbols import is_index_symbol
    if is_index_symbol(raw):
        raise ValueError("index symbol is not a stock")
    code = "".join(c for c in raw if c.isdigit())[-6:]
    if len(code) != 6:
        raise ValueError("invalid symbol")
    if len(raw) == 8 and raw[:2] in ("sh", "sz", "bj"):
        return raw, code
    from .symbols import code_to_symbol
    return code_to_symbol(code), code


def _iso(ts):
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, TZ).isoformat()


def serialize(row, current_price=None):
    return {
        "id": row["id"], "symbol": row["symbol"], "code": row["code"],
        "name": row["name"], "direction": row["direction"],
        "direction_label": "跌破" if row["direction"] == "down" else "突破",
        "price": row["price"], "note": row.get("note") or "",
        "active": bool(row.get("active", True)),
        "current_price": current_price,
        "triggered": row.get("triggered_at") is not None,
        "triggered_at": _iso(row.get("triggered_at")),
        "triggered_price": row.get("triggered_price"),
        "trigger_mode": row.get("trigger_mode") or "touch",
        "triggered_snapshot_id": row.get("triggered_snapshot_id"),
        "triggered_quote_time": row.get("triggered_quote_time"),
        "created_at": _iso(row.get("created_at")),
    }


def _price_of(stocks, code):
    quote = (stocks or {}).get(code) or {}
    price = quote.get("price") or 0
    return float(price) if price and price > 0 else None


def create(symbol, direction, price, name="", note="", stocks=None, trigger_mode="touch"):
    symbol, code = normalize_symbol(symbol)
    direction = normalize_direction(direction)
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("price must be a number") from None
    if not math.isfinite(price) or price <= 0:
        raise ValueError("price must be positive")
    if not name and stocks:
        name = ((stocks.get(code) or {}).get("name") or "")
    if trigger_mode not in MODES:
        raise ValueError("trigger_mode must be touch/cross（触及/穿越）")
    row = database.add_price_alert(symbol, code, name, direction,
                                   round(price, 3), note,
                                   trigger_mode=trigger_mode)
    return serialize(row, _price_of(stocks, code))


def listing(stocks=None, include_triggered=True, symbol=""):
    if symbol:
        symbol, _ = normalize_symbol(symbol)
    return [serialize(r, _price_of(stocks, r["code"]))
            for r in database.list_price_alerts(include_triggered, symbol)]


def remove(alert_id):
    return database.delete_price_alert(alert_id)


def _fresh_price(stocks, code, now_dt):
    """(price, quote_time_iso) only if THIS stock's own quote is
    fresh; (None, None) for stale / no-time / future / explicitly
    suspended quotes. The batch quote_time (newest quote in the
    snapshot) never vouches for an individual stock."""
    quote = (stocks or {}).get(code) or {}
    if snap.quote_freshness(quote, now_dt) != "fresh":
        return None, None
    price = _price_of(stocks, code)
    if price is None:
        return None, None
    qt = snap.parse_quote_time(quote.get("quote_time"))
    return price, qt.isoformat() if qt else None


def evaluate(stocks, now_ts=None, snapshot_id=None, quote_time=None):
    """判定未触发预警；只触发一次。返回本次新触发的预警列表。

    Only the collector (validated snapshot) should call this; GET
    listing is read-only. Freshness is per stock: a quote whose
    own quote_time is stale (>15min), missing/unparseable, far in
    the future, or explicitly suspended never triggers and never
    updates the cross-mode baseline, however fresh the batch's
    newest quote (`quote_time`, kept only as an extra whole-batch
    stale guard) is. touch=触及价位，cross=从另一侧穿越价位。"""
    now_ts = int(now_ts or time.time())
    now_dt = datetime.fromtimestamp(now_ts, TZ)
    if quote_time:
        qt = snap.parse_quote_time(quote_time)
        if qt and now_ts - qt.timestamp() > MAX_QUOTE_AGE_S:
            return []
    triggered = []
    for row in database.list_price_alerts(include_triggered=False):
        if not row["active"]:
            continue
        price, stock_quote_time = _fresh_price(stocks, row["code"], now_dt)
        if price is None:
            continue
        prev = _prev_price.get(row["code"])
        if (row.get("trigger_mode") or "touch") == "cross":
            hit = prev is not None and (
                prev > row["price"] >= price
                if row["direction"] == "down"
                else prev < row["price"] <= price)
        else:
            hit = (price <= row["price"] if row["direction"] == "down"
                   else price >= row["price"])
        if hit and database.mark_alert_triggered(
                row["id"], now_ts, price, snapshot_id=snapshot_id,
                quote_time=stock_quote_time):
            row = {**row, "triggered_at": now_ts,
                   "triggered_price": price,
                   "triggered_snapshot_id": snapshot_id,
                   "triggered_quote_time": stock_quote_time}
            triggered.append(serialize(row, price))
    # Cross baseline moves only on a fresh quote for that stock;
    # a stale/no-time round leaves the previous baseline intact.
    for code in {r["code"] for r in
                 database.list_price_alerts(include_triggered=False)}:
        price, _ = _fresh_price(stocks, code, now_dt)
        if price is not None:
            _prev_price[code] = price
    return triggered


def triggered_since(since_ts, stocks=None, codes=None):
    rows = database.triggered_alerts_since(since_ts)
    if codes is not None:
        rows = [r for r in rows if r["code"] in codes]
    return [serialize(r, _price_of(stocks, r["code"])) for r in rows]
