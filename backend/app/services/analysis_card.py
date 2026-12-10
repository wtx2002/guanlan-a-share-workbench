"""Single-stock analysis card + rule-based research report.

Merged concept from the turn21 package (analysis card / research
report), implemented without any external LLM: the report is a
deterministic rule engine over quote + financial check + related
news/anomalies + knowledge-base refs, with numbered evidence
citations (f1..fn). No API key, no outbound call beyond the data
sources this package already uses.

Settled rules preserved: rumors are labelled 传闻未证实 and never
count as positive catalysts; company clarifications denying a rumor
are reported as clarifications, not positives.

Hierarchy (user-given 2026-12-03): 以人设为底，知识库、情报为辅。
人设定框架/语感/纪律，知识库与情报（行情/新闻/机构/量价/财报）
只作证据支撑，不得凌驾于铁律之上。
Persona (analysis-persona.md): 百年金融史视角落地A股的老派实战策略家。四大铁律——不把美股死拿套A股周期（均值
回归、情绪沸腾兑现）、听政策更看资金底牌（成交额/社融/ETF险资
验证）、排雷优先于抓牛股（存贷双高/定增抽血/大股东减持/商誉/
蹭热点一票否决）、敬畏筹码拥挤度。报告按五维输出：大势与风格
坐标→商业本质与A股排雷→估值与赔率评估→筹码结构与证伪死穴→
策略纪律与姿态；语感冷静克制、不用江湖黑话、不迎合FOMO；不预测
点数、不喊单、不承诺必涨，缺数据明说，结尾一句风控提醒。
五维之后、风控提醒之前加「大白话总结」（plain_summary，用户
2026-12-03定）：说人话讲清现在姿态、盯什么价位/信号、什么情况
离场、仓位轻重；价位只用行情里的真实高低点，缺数据明说降级、
不编价位。
"""
import re

from . import evidence as evidence_mod
from . import financial as financial_mod
from . import knowledge as kb

CLARIFY_WORDS = ("澄清", "否认", "不实", "未涉及", "无相关")

# ---- structured evidence facts ----
# Every evidence entry carries facts: [{metric, value, unit,
# direction}]. value is normalised (amounts in base currency units,
# percentages in percentage points, magnitude only); direction is
# "up" / "down" / "flat" / None and carries the sign. The LLM
# validator matches each numeric claim against the facts of the
# evidence it cites, so 营收99亿 cited for 订单99亿, or 上涨4%
# cited for 下跌4%, fails instead of passing on value alone.
_METRIC_ALIASES = {
    "price": ("现价", "股价", "现报", "报价", "价格"),
    "close_price": ("收盘价", "收盘报"),
    "open_price": ("开盘价", "开盘报"),
    "high_price": ("日内高点", "最高价", "高点"),
    "low_price": ("日内低点", "最低价", "低点"),
    "target_price": ("目标价",),
    "stop_loss_price": ("止损价",),
    "return_5d": ("近5日涨跌", "5日涨跌", "近5日涨幅", "5日涨幅",
                  "近五日涨跌"),
    "return_20d": ("近20日涨跌", "20日涨跌", "近20日涨幅",
                   "20日涨幅", "近二十日涨跌"),
    "range_position_20d": ("近20日区间位置", "20日区间位置",
                           "区间位置"),
    "volume_ratio": ("同时间量比", "量比"),
    "intraday_high": ("日内最高价", "盘中高点", "日内高点"),
    "intraday_low": ("日内最低价", "盘中低点", "日内低点"),
    "intraday_fade": ("冲高回落幅度", "距日高回落"),
    "relative_sector": ("相对板块强弱", "相对板块"),
    "relative_index_20d": ("近20日相对大盘强弱", "20日相对大盘"),
    "relative_index": ("相对大盘强弱", "相对大盘", "相对指数强弱"),
    "sector_pct_change": ("板块涨跌幅", "板块涨幅", "板块涨跌"),
    "index_pct_change": ("大盘涨跌幅", "指数涨跌幅", "大盘涨幅",
                         "指数涨幅"),
    "pct_change": ("涨跌幅", "涨幅", "跌幅", "涨跌"),
    "short_move": ("短时涨跌", "短时"),
    "turnover_amount": ("成交额", "成交金额", "成交"),
    "turnover_volume": ("成交量",),
    "revenue": ("营业收入", "主营业务收入", "主营收入", "营收", "收入"),
    "attributable_net_profit": ("归属于上市公司股东的净利润",
                                "归母净利润", "归母净利"),
    "deducted_net_profit": ("扣除非经常性损益后净利润", "扣非净利润",
                            "扣非净利"),
    "net_profit": ("净利润", "净利"),
    "operating_profit": ("营业利润",),
    "profit_total": ("利润总额",),
    "gross_profit": ("毛利",),
    "order": ("订单金额", "订单额", "订单"),
    "contract": ("合同金额", "合同额", "合同"),
    "bid": ("中标金额", "中标额", "中标"),
    "subsidy": ("政府补贴", "补贴金额", "补贴"),
    "market_cap": ("总市值", "市值"),
    "float_market_cap": ("流通市值",),
    "cash_flow": ("经营活动现金流量净额", "经营现金流",
                  "现金流量净额", "现金流"),
    "capex": ("资本开支", "资本支出"),
    "receivables": ("应收账款", "应收"),
    "inventory": ("存货",),
    "goodwill": ("商誉",),
    "pledge": ("质押金额", "质押"),
    "buyback": ("回购金额", "回购"),
    "increase_holding": ("增持金额", "增持"),
    "reduce_holding": ("减持金额", "减持"),
    "placement": ("定向增发", "定增金额", "定增"),
    "fundraising": ("募集资金", "募资"),
    "dividend": ("现金分红", "分红金额", "分红", "股息"),
    "loss": ("亏损金额", "亏损"),
    "net_amount": ("机构净额", "净买入额", "净卖出额", "净额",
                   "净买入", "净卖出"),
    "main_force_net": ("主力净流入", "主力净流出", "主力净额"),
    "gross_margin": ("毛利率",),
    "net_margin": ("净利率",),
    "roe": ("净资产收益率", "ROE"),
    "debt_ratio": ("资产负债率", "负债率"),
    "turnover_rate": ("换手率",),
    "share": ("占比",),
    "position": ("仓位",),
    "pe": ("市盈率", "PE"),
    "pb": ("市净率", "PB"),
    "eps": ("每股收益", "EPS"),
    "book_value_per_share": ("每股净资产",),
    "score": ("综合分", "评分", "得分"),
    "rd_expense": ("研发费用", "研发投入"),
    "total_assets": ("总资产", "资产总额"),
    "total_liabilities": ("总负债",),
    "net_assets": ("净资产", "股东权益"),
}
_RATE_METRICS = frozenset(
    ("gross_margin", "net_margin", "roe", "debt_ratio",
     "turnover_rate", "share", "position", "short_move",
     "return_5d", "return_20d", "range_position_20d",
     "relative_sector", "relative_index", "relative_index_20d",
     "sector_pct_change", "index_pct_change", "intraday_fade"))
