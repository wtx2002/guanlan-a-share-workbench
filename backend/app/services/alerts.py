"""价格预警（turn32 合并，按本包架构适配）：只提醒，不下单。

把「大白话总结」里的支撑/压力位（日内低点/高点）变成可触发的
提醒：用户在个股页一键创建（跌破支撑 down / 突破压力 up），
采集器每轮报价后 evaluate 判定，查询预警/推送摘要时也会评估；
触发一次即落 triggered_at，不重复播报。无任何下单路径。
"""
import math
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database

TZ = ZoneInfo("Asia/Shanghai")
DIRECTIONS = ("down", "up")
_ALIASES = {"down": "down", "up": "up", "跌破": "down", "突破": "up",
            "below": "down", "above": "up"}
DISCLAIMER = "价格预警只提醒，不自动下单、不构成买卖指令。"


def normalize_direction(value):
    direction = _ALIASES.get(str(value or "").strip().lower())
    if direction is None:
        raise ValueError("direction must be down/up（跌破/突破）")
    return direction


def normalize_symbol(value):
    """Accept sh600519 / 600519 -> (symbol, code); raise on garbage."""
    raw = str(value or "").strip().lower()
    code = "".join(c for c in raw if c.isdigit())[-6:]
    if len(code) != 6:
        raise ValueError("invalid symbol")
    if len(raw) == 8 and raw[:2] in ("sh", "sz", "bj"):
        return raw, code
    prefix = ("sh" if code[0] in "69" else
              "bj" if code.startswith(("920", "4", "8")) else "sz")
    return prefix + code, code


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
        "created_at": _iso(row.get("created_at")),
    }


def _price_of(stocks, code):
    quote = (stocks or {}).get(code) or {}
    price = quote.get("price") or 0
    return float(price) if price and price > 0 else None


def create(symbol, direction, price, name="", note="", stocks=None):
    symbol, code = normalize_symbol(symbol)
    direction = normalize_direction(direction)
    try:
        price = float(price)
    except (TypeError, ValueError):
        raise ValueError("price must be a number")
    if not math.isfinite(price) or price <= 0:
        raise ValueError("price must be positive")
    if not name and stocks:
        name = ((stocks.get(code) or {}).get("name") or "")
    row = database.add_price_alert(symbol, code, name, direction,
                                   round(price, 3), note)
    return serialize(row, _price_of(stocks, code))


def listing(stocks=None, include_triggered=True, symbol=""):
    if symbol:
        symbol, _ = normalize_symbol(symbol)
    return [serialize(r, _price_of(stocks, r["code"]))
            for r in database.list_price_alerts(include_triggered, symbol)]


def remove(alert_id):
    return database.delete_price_alert(alert_id)


def evaluate(stocks, now_ts=None):
    """判定未触发预警；只触发一次。返回本次新触发的预警列表。

    stocks: code -> quote（采集器内存快照）。无现价（非交易时段/
    只读 worker）时不判定、不误触发。"""
    now_ts = int(now_ts or time.time())
    triggered = []
    for row in database.list_price_alerts(include_triggered=False):
        if not row["active"]:
            continue
        price = _price_of(stocks, row["code"])
        if price is None:
            continue
        hit = (price <= row["price"] if row["direction"] == "down"
               else price >= row["price"])
        if hit and database.mark_alert_triggered(row["id"], now_ts, price):
            row = {**row, "triggered_at": now_ts,
                   "triggered_price": price}
            triggered.append(serialize(row, price))
    return triggered


def triggered_since(since_ts, stocks=None, codes=None):
    rows = database.triggered_alerts_since(since_ts)
    if codes is not None:
        rows = [r for r in rows if r["code"] in codes]
    return [serialize(r, _price_of(stocks, r["code"])) for r in rows]
