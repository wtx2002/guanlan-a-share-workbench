"""单股财报核查: financial-statement checks for one stock.

Source (verified reachable 2026-12-03, 方正科技600601):
Eastmoney datacenter F10 reports —
- RPT_F10_FINANCE_MAINFINADATA 主要财务指标 (营收/归母/扣非及同比、
  ROE/毛利率/净利率/资产负债率/每股净资产)
- RPT_F10_FINANCE_GCASHFLOW 现金流量表 (经营现金流 NETCASH_OPERATE、
  购建长期资产支出 CONSTRUCT_LONG_ASSET)
- RPT_F10_FINANCE_GBALANCE 资产负债表 (应收账款/存货)
Verified: 600601 2026三季报 扣非11.60亿、经营现金流11.66亿、
资本开支18.88亿, matching the published quarterly report.

Each check returns 健康/关注/异常 with the underlying numbers and a
knowledge-base fundamental entry reference. Missing source data is
labelled 无数据 — never fabricated. Research aid, not advice.
"""
import json
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from zoneinfo import ZoneInfo

DISCLAIMER = ("财报数据来自东方财富F10公开报表接口，报告期为累计口径"
              "（三季报=前三季度）；核查标签为规则判断，非审计结论，"
              "不构成投资建议，不自动下单。")
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                         "AppleWebKit/537.36 Chrome/126 Safari/537.36",
           "Referer": "https://data.eastmoney.com/"}
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_cache = {}
_lock = threading.Lock()
CACHE_TTL = 3600


