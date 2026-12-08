"""机构与主力信号: institution seats, block trades, northbound, volume-price.

Sources (verified 2026-12-03):
- 龙虎榜机构席位: Eastmoney datacenter RPT_BILLBOARD_DAILYDETAILSBUY /
  SELL, filter OPERATEDEPT_NAME containing 「机构」, aggregate NET by
  SECURITY_CODE (deduped across the two reports). Post-close data.
- 大宗交易: RPT_DATA_BLOCKTRADE, largest discounts first.
- 北向资金: 官方自2024-08-19起盘后只披露成交总额/总笔数/ETF
  成交总额/前十大活跃证券及季度持股，不再披露每日净买；盘中实时
  买卖额更早停止。东财kamt原始序列无官方字段口径，已下线展示，
  不换算净流入。
- 资金流四档净额: Eastmoney H5 getZDYLBData via
  services/fund_flow.py (push2 clist returned 502 in this
  environment 2026-12-03; H5 verified live). 分档统计非真实
  账户数据, evidence/display only, not in AI scoring weights.
- 量价信号: inferred from the full-market snapshot only (not real
  account data), rules aligned with the a-share-anomaly hook's
  main_entry / dip_buy / main_exit, adapted to a single snapshot:
  进场=涨2-7%贴近日高; 低吸=强势回踩企稳/探底回升;
  撤离=冲高回落/长上影滞涨. When a same-time-of-day baseline amount
  is supplied, 进场/撤离 additionally require volume ratio
  (amount/baseline) >= 1.2; without a baseline the basis is labelled
  绝对成交额口径 and no real volume-expansion claim is made.

Research aid only: not investment advice, never auto-trades.
"""
import json
import logging
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .. import http_client
from ..sources import sina
from . import fund_flow, symbols, trading_calendar

logger = logging.getLogger(__name__)

DISCLAIMER = ("龙虎榜与大宗交易为盘后披露数据；资金流四档净额为东方财富"
              "按单笔金额分档统计、量价信号为全市场快照推断，均非真实"
              "账户/席位数据；北向每日净买官方已停止披露。"
              "仅供研究参考，非投资建议，不自动下单。")

HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/126 Safari/537.36"),
    "Referer": "https://data.eastmoney.com/",
    "Accept": "*/*",
}
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"

_cache = {"ts": 0.0, "data": None}
_lock = threading.Lock()
CACHE_TTL = 300


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def fetch_json(url, timeout=15):
    return json.loads(http_client.get_text(
        url, timeout=timeout, headers=HEADERS))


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
        if pages > 10:
            # Never silently truncate: caller labels this part
            # missing/incomplete instead of showing partial rows
            # as if they were the whole day.
            raise RuntimeError(
                f"分页太多（共{pages}页），为避免只拿一部分冒充全部，"
                "这部分按空缺处理")
        if page >= pages or not batch:
            break
        page += 1
    return rows


def _is_multi_day_list(row):
    """连续三个交易日累计榜 rows must not be summed with 单日榜:
    the same seats would double-count (diagnosis Phase 1)."""
    for key in ("EXPLANATION", "REASON", "LIST_TYPE", "TYPE",
                "BOARD_TYPE", "REMARK"):
        text = str((row or {}).get(key) or "")
        if "连续三" in text or "三日" in text or "3日" in text:
            return True
    return False


def _aggregate_seats(buy_rows, sell_rows, name_by_code, dept_marker, top):
    name_by_code = name_by_code or {}
    seen = set()
    agg = {}
    for r in list(buy_rows) + list(sell_rows):
        if _is_multi_day_list(r):
            continue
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
    """Largest-discount block trades first (PREMIUM_RATIO < 0 = discount).

    No exchange/code-prefix filter: Beijing codes (920/4/8) are valid
    block-trade rows and must be counted like Shanghai/Shenzhen rows.
    """
    out = []
    for r in rows:
        premium = r.get("PREMIUM_RATIO")
        if premium is None:
            continue
        code = str(r.get("SECURITY_CODE") or "")
        out.append({
            "code": code,
            "symbol": symbols.code_to_symbol(code),
            "name": str(r.get("SECURITY_NAME_ABBR") or ""),
            "deal_price": _f(r.get("DEAL_PRICE")),
            "close_price": _f(r.get("CLOSE_PRICE")),
            "premium_pct": round(_f(premium) * 100, 2),
            "discount_pct": round(-_f(premium) * 100, 2),
            "amount": _f(r.get("DEAL_AMT")),
            "amount_yi": round(_f(r.get("DEAL_AMT")) / 1e8, 2),
            "buyer": str(r.get("BUYER_NAME") or ""),
            "seller": str(r.get("SELLER_NAME") or ""),
            "change_rate": round(_f(r.get("CHANGE_RATE")), 2),
        })
    out.sort(key=lambda x: x["premium_pct"])
    return out[:top]


