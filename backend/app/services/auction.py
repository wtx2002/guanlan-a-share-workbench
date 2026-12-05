"""Pre-open call-auction analysis (09:15-09:30 capture).

Source reality: no free official exchange auction feed is wired
in. During 09:15-09:25 the Sina hq quote's current price is the
indicative matching price and volume/amount are matched-so-far;
09:25-09:30 it is the opening print. We capture that, label it
`sina_hq_indicative`, and never present it as the exchange's
official auction book (unmatched orders are not available).
Outside the window the API serves the last capture, or degrades
to an open-snapshot comparison labelled as such.

Volume ratio here = auction volume / previous trading day total
volume (from the stored market snapshot), in percent -- labelled
竞价量占昨量, not the intraday 量比 definition.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from .. import database
from . import trading_calendar

TZ = ZoneInfo("Asia/Shanghai")
SOURCE = "sina_hq_indicative"
BASIS = ("新浪hq指示价/已匹配量额（非交易所官方竞价盘口，"
         "未匹配委托不可得）；量比=竞价量/昨日全天量")


def in_auction_window(dt):
    if not trading_calendar.is_trading_day(dt):
        return False
    secs = dt.hour * 3600 + dt.minute * 60 + dt.second
    return 9 * 3600 + 15 * 60 <= secs <= 9 * 3600 + 30 * 60


def _prev_volumes(date_str):
    """{code: volume} from the last stored snapshot before date."""
    try:
        snap = database.get_market_snapshot_as_of(
            f"{date_str} 00:00:00")
    except Exception:
        return {}
    stocks = (snap or {}).get("stocks") or []
    if isinstance(stocks, dict):
        stocks = list(stocks.values())
    out = {}
    for row in stocks:
        if isinstance(row, dict) and row.get("volume"):
            out[row.get("code")] = float(row["volume"])
    return out


def build(rows, watchlist_codes=(), captured_at=None,
          prev_volumes=None):
    captured_at = captured_at or datetime.now(TZ)
    date_str = captured_at.strftime("%Y-%m-%d")
    prev_volumes = _prev_volumes(date_str) \
        if prev_volumes is None else prev_volumes
    items = []
    for row in rows or []:
        price = float(row.get("price") or 0)
        prev_close = float(row.get("prev_close") or 0)
        if price <= 0 or prev_close <= 0:
            continue
        volume = float(row.get("volume") or 0)
        prev_volume = prev_volumes.get(row.get("code"))
        items.append({
            "code": row.get("code"), "symbol": row.get("symbol"),
            "name": row.get("name") or "",
            "auction_price": price, "prev_close": prev_close,
            "auction_pct": round((price / prev_close - 1) * 100, 2),
            "auction_volume": volume,
            "auction_amount": float(row.get("amount") or 0),
            "volume_ratio_pct": (
                round(volume / prev_volume * 100, 2)
                if prev_volume else None),
        })
    by_pct = sorted(items, key=lambda r: -r["auction_pct"])[:50]
    by_amount = sorted(items, key=lambda r: -r["auction_amount"])[:50]
    by_ratio = sorted(
        (r for r in items if r["volume_ratio_pct"] is not None),
        key=lambda r: -r["volume_ratio_pct"])[:50]
    watch = [r for r in items if r["code"] in set(watchlist_codes)]
    return {
        "date": date_str,
        "captured_at": captured_at.isoformat(timespec="seconds"),
        "phase": ("indicative" if captured_at.hour == 9
                  and captured_at.minute < 25 else "opening_print"),
        "source": SOURCE, "basis": BASIS,
        "stock_count": len(items),
        "top_pct": by_pct, "top_amount": by_amount,
        "top_volume_ratio": by_ratio,
        "watchlist": sorted(watch, key=lambda r: -r["auction_pct"]),
        "volume_ratio_missing": not prev_volumes,
    }


def capture(rows, watchlist_codes=(), captured_at=None,
            prev_volumes=None):
    payload = build(rows, watchlist_codes, captured_at, prev_volumes)
    database.save_auction_snapshot(
        payload["date"], payload["captured_at"][:16], SOURCE, payload)
    return payload


def latest(state_stocks=None, now=None):
    now = now or datetime.now(TZ)
    stored = database.latest_auction_snapshot()
    if stored:
        return {**stored["payload"], "stored": True}
    if state_stocks:
        # Degraded: no auction capture yet; show current snapshot
        # comparison and say so plainly.
        payload = build(list(state_stocks.values()),
                        [w["code"] for w in database.list_watchlist()],
                        captured_at=now)
        payload.update({"stored": False, "degraded": True,
                        "basis": "无竞价采集记录，降级为当前快照对比；"
                                 + BASIS})
        return payload
    return {"stored": False, "degraded": True, "stock_count": 0,
            "top_pct": [], "top_amount": [], "top_volume_ratio": [],
            "watchlist": [], "source": SOURCE,
            "basis": "暂无竞价采集（09:15-09:30交易日自动采集）；"
                     + BASIS}
