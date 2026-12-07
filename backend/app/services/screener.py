"""一句话选股 + 条件选股器.

Chinese natural-language parsing into structured, editable conditions.
Unparsed fragments are returned verbatim (无法解析明示，不编造）.
Financial conditions only judge stocks whose real disclosed summary
was fetched; missing stocks are excluded and counted, and any
candidate-pool truncation is labelled.
"""
import re

# field -> (label, unit, source: quote|financial)
FIELDS = {
    "pct": ("涨跌幅", "%", "quote"),
    "price": ("股价", "元", "quote"),
    "amount": ("成交额", "元", "quote"),
    "turnover": ("换手率", "%", "quote"),
    "mktcap": ("总市值", "元", "quote"),
    "nmc": ("流通市值", "元", "quote"),
    "per": ("市盈率PE", "倍", "quote"),
    "pb": ("市净率PB", "倍", "quote"),
    "roe_pct": ("ROE", "%", "financial"),
    "revenue_growth_pct": ("营收增速", "%", "financial"),
    "net_profit_growth_pct": ("归母净利增速", "%", "financial"),
    "deducted_growth_pct": ("扣非净利增速", "%", "financial"),
    "gross_margin_pct": ("毛利率", "%", "financial"),
    "net_margin_pct": ("净利率", "%", "financial"),
    "debt_ratio_pct": ("资产负债率", "%", "financial"),
}
ALIASES = [
    ("流通市值", "nmc"), ("总市值", "mktcap"), ("市值", "mktcap"),
    ("成交额", "amount"), ("成交量额", "amount"),
    ("换手率", "turnover"), ("换手", "turnover"),
    ("涨跌幅", "pct"), ("涨幅", "pct"), ("跌幅", "pct"),
    ("股价", "price"), ("价格", "price"),
    ("市盈率", "per"), ("PE", "per"), ("pe", "per"),
    ("市净率", "pb"), ("PB", "pb"), ("pb", "pb"),
    ("ROE", "roe_pct"), ("roe", "roe_pct"), ("净资产收益率", "roe_pct"),
    ("营收增速", "revenue_growth_pct"), ("营收增长", "revenue_growth_pct"),
    ("收入增速", "revenue_growth_pct"),
    ("归母净利增速", "net_profit_growth_pct"),
    ("净利润增速", "net_profit_growth_pct"),
    ("净利增速", "net_profit_growth_pct"),
    ("扣非增速", "deducted_growth_pct"),
    ("扣非净利增速", "deducted_growth_pct"),
    ("毛利率", "gross_margin_pct"), ("净利率", "net_margin_pct"),
    ("资产负债率", "debt_ratio_pct"), ("负债率", "debt_ratio_pct"),
]
OPS = [("不低于", ">="), ("不小于", ">="), ("至少", ">="), ("大于等于", ">="),
       ("不高于", "<="), ("不大于", "<="), ("至多", "<="), ("小于等于", "<="),
       ("大于", ">"), ("超过", ">"), ("高于", ">"), ("小于", "<"),
       ("低于", "<"), ("等于", "="), (">=", ">="), ("<=", "<="),
       (">", ">"), ("<", "<"), ("=", "=")]
BOARDS = [("科创板", "star"), ("创业板", "chinext"), ("北交所", "bse"),
          ("主板", "main")]
NUM = r"(-?\d+(?:\.\d+)?)\s*(亿|万|%|元|倍)?"


def _value(num, unit, field):
    v = float(num)
    if unit == "亿":
        v *= 1e8
    elif unit == "万":
        v *= 1e4
    return v