_PRICE_METRICS = frozenset(
    ("price", "close_price", "open_price", "high_price", "low_price",
     "target_price", "stop_loss_price", "eps", "book_value_per_share",
     "intraday_high", "intraday_low"))
_DIRECTION_WORDS = (
    ("flat", ("持平", "无变化", "不变")),
    ("up", ("净买入", "净流入", "上涨", "增长", "增加", "上升",
            "攀升", "走高", "提升", "提高", "扩大", "增持", "涨",
            "增", "升")),
    ("down", ("净卖出", "净流出", "下跌", "下降", "减少", "回落",
              "走低", "降低", "缩小", "减持", "亏损", "跌", "降")),
)
_NUM = r"[+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_AMOUNT_RE = re.compile(
    r"(?P<num>" + _NUM + r")\s*"
    r"(?P<unit>万亿(?:元|美元|港元|欧元)?|亿(?:元|美元|港元|欧元)?"
    r"|万(?:元|美元|港元|欧元)?|千元|元|美元|港元|欧元)")
_PCT_RE = re.compile(
    r"(?P<num>" + _NUM + r")\s*(?:%|％|个百分点|百分点)"
    r"|百分之\s*(?P<num2>" + _NUM + r")")
_DATE_SPAN_RE = re.compile(
    r"(?<!\d)(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{4}年\d{1,2}月"
    r"(?:\d{1,2}日)?|\d{1,2}月\d{1,2}日|\d{4}-\d{1,2})(?!\d)")
_BARE_NUM_RE = re.compile(r"(?<![\d.])[+-]?\d+(?:\.\d+)?(?![\d.])")
_UNIT_SCALE = {"万亿": 1e12, "亿": 1e8, "万": 1e4, "千元": 1e3}
_GROWTH_MARKERS = ("同比", "环比", "增长", "下降", "增速", "增幅",
                   "降幅", "增加", "减少", "上涨", "下跌")


def _metric_mentions(text):
    """[(start, end, metric)] non-overlapping, longest alias wins."""
    found = []
    for metric, aliases in _METRIC_ALIASES.items():
        for alias in aliases:
            if alias.isascii():
                pattern = r"(?<![A-Za-z])" + alias + r"(?![A-Za-z])"
            else:
                pattern = re.escape(alias)
            for m in re.finditer(pattern, text or "", re.IGNORECASE):
                found.append((m.start(), m.end(), metric))
    found.sort(key=lambda t: (t[0], -(t[1] - t[0])))
    out, occupied = [], []
    for start, end, metric in found:
        if any(start < e and s < end for s, e in occupied):
            continue
        occupied.append((start, end))
        out.append((start, end, metric))
    return sorted(out)


def _direction(before, after, num_text):
    if num_text.strip().startswith("-"):
        return "down"
    if num_text.strip().startswith("+"):
        return "up"
    # Neutral compounds (涨跌/增减/升降) assert no direction.
    def clean(s):
        return re.sub(r"涨跌幅|涨跌|增减|升降",
                      lambda m: " " * len(m.group(0)), s)
    before, after = clean(before), clean(after)
    best = None  # (distance, direction); nearest word to the number
    for direction, words in _DIRECTION_WORDS:
        for word in words:
            idx = before.rfind(word)
            if idx >= 0:
                dist = len(before) - (idx + len(word))
                if best is None or dist < best[0]:
                    best = (dist, direction)
            idx = after.find(word)
            if idx >= 0 and (best is None or idx + 1 < best[0]):
                best = (idx + 1, direction)
    return best[1] if best else None


def _amount_value(num_text, unit):
    currency = "元"
    for cur in ("美元", "港元", "欧元"):
        if unit.endswith(cur):
            currency = cur
            unit = unit[:-len(cur)] or "元"
            break
    if unit.endswith("元") and unit != "千元":
        unit = unit[:-1] or "元"
    value = abs(float(num_text.replace(",", ""))) \
        * _UNIT_SCALE.get(unit, 1.0)
    return value, currency