NORTHBOUND_NOTE = (
    "北向每日净买官方已停止披露（2024-08-19起盘后只披露成交总额/"
    "总笔数/ETF成交总额/前十大活跃证券，持股季度披露）；"
    "原始序列无官方口径，已下线，不换算净流入")


def parse_northbound(data=None):
    """Northbound daily net-buy disclosure was discontinued.

    Kept as a compatibility shim returning only the accurate
    disclosure note; the undocumented raw series is not shown."""
    return {"status": "discontinued", "note": NORTHBOUND_NOTE}


# Same-time baseline volume-ratio gate for 进场/撤离: below this the
# amount is not expansion vs the same time of day, however large it
# looks in absolute terms (0.5x must never trigger 主力进场).
VOLUME_RATIO_MIN = 1.2


def _sector_index(sectors):
    """key -> sector row index, built once per volume_signals call.

    Rebuilding this inside _sector_pct_for made the full-market scan
    O(stocks x sectors) in dict construction alone (5581 x ~221)."""
    by_key = {}
    if isinstance(sectors, dict):
        by_key.update({str(k): v for k, v in sectors.items()})
        rows = sectors.values()
    else:
        rows = sectors
    for v in rows or []:
        if not isinstance(v, dict):
            continue
        for key in (v.get("code"), v.get("name")):
            if key:
                by_key.setdefault(str(key), v)
    return by_key


def _sector_pct_for(stock, sectors, by_key=None):
    """(sector_pct, sector_name, basis) from stock field or sectors.

    sectors may be {code: sector row} (collector shape) or a list of
    sector rows; the stock links via sector_pct directly, or via
    sector_code/sector/industry_code/sector_name keys. Callers
    scanning many stocks pass a prebuilt _sector_index as by_key."""
    if stock.get("sector_pct") is not None:
        return (_f(stock.get("sector_pct")),
                str(stock.get("sector_name") or ""), "stock.sector_pct")
    if not sectors:
        return None, "", "缺板块涨幅，未计算相对强弱"
    if by_key is None:
        by_key = _sector_index(sectors)
    for field in ("sector_code", "sector", "industry_code",
                  "sector_name", "industry"):
        key = stock.get(field)
        if key and str(key) in by_key:
            sec = by_key[str(key)]
            return (_f(sec.get("pct")), str(sec.get("name") or ""),
                    f"sectors[{key}]")
    return None, "", "缺板块涨幅，未计算相对强弱"


