"""机构与主力信号: institution seats, block trades, northbound, volume-price.

Sources (verified 2026-12-03):
- 龙虎榜机构席位: Eastmoney datacenter RPT_BILLBOARD_DAILYDETAILSBUY /
  SELL, filter OPERATEDEPT_NAME containing 「机构」, aggregate NET by
  SECURITY_CODE (deduped across the two reports). Post-close data.
- 大宗交易: RPT_DATA_BLOCKTRADE, largest discounts first.
- 北向资金: push2 kamt.rtmin s2n/n2s raw series. Field semantics are
  not confirmed here, so only the raw last values are shown, labelled
  口径待核 — no fabricated net-inflow amounts.
- 量价信号: inferred from the full-market snapshot only (not real
  account data), rules aligned with the a-share-anomaly hook's
  main_entry / dip_buy / main_exit, adapted to a single snapshot:
  进场=涨2-7%放量贴近日高; 低吸=强势回踩企稳/探底回升;
  撤离=放量冲高回落/长上影放量滞涨.

Research aid only: not investment advice, never auto-trades.
"""
import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..sources import sina
logger = logging.getLogger(__name__)

DISCLAIMER = ("龙虎榜与大宗交易为盘后披露数据；量价信号为全市场快照推断，"
              "非真实账户/席位数据；北向为原始序列、口径待核。"
              "仅供研究参考，非投资建议，不自动下单。")

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/126 Safari/537.36"),
    "Referer": "https://data.eastmoney.com/",
    "Accept": "*/*",
}
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
KAMT_URL = ("https://push2.eastmoney.com/api/qt/kamt.rtmin/get"
            "?fields1=f1,f2,f3,f4&fields2=f51,f52,f53,f54,f55,f56")