def extract_numeric_mentions(text):
    """Numeric mentions with metric/value/unit/direction.

    Amounts and percentages always count; a bare number counts only
    when a known metric sits right before it (现价1500, 涨幅4,
    综合分65), so stock codes, years and counts are ignored.
    Citations [fN] are blanked first. Used both to build evidence
    facts and to extract the claims an LLM sentence makes, so both
    sides are read with the same lexicon.
    """
    text = re.sub(r"\[\s*[fF]\d+\s*\]",
                  lambda m: " " * len(m.group(0)), str(text or ""))
    tokens = []  # (start, end, kind, raw, value, unit, num_text, metric)
    for m in _AMOUNT_RE.finditer(text):
        value, unit = _amount_value(m.group("num"), m.group("unit"))
        tokens.append([m.start(), m.end(), "amount", m.group(0),
                       value, unit, m.group("num"), None])
    for m in _PCT_RE.finditer(text):
        num = m.group("num") or m.group("num2")
        tokens.append([m.start(), m.end(), "pct", m.group(0),
                       abs(float(num.replace(",", ""))), "%", num,
                       None])
    taken = [(t[0], t[1]) for t in tokens] \
        + [m.span() for m in _DATE_SPAN_RE.finditer(text)]
    for m in _BARE_NUM_RE.finditer(text):
        if any(m.start() < e and s < m.end() for s, e in taken):
            continue
        metric = None
        for start, end, cand in _metric_mentions(text[:m.start()]):
            gap = text[end:m.start()]
            if len(gap) <= 10 and re.fullmatch(
                    r"(?:同比|环比|增长|下降|上涨|下跌|增加|减少|"
                    r"为|达|是|约|：|:|=|\s)*", gap):
                if metric is None or end > metric[1]:
                    metric = (start, end, cand)
        if metric is None:
            continue
        cand = metric[2]
        unit = ("元" if cand in _PRICE_METRICS else
                "%" if cand in _RATE_METRICS or cand == "pct_change"
                else "倍" if cand in ("pe", "pb", "volume_ratio") else
                "分" if cand == "score" else None)
        tokens.append([m.start(), m.end(), "bare", m.group(0),
                       abs(float(m.group(0))), unit, m.group(0),
                       cand])
    tokens.sort(key=lambda t: t[0])
    boundaries = [i for i, ch in enumerate(text)
                  if ch in "，；。！？、\n;:"]
    mentions = []
    for idx, (start, end, kind, raw, value, unit, num, bare_metric) \
            in enumerate(tokens):
        clause_start = max([b + 1 for b in boundaries if b < start]
                           or [0])
        clause_end = min([b for b in boundaries if b >= end]
                         or [len(text)])
        prev_end = tokens[idx - 1][1] if idx and \
            tokens[idx - 1][1] > clause_start else clause_start
        next_start = tokens[idx + 1][0] if idx + 1 < len(tokens) \
            and tokens[idx + 1][0] < clause_end else clause_end
        before = text[prev_end:start]
        after = text[end:min(next_start, end + 12)]
        base = bare_metric
        # 营收和净利润分别为99亿和10亿: metrics before 分别 map in
        # order onto the numbers after it.
        clause = text[clause_start:clause_end]
        fenbie = clause.find("分别")
        if fenbie >= 0 and clause_start + fenbie < start:
            metrics = [m for _, _, m in
                       _metric_mentions(clause[:fenbie])]
            order = [t for t in tokens
                     if clause_start + fenbie < t[0] < clause_end]
            pos = [t[0] for t in order].index(start)
            if pos < len(metrics):
                base = metrics[pos]
        if base is None:
            near = _metric_mentions(before)
            if near:
                base = max(near, key=lambda t: (t[1], t[1] - t[0]))[2]
        if base is None:  # 99亿订单: metric right after the number
            near = [t for t in _metric_mentions(after[:8])
                    if t[0] <= 2]
            if near:
                base = near[0][2]
        if base is None:  # 股价上涨4%至1500元: inherit clause metric
            near = _metric_mentions(text[clause_start:start])
            if near:
                base = max(near, key=lambda t: (t[1], t[1] - t[0]))[2]
        direction = _direction(before, after[:8], num)
        context = before + after[:8]
        metric = base
        if kind == "pct" or (kind == "bare" and unit == "%"):
            period = ("_yoy" if "同比" in context else
                      "_qoq" if "环比" in context else "")
            if base in _RATE_METRICS:
                metric = base
            elif base in _PRICE_METRICS and any(
                    w in context for w in
                    ("上涨", "下跌", "涨幅", "跌幅", "涨跌")):
                metric = "pct_change"  # 股价上涨4% is the quote move
            elif base and base != "pct_change" and any(
                    g in context for g in _GROWTH_MARKERS):
                metric = f"{base}{period}_growth"
            elif base == "pct_change" or any(
                    w in context for w in
                    ("上涨", "下跌", "涨幅", "跌幅", "涨跌")):
                metric = "pct_change"
            elif period:
                metric = f"{period[1:]}_growth"
            elif any(g in context for g in _GROWTH_MARKERS):
                metric = "growth"
        mentions.append({"raw": raw.strip(), "kind": kind,
                         "metric": metric, "value": value,
                         "unit": unit, "direction": direction})
    return mentions


def extract_facts(text):
    """Structured facts [{metric, value, unit, direction}] of a text."""
    facts, seen = [], set()
    for m in extract_numeric_mentions(text):
        fact = {k: m[k] for k in ("metric", "value", "unit",
                                  "direction")}
        key = (fact["metric"], fact["value"], fact["unit"],
               fact["direction"])
        if key not in seen:
            seen.add(key)
            facts.append(fact)
    return facts


def _news_label(item):
    label = evidence_mod.classify(item)
    return "澄清否认（不作利好）" if label == "澄清否认" else label


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _fmt_price(value):
    return f"{value:g}"


# ---- shared conclusion (P0 consistency, 2026-12-10) ----
# One conclusion derivation feeds the card verdict, the plain
# summary and the research report, so a high score can never make
# one view say 彻底回避 while another talks about adding after
# confirmation. Score itself is untouched: red lines, missing-data
# / yellow-line caps and breakouts only cap the conclusion.
_RED_LINE_NAMES = ("商誉/净资产（红黄线）", "近3年现金流覆盖（红黄线）",
                   "质押/解禁/研发资本化（红黄线）", "退市/ST红线")


def _is_breakout(trend):
    trend = trend or {}
    return (trend.get("kind") == "volume_breakout"
            or "放量突破" in str(trend.get("label") or ""))


