"""Anomaly detection vs a snapshot from ~3 minutes earlier.

Default is upward-only (the settled rule). With downside=True (settings
switch, default off) it also reports plunges, new limit-downs, broken
limit-up boards and sector plunges, for risk visibility.
"""
COOLDOWN_SECS = 900  # same stock/sector + kind: 15 minutes


def limit_pct(code, name):
    if "ST" in (name or "").upper():
        return 4.8
    if code.startswith(("300", "301", "688", "689")):
        return 19.5
    if code.startswith(("920", "4", "8")):
        return 29.5
    return 9.5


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
        kind = None
        if prev["pct"] < lim - 0.5 <= s["pct"]:
            kind = "new_limit_up"
        elif move >= 3 and amount_inc >= 1e8:
            kind = "surge"
        elif move >= 1.5 and amount_inc >= 3e8:
            kind = "volume_surge_up"
        elif (s["pct"] >= uptrend_day and move >= 0.8
              and amount_inc >= 5e7 and s["high"] > 0
              and s["price"] >= s["high"] * 0.99):
            kind = "uptrend"
        elif downside and prev["pct"] >= lim - 0.5 > s["pct"] + 0.5:
            kind = "broken_board"  # was limit-up, opened and fell away
        elif downside and prev["pct"] > -(lim - 0.5) >= s["pct"]:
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
