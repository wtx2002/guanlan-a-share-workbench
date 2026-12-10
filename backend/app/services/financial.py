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

Canonical wiring (checks == items everywhere): every entry is
{name, label, detail, status, value, kb, report_period} where label
is 健康/关注/异常/无数据, status is ok/warn/bad/missing and value
mirrors label (legacy items used {label: name, value: 健康}). The
payload carries counts + report_period + reportName (+ report) so
the analysis card and the frontend read the same fields.

Period alignment: cash-flow / balance-sheet rows must match the main
table's REPORT_DATE_NAME (or REPORT_DATE). A row from another period
(e.g. 中报现金流 vs 三季报净利) is labelled 无数据 with 口径不一致 —
never 健康 — and summary cash-flow/capex stay None until aligned.
Rows carrying no period field at all (legacy unit samples) are used
as-is; fetched rows always carry REPORT_DATE + REPORT_DATE_NAME.
"""
import json
import threading
import time
import urllib.parse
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
CACHE_MAX_ENTRIES = 128  # 财报组合缓存容量上限，超限淘汰最久未用


def _fetch(report, code, columns, page_size=9):
    q = urllib.parse.urlencode({
        "reportName": report, "columns": columns,
        "filter": f'(SECURITY_CODE="{code}")',
        "pageNumber": 1, "pageSize": page_size,
        "sortColumns": "REPORT_DATE", "sortTypes": -1,
        "source": "WEB", "client": "WEB"})
    from .. import http_client
    data = json.loads(http_client.get_text(
        f"{URL}?{q}", timeout=20, headers=HEADERS))
    return (data.get("result") or {}).get("data") or []


def _n(v):
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _yi(v):
    return round(v / 1e8, 2) if v is not None else None


def _yi_str(v):
    yi = _yi(v)
    return f"{yi}亿" if yi is not None else "无数据"


def _pct_str(v):
    """Signed percent or 无数据; a missing field must never break
    formatting of the whole check list."""
    return f"{v:+.1f}%" if v is not None else "无数据"


STATUS_BY_LABEL = {"健康": "ok", "关注": "warn", "异常": "bad",
                   "无数据": "missing"}
LABEL_BY_STATUS = {v: k for k, v in STATUS_BY_LABEL.items()}


def _check(name, label, detail, kb, report_period=None):
    return {"name": name, "label": label, "detail": detail,
            "status": STATUS_BY_LABEL.get(label, "missing"),
            "value": label, "kb": kb, "report_period": report_period}


def _set_label(check, label):
    check["label"] = label
    check["status"] = STATUS_BY_LABEL.get(label, "missing")
    check["value"] = label
    return check


def normalize_check(item, report_period=None):
    """One canonical entry from new checks or legacy items input.

    Legacy items look like {label: "经营现金流", value: "健康",
    status: "ok"} (label held the check name); new checks look like
    {name, label: 健康, detail, kb}. Both become
    {name, label, detail, status, value, kb, report_period} with
    label/status/value mutually consistent.
    """
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    label = item.get("label")
    value = item.get("value")
    status = item.get("status")
    if not name and label and label not in STATUS_BY_LABEL:
        # Legacy shape: label is the check name, value/status the verdict.
        name = label
        label = value if value in STATUS_BY_LABEL else \
            LABEL_BY_STATUS.get(status)
    if label not in STATUS_BY_LABEL:
        label = value if value in STATUS_BY_LABEL else \
            LABEL_BY_STATUS.get(status, "无数据")
    detail = item.get("detail") or ""
    if not detail and isinstance(value, str) \
            and value not in STATUS_BY_LABEL:
        detail = value
    return {**item,
            "name": name or "财报核查项",
            "label": label,
            "detail": detail,
            "status": STATUS_BY_LABEL[label],
            "value": value if value not in STATUS_BY_LABEL
                     and value is not None else label,
            "kb": item.get("kb") or "",
            "report_period": item.get("report_period")
                             or item.get("reportPeriod")
                             or report_period}


def normalize_checks(items, report_period=None):
    return [c for c in (normalize_check(i, report_period)
                        for i in items or []) if c is not None]


def count_checks(items):
    counts = {"ok": 0, "warn": 0, "bad": 0, "missing": 0}
    for item in normalize_checks(items):
        counts[item["status"]] += 1
    return counts


def _period_name(row):
    return str((row or {}).get("REPORT_DATE_NAME") or "").strip() or None


def _period_date(row):
    raw = str((row or {}).get("REPORT_DATE") or "").strip()
    return raw[:10] or None


def _period_label(row):
    return _period_name(row) or _period_date(row)


def _periods_match(main_row, row):
    """True/False when comparable, None when no shared period field."""
    name_a, name_b = _period_name(main_row), _period_name(row)
    date_a, date_b = _period_date(main_row), _period_date(row)
    if name_a and name_b and name_a == name_b:
        return True
    if date_a and date_b and date_a == date_b:
        return True
    if (name_a and name_b) or (date_a and date_b):
        return False
    return None


def _aligned_row(main_row, rows):
    """(row, state): row aligned to main's report period, if any.

    state: aligned | misaligned | missing. Rows with no period field
    at all are legacy samples and only used when no row carries a
    comparable period; a known other-period row is never substituted.
    """
    rows = [r for r in rows or [] if isinstance(r, dict)]
    if not rows:
        return None, "missing"
    comparable = False
    for row in rows:
        match = _periods_match(main_row, row)
        if match is True:
            return row, "aligned"
        comparable = comparable or match is False
    if comparable:
        return None, "misaligned"
    return rows[0], "aligned"


def _is_prior_year(main_row, row):
    """True/False/None: row is main's same period one year earlier."""
    name_a, name_b = _period_name(main_row), _period_name(row)
    date_a, date_b = _period_date(main_row), _period_date(row)
    if name_a and name_b and len(name_a) > 4 and len(name_b) > 4 \
            and name_a[:4].isdigit() and name_b[:4].isdigit():
        return int(name_b[:4]) == int(name_a[:4]) - 1 \
            and name_b[4:] == name_a[4:]
    if date_a and date_b and len(date_a) == 10 and len(date_b) == 10:
        return date_b[:4].isdigit() and date_a[:4].isdigit() \
            and int(date_b[:4]) == int(date_a[:4]) - 1 \
            and date_b[4:] == date_a[4:]
    return None