def parse_query(text):
    """Parse Chinese text -> {conditions, unparsed, text}."""
    original = str(text or "").strip()
    work = original
    conditions, spans = [], []

    def claim(start, end, cond):
        spans.append((start, end))
        conditions.append(cond)

    # Negation prefix (不要/排除/非/剔除/不选) inverts the condition:
    # 不要市盈率大于30 must become per<=30, never per>30 with the
    # negation left as an unparsed fragment.
    neg = r"(不要|排除|剔除|不选|非)?\s*"
    invert = {">": "<=", ">=": "<", "<": ">=", "<=": ">",
              "=": "!=", "between": "outside"}
    # 介于 X 和 Y / X-Y 区间 (field first)
    for alias, field in ALIASES:
        pat = re.compile(
            neg + re.escape(alias) + r"\s*(?:介于|在)?\s*" + NUM +
            r"\s*(?:和|到|至|-|~)\s*" + NUM)
        for m in pat.finditer(work):
            if any(m.start() < e and m.end() > s for s, e in spans):
                continue
            lo = _value(m.group(2), m.group(3), field)
            hi = _value(m.group(4), m.group(5) or m.group(3), field)
            op = invert["between"] if m.group(1) else "between"
            claim(m.start(), m.end(), {
                "field": field, "op": op, "value": lo,
                "value2": hi, "raw": m.group(0)})
    # field op value
    op_alt = "|".join(re.escape(o) for o, _ in OPS)
    op_map = dict(OPS)
    for alias, field in ALIASES:
        pat = re.compile(neg + re.escape(alias)
                         + r"\s*(" + op_alt + r")\s*" + NUM)
        for m in pat.finditer(work):
            if any(m.start() < e and m.end() > s for s, e in spans):
                continue
            value = _value(m.group(3), m.group(4), field)
            op = op_map[m.group(2)]
            if alias == "跌幅" and value > 0:
                value, op = -value, {"<": ">", "<=": ">=", ">": "<",
                                     ">=": "<="}.get(op, op)
            if m.group(1):
                op = invert[op]
            claim(m.start(), m.end(), {
                "field": field, "op": op, "value": value,
                "raw": m.group(0)})
    # 市盈率不为负 / PE为正 / 排除亏损股 -> per>0 (explicit, editable)
    for m in re.finditer(
            r"(市盈率|PE|pe)\s*(不为负|为正|是正数)"
            r"|(排除|不要|非)亏损股?", work):
        if any(m.start() < e and m.end() > s for s, e in spans):
            continue
        claim(m.start(), m.end(), {
            "field": "per", "op": ">", "value": 0.0,
            "raw": m.group(0)})
    for m in re.finditer(r"(市净率|PB|pb)\s*(不为负|为正|是正数)", work):
        if any(m.start() < e and m.end() > s for s, e in spans):
            continue
        claim(m.start(), m.end(), {
            "field": "pb", "op": ">", "value": 0.0,
            "raw": m.group(0)})
    # Chained condition without repeating the field:
    # 市盈率不为负且小于20 / PE大于0且小于20 -> inherits the
    # nearest preceding numeric field condition.
    for m in re.finditer(r"(?:且|并且|同时)\s*(" + op_alt + r")\s*"
                         + NUM, work):
        if any(m.start() < e and m.end() > s for s, e in spans):
            continue
        prev = [(e, conditions[i]) for i, (s0, e)
                in enumerate(spans) if e <= m.start()
                and conditions[i]["field"] in FIELDS]
        if not prev:
            continue
        field = max(prev, key=lambda x: x[0])[1]["field"]
        claim(m.start(), m.end(), {
            "field": field, "op": op_map[m.group(1)],
            "value": _value(m.group(2), m.group(3), field),
            "raw": m.group(0)})
    # 板块/行业名称: XX板块 / XX行业 / XX概念
    for m in re.finditer(r"([\u4e00-\u9fa5A-Za-z0-9]{2,12}?)"
                         r"(板块|行业|概念)", work):
        if any(m.start() < e and m.end() > s for s, e in spans):
            continue
        name = m.group(1)
        for prefix in ("找", "筛选", "选", "的", "在"):
            name = name.removeprefix(prefix)
        if name and name not in ("主", "创业", "科创"):
            claim(m.start(), m.end(), {
                "field": "sector", "op": "in", "value": name,
                "raw": m.group(0)})
    for label, board in BOARDS:
        idx = work.find(label)
        if idx >= 0 and not any(idx < e and idx + len(label) > s
                                for s, e in spans):
            claim(idx, idx + len(label), {
                "field": "board", "op": "=", "value": board,
                "raw": label})
    for phrase, field in (("排除ST", "exclude_st"), ("非ST", "exclude_st"),
                          ("不要ST", "exclude_st"),
                          ("排除涨停", "exclude_limit_up"),
                          ("不要涨停", "exclude_limit_up"),
                          ("非涨停", "exclude_limit_up"),
                          ("涨停", "only_limit_up")):
        idx = work.find(phrase)
        if idx >= 0 and not any(idx < e and idx + len(phrase) > s
                                for s, e in spans):
            claim(idx, idx + len(phrase), {
                "field": field, "op": "=", "value": True, "raw": phrase})
    # Unparsed fragments: remove claimed spans + filler words.
    chars = list(work)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    rest = "".join(chars)
    for filler in ("帮我", "请", "筛选", "选股", "找出", "找", "选", "的",
                   "股票", "个股", "且", "并且", "同时", "和", "与", "，",
                   ",", "。", "、", " ", "的股"):
        rest = rest.replace(filler, " ")
    unparsed = [frag for frag in re.split(r"\s+", rest.strip()) if frag]
    for cond in conditions:
        field = cond["field"]
        cond["label"] = FIELDS.get(field, ({
            "sector": "板块", "board": "上市板块",
            "exclude_st": "排除ST", "exclude_limit_up": "排除涨停",
            "only_limit_up": "只看涨停"}.get(field, field), "", ""))[0]
        cond["unit"] = FIELDS.get(field, ("", "", ""))[1]
        cond["source"] = FIELDS.get(field, ("", "", "quote"))[2]
    return {"text": original, "conditions": conditions,
            "unparsed": unparsed,
            "note": ("无法解析片段已明示，未编造条件" if unparsed
                     else "全部片段已解析")}


def board_of(code):
    code = str(code or "")
    if code.startswith(("688", "689")):
        return "star"
    if code.startswith(("300", "301")):
        return "chinext"
    if code.startswith(("4", "8", "920")):
        return "bse"
    return "main"


