"""估值相对坐标: 3-5年 PE/PB 历史分位 + 同板块中位数偏离.

Approximation, labelled: PB_t = 原始收盘价 / 当时已披露每股净资产；
PE_t = 原始收盘价 / TTM每股收益（年报EPS + 本期累计EPS - 去年同期
累计EPS）。报表按披露日对齐，不用未来报表。负PE/缺BPS-EPS标无数据。
同板块中位数来自东财行业板块映射成员的当前PE/PB中位数，
不是官方行业分类中位数。
"""
import statistics

from . import datacenter


def _n(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _ttm_eps(rows_by_period, report_date):
    """TTM EPS from cumulative EPS: annual + current - prior-year same."""
    cur = rows_by_period.get(report_date)
    if not cur:
        return None
    eps = _n(cur.get("EPSJB"))
    if eps is None:
        return None
    year, month_day = report_date[:4], report_date[5:]
    if month_day == "12-31":
        return eps
    annual = rows_by_period.get(f"{int(year) - 1}-12-31")
    prior = rows_by_period.get(f"{int(year) - 1}-{month_day}")
    if not annual or not prior:
        return None
    a, p = _n(annual.get("EPSJB")), _n(prior.get("EPSJB"))
    if a is None or p is None:
        return None
    return a + eps - p


def percentile_series(bars, fin_rows):
    """Pure core: bars [{date, raw_close|close}], fin_rows main-finance
    rows with REPORT_DATE/NOTICE_DATE/EPSJB/BPS. Returns PE/PB series
    stats with sample counts and date range."""
    fin = sorted(fin_rows or [],
                 key=lambda r: str(r.get("NOTICE_DATE") or ""))
    by_period = {str(r.get("REPORT_DATE") or "")[:10]: r for r in fin}
    pe_values, pb_values, pe_dates, pb_dates = [], [], [], []
    idx = 0
    current = None
    for bar in sorted(bars or [], key=lambda b: str(b.get("date"))):
        day = str(bar.get("date") or "")[:10]
        while idx < len(fin) and str(
                fin[idx].get("NOTICE_DATE") or "")[:10] <= day:
            current = fin[idx]
            idx += 1
        price = _n(bar.get("raw_close") or bar.get("close"))
        if not current or not price or price <= 0:
            continue
        bps = _n(current.get("BPS"))
        if bps and bps > 0:
            pb_values.append(price / bps)
            pb_dates.append(day)
        ttm = _ttm_eps(by_period,
                       str(current.get("REPORT_DATE") or "")[:10])
        if ttm and ttm > 0:
            pe_values.append(price / ttm)
            pe_dates.append(day)

    def stats(values, dates):
        if len(values) < 60:
            return {"status": "insufficient_data", "samples": len(values),
                    "detail": "样本不足60个交易日，分位无数据"}
        current_v = values[-1]
        rank = sum(1 for v in values if v <= current_v) / len(values)
        return {"status": "ok", "current": round(current_v, 2),
                "percentile_pct": round(rank * 100, 1),
                "min": round(min(values), 2), "max": round(max(values), 2),
                "median": round(statistics.median(values), 2),
                "samples": len(values),
                "from": dates[0], "to": dates[-1]}
    return {"pe": stats(pe_values, pe_dates),
            "pb": stats(pb_values, pb_dates)}


def industry_median(code, stocks, board_map):
    """Current PE/PB median of same-board members + deviation."""
    board = (board_map or {}).get(code) or {}
    name = board.get("board_name")
    if not name:
        return {"status": "no_data", "detail": "行业板块归属无数据"}
    members = [c for c, b in board_map.items()
               if (b or {}).get("board_name") == name]
    pes, pbs = [], []
    for c in members:
        s = (stocks or {}).get(c) or {}
        if _n(s.get("per")) and _n(s.get("per")) > 0:
            pes.append(float(s["per"]))
        if _n(s.get("pb")) and _n(s.get("pb")) > 0:
            pbs.append(float(s["pb"]))
    own = (stocks or {}).get(code) or {}
    out = {"status": "ok", "board_name": name,
           "members": len(members),
           "pe_samples": len(pes), "pb_samples": len(pbs),
           "basis": "同板块（东财行业映射）成员当前PE/PB中位数，"
                    "非官方行业分类中位数；负PE剔除"}
    for key, values, own_v in (("pe", pes, _n(own.get("per"))),
                               ("pb", pbs, _n(own.get("pb")))):
        if len(values) < 5:
            out[key] = {"status": "insufficient_data",
                        "samples": len(values)}
            continue
        median = statistics.median(values)
        out[key] = {"status": "ok", "median": round(median, 2),
                    "own": own_v,
                    "deviation_pct": (round((own_v / median - 1) * 100, 1)
                                      if own_v and own_v > 0 else None)}
    return out


def get_valuation(code, symbol, stocks):
    from . import backtest
    errors = []
    try:
        fin_rows = datacenter.financial_history(code, years=6)
    except Exception as exc:  # noqa: BLE001
        fin_rows, errors = [], [f"财务历史: {exc}"[:160]]
    try:
        _, bars, source = backtest.fetch_daily(symbol, count=1250)
    except Exception as exc:  # noqa: BLE001
        bars, source = [], None
        errors.append(f"日K: {exc}"[:160])
    series = percentile_series(bars, fin_rows)
    board_map, meta = datacenter.board_mapping()
    return {"code": code, "symbol": symbol,
            "history": series,
            "industry": industry_median(code, stocks, board_map),
            "board_mapping": meta, "kline_source": source,
            "errors": errors,
            "basis": "PB=原始收盘价/当时已披露每股净资产；"
                     "PE=原始收盘价/TTM每股收益（年报+本期-去年同期）；"
                     "按披露日对齐；近似口径，负PE/缺数据标无数据"}