_cache = {"ts": 0.0, "data": None}
_lock = threading.Lock()
CACHE_TTL = 300


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def fetch_json(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_report(report_name, date_str, page_size=1000):
    """All rows for the date, following datacenter pagination (a busy
    day can exceed one 1000-row page; truncating would skew seat nets)."""
    rows, page = [], 1
    while page <= 10:
        params = {
            "reportName": report_name, "columns": "ALL",
            "filter": f"(TRADE_DATE='{date_str}')",
            "pageNumber": page, "pageSize": page_size,
            "sortTypes": -1, "sortColumns": "TRADE_DATE",
            "source": "WEB", "client": "WEB",
        }
        data = fetch_json(f"{DATACENTER_URL}?{urllib.parse.urlencode(params)}")
        result = data.get("result") or {}
        batch = result.get("data") or []
        rows.extend(batch)
        pages = result.get("pages") or 1
        if page >= pages or not batch:
            break
        page += 1
    return rows


def _aggregate_seats(buy_rows, sell_rows, name_by_code, dept_marker, top):
    name_by_code = name_by_code or {}
    seen = set()
    agg = {}
    for r in list(buy_rows) + list(sell_rows):
        if dept_marker not in str(r.get("OPERATEDEPT_NAME") or ""):
            continue
        code = str(r.get("SECURITY_CODE") or "")
        if not code:
            continue
        key = (code, r.get("OPERATEDEPT_CODE"), r.get("TRADE_ID"),
               r.get("BUY"), r.get("SELL"))
        if key in seen:
            continue
        seen.add(key)
        a = agg.setdefault(code, {"code": code, "net": 0.0, "buy": 0.0,
                                  "sell": 0.0, "seats": 0,
                                  "change_rate": _f(r.get("CHANGE_RATE")),
                                  "close_price": _f(r.get("CLOSE_PRICE"))})
        a["net"] += _f(r.get("NET"))
        a["buy"] += _f(r.get("BUY"))
        a["sell"] += _f(r.get("SELL"))
        a["seats"] += 1
    rows = []
    for a in agg.values():
        rows.append({**a, "name": name_by_code.get(a["code"], ""),
                     "net_yi": round(a["net"] / 1e8, 2),
                     "buy_yi": round(a["buy"] / 1e8, 2),
                     "sell_yi": round(a["sell"] / 1e8, 2),
                     "change_rate": round(a["change_rate"], 2)})
    rows.sort(key=lambda x: -x["net"])
    net_buy = [r for r in rows if r["net"] > 0][:top]
    net_sell = [r for r in reversed(rows) if r["net"] < 0][:top]
    return net_buy, net_sell


def aggregate_institutions(buy_rows, sell_rows, name_by_code=None, top=15):
    """机构席位 NET aggregated by stock, deduped across buy/sell reports
    (the same seat row can appear in both). Returns (net_buy, net_sell)."""
    return _aggregate_seats(buy_rows, sell_rows, name_by_code, "机构", top)


def aggregate_connect(buy_rows, sell_rows, name_by_code=None, top=100000):
    """沪/深股通席位 NET aggregated by stock (same dedupe as institutions)."""
    return _aggregate_seats(buy_rows, sell_rows, name_by_code, "股通", top)


def parse_block_trades(rows, top=15):
    """Largest-discount block trades first (PREMIUM_RATIO < 0 = discount)."""
    out = []
    for r in rows:
        premium = r.get("PREMIUM_RATIO")
        if premium is None:
            continue
        out.append({
            "code": str(r.get("SECURITY_CODE") or ""),
            "name": str(r.get("SECURITY_NAME_ABBR") or ""),
            "deal_price": _f(r.get("DEAL_PRICE")),
            "close_price": _f(r.get("CLOSE_PRICE")),
            "premium_pct": round(_f(premium) * 100, 2),
            "discount_pct": round(-_f(premium) * 100, 2),
            "amount_yi": round(_f(r.get("DEAL_AMT")) / 1e8, 2),
            "buyer": str(r.get("BUYER_NAME") or ""),
            "seller": str(r.get("SELLER_NAME") or ""),
            "change_rate": round(_f(r.get("CHANGE_RATE")), 2),
        })
    out.sort(key=lambda x: x["premium_pct"])
    return out[:top]


def parse_northbound(data):
    """Raw s2n/n2s series tails; semantics unconfirmed, do not invent
    net-inflow amounts."""
    d = (data or {}).get("data") or {}
    out = {"note": "北向原始序列（字段口径待核，不换算净流入金额）"}
    for key, label in (("s2n", "沪股通"), ("n2s", "深股通")):
        series = [s for s in (d.get(key) or []) if s]
        out[key] = {
            "label": label,
            "date": d.get(f"{key}Date") or "",
            "points": len(series),
            "first_raw": series[0] if series else "",
            "last_raw": series[-1] if series else "",
        }
    return out


def volume_signals(stocks, top=15, baseline=None):
    """量价推断三榜 from one full-market snapshot (not account data).

    baseline: optional {code: same-time-of-day average amount}; when
    present reasons cite the 放量倍数 vs baseline, otherwise they are
    explicitly labelled 绝对成交额口径 (not a same-time comparison)."""
    entry, dip, exit_ = [], [], []
    for s in stocks:
        name = str(s.get("name") or "")
        if "ST" in name.upper():
            continue
        price, pct, amt = _f(s.get("price")), _f(s.get("pct")), _f(s.get("amount"))
        high, low, open_ = _f(s.get("high")), _f(s.get("low")), _f(s.get("open"))
        prev = _f(s.get("prev_close"))
        if price <= 0 or amt < 1e8 or high <= 0:
            continue
        base = (baseline or {}).get(str(s.get("code") or ""))
        vol_note = (f"同时间基线{amt / base:.1f}倍" if base
                    else "绝对成交额口径，未做同时间基线对照")
        row = {"code": str(s.get("code") or ""), "name": name,
               "price": price, "pct": round(pct, 2),
               "amount_yi": round(amt / 1e8, 1),
               "volume_basis": vol_note}
        high_pct = (high / prev - 1) * 100 if prev > 0 else pct
        if 2 <= pct <= 7 and amt >= 2e8 and price >= high * 0.99:
            entry.append({**row, "signal": "主力进场（推断）",
                          "reason": f"涨{pct:.1f}%成交{amt/1e8:.0f}亿贴近日高（{vol_note}）"})
        elif pct >= 3 and price <= high * 0.97 and amt >= 2e8:
            exit_.append({**row, "signal": "主力撤离（推断）",
                          "reason": f"长上影放量滞涨，收盘低于日高"
                                    f"{(1-price/high)*100:.1f}%"})
        elif high_pct >= 7 and pct <= high_pct - 3 and amt >= 1e8:
            exit_.append({**row, "signal": "主力撤离（推断）",
                          "reason": f"盘中冲高{high_pct:.1f}%回落至{pct:.1f}%放量"})
        elif -3 <= pct <= 1 and open_ > 0 and low < open_ * 0.98 \
                and price >= open_ and amt >= 2e8:
            dip.append({**row, "signal": "低吸（推断）",
                        "reason": "探底回升企稳，收复开盘价"})
        elif pct >= 3 and high * 0.96 <= price <= high * 0.985 and amt >= 2e8:
            dip.append({**row, "signal": "低吸（推断）",
                        "reason": f"强势股回踩企稳，距日高{(1-price/high)*100:.1f}%"})
    for rows in (entry, dip, exit_):
        rows.sort(key=lambda x: -x["amount_yi"])
    return {"main_entry": entry[:top], "dip_buy": dip[:top],
            "main_exit": exit_[:top]}


def _latest_trade_date(fetch=fetch_report, today=None, max_back=7):
    """Most recent date with billboard data (step back day by day)."""
    day = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    for _ in range(max_back + 1):
        date_str = day.isoformat()
        rows = fetch("RPT_BILLBOARD_DAILYDETAILSBUY", date_str)
        if rows:
            return date_str, rows
        day -= timedelta(days=1)
    return day.isoformat(), []


def build_signals(stocks=None):
    errors = {}
    stocks = stocks or []
    if len(stocks) < 1000:
        try:
            stocks = sina.fetch_symbol_list("hs_a")
        except Exception as e:
            errors["snapshot"] = f"{type(e).__name__}: {e}"
    name_by_code = {str(s.get("code")): s.get("name", "") for s in stocks}

    trade_date, net_buy, net_sell, block = "", [], [], []
    try:
        trade_date, buy_rows = _latest_trade_date()
        sell_rows = fetch_report("RPT_BILLBOARD_DAILYDETAILSSELL", trade_date)
        net_buy, net_sell = aggregate_institutions(
            buy_rows, sell_rows, name_by_code)
    except Exception as e:
        errors["billboard"] = f"{type(e).__name__}: {e}"
    if trade_date:
        try:
            block = parse_block_trades(
                fetch_report("RPT_DATA_BLOCKTRADE", trade_date))
        except Exception as e:
            errors["block_trade"] = f"{type(e).__name__}: {e}"

    northbound = {}
    try:
        northbound = parse_northbound(fetch_json(KAMT_URL))
    except Exception as e:
        errors["northbound"] = f"{type(e).__name__}: {e}"

    return {
        "trade_date": trade_date,
        "updated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(
            timespec="seconds"),
        "stale": False,
        "institution_net_buy": net_buy,
        "institution_net_sell": net_sell,
        "block_trade_discounts": block,
        "northbound": northbound,
        "volume_signals": volume_signals(stocks),
        "stock_count": len(stocks),
        "errors": errors,
        "disclaimer": DISCLAIMER,
    }