def _compare(actual, op, value, value2=None):
    if actual is None:
        return None
    if op == ">":
        return actual > value
    if op == ">=":
        return actual >= value
    if op == "<":
        return actual < value
    if op == "<=":
        return actual <= value
    if op == "=":
        return actual == value
    if op == "!=":
        return actual != value
    if op == "between":
        return value <= actual <= value2
    if op == "outside":
        return actual < value or actual > value2
    return None


def _targets_non_positive(cond):
    """True when the condition explicitly asks for <=0 values."""
    op, value = cond.get("op"), cond.get("value")
    try:
        value = float(value)
    except (TypeError, ValueError):
        return False
    if op in ("<", "<=", "="):
        return value <= 0
    if op in (">", ">="):
        return value < 0
    if op == "between":
        return float(cond.get("value2") or 0) <= 0 or value < 0
    if op == "outside":
        return value < 0
    return False


def run_screen(stocks, conditions, financial=None, sector_codes=None,
               sector_note=None, limit=100):
    """Pure screening. stocks: list of quote rows (mktcap/nmc in 万元
    as in snapshot; converted to 元 here). financial: code->summary.
    sector_codes: set for sector condition or None if unavailable."""
    financial = financial or {}
    conditions = conditions or []
    needs_financial = any(c.get("source") == "financial"
                          or c.get("field") in FIELDS
                          and FIELDS[c["field"]][2] == "financial"
                          for c in conditions)
    sector_cond = next((c for c in conditions
                        if c.get("field") == "sector"), None)
    degraded = []
    if sector_cond and sector_codes is None:
        degraded.append(sector_note or
                        f"板块「{sector_cond.get('value')}」成分股无数据，"
                        "该条件未生效（降级明示）")
    matched, missing_financial, missing_quote = [], 0, 0
    invalid_valuation = 0
    for s in stocks or []:
        code = str(s.get("code") or "")
        values = {}
        ok = True
        for cond in conditions:
            field, op = cond.get("field"), cond.get("op")
            if field == "sector":
                if sector_codes is not None and code not in sector_codes:
                    ok = False
                    break
                values[field] = sector_cond.get("value")
                continue
            if field == "board":
                if board_of(code) != cond.get("value"):
                    ok = False
                    break
                values[field] = cond.get("value")
                continue
            if field == "exclude_st":
                if "ST" in str(s.get("name") or "").upper():
                    ok = False
                    break
                continue
            if field in ("exclude_limit_up", "only_limit_up"):
                from .anomaly import is_limit_up
                up = is_limit_up(s)
                if (field == "exclude_limit_up") == up:
                    ok = False
                    break
                continue
            if field not in FIELDS:
                degraded.append(f"未知字段{field}未生效")
                continue
            if FIELDS[field][2] == "financial":
                summary = financial.get(code)
                actual = (summary or {}).get(field)
                if actual is None:
                    missing_financial += 1
                    ok = False
                    break
            else:
                actual = s.get(field)
                if actual is not None and field in ("mktcap", "nmc"):
                    actual = float(actual) * 1e4  # 万元 -> 元
                if actual is None:
                    missing_quote += 1
                    ok = False
                    break
            values[field] = actual
            if field in ("per", "pb") and float(actual) <= 0 \
                    and not _targets_non_positive(cond):
                # Negative PE/PB is not "cheap": 亏损/负净资产 must
                # not pass a per<20 screen. Explicitly targeting
                # non-positive values (per<0) still works.
                invalid_valuation += 1
                ok = False
                break
            if not _compare(float(actual), op, float(cond["value"]),
                            cond.get("value2")):
                ok = False
                break
        if ok:
            matched.append({
                "code": code, "symbol": s.get("symbol"),
                "name": s.get("name"), "price": s.get("price"),
                "pct": s.get("pct"), "amount": s.get("amount"),
                "turnover": s.get("turnover"), "per": s.get("per"),
                "pb": s.get("pb"),
                "mktcap_yi": (round(float(s["mktcap"]) / 1e4, 1)
                              if s.get("mktcap") else None),
                "values": values,
                "financial_report": (financial.get(code) or {}).get(
                    "report_name")})
    matched.sort(key=lambda r: -(r.get("amount") or 0))
    return {
        "matched_count": len(matched),
        "results": matched[:max(1, min(int(limit), 500))],
        "truncated": len(matched) > limit,
        "universe_count": len(stocks or []),
        "missing_financial_excluded": missing_financial,
        "missing_quote_excluded": missing_quote,
        "invalid_valuation_excluded": invalid_valuation,
        "needs_financial": needs_financial,
        "degraded": sorted(set(degraded)),
        "basis": "行情条件用当前快照（市值万元转元）；财务条件只判定"
                 "已取到真实披露摘要的股票，缺失排除并计数；"
                 "负市盈率/负市净率不算低估，排除并计数（显式筛负值除外）；"
                 "板块条件用成分股/行业映射成员关系",
    }