def _derive_conclusion(score, fin_items, fin_status, trend, quote):
    fin_items = [i for i in (fin_items or []) if isinstance(i, dict)]
    red_hit = [i["name"] for i in fin_items
               if i.get("name") in _RED_LINE_NAMES
               and (i.get("status") == "bad"
                    or i.get("label") == "异常")]
    yellow_hit = [i["name"] for i in fin_items
                  if "红黄线" in (i.get("name") or "")
                  and (i.get("status") == "warn"
                       or i.get("label") == "关注")]
    missing_core = []
    if fin_status != "已核查":
        missing_core.append("最新核心财报")
    if (trend or {}).get("status") in ("missing", "insufficient_data"):
        missing_core.append("近期量价/走势数据")
    if not (quote or {}).get("price"):
        missing_core.append("现价")
    if red_hit:
        code = "red_avoid"
        verdict = "彻底回避（排雷红线：" + "、".join(red_hit) + "）"
    elif score >= 65 and missing_core:
        # 降级锁：缺核心财报/量价筹码，姿态最高纳入观察。
        code = "observe_only"
        verdict = ("纳入观察（数据缺失降级锁：缺"
                   + "、".join(missing_core)
                   + "，最高纳入观察，不给左侧分批/右侧趋势跟随）")
    elif score >= 65 and yellow_hit:
        code = "observe_only"
        verdict = ("纳入观察（排雷黄线降级："
                   + "、".join(yellow_hit) + "，降一档并缩仓）")
    elif score >= 65 and _is_breakout(trend):
        # 突破只作观察：不因放量突破升级为趋势跟随/确认后加。
        code = "observe_only"
        verdict = "纳入观察（放量突破只作观察，不追高）"
    elif score >= 65:
        code = "follow_pending"
        verdict = "纳入观察，右侧趋势跟随待确认"
    elif score >= 50:
        code, verdict = "neutral", "中性观察"
    else:
        code, verdict = "weak_avoid", "高危回避区，偏弱不追"
    return {"code": code, "verdict": verdict, "red_hits": red_hit,
            "yellow_hits": yellow_hit, "missing_core": missing_core}


def shared_conclusion(card):
    """The single conclusion every view of a card must present.

    Re-derived from the card's own evidence fields (financial
    checks, trend, quote, score) so a stale or hand-built verdict
    cannot contradict the summary/report; a red-line verdict or a
    downgrade cap already on the card is honoured even when the
    underlying sections are incomplete.
    """
    card = card or {}
    verdict_text = str(card.get("verdict") or "")
    if "insufficient_data" in verdict_text \
            or verdict_text.startswith("无历史行情"):
        return {"code": "no_data", "verdict": verdict_text,
                "red_hits": [], "yellow_hits": [], "missing_core": []}
    sections = card.get("sections") or {}
    fin = sections.get("financial") or {}
    trend = card.get("trend") or sections.get("trend") or {}
    derived = _derive_conclusion(
        _num(card.get("score")), fin.get("items") or fin.get("checks"),
        fin.get("status"), trend, card.get("quote") or {})
    if derived["code"] == "red_avoid":
        return derived
    if verdict_text.startswith("彻底回避"):
        return {**derived, "code": "red_avoid",
                "verdict": verdict_text}
    if derived["code"] == "follow_pending" and (
            "数据缺失降级锁" in verdict_text
            or "排雷黄线降级" in verdict_text):
        return {**derived, "code": "observe_only",
                "verdict": verdict_text}
    return derived


def build_plain_summary(card):
    """大白话操作总结：姿态/盯价位信号/离场/仓位，说人话不绕弯。

    价位只来自行情真实数据（现价/日内高低点），缺失就明说降级、
    不编价位；量价确认标注推断，传闻未证实、澄清不作利好；
    只讲姿态与纪律，不喊单、不承诺收益。
    """
    q = card.get("quote") or {}
    sections = card.get("sections") or {}
    fin = sections.get("financial") or {}
    labels = [n.get("label", "") for n in sections.get("news") or []]
    pct = _num(q.get("pct"))
    amount_yi = _num(q.get("amount")) / 1e8
    price, high, low = (_num(q.get("price")), _num(q.get("high")),
                        _num(q.get("low")))
    conclusion = shared_conclusion(card)
    code, verdict = conclusion["code"], conclusion["verdict"]
    if code in ("red_avoid", "no_data"):
        # 红线/无数据：所有视图只给回避（或无数据）结论与理由，
        # 不给价位、仓位或确认后行动的话术，分数再高也不升级。
        return (f"当前姿态：现在姿态是{verdict}。\n"
                "盯盘锚点：盯：不设盯盘锚点、不给价位。\n"
                "离场红线：离场：已有仓位按回避结论处理，"
                "不向下摊平。\n"
                "仓位纪律：仓位：空仓回避、不开新仓。")

    downgrades = []
    if price <= 0:
        downgrades.append("现价数据缺失")
    if fin.get("status") != "已核查":
        downgrades.append("财报排雷还没做完")
    elif (fin.get("counts") or {}).get("bad", 0) >= 3:
        downgrades.append("财报异常项不少")
    if pct >= 9:
        downgrades.append("涨幅已经很高、情绪偏热")
    if amount_yi < 0.5:
        downgrades.append("成交额偏低或缺失、资金底牌没验证")
    if any(label == "传闻未证实" for label in labels):
        downgrades.append("有传闻未证实")
    if any("澄清" in label for label in labels):
        downgrades.append("公司已澄清否认传闻、不作利好")

    if code == "follow_pending":
        posture = "现在姿态是纳入观察、等右侧确认，没确认之前别抢跑追高"
    elif code == "observe_only":
        posture = f"现在姿态是{verdict}，只观察、不抢跑"
    elif code == "neutral":
        posture = "现在姿态是中性观察，先看着，不急着动手，也不急着否定"
    else:
        posture = "现在姿态是高危回避，先躲开，别想着捡便宜"

    trend = card.get("trend") or (card.get("sections") or {}).get(
        "trend") or {}
    if trend.get("label"):
        posture += f"（走势：{trend['label']}）"
    watch = []
    if price > 0:
        watch.append(f"现价{_fmt_price(price)}")
    range_high = _num(trend.get("range_high_20d"))
    range_low = _num(trend.get("range_low_20d"))
    if range_high > 0 or range_low > 0:
        # 只写有证据的那一沿，缺失的一沿不以0冒充。
        basis_note = ("（前复权口径）"
                      if trend.get("price_basis") == "qfq_adjusted"
                      and trend.get("price_factor") not in (None, 1.0)
                      else "")
        edges = []
        if range_high > 0:
            edges.append(f"近20日区间上沿{_fmt_price(range_high)}")
        if range_low > 0:
            edges.append(f"下沿{_fmt_price(range_low)}")
        watch.append("、".join(edges) + basis_note)
    if high > 0:
        # 突破/观察类结论下站稳只作观察，不作确认后行动依据。
        confirm_note = ("放量站稳才算确认（量价推断）"
                        if code == "follow_pending"
                        else "仅作观察（量价推断）")
        watch.append(f"盯日内高点{_fmt_price(high)}，{confirm_note}")
    if low > 0:
        watch.append(f"盯日内低点{_fmt_price(low)}，跌破收不回就证伪")
    if high <= 0 and low <= 0:
        watch.append("缺日内高低点数据，不编具体价位、"
                     "不设确认位或失效位，数据补齐再定价位")

    exit_bits = []
    if low > 0:
        exit_bits.append(f"跌破日内低点{_fmt_price(low)}收不回")
    exit_bits.append("逻辑被证伪")
    if any(label == "传闻未证实" for label in labels):
        exit_bits.append("传闻被公司澄清")
    exit_text = ("要是" + "、".join(exit_bits)
                 + "，就离场，别向下摊平；单票浮亏到7%-8%硬止损")
    if low <= 0:
        # 没有低点证据就不生成失效位（不写含糊的「关键位」）。
        exit_text += "；缺日内低点数据，不设失效位"
    if pct >= 9:
        exit_text += "；高位情绪沸腾时更要想着兑现，别把纸面盈利当落袋"

    if code == "weak_avoid":
        position = "仓位：先空仓观察、不开新仓，已有仓位触发离场条件就走"
    elif downgrades:
        position = (f"仓位只能轻，{'、'.join(downgrades)}，"
                    "判断降级，别重仓、别加码")
    elif code == "follow_pending":
        position = "仓位也只能轻仓、单票设上限，确认了再谈加不加，不重仓押注"
    elif code == "observe_only":
        position = "仓位也只能轻仓、单票设上限，只观察、不加码，不重仓押注"
    else:
        position = "仓位轻仓或空仓观察，不加码"

    script = card.get("script") or {}
    script_note = (f"（{script['label']}）" if script.get("label") else "")
    # 终版大白话四行：当前姿态/盯盘锚点/离场红线/仓位纪律。
    return (f"当前姿态：{posture}{script_note}。\n"
            f"盯盘锚点：盯：{'；'.join(watch)}。\n"
            f"离场红线：离场：{exit_text}。\n"
            f"仓位纪律：{position}。")