def volume_signals(stocks, top=15, baseline=None, sectors=None,
                   include_rejected=False):
    """量价推断三榜 from one full-market snapshot (not account data).

    baseline: optional {code: same-time-of-day average amount}. When
    a baseline exists for a stock, its volume ratio amount/baseline
    participates in the decision: 主力进场/主力撤离 require ratio
    >= VOLUME_RATIO_MIN (1.2); a 0.5x stock never triggers 进场.
    Without a baseline the row is labelled 绝对成交额口径 and the
    reason makes no volume-expansion claim. sectors (collector dict
    or list) or a stock-level sector_pct yields relative_strength
    (stock pct - sector pct, percentage points). Every row carries
    checkable fields: volume_ratio, near_high, distance_to_high_pct,
    high_pct, fade_pp (high_pct - pct), relative_strength."""
    entry, dip, exit_, rejected = [], [], [], []
    sector_by_key = _sector_index(sectors) if sectors else {}
    for s in stocks:
        name = str(s.get("name") or "")
        if "ST" in name.upper():
            continue
        price, pct, amt = _f(s.get("price")), _f(s.get("pct")), _f(s.get("amount"))
        high, low, open_ = _f(s.get("high")), _f(s.get("low")), _f(s.get("open"))
        prev = _f(s.get("prev_close"))
        if price <= 0 or amt < 1e8 or high <= 0:
            continue
        code = str(s.get("code") or "")
        base = _f((baseline or {}).get(code)) or None
        ratio = amt / base if base else None
        # Expansion is only claimable against a same-time baseline.
        expansion = (ratio >= VOLUME_RATIO_MIN) if ratio is not None \
            else None
        vol_note = (f"同时间基线量比{ratio:.2f}倍"
                    f"（进场/撤离阈值≥{VOLUME_RATIO_MIN}倍）"
                    if ratio is not None
                    else "绝对成交额口径，未做同时间基线对照")
        sector_pct, sector_name, rs_basis = _sector_pct_for(
            s, sectors, by_key=sector_by_key)
        high_pct = (high / prev - 1) * 100 if prev > 0 else pct
        distance_to_high = (1 - price / high) * 100
        row = {"code": code, "name": name,
               "price": price, "pct": round(pct, 2),
               "amount_yi": round(amt / 1e8, 1),
               "volume_basis": vol_note,
               "volume_ratio": round(ratio, 3) if ratio is not None
               else None,
               "volume_ratio_threshold": VOLUME_RATIO_MIN,
               "baseline_amount_yi": round(base / 1e8, 2) if base
               else None,
               "is_volume_expansion": expansion,
               "sector_pct": round(sector_pct, 2)
               if sector_pct is not None else None,
               "sector_name": sector_name,
               "relative_strength": round(pct - sector_pct, 2)
               if sector_pct is not None else None,
               "relative_strength_basis": (
                   "个股涨幅-板块涨幅（百分点）"
                   if sector_pct is not None else rs_basis),
               "near_high": price >= high * 0.99,
               "distance_to_high_pct": round(distance_to_high, 2),
               "high_pct": round(high_pct, 2),
               "fade_pp": round(high_pct - pct, 2)}
        # Shape first, baseline gate second: a shape that fails the
        # ratio gate is dropped, never reclassified into another list.
        if 2 <= pct <= 7 and amt >= 2e8 and price >= high * 0.99:
            if expansion is False:
                if include_rejected:
                    rejected.append({**row, "signal": "主力进场（推断）",
                                     "reason": f"涨{pct:.1f}%成交"
                                               f"{amt/1e8:.0f}亿贴近日高"
                                               f"（{vol_note}）"})
                continue
            entry.append({**row, "signal": "主力进场（推断）",
                          "reason": f"涨{pct:.1f}%成交{amt/1e8:.0f}亿"
                                    f"贴近日高（{vol_note}）"})
        elif pct >= 3 and price <= high * 0.97 and amt >= 2e8:
            if expansion is False:
                continue
            exit_.append({**row, "signal": "主力撤离（推断）",
                          "reason": f"长上影滞涨，距日高"
                                    f"{distance_to_high:.1f}%（{vol_note}）"})
        elif high_pct >= 7 and pct <= high_pct - 3 and amt >= 1e8:
            if expansion is False:
                continue
            exit_.append({**row, "signal": "主力撤离（推断）",
                          "reason": f"盘中冲高{high_pct:.1f}%回落至"
                                    f"{pct:.1f}%（{vol_note}）"})
        elif -3 <= pct <= 1 and open_ > 0 and low < open_ * 0.98 \
                and price >= open_ and amt >= 2e8:
            dip.append({**row, "signal": "低吸（推断）",
                        "reason": f"探底回升企稳，收复开盘价（{vol_note}）"})
        elif pct >= 3 and high * 0.96 <= price <= high * 0.985 and amt >= 2e8:
            dip.append({**row, "signal": "低吸（推断）",
                        "reason": f"强势股回踩企稳，距日高"
                                  f"{distance_to_high:.1f}%（{vol_note}）"})
    for rows in (entry, dip, exit_, rejected):
        rows.sort(key=lambda x: -x["amount_yi"])
    out = {"main_entry": entry[:top], "dip_buy": dip[:top],
           "main_exit": exit_[:top]}
    if include_rejected:
        out["main_entry_rejected"] = rejected[:top]
    return out


def _prev_trading_day(day):
    cur = day - timedelta(days=1)
    for _ in range(31):
        if trading_calendar.is_trading_day(cur):
            return cur
        cur -= timedelta(days=1)
    return cur


def _latest_report_date(report_name, fetch=None, today=None,
                        max_back=7):
    """Most recent trading day with rows for one report.

    Only trading days are queried: on a weekend/holiday (or before
    today's post-close disclosure lands) stepping through calendar
    days would burn full paginated requests on dates that cannot
    have rows. max_back counts trading-day attempts."""
    fetch = fetch or fetch_report
    day = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    if not trading_calendar.is_trading_day(day):
        day = _prev_trading_day(day)
    for _ in range(max_back + 1):
        date_str = day.isoformat()
        rows = fetch(report_name, date_str)
        if rows:
            return date_str, rows
        day = _prev_trading_day(day)
    return "", []


