"""Trading-discipline engine over manually entered positions.

Rules: single-name weight >30% warning, >50% strong warning,
price at/below stop line, floating loss >7%. Reminders only --
no broker account, no order path. Webhook pushes de-duplicated
per position per day via positions.alert_state.
"""
import math
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database
from . import webhook
from .alerts import normalize_symbol

TZ = ZoneInfo("Asia/Shanghai")
WEIGHT_WARN_PCT = 30.0
WEIGHT_STRONG_PCT = 50.0
LOSS_WARN_PCT = -7.0
DISCLAIMER = "持仓为手动录入，纪律提醒只提示不下单、不连接真实账户。"


def _positive(value, field):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number") from None
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be positive")
    return number


def _optional_positive(value, field):
    if value in (None, ""):
        return None
    return _positive(value, field)


def total_assets():
    value = database.get_setting("portfolio_total_assets", None)
    try:
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def set_total_assets(value):
    amount = _positive(value, "total_assets")
    database.set_setting("portfolio_total_assets", amount)
    return amount


def create(payload, stocks=None):
    payload = payload or {}
    symbol, code = normalize_symbol(payload.get("symbol")
                                    or payload.get("code"))
    shares = _positive(payload.get("shares"), "shares")
    cost = _positive(payload.get("cost"), "cost")
    stop = _optional_positive(payload.get("stop_loss"), "stop_loss")
    name = str(payload.get("name") or "").strip()
    if not name and stocks:
        name = ((stocks.get(code) or {}).get("name") or "")
    if payload.get("total_assets") not in (None, ""):
        set_total_assets(payload["total_assets"])
    return database.add_position(symbol, code, name, shares, cost,
                                 stop, str(payload.get("note") or ""))


def update(position_id, payload):
    payload = payload or {}
    fields = {}
    if "shares" in payload:
        fields["shares"] = _positive(payload["shares"], "shares")
    if "cost" in payload:
        fields["cost"] = _positive(payload["cost"], "cost")
    if "stop_loss" in payload:
        fields["stop_loss"] = _optional_positive(
            payload["stop_loss"], "stop_loss")
    for key in ("name", "note"):
        if key in payload:
            fields[key] = str(payload[key] or "")
    if payload.get("total_assets") not in (None, ""):
        set_total_assets(payload["total_assets"])
    return database.update_position(position_id, fields)


def evaluate(positions=None, stocks=None, assets=None):
    positions = database.list_positions() if positions is None \
        else positions
    stocks = stocks or {}
    assets = total_assets() if assets is None else assets
    items, alerts = [], []
    market_value_total = 0.0
    for pos in positions:
        quote = stocks.get(pos["code"]) or {}
        raw_price = quote.get("price")
        price = float(raw_price) if raw_price and float(raw_price) > 0 \
            else None
        shares, cost = float(pos["shares"]), float(pos["cost"])
        cost_value = shares * cost
        market_value = shares * price if price else None
        if market_value is not None:
            market_value_total += market_value
        pnl = market_value - cost_value \
            if market_value is not None else None
        pnl_pct = (price / cost - 1) * 100 if price else None
        weight = market_value / assets * 100 \
            if market_value is not None and assets else None
        stop = pos.get("stop_loss")
        stop_distance = (price / stop - 1) * 100 \
            if price and stop else None
        pos_alerts = []
        if weight is not None and weight > WEIGHT_STRONG_PCT:
            pos_alerts.append({"kind": "weight_strong",
                               "level": "strong",
                               "text": f"单票仓位{weight:.1f}%超过50%，强警告"})
        elif weight is not None and weight > WEIGHT_WARN_PCT:
            pos_alerts.append({"kind": "weight_warn", "level": "warn",
                               "text": f"单票仓位{weight:.1f}%超过30%，警告"})
        if price and stop and price <= stop:
            pos_alerts.append({"kind": "stop_broken", "level": "strong",
                               "text": f"现价{price:.2f}已破止损线{stop:.2f}"})
        if pnl_pct is not None and pnl_pct <= LOSS_WARN_PCT:
            pos_alerts.append({"kind": "loss_warn", "level": "warn",
                               "text": f"浮亏{pnl_pct:.1f}%超过7%提醒线"})
        name = pos.get("name") or quote.get("name") or ""
        for alert in pos_alerts:
            alerts.append({**alert, "position_id": pos["id"],
                           "code": pos["code"], "name": name})
        items.append({
            "id": pos["id"], "symbol": pos["symbol"],
            "code": pos["code"], "name": name,
            "shares": pos["shares"], "cost": pos["cost"],
            "stop_loss": stop, "note": pos.get("note") or "",
            "price": price, "quote_missing": price is None,
            "cost_value": round(cost_value, 2),
            "market_value": round(market_value, 2)
            if market_value is not None else None,
            "pnl": round(pnl, 2) if pnl is not None else None,
            "pnl_pct": round(pnl_pct, 2) if pnl_pct is not None else None,
            "weight_pct": round(weight, 2) if weight is not None else None,
            "stop_distance_pct": round(stop_distance, 2)
            if stop_distance is not None else None,
            "alerts": pos_alerts})
    return {"total_assets": assets,
            "total_assets_missing": not assets,
            "market_value_total": round(market_value_total, 2),
            "position_weight_pct": round(
                market_value_total / assets * 100, 2) if assets else None,
            "items": items, "alerts": alerts,
            "rules": {"weight_warn_pct": WEIGHT_WARN_PCT,
                      "weight_strong_pct": WEIGHT_STRONG_PCT,
                      "loss_warn_pct": LOSS_WARN_PCT},
            "disclaimer": DISCLAIMER}



def notify_new_alerts(stocks, now=None):
    """Collector path: push each discipline alert once per day."""
    if not webhook.configured():
        return {"status": "disabled", "sent": False}
    day = (now or datetime.now(TZ)).strftime("%Y-%m-%d")
    positions = database.list_positions()
    report = evaluate(positions, stocks)
    by_id = {p["id"]: p for p in positions}
    fresh = []
    for alert in report["alerts"]:
        pos = by_id[alert["position_id"]]
        key = f"{day}:{alert['kind']}"
        seen = {k for k in (pos.get("alert_state") or "").split(",")
                if k.startswith(day + ":")}
        if key not in seen:
            seen.add(key)
            state = ",".join(sorted(seen))
            database.set_position_alert_state(pos["id"], state)
            pos["alert_state"] = state
            fresh.append(alert)
    if not fresh:
        return {"status": "none", "sent": False}
    text = "\n".join(
        f"【观澜纪律提醒】{a['name']}({a['code']}) {a['text']}。"
        "只提醒，不自动下单。" for a in fresh)
    return webhook.send_text_async(text)