def build_card(quote, financial=None, news=None, anomalies=None,
               capital=None, as_of=None, capital_state=None,
               financial_state=None, snapshot_id=None, trend=None,
               imported_docs=None):
    # Shared evidence layer: as-of filter + syndication dedupe +
    # clarification linking, identical rules to the picks board.
    news = evidence_mod.link_clarifications(
        evidence_mod.dedupe_news(evidence_mod.as_of_filter(news or [], as_of)
                       if as_of else (news or [])))
    anomalies = anomalies or []
    # Historical replay gates: financial versions disclosed after
    # as_of and institution records disclosed after as_of exit the
    # card scoring (labelled missing), never leak from the future.
    _moment = evidence_mod.parse_time(as_of) if as_of else None
    if _moment is not None and financial:
        _notice = str(financial.get("notice_date") or "")[:10]
        if _notice and _notice > _moment.date().isoformat():
            financial, financial_state = None, "missing"
    if _moment is not None and capital:
        _trade = evidence_mod.parse_time(
            str(capital.get("trade_date") or "") + " 18:00:00"
            if capital.get("trade_date") else None)
        if _trade is None or _trade > _moment:
            capital, capital_state = None, "missing"
    evidence = []

    def ev(kind, text, facts=None, citation=None):
        merged, seen = [], set()
        for fact in list(facts or []) + extract_facts(text):
            key = (fact.get("metric"), fact.get("value"),
                   fact.get("unit"), fact.get("direction"))
            if key not in seen:
                seen.add(key)
                merged.append(fact)
        entry = {"id": f"f{len(evidence) + 1}", "kind": kind,
                 "text": text, "facts": merged}
        if citation:
            entry["citation"] = citation
        evidence.append(entry)
        return evidence[-1]["id"]

    pct = quote.get("pct") or 0
    amount_yi = (quote.get("amount") or 0) / 1e8
    # Quote facts are explicit: the text alone has no unit on 现价
    # and no direction word on 涨跌, so price / pct direction /
    # turnover amount are stated structurally for claim checking.
    pct_direction = "up" if pct > 0 else "down" if pct < 0 else "flat"
    quote_facts = [
        {"metric": "pct_change", "value": abs(float(pct)), "unit": "%",
         "direction": pct_direction},
        {"metric": "turnover_amount",
         "value": abs(float(quote.get("amount") or 0)), "unit": "元",
         "direction": None},
    ]
    if quote.get("price") is not None:
        quote_facts.insert(0, {
            "metric": "price", "value": abs(float(quote["price"])),
            "unit": "元", "direction": pct_direction})
    ev("quote", f"{quote.get('name')}({quote.get('code')}) 现价"
                f"{quote.get('price')} 涨跌{pct}% 成交{amount_yi:.2f}亿",
       facts=quote_facts)

    # Trend context (走势对照): structured evidence + score delta.
    # Same +4% day, different structure -> different judgment:
    # volume breakout of the 20-day range scores up, a rebound after
    # consecutive declines is downgraded until it reclaims the range.
    trend_section = trend or {
        "status": "missing", "kind": "insufficient_data",
        "label": "走势数据不足",
        "judgment": "未读取走势对照数据，不以单日涨幅判断趋势",
        "missing": ["走势对照未读取"], "facts": [], "text": ""}
    if trend:
        ev("trend", trend.get("text") or trend.get("label") or "",
           facts=trend.get("facts") or [])
    score = 50.0
    score += float(trend_section.get("score_delta") or 0)
    score += max(-15, min(15, pct * 1.5))
    if amount_yi >= 10:
        score += 5
    elif amount_yi >= 3:
        score += 3
    elif amount_yi < 0.5:
        score -= 5

    # Unified financial wiring: get_financial_check returns checks
    # (== items) + counts + report_period/reportName; legacy payloads
    # carry only items/counts/reportName with {label: name,
    # value: 健康} entries. Both normalize to the same entry shape
    # {name, label, detail, status, value, kb, report_period} and
    # every entry lands in the card (display, score, evidence).
    financial = financial or {}
    raw_checks = financial.get("checks") or []
    raw_items = raw_checks or financial.get("items") or []
    report_period = (financial.get("report_period")
                     or financial.get("reportName")
                     or financial.get("report")
                     or next((i.get("report_period") for i in raw_items
                              if isinstance(i, dict)
                              and i.get("report_period")), None))
    fin_items = financial_mod.normalize_checks(raw_items, report_period)
    if fin_items:
        counts = financial_mod.count_checks(fin_items)
        if not raw_checks and isinstance(financial.get("counts"), dict):
            # Legacy items payload: its counts are authoritative
            # (they may cover more checks than the sample items).
            for key in counts:
                provided = financial["counts"].get(key)
                if isinstance(provided, (int, float)):
                    counts[key] = int(provided)
        fin_section = {"status": "已核查", "state": "ok",
                       "counts": counts,
                       "report": report_period,
                       "reportName": report_period,
                       "report_period": report_period,
                       "items": fin_items, "checks": fin_items}
        if financial.get("summary") is not None:
            fin_section["summary"] = financial["summary"]
        score += (counts.get("ok", 0) * 2 - counts.get("bad", 0) * 3
                  - counts.get("warn", 0))
        bad = [i for i in fin_items if i.get("status") == "bad"]
        ev("financial",
           f"财报核查{report_period or ''}："
           f"健康{counts.get('ok', 0)}/关注{counts.get('warn', 0)}/"
           f"异常{counts.get('bad', 0)}/无数据{counts.get('missing', 0)}"
           + ("；异常项：" + "、".join(
               f"{i['name']}={i['label']}" for i in bad[:4]) if bad else ""))
    else:
        # No entries -> never claim 已核查 with an empty list.
        state = financial_state if financial_state not in (None, "ok") \
            else "missing"
        fin_section = {**evidence_mod.availability(state),
                       "counts": {"ok": 0, "warn": 0, "bad": 0,
                                  "missing": 0},
                       "report": report_period,
                       "reportName": report_period,
                       "report_period": report_period,
                       "items": [], "checks": []}

    news_section = []
    for item in news[:8]:
        label = _news_label(item)
        news_section.append({**item, "label": label})
        ev("news", f"[{label}] {(item.get('text') or '')[:120]}")
        if label in ("官方公告", "公司口径", "利好催化") \
                and (item.get("score") or 0) >= 4:
            score += 2
    # Rumors/clarifications never add score (settled rule).

    anom_section = anomalies[:8]
    for a in anom_section[:4]:
        ev("anomaly", f"异动 {a.get('kind')} 涨跌{a.get('pct')}% "
                      f"短时{a.get('move_pct', a.get('move_pp'))}%")

    cap_section = evidence_mod.availability(capital_state or "missing")
    if capital:
        cap_section = {"status": "已核查", "state": "ok", **capital}
        net = capital.get("institution_net_yi")
        if net is not None:
            score += max(-6, min(6, net * 2))
            ev("capital", f"龙虎榜机构席位净额{net}亿（盘后披露口径）")

    tags, related = kb.tag_event(
        " ".join((n.get("text") or "") for n in news[:5]),
        anomalies[0].get("kind", "") if anomalies else "", limit=4)

    # Imported documents matched from the stock's news keywords:
    # cited as evidence with chapter/page/document+index version so
    # the report can point back to the exact imported passage.
    # Knowledge is auxiliary （人设为底、知识库为辅）: no score effect.
    imported = []
    for doc in (imported_docs or [])[:3]:
        citation = dict(doc.get("citation") or {})
        citation.setdefault("document", doc.get("title"))
        citation.setdefault("doc_version", doc.get("version"))
        citation.setdefault("index_version", doc.get("index_version"))
        chapter = citation.get("chapter") or ""
        page = citation.get("page")
        label = (f"导入文档《{citation.get('document')}》"
                 + (f" {chapter}" if chapter else "")
                 + (f" 第{page}页" if page else "")
                 + f"（文档版本v{citation.get('doc_version')}，"
                   f"索引版本{citation.get('index_version')}）")
        excerpt = (doc.get("core") or doc.get("text") or "")[:160]
        ev("imported_document",
           label + (f"：{excerpt}" if excerpt else ""),
           citation=citation)
        imported.append({**doc, "citation": citation,
                         "citation_label": label})

    risks = []
    if pct >= 9:
        risks.append("接近涨停/高位，情绪沸腾处兑现压力大，"
                     "T+1追高隔夜风险自担")
    if amount_yi < 0.5:
        risks.append("成交额偏低，资金底牌未验证，"
                     "流动性与冲击成本需预留")
    if fin_section["status"] == "已核查" and \
            (fin_section.get("counts") or {}).get("bad", 0) >= 3:
        risks.append("财报核查多项异常，排雷未过，先排雷再谈潜力")
    if fin_section["status"] != "已核查":
        risks.append("缺财报核查数据，排雷未完成，判断降级")
    if trend_section.get("kind") == "rebound_after_decline":
        risks.append("连续下跌后反弹未收复近20日区间中部，"
                     "反弹不等于反转，防二次探底")
    if trend_section.get("kind") == "volume_breakout":
        risks.append("放量突破只作观察，防高开兑现与假突破，"
                     "不以突破作为跟随依据")
    if trend_section.get("kind") == "decline_continuation":
        risks.append("连续下跌后延续下跌，未见回升，防二次探底")
    if trend_section.get("status") in ("missing",
                                       "insufficient_data"):
        risks.append("走势对照数据不足，趋势判断降级")
    if any(n["label"] == "传闻未证实" for n in news_section):
        risks.append("存在传闻未证实信息，防公司澄清证伪")
    if any("澄清" in n["label"] for n in news_section):
        risks.append("公司已澄清否认相关传闻，不作利好解读")
    if not risks:
        risks.append("无显著单项风险标记，仍须结合仓位与止损纪律")

    score = round(max(0, min(100, score)), 1)
    # ---- 终版人设增补（2026-12-04）：双剧本路由 ----
    # 剧本B 题材/动量博弈：当日大涨/接近涨停/有异动或强催化新闻；
    # 否则剧本A 价值/景气潜伏。判定依据明示，不冒充确定性分类。
    has_catalyst = any(
        n["label"] in ("官方公告", "公司口径", "利好催化")
        and (n.get("score") or 0) >= 4 for n in news_section)
    if pct >= 5 or anom_section or has_catalyst:
        script = {"code": "B", "label": "剧本B 题材/动量博弈",
                  "basis": "当日涨幅/异动/催化显示短线资金博弈特征；"
                           "底线排雷，弱化静态PE，重筹码与情绪周期，"
                           "逻辑证伪/板块退潮退出（计入T+1），"
                           "轻仓并按次日跌停无法卖出倒推仓位"}
    else:
        script = {"code": "A", "label": "剧本A 价值/景气潜伏",
                  "basis": "未见短线题材博弈特征；全套财务排雷，"
                           "严看估值分位/PEG/股息率，基本面证伪退出，"
                           "可左侧分批、单笔风险1%-2%"}
    # ---- 红黄线裁决 + 数据缺失降级锁 + 突破只观察 ----
    # 与短摘要/研报共用同一结论推导（shared_conclusion）。
    conclusion = _derive_conclusion(score, fin_items,
                                    fin_section["status"],
                                    trend_section, quote)
    verdict = conclusion["verdict"]
    red_hit, yellow_hit = conclusion["red_hits"], conclusion["yellow_hits"]
    if red_hit:
        risks.insert(0, "排雷红线触发（" + "、".join(red_hit)
                     + "），一票否决，情报强势也不升级")
    if yellow_hit and not red_hit:
        risks.append("排雷黄线：" + "、".join(yellow_hit)
                     + "，姿态降一档并缩仓")
    if conclusion["code"] != "follow_pending":
        # 剧本分类只作背景：其通用行动话术（左侧分批/轻仓等）
        # 不得与回避/只观察结论并列出现在同一张卡上。
        script = {**script,
                  "basis": f"{verdict}；剧本分类只作背景，"
                           "不改变这一结论"}
    card = {
        "symbol": quote.get("symbol"), "code": quote.get("code"),
        "name": quote.get("name"), "quote": quote,
        "score": score, "verdict": verdict, "script": script,
        "sections": {"financial": fin_section, "news": news_section,
                     "anomalies": anom_section, "capital": cap_section,
                     "trend": trend_section,
                     "imported_documents": imported},
        "trend": trend_section,
        "knowledge": {"tags": tags, "related": related,
                      "imported": imported},
        "risks": risks, "evidence": evidence,
        "snapshot_id": snapshot_id,
        "as_of": str(as_of) if as_of else None,
    }
    card["plain_summary"] = build_plain_summary(card)
    return card


