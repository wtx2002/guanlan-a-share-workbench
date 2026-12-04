"""Anomaly detection vs a snapshot from ~3 minutes earlier.

Default is upward-only (the settled rule). With downside=True (settings
switch, default off) it also reports plunges, new limit-downs, broken
limit-up boards and sector plunges, for risk visibility.
"""
COOLDOWN_SECS = 900  # same stock/sector + kind: 15 minutes


def is_no_limit_new_stock(name):
    """N/C prefix: first 5 sessions after IPO have no price limit."""
    n = str(name or "").strip()
    return len(n) > 1 and n[0] in "NC" and not n[1].isascii()


def limit_ratio_pct(code, name):
    """Actual daily limit ratio %; None = no limit (N/C new stock).

    ChiNext/STAR ST shares keep the board's 20% limit under the
    registration system; only main-board ST is 5%; Beijing 30%.
    """
    if is_no_limit_new_stock(name):
        return None
    if code.startswith(("300", "301", "688", "689")):
        return 20.0
    if code.startswith(("920", "4", "8")):
        return 30.0
    if "ST" in (name or "").upper():
        return 5.0
    return 10.0


def limit_pct(code, name):
    """Near-limit threshold (ratio - 0.5pp); inf when no limit."""
    ratio = limit_ratio_pct(code, name)
    return float("inf") if ratio is None else ratio - 0.5


def calc_limit_prices(prev_close, code, name):
    """(up_limit, down_limit) rounded half-up to 0.01, or (None, None)."""
    from decimal import ROUND_HALF_UP, Decimal
    ratio = limit_ratio_pct(code, name)
    if ratio is None or not prev_close or prev_close <= 0:
        return None, None
    base = Decimal(str(prev_close))
    up = float((base * (1 + Decimal(str(ratio)) / 100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP))
    down = float((base * (1 - Decimal(str(ratio)) / 100)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP))
    return up, down


def is_limit_up(stock):
    up, _ = calc_limit_prices(stock.get("prev_close"),
                              str(stock.get("code") or ""),
                              stock.get("name"))
    if up is not None:
        return stock.get("price", 0) >= up - 0.001
    return stock.get("pct", 0) >= limit_pct(
        str(stock.get("code") or ""), stock.get("name"))


def detect(prev_stocks, curr_stocks, prev_sectors, curr_sectors,
           alerts, now_ts, downside=False):
    """Return (events, updated_alerts). Stocks/sectors are dicts by code."""
    events = []

    def cooled(key):
        return now_ts - int(alerts.get(key) or 0) < COOLDOWN_SECS

    for code, s in curr_stocks.items():
        prev = prev_stocks.get(code)
        if not prev or s["price"] <= 0 or prev["price"] <= 0:
            continue
        move = (s["price"] / prev["price"] - 1) * 100
        amount_inc = s["amount"] - prev["amount"]
        lim = limit_pct(code, s["name"])
        uptrend_day = 10 if lim >= 19.5 else 5
        up_limit, down_limit = calc_limit_prices(
            s.get("prev_close"), code, s["name"])
        sealed_up = (s["price"] >= up_limit - 0.001
                     if up_limit is not None else s["pct"] >= lim)
        was_up = (prev["price"] >= up_limit - 0.001
                  if up_limit is not None else prev["pct"] >= lim)
        sealed_down = (s["price"] <= down_limit + 0.001
                       if down_limit is not None else s["pct"] <= -lim)
        was_down = (prev["price"] <= down_limit + 0.001
                    if down_limit is not None else prev["pct"] <= -lim)
        kind = None
        if sealed_up and not was_up:
            kind = "new_limit_up"
        elif move >= 3 and amount_inc >= 1e8:
            kind = "surge"
        elif move >= 1.5 and amount_inc >= 3e8:
            kind = "volume_surge_up"
        elif (s["pct"] >= uptrend_day and move >= 0.8
              and amount_inc >= 5e7 and s["high"] > 0
              and s["price"] >= s["high"] * 0.99):
            kind = "uptrend"
        elif downside and was_up and not sealed_up \
                and s["pct"] < lim - 0.5:
            kind = "broken_board"  # was limit-up, opened and fell away
        elif downside and sealed_down and not was_down:
            kind = "new_limit_down"
        elif downside and move <= -3 and amount_inc >= 1e8:
            kind = "plunge"
        elif downside and move <= -1.5 and amount_inc >= 3e8:
            kind = "volume_plunge_down"
        if not kind:
            continue
        key = f"stock:{code}:{kind}"
        if cooled(key):
            continue
        alerts[key] = now_ts
        events.append({
            "kind": kind, "code": code, "symbol": s["symbol"],
            "name": s["name"], "price": s["price"], "pct": round(s["pct"], 2),
            "move_pct": round(move, 2), "amount_inc": amount_inc,
            "amount": s["amount"], "ts": now_ts,
        })

    for code, s in curr_sectors.items():
        prev = prev_sectors.get(code)
        if not prev:
            continue
        move_pp = s["pct"] - prev["pct"]
        is_industry = s["kind"] == "industry"
        move_thr = 0.8 if is_industry else 1.2
        day_thr = 3.5 if is_industry else 5.0
        kind = None
        if move_pp >= move_thr and s["pct"] > 0:
            # Upward-only: a sector still negative on the day (e.g. -3.6%
            # recovering 0.98pp) is not a 板块急涨.
            kind = "sector_surge"
        elif prev["pct"] < day_thr <= s["pct"]:
            kind = "sector_day_extreme"
        elif downside and move_pp <= -move_thr:
            kind = "sector_plunge"
        elif downside and prev["pct"] > -day_thr >= s["pct"]:
            kind = "sector_day_extreme_down"
        if not kind:
            continue
        key = f"sector:{code}:{kind}"
        if cooled(key):
            continue
        alerts[key] = now_ts
        events.append({
            "kind": kind, "code": code, "name": s["name"],
            "sector_kind": s["kind"], "pct": round(s["pct"], 2),
            "move_pp": round(move_pp, 2), "amount": s["amount"],
            "leader": s.get("leader"), "leader_pct": s.get("leader_pct"),
            "ts": now_ts,
        })

    events.sort(key=lambda e: abs(e.get("move_pct", e.get("move_pp", 0))),
                reverse=True)
    return events, alerts
