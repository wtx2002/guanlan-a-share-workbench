"""Trading-discipline engine over manually entered positions.

Rules: single-name weight >30%/>50%, stop line, floating loss >7%,
take-profit, trailing lock-in (peak drawdown after activation),
industry concentration, sentiment-based total position cap, and a
buy-plan -> close attribution loop feeding calibration. Reminders
only -- no broker account, no order path. Webhook pushes
de-duplicated per position per day via positions.alert_state.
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
# Threshold comparisons carry a 1e-9 epsilon: exact-boundary cases
# like cost 10 -> price 9.3 compute pnl as -6.999999999999995 in
# binary floating point and would silently miss the -7% line
# (same for +7% take-profit, 20% trailing activation, 11.4 trigger).
EPS = 1e-9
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


PLAN_FIELDS = ("industry", "take_profit_pct", "take_profit_price",
               "trailing_activate_pct", "trailing_drawdown_pct",
               "plan_reason", "plan_hold_days", "plan_position_pct",
               "plan_invalidation", "plan_source", "plan_score",
               "plan_breakdown")
_NUMERIC_PLAN = {"take_profit_pct", "take_profit_price",
                 "trailing_activate_pct", "trailing_drawdown_pct",
                 "plan_position_pct", "plan_score"}


def _plan_from(payload):
    plan = {}
    for key in PLAN_FIELDS:
        if key not in (payload or {}):
            continue
        value = payload[key]
        if key in _NUMERIC_PLAN:
            plan[key] = _optional_positive(value, key) \
                if key != "plan_score" else (
                    float(value) if value not in (None, "") else None)
        elif key == "plan_hold_days":
            plan[key] = int(value) if value not in (None, "") else None
        elif key == "plan_breakdown":
            plan[key] = value if isinstance(value, dict) else None
        else:
            plan[key] = str(value or "")
    return plan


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
    return database.add_position(
        symbol, code, name, shares, cost, stop,
        str(payload.get("note") or ""), plan=_plan_from(payload))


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
    fields.update(_plan_from(payload))
    if payload.get("total_assets") not in (None, ""):
        set_total_assets(payload["total_assets"])
    return database.update_position(position_id, fields)


def sentiment_cap_pct(temperature):
    """Transparent mapping; None temperature -> no cap (labelled)."""
    if temperature is None:
        return None
    temp = float(temperature)
    if temp < 20:
        return 30.0
    if temp < 35:
        return 50.0
    if temp < 60:
        return 70.0
    return 85.0


def close(position_id, payload):
    payload = payload or {}
    price = _positive(payload.get("close_price"), "close_price")
    closed_at = str(payload.get("closed_at")
                    or datetime.now(TZ).date().isoformat())[:10]
    return database.close_position(
        position_id, price, str(payload.get("close_reason") or ""),
        closed_at)


def evaluate(positions=None, stocks=None, assets=None,
             sentiment_temperature=None, persist_peak=False):
    positions = database.list_positions(status="open") \
        if positions is None else [
            p for p in positions
            if (p.get("status") or "open") == "open"]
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
        pnl_pct = (price / cost - 1) * 100 \
            if price and cost > 0 else None
        weight = market_value / assets * 100 \
            if market_value is not None and assets else None
        stop = pos.get("stop_loss")
        stop_distance = (price / stop - 1) * 100 \
            if price and stop else None
        pos_alerts = []
        if weight is not None and weight > WEIGHT_STRONG_PCT + EPS:
            pos_alerts.append({"kind": "weight_strong",
                               "level": "strong",
                               "text": f"单票仓位{weight:.1f}%超过50%，强警告"})
        elif weight is not None and weight > WEIGHT_WARN_PCT + EPS:
            pos_alerts.append({"kind": "weight_warn", "level": "warn",
                               "text": f"单票仓位{weight:.1f}%超过30%，警告"})
        if price and stop and price <= stop + EPS:
            pos_alerts.append({"kind": "stop_broken", "level": "strong",
                               "text": f"现价{price:.2f}已破止损线{stop:.2f}"})
        if pnl_pct is not None and pnl_pct <= LOSS_WARN_PCT + EPS:
            pos_alerts.append({"kind": "loss_warn", "level": "warn",
                               "text": f"浮亏{pnl_pct:.1f}%超过7%提醒线"})
        tp_price, tp_pct = pos.get("take_profit_price"), \
            pos.get("take_profit_pct")
        if price and ((tp_price and price >= tp_price - EPS)
                      or (tp_pct and pnl_pct is not None
                          and pnl_pct >= tp_pct - EPS)):
            # tp_price can trigger while pnl_pct is None (cost<=0
            # legacy/manual row); never format None as a percent.
            pnl_text = (f"浮盈{pnl_pct:.1f}%"
                        if pnl_pct is not None else "浮盈无数据")
            pos_alerts.append({
                "kind": "take_profit", "level": "warn",
                "text": f"已达止盈线（现价{price:.2f}，{pnl_text}），"
                        "按计划考虑锁利"})
        peak = max(float(pos.get("peak_price") or cost),
                   price or cost, cost)
        if persist_peak and price and peak > float(
                pos.get("peak_price") or 0):
            database.set_position_peak(pos["id"], peak)
        activate = pos.get("trailing_activate_pct")
        drawdown = pos.get("trailing_drawdown_pct")
        trailing_trigger = None
        if activate and drawdown and price and cost > 0:
            if (peak / cost - 1) * 100 >= activate - EPS:
                trailing_trigger = peak * (1 - drawdown / 100)
                if price <= trailing_trigger + EPS:
                    pos_alerts.append({
                        "kind": "trailing_lock", "level": "strong",
                        "text": f"移动锁利触发：峰值{peak:.2f}回撤"
                                f"至{price:.2f}（触发线"
                                f"{trailing_trigger:.2f}）"})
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
            "industry": pos.get("industry") or quote.get("industry")
            or quote.get("board_name") or None,
            "take_profit_pct": pos.get("take_profit_pct"),
            "take_profit_price": pos.get("take_profit_price"),
            "trailing_activate_pct": pos.get("trailing_activate_pct"),
            "trailing_drawdown_pct": pos.get("trailing_drawdown_pct"),
            "peak_price": round(peak, 3),
            "trailing_trigger": (round(trailing_trigger, 3)
                                 if trailing_trigger else None),
            "plan_reason": pos.get("plan_reason") or "",
            "plan_hold_days": pos.get("plan_hold_days"),
            "plan_position_pct": pos.get("plan_position_pct"),
            "plan_invalidation": pos.get("plan_invalidation") or "",
            "plan_source": pos.get("plan_source") or "",
            "plan_score": pos.get("plan_score"),
            "plan_breakdown": pos.get("plan_breakdown"),
            "status": "open",
            "alerts": pos_alerts})
    industry_weights = {}
    for item in items:
        if item["market_value"] is None:
            continue
        key = item["industry"] or "行业无数据"
        industry_weights[key] = industry_weights.get(key, 0) \
            + item["market_value"]
    industry_concentration = [
        {"industry": k, "market_value": round(v, 2),
         "weight_pct": round(v / assets * 100, 2) if assets else None,
         "share_of_holdings_pct": round(
             v / market_value_total * 100, 1)
         if market_value_total else None,
         "warn": bool(market_value_total
                      and v / market_value_total > 0.5 + EPS
                      and k != "行业无数据")}
        for k, v in sorted(industry_weights.items(),
                           key=lambda kv: -kv[1])]
    cap = sentiment_cap_pct(sentiment_temperature)
    position_weight = (round(market_value_total / assets * 100, 2)
                       if assets else None)
    sentiment_block = {
        "temperature": sentiment_temperature, "cap_pct": cap,
        "position_weight_pct": position_weight,
        "over_cap": bool(cap is not None
                         and position_weight is not None
                         and position_weight > cap + EPS),
        "note": ("情绪温度无数据，总仓位上限无数据（不擅自限制或放行）"
                 if cap is None else
                 "上限映射：温度<20→30%，20-35→50%，35-60→70%，"
                 "≥60→85%")}
    if sentiment_block["over_cap"]:
        alerts.append({
            "kind": "sentiment_cap", "level": "strong",
            "position_id": None, "code": "", "name": "",
            "text": f"总仓位{position_weight:.1f}%超过情绪上限"
                    f"{cap:.0f}%（温度{sentiment_temperature}）"})
    for row in industry_concentration:
        if row["warn"]:
            alerts.append({
                "kind": "industry_concentration", "level": "warn",
                "position_id": None, "code": "", "name": "",
                "text": f"行业{row['industry']}占持仓市值"
                        f"{row['share_of_holdings_pct']:.1f}%，集中度过高"})
    try:
        from . import calibration
        attribution = calibration.discipline_attribution()
    except Exception:  # noqa: BLE001
        attribution = {"closed_count": 0, "note": "归因数据不可用"}
    return {"total_assets": assets,
            "industry_concentration": industry_concentration,
            "sentiment_cap": sentiment_block,
            "attribution": attribution,
            "total_assets_missing": not assets,
            "market_value_total": round(market_value_total, 2),
            "position_weight_pct": round(
                market_value_total / assets * 100, 2) if assets else None,
            "items": items, "alerts": alerts,
            "rules": {"weight_warn_pct": WEIGHT_WARN_PCT,
                      "weight_strong_pct": WEIGHT_STRONG_PCT,
                      "loss_warn_pct": LOSS_WARN_PCT,
                      "industry_warn_share_pct": 50,
                      "sentiment_cap": "温度<20→30%/20-35→50%/"
                                       "35-60→70%/≥60→85%"},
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
    # Global alerts (sentiment cap / industry concentration) carry
    # position_id=None; dedupe those via a settings key instead of
    # crashing on by_id[None] and losing the whole push.
    global_seen = {k for k in str(database.get_setting(
        "discipline_global_alert_state", "") or "").split(",")
        if k.startswith(day + ":")}
    global_dirty = False
    for alert in report["alerts"]:
        key = f"{day}:{alert['kind']}"
        pos = by_id.get(alert.get("position_id"))
        if pos is None:
            if key not in global_seen:
                global_seen.add(key)
                global_dirty = True
                fresh.append(alert)
            continue
        seen = {k for k in (pos.get("alert_state") or "").split(",")
                if k.startswith(day + ":")}
        if key not in seen:
            seen.add(key)
            state = ",".join(sorted(seen))
            database.set_position_alert_state(pos["id"], state)
            pos["alert_state"] = state
            fresh.append(alert)
    if global_dirty:
        database.set_setting("discipline_global_alert_state",
                             ",".join(sorted(global_seen)))
    if not fresh:
        return {"status": "none", "sent": False}
    text = "\n".join(
        f"【观澜纪律提醒】{a['name']}({a['code']}) {a['text']}。"
        "只提醒，不自动下单。" for a in fresh)
    return webhook.send_text_async(text)