def _latest_trade_date(fetch=None, today=None, max_back=7):
    """Most recent date with billboard data (step back day by day)."""
    return _latest_report_date(
        "RPT_BILLBOARD_DAILYDETAILSBUY", fetch=fetch, today=today,
        max_back=max_back)


def _latest_block_trades(fetch=None, today=None, max_back=7):
    """Latest block-trade date/rows, independent of billboard timing.

    The two post-close reports do not publish at the same moment. Tying
    block trades to the billboard date hid a same-day Beijing row when
    billboard seat details still pointed at the previous trading day.
    """
    return _latest_report_date(
        "RPT_DATA_BLOCKTRADE", fetch=fetch, today=today,
        max_back=max_back)


def _billboard_rows():
    trade_date, buy_rows = _latest_trade_date()
    if not trade_date:
        return trade_date, buy_rows, []
    sell_rows = fetch_report("RPT_BILLBOARD_DAILYDETAILSSELL", trade_date)
    return trade_date, buy_rows, sell_rows


def build_signals(stocks=None, today=None):
    # Independent legs (snapshot / billboard / block / fund-flow)
    # fetch in parallel; assembly below runs in a fixed order so
    # error keys and aggregation stay deterministic. Each leg still
    # fails independently into errors, never dragging down the rest.
    errors = {}
    stocks = stocks or []
    legs = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        if len(stocks) < 1000:
            legs["snapshot"] = ex.submit(sina.fetch_symbol_list, "hs_a")
        legs["billboard"] = ex.submit(_billboard_rows)
        legs["block_trade"] = ex.submit(_latest_block_trades)
        # 资金流 (东财H5四档净额): failure is labelled in errors + an
        # empty section, never feeds AI scoring weights.
        legs["fund_flow"] = ex.submit(
            lambda: fund_flow.section(fund_flow.get_fund_flow()))
        results = {}
        for name in ("snapshot", "billboard", "block_trade",
                     "fund_flow"):
            if name not in legs:
                continue
            try:
                results[name] = legs[name].result()
            except Exception as e:  # noqa: BLE001 - per-leg isolation
                errors[name] = f"{type(e).__name__}: {e}"
    if "snapshot" in results:
        stocks = results["snapshot"]
    name_by_code = {str(s.get("code")): s.get("name", "") for s in stocks}

    trade_date, net_buy, net_sell, block = "", [], [], []
    net_buy_total = net_sell_total = 0
    block_trade_date, block_trade_count, block_trade_amount = "", 0, 0.0
    if "billboard" in results:
        try:
            trade_date, buy_rows, sell_rows = results["billboard"]
            all_buy, all_sell = aggregate_institutions(
                buy_rows, sell_rows, name_by_code, top=100000)
            net_buy_total, net_sell_total = len(all_buy), len(all_sell)
            net_buy, net_sell = all_buy[:15], all_sell[:15]
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors["billboard"] = f"{type(e).__name__}: {e}"
    if "block_trade" in results:
        try:
            block_trade_date, block_rows = results["block_trade"]
            parsed_block = parse_block_trades(block_rows, top=100000)
            block = parsed_block[:15]
            block_trade_count = len(parsed_block)
            block_trade_amount = sum(r["amount"] for r in parsed_block)
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors["block_trade"] = f"{type(e).__name__}: {e}"

    northbound = parse_northbound()
    fund = results.get("fund_flow")
    if fund is None:
        fund = fund_flow.empty_section(errors.get("fund_flow", ""))

    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    today_str = today.isoformat()
    part_labels = {"billboard": "龙虎榜", "block_trade": "大宗交易",
                   "fund_flow": "资金流", "snapshot": "全市场行情快照"}
    missing_parts = [part_labels.get(k, k) for k in errors]
    data_notes = []
    if not trading_calendar.is_trading_day(today):
        data_notes.append(
            f"今天（{today_str}）不是交易日，没有今天新披露的"
            "龙虎榜和大宗数据；下面是最近一个交易日的数据，"
            "不要当成今天的。")
    for label, actual in (("龙虎榜", trade_date),
                          ("大宗交易", block_trade_date)):
        if actual and actual != today_str:
            data_notes.append(
                f"{label}实际数据日期是{actual}，不是今天"
                f"（{today_str}）；今天的数据还没披露或今天不是"
                f"交易日，下面按{actual}看。")
        elif not actual:
            data_notes.append(
                f"{label}没有取到数据，这部分是空缺，"
                "不要当成没有买卖。")
            if label not in missing_parts:
                missing_parts.append(label)
    if fund is not None and not fund.get("complete"):
        if "资金流" not in missing_parts:
            missing_parts.append("资金流")
    if len(stocks) < 1000:
        data_notes.append(
            f"全市场行情快照只有{len(stocks)}只股票（不足1000只），"
            "量价信号结果不完整。")
        if "全市场行情快照" not in missing_parts:
            missing_parts.append("全市场行情快照")
    if missing_parts:
        data_notes.append(
            "结果不完整，没取到或没取全的部分："
            + "、".join(missing_parts) + "。缺的部分没有编数。")
    return {
        "today": today_str,
        "is_trading_day_today": trading_calendar.is_trading_day(today),
        "trade_date": trade_date,
        "updated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(
            timespec="seconds"),
        "stale": False,
        "cached": False,
        "complete": not missing_parts,
        "missing_parts": missing_parts,
        "data_notes": data_notes,
        "sources": {
            "billboard": "东方财富龙虎榜机构席位（盘后披露）",
            "block_trade": "东方财富大宗交易（盘后披露）",
            "fund_flow": (fund or {}).get("source") or "",
            "volume_signals": "全市场行情快照推断（不是真实账户数据）",
        },
        "institution_net_buy": net_buy,
        "institution_net_sell": net_sell,
        "institution_net_buy_total": net_buy_total,
        "institution_net_sell_total": net_sell_total,
        "block_trade_date": block_trade_date,
        "block_trade_count": block_trade_count,
        "block_trade_amount": block_trade_amount,
        "block_trade_discounts": block,
        "northbound": northbound,
        "fund_flow": fund,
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
    block_trade_date = ""
    # Billboard and block-trade legs are independent: fetch in
    # parallel, assemble in fixed order (deterministic errors).
    with ThreadPoolExecutor(max_workers=2) as ex:
        f_billboard = ex.submit(_billboard_rows)
        f_block = ex.submit(_latest_block_trades)
        legs = {}
        for name, fut in (("billboard", f_billboard),
                          ("block_trade", f_block)):
            try:
                legs[name] = fut.result()
            except Exception as e:  # noqa: BLE001 - per-leg isolation
                errors[name] = f"{type(e).__name__}: {e}"
    if "billboard" in legs:
        try:
            trade_date, buy_rows, sell_rows = legs["billboard"]
            for rows in aggregate_institutions(
                    buy_rows, sell_rows, name_by_code, top=100000):
                for r in rows:
                    institution[r["code"]] = r
            for rows in aggregate_connect(buy_rows, sell_rows,
                                          name_by_code):
                for r in rows:
                    connect[r["code"]] = r
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors["billboard"] = f"{type(e).__name__}: {e}"
    if "block_trade" in legs:
        try:
            block_trade_date, block_rows = legs["block_trade"]
            for r in parse_block_trades(block_rows, top=100000):
                cur = block.get(r["code"])
                if cur is None or r["discount_pct"] > cur["discount_pct"]:
                    block[r["code"]] = r
        except Exception as e:  # noqa: BLE001 - labelled degradation
            errors["block_trade"] = f"{type(e).__name__}: {e}"
    return {"trade_date": trade_date,
            "block_trade_date": block_trade_date,
            "institution": institution,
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
            data = _cache["data"]
            return {**data, "cached": True,
                    "data_notes": list(data.get("data_notes") or []) + [
                        "这次显示的是5分钟内的缓存，没有重新去抓；"
                        "数据时间看上方更新时间和实际数据日期。"]}
        try:
            data = build_signals(stocks)
            if not data["institution_net_buy"] and not data["volume_signals"]["main_entry"] \
                    and not data.get("fund_flow", {}).get("fetched"):
                raise RuntimeError(f"capital data empty: {data['errors']}")
        except Exception:
            logger.warning("capital signals failed", exc_info=True)
            if _cache["data"]:
                data = _cache["data"]
                return {**data, "stale": True, "cached": True,
                        "complete": False,
                        "data_notes": list(
                            data.get("data_notes") or []) + [
                            "这次没抓到新数据，显示的是旧缓存；"
                            "实际数据日期看上方标注，不要当成刚更新的。"]}
            raise
        _cache.update(ts=time.time(), data=data)
        return data