def build_report(card):
    """Rule-engine research report, persona five-dimension structure.

    大势与风格坐标→商业本质与A股排雷→估值与赔率评估→筹码结构与
    证伪死穴→策略纪律与姿态→大白话总结，结尾一句风控。
    缺数据明说，不编造。
    """
    ev_ids = [e["id"] for e in card["evidence"]]
    def cite(*ids):
        return "".join(f"[{i}]" for i in ids if i in ev_ids)
    fin_ids = [e["id"] for e in card["evidence"] if e["kind"] == "financial"]
    news_ids = [e["id"] for e in card["evidence"] if e["kind"] == "news"]
    cap_ids = [e["id"] for e in card["evidence"] if e["kind"] == "capital"]
    doc_ids = [e["id"] for e in card["evidence"]
               if e["kind"] == "imported_document"]
    doc_labels = [e.get("citation_label") or ""
                  for e in (card.get("knowledge") or {}).get(
                      "imported") or []]
    q = card["quote"]
    pct = q.get("pct") or 0
    amount_yi = (q.get("amount") or 0) / 1e8
    fin = card["sections"]["financial"]
    # 与个股卡/短摘要共用同一结论；卡上旧结论与证据矛盾时以
    # 共用推导为准，研报不另行升级。
    conclusion = shared_conclusion(card)
    code, verdict = conclusion["code"], conclusion["verdict"]
    high, low = _num(q.get("high")), _num(q.get("low"))
    _contradictory = ("确认了再谈", "加不加", "加仓",
                      "回踩区间上沿不破才算确认", "右侧趋势跟随待确认")
    report_risks = [r for r in (card.get("risks") or [])
                    if code == "follow_pending"
                    or not any(p in str(r) for p in _contradictory)]

    # 1 辨水情：只有单股量价时明说缺大盘/板块风格全貌。
    style = ("单股强势、成交放大" if pct >= 3 and amount_yi >= 3 else
             "单股偏弱" if pct < 0 else "单股中性")
    trend = card.get("trend") or (card.get("sections") or {}).get(
        "trend") or {}
    trend_ids = [e["id"] for e in card["evidence"]
                 if e["kind"] == "trend"]
    if trend.get("text"):
        dim1 = (f"{card['name']}({card['code']}) 现价{q.get('price')}，"
                f"涨跌{pct}%，成交{amount_yi:.2f}亿，{style}。"
                f"{cite('f1')}{trend['text']}{cite(*trend_ids)}"
                f"判断：{trend.get('judgment', '')}。"
                "政策风向须以成交额等真金白银验证，量价信号为推断，"
                "非真实账户数据。")
    else:
        dim1 = (f"{card['name']}({card['code']}) 现价{q.get('price')}，"
                f"涨跌{pct}%，成交{amount_yi:.2f}亿，{style}。{cite('f1')}"
                "走势对照数据缺失，不以单日强弱冒充趋势判断；"
                "政策风向须以成交额等真金白银验证，量价信号为推断，"
                "非真实账户数据。")
    if code == "red_avoid":
        dim1 += "走势强弱不改变回避结论。"
    elif code == "observe_only" and _is_breakout(trend):
        dim1 += "放量突破只作观察。"

    # 2 先排雷：财报核查是排雷主证据，缺失即明说未排雷。
    fin_items = financial_mod.normalize_checks(
        fin.get("items") or fin.get("checks") or [],
        fin.get("report_period") or fin.get("reportName")
        or fin.get("report"))
    if fin["status"] == "已核查" and fin_items:
        counts = fin.get("counts") or financial_mod.count_checks(fin_items)
        bad = [i for i in fin_items if i.get("status") == "bad"]
        report_period = (fin.get("report_period") or fin.get("reportName")
                         or fin.get("report") or "")
        dim2 = (f"财报核查{report_period}：健康"
                f"{counts.get('ok', 0)}/关注{counts.get('warn', 0)}/"
                f"异常{counts.get('bad', 0)}/"
                f"无数据{counts.get('missing', 0)}。{cite(*fin_ids)}"
                + ("异常项：" + "、".join(
                    f"{i['name']}={i['label']}" for i in bad[:4])
                   + "。排雷未过，不谈潜力。" if bad
                   else "未见异常项，排雷初过，仍看现金流与分红融资比。"))
    else:
        dim2 = ("缺财报核查数据，排雷未完成：经营现金流、应收存货、"
                "质押与分红融资比均无证据，判断降级，不编造数字。")

    # 3 定周期与估值：有PE/PB才谈赔率，缺历史分位明说。
    per, pb = q.get("per"), q.get("pb")
    if per or pb:
        dim3 = (f"PE {per if per else '无数据'}、PB "
                f"{pb if pb else '无数据'}。{cite('f1')}"
                "缺历史估值分位与股息率数据，只能看绝对水平，"
                "赔率判断打折；把强周期当永续成长买，是亏光本金的捷径。")
    else:
        dim3 = ("缺PE/PB与历史估值分位数据，估值赔率无从评估，"
                "不以涨幅代替赔率。")

    # 4 察筹码与情绪：拥挤度+证伪死穴（风险清单即死穴）。
    crowd = ("涨幅已高，筹码拥挤、获利盘抛压待释放，防一致看多踩踏"
             if pct >= 9 else
             "成交放大，资金参与度升，仍属量价推断" if amount_yi >= 10
             else "成交未见极端拥挤信号")
    dim4 = (f"{crowd}。{cite('f1', *cap_ids)}"
            + ("相关新闻/公告见证据；传闻标注未证实，澄清否认不作利好。"
               f"{cite(*news_ids[:4])}" if news_ids
               else "暂无关联新闻证据，不把无催化拉升当确定性机会。")
            + (("导入资料引用：" + "；".join(
                f"{label}{cite(eid)}"
                for label, eid in zip(doc_labels, doc_ids) if label)
                + "。知识库为辅，只作框架参照，不替代行情与财报证据。")
               if doc_ids and any(doc_labels) else "")
            + "证伪死穴："
            + ("排雷红线触发，一票否决，情报强势也不升级"
               if code == "red_avoid"
               else "；".join(report_risks[:3])) + "。")

    # 5 落纪律：姿态与个股卡/短摘要同一结论；确认/失效位只在
    # 有日内高低点证据时才写，没有证据不生成回踩区或失效位。
    script = card.get("script") or {}
    if code != "follow_pending" and script:
        script = {**script,
                  "basis": f"{verdict}；剧本分类只作背景，"
                           "不改变这一结论"}
    if code in ("red_avoid", "no_data"):
        dim5 = (f"综合分{card['score']}，姿态：{verdict}。"
                "排雷红线一票否决，情报强势也不升级；"
                "不给仓位与价位建议。")
    else:
        signals = []
        if code == "follow_pending":
            if high > 0:
                signals.append(
                    f"放量站稳日内高点{_fmt_price(high)}"
                    "且板块同步走强才算确认")
            else:
                signals.append("缺日内高点数据，不设确认位")
        elif code == "observe_only":
            signals.append("突破与站稳只作观察，不作为跟随依据")
        if low > 0:
            signals.append(f"跌破日内低点{_fmt_price(low)}"
                           "不能收回则逻辑证伪")
        else:
            signals.append("缺日内低点数据，不设失效位")
        dim5 = (f"综合分{card['score']}，姿态：{verdict}。"
                + (f"{script['label']}：{script['basis']}。"
                   if code == "follow_pending"
                   and script.get("label") and script.get("basis")
                   else f"{script['label']}。"
                   if script.get("label") else "")
                + "；".join(signals) + "。"
                + ("不开新仓，已有仓位触发离场条件就走；"
                   if code == "weak_avoid"
                   else "仓位只能轻、单票设上限，")
                + "执行7%-8%硬止损，不向下摊平，"
                  "不迎合踏空焦虑追高。")

    # 大白话总结：五维之后、风控提醒之前，字段与段落同文。
    plain_summary = build_plain_summary(card)

    sections = [
        {"title": "大势与风格坐标", "body": dim1},
        {"title": "商业本质与A股排雷", "body": dim2},
        {"title": "估值与赔率评估", "body": dim3},
        {"title": "筹码结构与证伪死穴", "body": dim4},
        {"title": "策略纪律与姿态", "body": dim5},
        {"title": "大白话总结", "body": plain_summary},
        {"title": "风控提醒",
         "body": "排雷优先于抓牛股；逻辑证伪就走，"
                 "高位不兑现的盈利只是纸面富贵。"},
    ]
    return {"symbol": card["symbol"], "code": card["code"],
            "name": card["name"], "engine": "rule",
            "engine_note": "规则引擎报告（无外部LLM密钥，不外发数据）",
            "hierarchy": "以人设为底，知识库、情报为辅：人设定框架/"
                         "语感/纪律，知识库与情报只作证据支撑",
            "score": card["score"], "verdict": verdict,
            "script": script or card.get("script"),
            "plain_summary": plain_summary,
            "sections": sections, "evidence": card["evidence"],
            "knowledge": card["knowledge"], "risks": report_risks,
            "disclaimer": "概率与情景判断，非投资建议，不构成买卖指令。"}