_FINANCIAL_NAME_WORDS = ("银行", "证券", "保险", "信托", "期货")


def is_financial_sector(name, quote=None):
    """Bank/broker/insurer detection for rule routing. Uses an
    industry field when the quote carries one, else name keywords
    (no industry feed is wired; stated, not guessed beyond name)."""
    q = quote or {}
    industry = str(q.get("industry") or q.get("sector") or "")
    if any(w in industry for w in ("金融", "银行", "保险", "证券")):
        return True
    return any(w in str(name or "") for w in _FINANCIAL_NAME_WORDS)


def build_checks(main, cash, balance, quote=None, code=None,
                 risk_provider=None):
    """Pure rule layer (unit-testable). Rows newest-first."""
    checks = []
    if not main:
        return checks
    m = main[0]
    financial_sector = is_financial_sector(
        m.get("SECURITY_NAME_ABBR") or (quote or {}).get("name"), quote)
    report_period = _period_label(m)
    rev, rev_yoy = _n(m.get("TOTALOPERATEREVE")), _n(m.get("TOTALOPERATEREVETZ"))
    np_, np_yoy = _n(m.get("PARENTNETPROFIT")), _n(m.get("PARENTNETPROFITTZ"))
    kf, kf_yoy = _n(m.get("KCFJCXSYJLR")), _n(m.get("KCFJCXSYJLRTZ"))

    def growth_label(yoy):
        if yoy is None:
            return "无数据"
        return "健康" if yoy >= 20 else "关注" if yoy >= 0 else "异常"

    checks.append(_check(
        "营收增长", growth_label(rev_yoy),
        f"营收{_yi_str(rev)}，同比{_pct_str(rev_yoy)}"
        if rev_yoy is not None
        else f"营收{_yi_str(rev)}，同比无数据", "fundamental-01"))
    checks.append(_check(
        "扣非净利润", growth_label(kf_yoy),
        (f"扣非{_yi_str(kf)}，同比{_pct_str(kf_yoy)}；"
         f"归母{_yi_str(np_)}（同比{_pct_str(np_yoy)}）"
         + (f"；扣非占归母{kf / np_ * 100:.0f}%"
            if kf is not None and np_ else ""))
        if kf_yoy is not None else "扣非数据无", "fundamental-01"))
    if kf is not None and np_ and np_ > 0 and kf / np_ < 0.7:
        if checks[-1]["label"] == "健康":
            _set_label(checks[-1], "关注")
        checks[-1]["detail"] += "；非经常性损益占比偏高"
    if kf is not None and kf < 0:
        # Loss narrowing can show positive YoY; never label it 健康.
        _set_label(checks[-1], "异常")
        checks[-1]["detail"] += "；扣非仍为负（主业亏损）"

    # Cash flow must be the same report period as the main table;
    # a cross-period row (中报现金流 vs 三季报净利) is 无数据, not 健康.
    cash_row, cash_state = _aligned_row(m, cash)
    cash_period = _period_label(cash[0]) if cash else None
    cash_mismatch = (f"口径不一致：现金流量表报告期{cash_period or '未知'}"
                     f"与主表报告期{report_period or '未知'}不一致，"
                     "不作健康判断")
    c = cash_row or {}
    ocf, capex = _n(c.get("NETCASH_OPERATE")), _n(c.get("CONSTRUCT_LONG_ASSET"))
    if financial_sector:
        # Bank/broker/insurer cash-flow & capex rules are not the
        # industrial ones; label 不适用 instead of 异常.
        checks.append(_check("现金流含金量", "无数据",
                             "金融行业口径不适用，看ROE/PB/净利增速",
                             "fundamental-03"))
        checks.append(_check("资本开支与自由现金流", "无数据",
                             "金融行业口径不适用", "fundamental-03"))
        ocf = capex = None
        cash_state = "financial_na"
    if cash_state == "financial_na":
        pass
    elif cash_state == "misaligned":
        checks.append(_check("现金流含金量", "无数据",
                             cash_mismatch, "fundamental-03"))
    elif ocf is not None and np_:
        ratio = ocf / np_
        label = ("健康" if ratio >= 0.8 else "关注" if ratio >= 0.5
                 else "异常") if np_ > 0 else "关注"
        checks.append(_check(
            "现金流含金量", label,
            f"经营现金流{_yi_str(ocf)} / 归母净利{_yi_str(np_)}"
            f" = {ratio:.2f}"
            "（≥0.8利润有现金支撑）", "fundamental-03"))
    else:
        checks.append(_check("现金流含金量", "无数据",
                             "现金流量表数据缺失", "fundamental-03"))
    if cash_state == "financial_na":
        pass
    elif cash_state == "misaligned":
        checks.append(_check("资本开支与自由现金流", "无数据",
                             cash_mismatch, "fundamental-03"))
    elif ocf is not None and capex is not None:
        fcf = ocf - capex
        label = "健康" if fcf >= 0 else "关注" if capex <= 2 * max(ocf, 0) else "异常"
        checks.append(_check(
            "资本开支与自由现金流", label,
            f"购建长期资产支出{_yi_str(capex)}，粗算自由现金流"
            f"{_yi_str(fcf)}（经营现金流-资本开支）"
            + ("，扩张期投入大于经营现金流" if fcf < 0 else ""),
            "fundamental-03"))
    else:
        checks.append(_check("资本开支与自由现金流", "无数据",
                             "现金流量表数据缺失", "fundamental-03"))

    def trend(key, name, kb, unit="%"):
        if financial_sector and key == "XSMLL":
            checks.append(_check(name, "无数据",
                                 "金融行业无毛利率口径，不适用", kb))
            return
        vals = [(_n(r.get(key)), r.get("REPORT_DATE_NAME"))
                for r in main[:4]]
        vals = [(v, p) for v, p in vals if v is not None]
        if not vals:
            checks.append(_check(name, "无数据", "指标缺失", kb))
            return
        # YoY-aligned: latest vs same period last year, never
        # Q3-vs-annual cross-season comparison.
        latest = _n(m.get(key))
        prior_row = next((r for r in main[1:]
                          if _is_prior_year(m, r) is True), None)
        prior = _n(prior_row.get(key)) if prior_row else None
        series = " → ".join(f"{p}{v:.1f}{unit}"
                             for v, p in reversed(vals))
        if latest is None or prior is None:
            checks.append(_check(
                name, "无数据",
                f"近{len(vals)}期 {series}；去年同期同口径缺失，"
                "不跨季比较", kb))
            return
        diff = latest - prior
        label = "健康" if diff >= 0 else "关注" if diff >= -3 else "异常"
        checks.append(_check(
            name, label,
            f"近{len(vals)}期 {series}；同比{diff:+.1f}个百分点", kb))

    trend("XSMLL", "毛利率趋势", "fundamental-04")
    trend("XSJLL", "净利率趋势", "fundamental-04")

    roe = _n(m.get("ROEJQ"))
    _prior = next((r for r in main[1:]
                   if _is_prior_year(m, r) is True), None)
    roe_prev = _n(_prior.get("ROEJQ")) if _prior else None
    if roe is not None:
        label = ("健康" if roe_prev is None or roe >= roe_prev
                 else "关注" if roe >= roe_prev - 3 else "异常")
        checks.append(_check(
            "ROE（累计口径）", label,
            f"本期{roe:.2f}%"
            + (f"，去年同期{roe_prev:.2f}%" if roe_prev is not None else "")
            + "；季报为累计值不可直接年化", "fundamental-02"))
    else:
        checks.append(_check("ROE（累计口径）", "无数据",
                             "ROE指标缺失", "fundamental-02"))
    zcf = _n(m.get("ZCFZL"))
    if zcf is not None and financial_sector:
        checks.append(_check(
            "资产负债率", "关注",
            f"{zcf:.1f}%（金融行业高负债为经营模式，不按工商企业"
            "70%异常线判定，需同业/PB对比）", "fundamental-01"))
    elif zcf is not None:
        label = "健康" if zcf < 50 else "关注" if zcf <= 70 else "异常"
        checks.append(_check(
            "资产负债率", label,
            f"{zcf:.1f}%（金融/地产行业口径不同，需同业对比）",
            "fundamental-01"))
    else:
        checks.append(_check("资产负债率", "无数据",
                             "资产负债率指标缺失", "fundamental-01"))

    # Balance sheet: current row must match the main report period,
    # and the comparison row must be the same period a year earlier.
    bal_row, bal_state = _aligned_row(m, balance)
    bal_period = _period_label(balance[0]) if balance else None
    b = bal_row or {}
    b_prev, prev_mismatch = {}, None
    if bal_row is not None:
        idx = next(i for i, r in enumerate(balance) if r is bal_row)
        prior = next((r for r in balance
                      if r is not bal_row
                      and _is_prior_year(m, r) is True), None)
        if prior is not None:
            b_prev = prior
        elif idx + 4 < len(balance):
            cand = balance[idx + 4]
            if _is_prior_year(m, cand) is False:
                prev_mismatch = _period_label(cand)
            else:  # no period fields: legacy positional comparison
                b_prev = cand
    for key, name in (("ACCOUNTS_RECE", "应收账款"), ("INVENTORY", "存货")):
        if financial_sector:
            checks.append(_check(f"{name}增速", "无数据",
                                 "金融行业口径不适用", "fundamental-01"))
            continue
        cur, prev = _n(b.get(key)), _n(b_prev.get(key))
        if bal_state == "misaligned":
            checks.append(_check(
                f"{name}增速", "无数据",
                f"口径不一致：资产负债表报告期{bal_period or '未知'}"
                f"与主表报告期{report_period or '未知'}不一致，"
                "不作健康判断", "fundamental-01"))
            continue
        if prev_mismatch is not None:
            checks.append(_check(
                f"{name}增速", "无数据",
                f"口径不一致：资产负债表去年同期报告期{prev_mismatch}"
                f"与主表报告期{report_period or '未知'}不对应，"
                "不作健康判断", "fundamental-01"))
            continue
        if cur is None or not prev or rev_yoy is None:
            checks.append(_check(f"{name}增速", "无数据",
                                 "资产负债表同期数据缺失", "fundamental-01"))
            continue
        g = (cur / prev - 1) * 100
        gap = g - rev_yoy
        label = "健康" if gap <= 10 else "关注" if gap <= 30 else "异常"
        checks.append(_check(
            f"{name}增速", label,
            f"{name}{_yi_str(cur)}，同比{_pct_str(g)}，"
            f"营收同比{_pct_str(rev_yoy)}（差{gap:+.1f}个百分点"
            + ("，增速明显快于营收需警惕回款/积压）" if gap > 10 else "）"),
            "fundamental-01"))

    # ---- 终版人设排雷红黄线（2026-12-04）----
    # 红线=异常（一票否决），黄线=关注（降级缩仓）。只用已接入的
    # F10 字段定量核查；质押/解禁/研发资本化无数据源，明确标
    # 无数据，不编造。字段名经东财 GBALANCE 实测：GOODWILL /
    # TOTAL_PARENT_EQUITY / MONETARYFUNDS / SHORT_LOAN / LONG_LOAN /
    # BOND_PAYABLE / SHORT_BOND_PAYABLE / TOTAL_ASSETS。
    stock_name = str(m.get("SECURITY_NAME_ABBR")
                     or (quote or {}).get("name") or "")
    if "ST" in stock_name.upper():
        checks.append(_check(
            "退市/ST红线", "异常",
            f"{stock_name}带ST标记，触及排雷红线，彻底回避",
            "fundamental-01"))
    equity = _n(b.get("TOTAL_PARENT_EQUITY")) or _n(b.get("TOTAL_EQUITY"))
    if bal_state == "misaligned":
        checks.append(_check(
            "商誉/净资产（红黄线）", "无数据",
            f"口径不一致：资产负债表报告期{bal_period or '未知'}"
            f"与主表报告期{report_period or '未知'}不一致，不作判断",
            "fundamental-01"))
    elif "GOODWILL" in b and equity:
        goodwill = _n(b.get("GOODWILL")) or 0.0
        gw_ratio = goodwill / equity * 100
        gw_label = ("异常" if gw_ratio > 50 else
                    "关注" if gw_ratio >= 30 else "健康")
        checks.append(_check(
            "商誉/净资产（红黄线）", gw_label,
            f"商誉{_yi_str(goodwill)} / 净资产{_yi_str(equity)}"
            f" = {gw_ratio:.1f}%（>50%红线一票否决，30%-50%黄线"
            "降级缩仓）", "fundamental-01"))
    else:
        checks.append(_check(
            "商誉/净资产（红黄线）", "无数据",
            "资产负债表商誉/净资产字段缺失，不编造", "fundamental-01"))
    total_assets = _n(b.get("TOTAL_ASSETS"))
    monetary = _n(b.get("MONETARYFUNDS"))
    debt_parts = [_n(b.get(k)) for k in
                  ("SHORT_LOAN", "LONG_LOAN", "BOND_PAYABLE",
                   "SHORT_BOND_PAYABLE")]
    if (bal_state != "misaligned" and total_assets and monetary is not None
            and any(v is not None for v in debt_parts)):
        interest_debt = sum(v or 0.0 for v in debt_parts)
        debt_ratio = interest_debt / total_assets * 100
        cash_ratio = monetary / total_assets * 100
        suspect = debt_ratio > 40 and cash_ratio > 20
        checks.append(_check(
            "存贷双高（红黄线）", "关注" if suspect else "健康",
            f"货币资金{_yi_str(monetary)}（占总资产{cash_ratio:.1f}%），"
            f"有息负债{_yi_str(interest_debt)}（占总资产"
            f"{debt_ratio:.1f}%）"
            + ("；高现金伴随有息负债率>40%，疑似存贷双高，须核"
               "利息收入收益率，确认异常即红线一票否决"
               if suspect else "；未见高现金+高有息负债并存"),
            "fundamental-01"))
    else:
        checks.append(_check(
            "存贷双高（红黄线）", "无数据",
            "货币资金/有息负债字段缺失或口径不一致，不编造",
            "fundamental-01"))
    # 近3年经营现金流/归母净利润：只取年报期、按年份对齐。
    def _annual(rows, key):
        out = {}
        for r in rows or []:
            name_p = _period_name(r) or ""
            date_p = _period_date(r) or ""
            if name_p.endswith("年报") and name_p[:4].isdigit():
                out[int(name_p[:4])] = _n(r.get(key))
            elif date_p[5:7] == "12" and date_p[:4].isdigit():
                out.setdefault(int(date_p[:4]), _n(r.get(key)))
        return out
    annual_np = _annual(main, "PARENTNETPROFIT")
    annual_ocf = _annual(cash, "NETCASH_OPERATE")
    years = sorted(set(annual_np) & set(annual_ocf), reverse=True)[:3]
    if financial_sector:
        checks.append(_check(
            "近3年现金流覆盖（红黄线）", "无数据",
            "金融行业口径不适用", "fundamental-03"))
    elif len(years) == 3 and all(annual_np[y] is not None
                                 and annual_ocf[y] is not None
                                 for y in years):
        sum_np = sum(annual_np[y] for y in years)
        sum_ocf = sum(annual_ocf[y] for y in years)
        if sum_np > 0:
            cover = sum_ocf / sum_np
            cover_label = ("异常" if cover < 0.5 else
                           "关注" if cover <= 0.7 else "健康")
            checks.append(_check(
                "近3年现金流覆盖（红黄线）", cover_label,
                f"{years[-1]}-{years[0]}年累计经营现金流"
                f"{_yi_str(sum_ocf)} / 归母净利{_yi_str(sum_np)}"
                f" = {cover:.2f}（<0.5红线一票否决，0.5-0.7黄线"
                "降级缩仓；周期极端谷底需单列说明）",
                "fundamental-03"))
        else:
            checks.append(_check(
                "近3年现金流覆盖（红黄线）", "关注",
                f"{years[-1]}-{years[0]}年累计归母净利"
                f"{_yi_str(sum_np)}非正，覆盖率不可算，按黄线降级",
                "fundamental-03"))
    else:
        checks.append(_check(
            "近3年现金流覆盖（红黄线）", "无数据",
            f"年报期对齐数据不足3年（现有{len(years)}年），不编造",
            "fundamental-03"))
    # 质押/解禁走东方财富表（全公司质押比例，非控股股东比例）；
    # 研发资本化仍是可选外部源，无配置标无数据，绝不编造。
    # as_of 历史回放不传 code，避免当前数据穿越回过去。
    from . import risk_factors
    _rf = risk_factors.risk_factor_check(code, provider=risk_provider)
    checks.append(_check(_rf["name"], _rf["label"], _rf["detail"],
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
    return normalize_checks(checks, report_period)


def _with_wiring(result, checks):
    """Attach the unified checks/items/counts/report-name fields."""
    report_period = result.get("report_period") \
        or result.get("reportName") or result.get("report")
    items = normalize_checks(checks, report_period)
    result.update({"checks": items, "items": items,
                   "counts": count_checks(items),
                   "report_period": report_period,
                   "reportName": report_period, "report": report_period})
    return result


def _as_of_date(as_of):
    if as_of is None or as_of == "":
        return None
    text = str(as_of)[:10]
    return text if len(text) == 10 and text[4] == "-" else None


def _visible_rows(rows, as_of_date):
    """Rows disclosed (NOTICE_DATE) on/before the research date.
    Without a notice date a row's historical availability cannot be
    verified, so in as_of mode it is excluded rather than assumed
    visible; no as_of keeps the current-disclosure basis."""
    if as_of_date is None:
        return list(rows or [])
    return [r for r in rows or []
            if str(r.get("NOTICE_DATE") or "")[:10]
            and str(r.get("NOTICE_DATE"))[:10] <= as_of_date]


def get_financial_check(code, quote=None, force=False, as_of=None):
    """Financial check; with as_of, only report versions disclosed
    (NOTICE_DATE) on/before that date enter — a later-disclosed
    report never scores in an earlier replay, and when no disclosed
    version exists this raises instead of substituting current data."""
    code = "".join(ch for ch in str(code) if ch.isdigit())[-6:]
    if len(code) != 6:
        raise ValueError("invalid stock code")
    as_of_date = _as_of_date(as_of)
    cache_key = (code, as_of_date)
    now = time.time()
    with _lock:
        hit = _cache.get(cache_key)
        if hit and not force and now - hit[0] < CACHE_TTL:
            _cache[cache_key] = _cache.pop(cache_key)  # 最近使用
    if hit and not force and now - hit[0] < CACHE_TTL:
        # Deep-copy under no lock afterwards: concurrent callers
        # must not pop each other's _rows (diagnosis race).
        import copy as _copy
        cached = _copy.deepcopy(hit[1])
        rows = cached.pop("_rows", None)
        if rows is not None:
            _with_wiring(cached, build_checks(
                rows.get("main") or [], rows.get("cash") or [],
                rows.get("balance") or [], quote,
                code=code if as_of_date is None else None))
            cached["_rows"] = rows
        else:
            _with_wiring(cached, cached.get("checks")
                         or cached.get("items") or [])
        return {k: v for k, v in cached.items() if k != "_rows"}
    jobs = {
        "main": ("RPT_F10_FINANCE_MAINFINADATA",
                 "SECURITY_NAME_ABBR,REPORT_DATE,REPORT_DATE_NAME,"
                 "NOTICE_DATE,TOTALOPERATEREVE,TOTALOPERATEREVETZ,"
                 "PARENTNETPROFIT,PARENTNETPROFITTZ,KCFJCXSYJLR,"
                 "KCFJCXSYJLRTZ,ROEJQ,XSMLL,XSJLL,ZCFZL,BPS,EPSJB"),
        "cash": ("RPT_F10_FINANCE_GCASHFLOW",
                 "REPORT_DATE,REPORT_DATE_NAME,NOTICE_DATE,"
                 "NETCASH_OPERATE,"
                 "CONSTRUCT_LONG_ASSET,NETCASH_INVEST,NETCASH_FINANCE"),
        "balance": ("RPT_F10_FINANCE_GBALANCE",
                    "REPORT_DATE,REPORT_DATE_NAME,NOTICE_DATE,"
                    "ACCOUNTS_RECE,"
                    "INVENTORY,TOTAL_ASSETS,TOTAL_LIABILITIES,"
                    "GOODWILL,TOTAL_PARENT_EQUITY,TOTAL_EQUITY,"
                    "MONETARYFUNDS,SHORT_LOAN,LONG_LOAN,"
                    "BOND_PAYABLE,SHORT_BOND_PAYABLE"),
    }
    rows, errors = {}, {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        # 16 rows ≈ 4 years of quarters: enough annual periods for
        # the 近3年现金流覆盖 red/yellow-line check.
        futs = {k: ex.submit(_fetch, rep, code, cols, page_size=16)
                for k, (rep, cols) in jobs.items()}
        for k, fut in futs.items():
            try:
                rows[k] = fut.result()
            except Exception as e:  # source failure: label, never fabricate
                rows[k], errors[k] = [], str(e)
    if as_of_date is not None:
        rows = {k: _visible_rows(v, as_of_date)
                for k, v in rows.items()}
    main = rows.get("main") or []
    if not main:
        raise RuntimeError(
            f"financial data unavailable"
            f"{' as of ' + as_of_date if as_of_date else ''}: {errors}")
    m = main[0]
    # Summary cash-flow/capex only when the cash row is period-aligned
    # with the main table; cross-period values stay None, not 健康.
    cash_row, _cash_state = _aligned_row(m, rows.get("cash") or [])
    cash_aligned = cash_row or {}
    result = {
        "code": code,
        "name": m.get("SECURITY_NAME_ABBR"),
        "report_period": _period_label(m),
        "report_date": (m.get("REPORT_DATE") or "")[:10],
        "notice_date": (m.get("NOTICE_DATE") or "")[:10],
        "summary": {
            "revenue_yi": _yi(_n(m.get("TOTALOPERATEREVE"))),
            "revenue_yoy": _n(m.get("TOTALOPERATEREVETZ")),
            "parent_net_profit_yi": _yi(_n(m.get("PARENTNETPROFIT"))),
            "parent_net_profit_yoy": _n(m.get("PARENTNETPROFITTZ")),
            "deducted_net_profit_yi": _yi(_n(m.get("KCFJCXSYJLR"))),
            "deducted_net_profit_yoy": _n(m.get("KCFJCXSYJLRTZ")),
            "operating_cashflow_yi": _yi(
                _n(cash_aligned.get("NETCASH_OPERATE"))),
            "capex_yi": _yi(_n(cash_aligned.get("CONSTRUCT_LONG_ASSET"))),
            "roe": _n(m.get("ROEJQ")), "gross_margin": _n(m.get("XSMLL")),
            "net_margin": _n(m.get("XSJLL")),
            "debt_ratio": _n(m.get("ZCFZL")),
        },
        "checks": build_checks(main, rows.get("cash") or [],
                               rows.get("balance") or [], quote,
                               code=code if as_of_date is None
                               else None),
        "errors": errors,
        "as_of": as_of_date,
        "source": "东方财富财务报表",
        "updated_at": datetime.now(ZoneInfo("Asia/Shanghai"))
        .strftime("%Y-%m-%d %H:%M:%S"),
        "disclaimer": DISCLAIMER,
    }
    _with_wiring(result, result["checks"])
    result["_rows"] = rows
    with _lock:
        _cache.pop(cache_key, None)
        _cache[cache_key] = (now, result)
        while len(_cache) > CACHE_MAX_ENTRIES:
            _cache.pop(next(iter(_cache)))
    return {k: v for k, v in result.items() if k != "_rows"}