def _fetch(report, code, columns, page_size=9):
    q = urllib.parse.urlencode({
        "reportName": report, "columns": columns,
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": 1, "pageSize": page_size,
        "sortColumns": "REPORT_DATE", "sortTypes": -1,
        "source": "WEB", "client": "WEB"})
    req = urllib.request.Request(f"{URL}?{q}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    return (data.get("result") or {}).get("data") or []


def _n(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _yi(v):
    return round(v / 1e8, 2) if v is not None else None


def _check(name, label, detail, kb):
    return {"name": name, "label": label, "detail": detail, "kb": kb}


def build_checks(main, cash, balance, quote=None):
    """Pure rule layer (unit-testable). Rows newest-first."""
    checks = []
    if not main:
        return checks
    m = main[0]
    rev, rev_yoy = _n(m.get("TOTALOPERATEREVE")), _n(m.get("TOTALOPERATEREVETZ"))
    np_, np_yoy = _n(m.get("PARENTNETPROFIT")), _n(m.get("PARENTNETPROFITTZ"))
    kf, kf_yoy = _n(m.get("KCFJCXSYJLR")), _n(m.get("KCFJCXSYJLRTZ"))

    def growth_label(yoy):
        if yoy is None:
            return "无数据"
        return "健康" if yoy >= 20 else "关注" if yoy >= 0 else "异常"

    checks.append(_check(
        "营收增长", growth_label(rev_yoy),
        f"营收{_yi(rev)}亿，同比{rev_yoy:+.1f}%" if rev_yoy is not None
        else "营收同比无数据", "fundamental-01"))
    checks.append(_check(
        "扣非净利润", growth_label(kf_yoy),
        (f"扣非{_yi(kf)}亿，同比{kf_yoy:+.1f}%；归母{_yi(np_)}亿"
         f"（同比{np_yoy:+.1f}%）"
         + (f"；扣非占归母{kf / np_ * 100:.0f}%"
            if kf is not None and np_ else ""))
        if kf_yoy is not None else "扣非数据无", "fundamental-01"))
    if kf is not None and np_ and np_ > 0 and kf / np_ < 0.7:
        if checks[-1]["label"] == "健康":
            checks[-1]["label"] = "关注"
        checks[-1]["detail"] += "；非经常性损益占比偏高"
    if kf is not None and kf < 0:
        # Loss narrowing can show positive YoY; never label it 健康.
        checks[-1]["label"] = "异常"
        checks[-1]["detail"] += "；扣非仍为负（主业亏损）"

    c = cash[0] if cash else {}
    ocf, capex = _n(c.get("NETCASH_OPERATE")), _n(c.get("CONSTRUCT_LONG_ASSET"))
    if ocf is not None and np_:
        ratio = ocf / np_
        label = ("健康" if ratio >= 0.8 else "关注" if ratio >= 0.5
                 else "异常") if np_ > 0 else "关注"
        checks.append(_check(
            "现金流含金量", label,
            f"经营现金流{_yi(ocf)}亿 / 归母净利{_yi(np_)}亿 = {ratio:.2f}"
            "（≥0.8利润有现金支撑）", "fundamental-03"))
    else:
        checks.append(_check("现金流含金量", "无数据",
                             "现金流量表数据缺失", "fundamental-03"))
    if ocf is not None and capex is not None:
        fcf = ocf - capex
        label = "健康" if fcf >= 0 else "关注" if capex <= 2 * max(ocf, 0) else "异常"
        checks.append(_check(
            "资本开支与自由现金流", label,
            f"购建长期资产支出{_yi(capex)}亿，粗算自由现金流"
            f"{_yi(fcf)}亿（经营现金流-资本开支）"
            + ("，扩张期投入大于经营现金流" if fcf < 0 else ""),
            "fundamental-03"))

    def trend(key, name, kb, unit="%"):
        vals = [(_n(r.get(key)), r.get("REPORT_DATE_NAME")) for r in main[:4]]
        vals = [(v, p) for v, p in vals if v is not None]
        if not vals:
            checks.append(_check(name, "无数据", "指标缺失", kb))
            return
        latest, oldest = vals[0][0], vals[-1][0]
        diff = latest - oldest
        label = "健康" if diff >= 0 else "关注" if diff >= -3 else "异常"
        series = " → ".join(f"{p}{v:.1f}{unit}" for v, p in reversed(vals))
        checks.append(_check(name, label,
                             f"近{len(vals)}期 {series}", kb))

    trend("XSMLL", "毛利率趋势", "fundamental-04")
    trend("XSJLL", "净利率趋势", "fundamental-04")

    roe = _n(m.get("ROEJQ"))
    roe_prev = _n(main[4].get("ROEJQ")) if len(main) > 4 else None
    if roe is not None:
        label = ("健康" if roe_prev is None or roe >= roe_prev
                 else "关注" if roe >= roe_prev - 3 else "异常")
        checks.append(_check(
            "ROE（累计口径）", label,
            f"本期{roe:.2f}%"
            + (f"，去年同期{roe_prev:.2f}%" if roe_prev is not None else "")
            + "；季报为累计值不可直接年化", "fundamental-02"))
    zcf = _n(m.get("ZCFZL"))
    if zcf is not None:
        label = "健康" if zcf < 50 else "关注" if zcf <= 70 else "异常"
        checks.append(_check(
            "资产负债率", label,
            f"{zcf:.1f}%（金融/地产行业口径不同，需同业对比）",
            "fundamental-01"))

    b = balance[0] if balance else {}
    b_prev = balance[4] if len(balance) > 4 else {}
    for key, name in (("ACCOUNTS_RECE", "应收账款"), ("INVENTORY", "存货")):
        cur, prev = _n(b.get(key)), _n(b_prev.get(key))
        if cur is None or not prev or rev_yoy is None:
            checks.append(_check(f"{name}增速", "无数据",
                                 "资产负债表同期数据缺失", "fundamental-01"))
            continue
        g = (cur / prev - 1) * 100
        gap = g - rev_yoy
        label = "健康" if gap <= 10 else "关注" if gap <= 30 else "异常"
        checks.append(_check(
            f"{name}增速", label,
            f"{name}{_yi(cur)}亿，同比{g:+.1f}%，营收同比{rev_yoy:+.1f}%"
            f"（差{gap:+.1f}个百分点"
            + ("，增速明显快于营收需警惕回款/积压）" if gap > 10 else "）"),
            "fundamental-01"))

    q = quote or {}
    pe, pb = _n(q.get("per")), _n(q.get("pb"))
    if pe is not None or pb is not None:
        peg = pe / kf_yoy if pe and pe > 0 and kf_yoy and kf_yoy > 0 else None
        if pe is not None and pe <= 0:
            label, extra = "异常", "PE为负（亏损或利润为负）"
        elif peg is not None:
            label = "健康" if peg < 1 else "关注" if peg <= 2 else "异常"
            extra = f"PEG≈{peg:.2f}（PE/扣非增速，增速高时PEG易失真）"
        else:
            label, extra = "关注", "扣非增速非正，PEG不可算"
        checks.append(_check(
            "估值PE/PB/PEG", label,
            f"PE {pe if pe is not None else '无'} / PB "
            f"{pb if pb is not None else '无'}；{extra}",
            "fundamental-05"))
    return checks


def get_financial_check(code, quote=None, force=False):
    code = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    if len(code) != 6:
        raise ValueError("invalid stock code")
    now = time.time()
    with _lock:
        hit = _cache.get(code)
    if hit and not force and now - hit[0] < CACHE_TTL:
        cached = hit[1]
        rows = cached.pop("_rows", None)
        if rows is not None:
            cached["checks"] = build_checks(
                rows.get("main") or [], rows.get("cash") or [],
                rows.get("balance") or [], quote)
            cached["_rows"] = rows
        return {k: v for k, v in cached.items() if k != "_rows"}
    jobs = {
        "main": ("RPT_F10_FINANCE_MAINFINADATA",
                 "SECURITY_NAME_ABBR,REPORT_DATE,REPORT_DATE_NAME,"
                 "NOTICE_DATE,TOTALOPERATEREVE,TOTALOPERATEREVETZ,"
                 "PARENTNETPROFIT,PARENTNETPROFITTZ,KCFJCXSYJLR,"
                 "KCFJCXSYJLRTZ,ROEJQ,XSMLL,XSJLL,ZCFZL,BPS,EPSJB"),
        "cash": ("RPT_F10_FINANCE_GCASHFLOW",
                 "REPORT_DATE_NAME,NETCASH_OPERATE,CONSTRUCT_LONG_ASSET,"
                 "NETCASH_INVEST,NETCASH_FINANCE"),
        "balance": ("RPT_F10_FINANCE_GBALANCE",
                    "REPORT_DATE_NAME,ACCOUNTS_RECE,INVENTORY,"
                    "TOTAL_ASSETS,TOTAL_LIABILITIES"),
    }
    rows, errors = {}, {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {k: ex.submit(_fetch, rep, code, cols)
                for k, (rep, cols) in jobs.items()}
        for k, fut in futs.items():
            try:
                rows[k] = fut.result()
            except Exception as e:  # source failure: label, never fabricate
                rows[k], errors[k] = [], str(e)
    main = rows.get("main") or []
    if not main:
        raise RuntimeError(f"financial data unavailable: {errors}")
    m = main[0]
    result = {
        "code": code,
        "name": m.get("SECURITY_NAME_ABBR"),
        "report_period": m.get("REPORT_DATE_NAME"),
        "report_date": (m.get("REPORT_DATE") or "")[:10],
        "notice_date": (m.get("NOTICE_DATE") or "")[:10],
        "summary": {
            "revenue_yi": _yi(_n(m.get("TOTALOPERATEREVE"))),
            "revenue_yoy": _n(m.get("TOTALOPERATEREVETZ")),
            "parent_net_profit_yi": _yi(_n(m.get("PARENTNETPROFIT"))),
            "parent_net_profit_yoy": _n(m.get("PARENTNETPROFITTZ")),
            "deducted_net_profit_yi": _yi(_n(m.get("KCFJCXSYJLR"))),
            "deducted_net_profit_yoy": _n(m.get("KCFJCXSYJLRTZ")),
            "operating_cashflow_yi": _yi(_n((rows.get("cash") or [{}])[0]
                                            .get("NETCASH_OPERATE"))),
            "capex_yi": _yi(_n((rows.get("cash") or [{}])[0]
                               .get("CONSTRUCT_LONG_ASSET"))),
            "roe": _n(m.get("ROEJQ")), "gross_margin": _n(m.get("XSMLL")),
            "net_margin": _n(m.get("XSJLL")),
            "debt_ratio": _n(m.get("ZCFZL")),
        },
        "checks": build_checks(main, rows.get("cash") or [],
                               rows.get("balance") or [], quote),
        "errors": errors,
        "source": "东方财富datacenter F10财务报表",
        "updated_at": datetime.now(ZoneInfo("Asia/Shanghai"))
        .strftime("%Y-%m-%d %H:%M:%S"),
        "disclaimer": DISCLAIMER,
    }
    result["_rows"] = rows
    with _lock:
        _cache[code] = (now, result)
    return {k: v for k, v in result.items() if k != "_rows"}