_maps_cache = {"ts": 0.0, "data": None}
_maps_lock = threading.Lock()


def build_capital_maps(stocks=None):
    """Per-code maps for AI-score fusion: institution seats, 股通 seats
    and worst block-trade discount. Each source fails independently;
    failures land in errors and leave that map empty."""
    errors = {}
    name_by_code = {str(s.get("code")): s.get("name", "")
                    for s in (stocks or [])}
    institution, connect, block = {}, {}, {}
    trade_date = ""
    try:
        trade_date, buy_rows = _latest_trade_date()
        sell_rows = fetch_report("RPT_BILLBOARD_DAILYDETAILSSELL", trade_date)
        for rows in aggregate_institutions(buy_rows, sell_rows, name_by_code,
                                           top=100000):
            for r in rows:
                institution[r["code"]] = r
        for rows in aggregate_connect(buy_rows, sell_rows, name_by_code):
            for r in rows:
                connect[r["code"]] = r
    except Exception as e:
        errors["billboard"] = f"{type(e).__name__}: {e}"
    if trade_date:
        try:
            for r in parse_block_trades(
                    fetch_report("RPT_DATA_BLOCKTRADE", trade_date),
                    top=100000):
                cur = block.get(r["code"])
                if cur is None or r["discount_pct"] > cur["discount_pct"]:
                    block[r["code"]] = r
        except Exception as e:
            errors["block_trade"] = f"{type(e).__name__}: {e}"
    return {"trade_date": trade_date, "institution": institution,
            "connect": connect, "block": block, "errors": errors}


def get_capital_maps(stocks=None, force=False):
    """Cached (300s) capital maps; only successful billboard fetches are
    cached so a transient failure retries on the next picks build."""
    with _maps_lock:
        fresh = _maps_cache["data"] and \
            time.time() - _maps_cache["ts"] < CACHE_TTL
        if fresh and not force:
            return _maps_cache["data"]
        data = build_capital_maps(stocks)
        if data["trade_date"] and "billboard" not in data["errors"]:
            _maps_cache.update(ts=time.time(), data=data)
        elif _maps_cache["data"]:
            return {**_maps_cache["data"], "stale": True}
        return data


def get_signals(stocks=None, force=False):
    """Cached signals; on failure serve stale cache if available."""
    with _lock:
        fresh = _cache["data"] and time.time() - _cache["ts"] < CACHE_TTL
        if fresh and not force:
            return _cache["data"]
        try:
            data = build_signals(stocks)
            if not data["institution_net_buy"] and not data["volume_signals"]["main_entry"]:
                raise RuntimeError(f"capital data empty: {data['errors']}")
        except Exception:
            logger.warning("capital signals failed", exc_info=True)
            if _cache["data"]:
                return {**_cache["data"], "stale": True}
            raise
        _cache.update(ts=time.time(), data=data)
        return data
