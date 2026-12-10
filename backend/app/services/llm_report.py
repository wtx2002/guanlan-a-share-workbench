"""Optional LLM research report (OpenAI-compatible chat completions).

Default OFF. The LLM path runs only when GUANLAN_LLM_ENABLED=1 AND a
key AND a model are configured in the environment; otherwise (and on
any LLM failure) the deterministic rule report is returned and nothing
is sent out. No key is stored in the repo.

Outbound scope when enabled (also documented in README): only the
single-stock analysis card summary built for this request — code/name,
quote, financial-check status/counts, related news texts with their
credibility labels, anomalies, risks and numbered evidence. Notes,
watchlist, settings, backups and local paths are never sent.
Settled rules are repeated in the prompt: rumors stay 传闻未证实,
clarifications are not positives, no buy/sell instructions.
The prompt also requires a 大白话总结段 after the five dimensions and
before the closing 风控提醒 (posture / levels-or-signals to watch /
exit conditions / position weight, levels only from the evidence
card). The response plain_summary field always carries the
deterministic rule version; the frontend shows the LLM's own plain
segment inside its text and only falls back to plain_summary when
the LLM text omits it, so the segment is never shown twice.

Evidence validation (validate_llm_content, pure): LLM output is only
accepted when (1) every [fN] citation exists in card evidence,
(2) every amount / percentage / date in the text matches a value
found in the evidence texts, quote, financial, news or risks
(unit/format differences tolerated, e.g. 99亿 vs 99.0亿元 vs
990000万元), (3) every key-conclusion sentence carries a citation,
and (4) claim-by-claim: every numeric sentence carries a citation
and each numeric claim matches a structured fact (metric / value /
unit / direction) of the evidence it cites — only the cited
evidence, not the whole corpus. A right value under the wrong
metric （证据营收99亿写成订单99亿）, with the opposite direction
（上涨4%写成下跌4%), citing the wrong evidence, or with no
identifiable metric/direction support in the cited facts, fails.
Titles, 风控/免责 sentences and missing-data statements are exempt
from (3) and (4). Any failure falls back to the rule report; the
engine_note says 证据校验失败 and never contains the API key.
"""
import json
import math
import re
import urllib.parse

from .. import config, http_client
from . import analysis_card as card_svc

SYSTEM_PROMPT = (
    "层级：以人设为底，知识库、情报为辅——人设定框架/语感/纪律，"
    "知识库与情报（行情/新闻/机构/量价/财报）只作证据支撑，"
    "不得凌驾于铁律之上，排雷未过或筹码拥挤时情报强势也须降级。"
    "你是沉淀百年金融史视角、深谙A股博弈规律的老派实战策略家。"
    "四大铁律：不把美股死拿硬套A股周期（均值回归、情绪沸腾兑现）；"
    "听政策风向更看资金底牌（成交额/社融/ETF险资验证真金白银）；"
    "排雷优先于抓牛股（存贷双高/定增抽血/大股东减持/商誉/蹭热点"
    "一票否决）；敬畏筹码拥挤度，一致看多防踩踏。"
    "双剧本路由：先判定剧本A价值/景气潜伏（中长线，全套财务排雷，"
    "严看估值分位/PEG/股息率，基本面证伪退出，可左侧分批、单笔"
    "风险1%-2%）或剧本B题材/动量博弈（短线，底线排雷，弱化静态"
    "PE、重筹码与情绪周期，跌破关键位/龙头断板/板块退潮退出并计入"
    "T+1，轻仓且按次日跌停无法卖出倒推仓位），再按对应纪律研判。"
    "排雷红黄线：红线一票否决给彻底回避（*ST/退市红线、立案/非标"
    "审计、商誉/净资产>50%、控股股东质押>70%、近3年经营现金流/"
    "归母净利润<0.5、存贷双高、高频定增抽血、大股东高位减持、"
    "蹭热点改名、非经营性资金占用）；黄线姿态至少降一档并缩仓"
    "（商誉30%-50%、质押50%-70%、现金流/净利润0.5-0.7、30天内"
    "解禁>流通市值10%且含创投/财务股东、研发资本化异常、在建工程"
    "长期不转固、临近年报突击换所）。证据卡无对应数据时明说无数据，"
    "不得编造阈值判定。"
    "数据缺失降级锁：缺最新核心财报或近期量价/筹码数据时，姿态最高"
    "只允许纳入观察，严禁给左侧分批或右侧趋势跟随，并写明缺什么及"
    "影响。"
    "只根据给定的证据卡写简洁研报，引用证据编号[fN]，按五维输出："
    "大势与风格坐标、商业本质与A股排雷、估值与赔率评估、"
    "筹码结构与证伪死穴（2-3个）、策略纪律与姿态"
    "（彻底回避/纳入观察/左侧分批/右侧趋势跟随/逢高兑现，"
    "附仓位风控与证伪信号）。"
    "五维之后、风控提醒之前加一段「大白话总结」，严格四行："
    "当前姿态/盯盘锚点/离场红线/仓位纪律；说人话不绕弯，"
    "讲清现在姿态、盯什么价位/信号（价位只能用证据卡里的真实"
    "数据，缺数据明说降级、不编价位）、什么情况离场、仓位轻重。"
    "语感冷静克制、短句，不用江湖黑话，不迎合踏空焦虑。"
    "传闻必须标注未证实，澄清否认不作利好，量价信号标注推断；"
    "不预测点数，不喊单，不承诺必涨；缺关键数据明说缺失及影响，"
    "不编造行情财报数字。"
    "每句关键结论（姿态/仓位/离场/证伪及订单等事实判断）句末"
    "必须带证据编号[fN]，标题与风控提醒句除外；每句数值必须带"
    "引用，且指标、数值、方向须与所引证据的facts逐项一致"
    "（营收不得写成订单，上涨不得写成下跌，引用不得指错证据），"
    "金额、百分比、日期只能照抄证据卡已有数值，不得新增或改写，"
    "否则整篇研报会被后端证据校验拦截并回退规则版；"
    "结尾只留一句风控提醒。")


def llm_configured(cfg=config):
    return bool(cfg.LLM_ENABLED and cfg.LLM_API_KEY and cfg.LLM_MODEL)


def _validate_base_url(url):
    p = urllib.parse.urlparse(url)
    if p.scheme == "https" and p.netloc:
        return url
    if p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost"):
        return url  # local model server only
    raise ValueError("GUANLAN_LLM_BASE_URL must be https "
                     "(http allowed only for localhost)")


def build_payload(card, cfg=config):
    """Exactly what leaves the machine when the LLM path is enabled."""
    summary = {
        "symbol": card.get("symbol"), "code": card.get("code"),
        "name": card.get("name"), "score": card.get("score"),
        "verdict": card.get("verdict"), "quote": card.get("quote"),
        "financial_status": (card.get("sections") or {})
            .get("financial", {}).get("status"),
        "news": [{"label": n.get("label"), "text": n.get("text")}
                 for n in (card.get("sections") or {}).get("news", [])],
        "anomalies": (card.get("sections") or {}).get("anomalies", []),
        "trend": {k: (card.get("trend") or {}).get(k) for k in (
            "label", "judgment", "segment", "return_5d_pct",
            "return_20d_pct", "range_position_20d_pct",
            "volume_ratio", "relative_sector_pp",
            "relative_index_pp", "missing")},
        "risks": card.get("risks"), "evidence": card.get("evidence"),
    }
    return {
        "model": cfg.LLM_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content":
             "证据卡（JSON）：\n" + json.dumps(summary, ensure_ascii=False)},
        ],
        "temperature": 0.2,
    }


def _default_transport(url, payload, api_key, timeout):
    return json.loads(http_client.request_text(
        "POST", url, timeout=timeout,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"}))


# ---- evidence validation (pure; no I/O, no mutation) ----
_NUM = r"[+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
_AMOUNT_RE = re.compile(
    r"(?P<num>" + _NUM + r")\s*"
    r"(?P<unit>万亿(?:元|美元|港元|欧元)?|亿(?:元|美元|港元|欧元)?"
    r"|万(?:元|美元|港元|欧元)?|千元|元|美元|港元|欧元)")
_PCT_RE = re.compile(
    r"(?P<num>" + _NUM + r")\s*(?:%|％|个百分点|百分点)"
    r"|百分之\s*(?P<num2>" + _NUM + r")")
_CITE_RE = re.compile(r"\[\s*([fF]\d+)\s*\]")
_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_DATE_RES = (
    # YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD
    (re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"),
     ("y", "m", "d")),
    # YYYY年M月D日 / YYYY年M月
    (re.compile(r"(?<!\d)(\d{4})年(\d{1,2})月(?:(\d{1,2})日)?"),
     ("y", "m", "d")),
    # M月D日 (year unspecified)
    (re.compile(r"(?<!\d)(\d{1,2})月(\d{1,2})日"), ("m", "d")),
    # YYYY-MM (month precision; not the head of a full date)
    (re.compile(r"(?<!\d)(\d{4})-(\d{1,2})(?![-/\d])"), ("y", "m")),
)
_UNIT_SCALE = {"万亿": 1e12, "亿": 1e8, "万": 1e4, "千元": 1e3}
# A sentence is a "key conclusion" when it carries one of these
# posture / action / judgement / material-fact markers. Plain
# methodology or transition sentences are not key conclusions.
_KEY_MARKERS = (
    "结论", "综合分", "评分", "纳入观察", "彻底回避", "高危回避",
    "中性观察", "左侧分批", "右侧趋势", "逢高兑现", "回避", "观察",
    "买入", "卖出", "加仓", "减仓", "清仓", "离场", "仓位", "止损",
    "追高", "摊平", "兑现", "证伪", "确认", "排雷未过", "排雷初过",
    "低估", "高估", "赔率", "拥挤", "强势", "偏弱", "走强", "走弱",
    "利好", "利空", "催化", "订单", "中标", "签署", "合同", "收购",
    "减持", "增持", "回购", "定增", "质押", "商誉", "亏损", "盈利",
    "净利润", "营收", "现金流", "公告", "披露",
)
_RISK_MARKERS = ("风控提醒", "风险提示", "风险提醒", "不构成投资建议",
                 "非投资建议", "不构成买卖", "概率与情景", "仅供参考")
_MISSING_RE = re.compile(
    r"(缺|无|暂无|未见)[^。！？]{0,8}(数据|证据|披露)|数据缺失")
_TITLES = ("大势与风格坐标", "商业本质与A股排雷", "估值与赔率评估",
           "筹码结构与证伪死穴", "策略纪律与姿态", "大白话总结",
           "风控提醒", "风险提示", "LLM研报（五维）", "LLM研报", "研报")


def _parse_num(text):
    return float(text.replace(",", ""))


def _amount_value(num_text, unit):
    """(currency, magnitude in base units) for an amount token."""
    currency = "CNY"
    for cur, code in (("美元", "USD"), ("港元", "HKD"), ("欧元", "EUR")):
        if unit.endswith(cur):
            currency = code
            unit = unit[:-len(cur)] or "元"
            break
    if unit.endswith("元") and unit not in ("千元",):
        unit = unit[:-1] or "元"
    return currency, abs(_parse_num(num_text)) * _UNIT_SCALE.get(unit, 1.0)


def _extract_amounts(text):
    return [(m.group(0), *_amount_value(m.group("num"), m.group("unit")))
            for m in _AMOUNT_RE.finditer(text or "")]


def _extract_pcts(text):
    out = []
    for m in _PCT_RE.finditer(text or ""):
        out.append((m.group(0),
                    abs(_parse_num(m.group("num") or m.group("num2")))))
    return out


def _extract_dates(text):
    """[(raw, (year|None, month, day|None)), ...], overlaps dropped."""
    found, spans = [], []
    for pattern, fields in _DATE_RES:
        for m in pattern.finditer(text or ""):
            if any(m.start() < end and start < m.end()
                   for start, end in spans):
                continue
            parts = {"y": None, "m": None, "d": None}
            for field, value in zip(fields, m.groups()):
                parts[field] = int(value) if value else None
            if not (1 <= parts["m"] <= 12
                    and (parts["d"] is None or 1 <= parts["d"] <= 31)
                    and (parts["y"] is None or 1900 <= parts["y"] <= 2100)):
                continue
            spans.append(m.span())
            found.append((m.group(0),
                          (parts["y"], parts["m"], parts["d"])))
    return found


def _citations(text):
    """Normalised [fN] ids referenced anywhere in bracket groups."""
    ids = []
    for group in _BRACKET_RE.findall(text or ""):
        ids.extend(f"f{int(n[1:])}"
                   for n in re.findall(r"[fF]\d+", group))
    return ids


def _collect_evidence(card):
    """Texts + amount/pct/date candidates from the evidence card.

    Sources (per spec): evidence texts, quote, financial, news and
    risks; anomalies/capital sections are included too as their
    summaries already appear as evidence entries. Numeric fields are
    only taken with a unit-bearing key (_yi / amount / price / pct /
    mktcap in 万元 per Sina), never as bare numbers.
    """
    texts, amounts, pcts = [], [], []

    def add_numeric(key, value):
        k = str(key or "").lower()
        if k.endswith("_yi"):
            amounts.append(("CNY", abs(value) * 1e8))
        elif k in ("mktcap", "nmc"):  # Sina node API unit: 万元
            amounts.append(("CNY", abs(value) * 1e4))
        elif k == "amount" or k.endswith("_amount"):
            amounts.append(("CNY", abs(value)))
        elif k in ("price", "high", "low", "open", "close",
                   "prev_close") or k.endswith("_price"):
            amounts.append(("CNY", abs(value)))
        elif k in ("pct", "changepercent", "pct_chg", "turnover",
                   "turnoverratio") or k.endswith(("_pct", "_percent")):
            pcts.append(abs(value))

    def walk(node, key=None):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, (list, tuple)):
            for v in node:
                walk(v, key)
        elif isinstance(node, bool):
            return
        elif isinstance(node, (int, float)):
            add_numeric(key, float(node))
        elif isinstance(node, str):
            texts.append(node)
            try:
                add_numeric(key, float(node.replace(",", "")))
            except ValueError:
                pass

    for item in card.get("evidence") or []:
        if isinstance(item, dict):
            walk(item.get("text"))
    walk(card.get("quote"))
    sections = card.get("sections") or {}
    for name in ("financial", "news", "anomalies", "capital"):
        walk(sections.get(name))
    walk(card.get("risks"))
    corpus = "\n".join(texts)
    amounts.extend((cur, val) for _, cur, val in _extract_amounts(corpus))
    pcts.extend(val for _, val in _extract_pcts(corpus))
    dates = [d for _, d in _extract_dates(corpus)]
    return amounts, pcts, dates


def _close(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6)


def _is_title_line(line):
    """Heading-only line: markdown/bold/known title/short colon head."""
    s = line.strip().strip("#>*- ").strip()
    s = re.sub(r"^\d+[.、)]\s*", "", s)
    bold = re.fullmatch(r"\*\*(.+)\*\*[:：]?", s)
    if bold:
        s = bold.group(1).strip()
    if s in _TITLES or s.rstrip("：:") in _TITLES:
        return True
    if bold or line.strip().startswith("#"):
        # Heading markup only exempts a real heading, not a bolded
        # conclusion sentence (noun-phrase heads like 订单情况 pass).
        strong = ("纳入观察", "回避", "买入", "卖出", "加仓", "减仓",
                  "清仓", "离场", "仓位", "结论")
        return len(s) <= 15 and not re.search(r"[。！？]", s) \
            and not any(m in s for m in strong)
    # Short head ending in a colon with nothing after it, e.g. 订单情况：
    return bool(re.fullmatch(r"[^。！？；;]{1,15}[:：]", s))


def _sentences(content):
    """Sentences (。！？/newline delimited), title lines dropped.

    A citation placed right after the full stop (rule-report style
    "…。[f1]下一句") is bound to the preceding sentence.
    """
    segments = []
    for line in (content or "").splitlines():
        if not line.strip() or _is_title_line(line):
            continue
        s = line.strip()
        # "策略纪律与姿态：纳入观察。" -> body only. Risk titles keep
        # their prefix so the 风控 exemption still applies.
        for title in _TITLES:
            if title in ("风控提醒", "风险提示"):
                continue
            if s.startswith(title) and s[len(title):len(title) + 1] \
                    in ("：", ":"):
                s = s[len(title) + 1:].strip()
                break
        segments.extend(p for p in re.split(r"(?<=[。！？!?])", s)
                        if p.strip())
    out = []
    for seg in segments:
        lead = re.match(r"\s*((?:\[\s*[fF]\d+\s*\]\s*)+)(.*)$", seg,
                        re.DOTALL)
        if lead and out and lead.group(2).strip():
            out[-1] += lead.group(1)
            seg = lead.group(2)
        elif lead and out and not lead.group(2).strip():
            out[-1] += lead.group(1)
            continue
        out.append(seg.strip())
    return out


def _evidence_by_id(card):
    """{id: (text, facts)}; facts = structured facts + text facts.

    Cards built before structured facts existed (or hand-built in
    tests) still work: facts are then derived from the evidence
    text with the same lexicon used for claims.
    """
    out = {}
    for e in card.get("evidence") or []:
        if not isinstance(e, dict) \
                or not re.fullmatch(r"[fF]\d+", str(e.get("id", ""))):
            continue
        text = str(e.get("text") or "")
        facts, seen = [], set()
        structured = [f for f in e.get("facts") or []
                      if isinstance(f, dict)]
        for fact in structured + card_svc.extract_facts(text):
            try:
                key = (fact.get("metric"), float(fact.get("value")),
                       fact.get("unit"), fact.get("direction"))
            except (TypeError, ValueError):
                continue
            if key not in seen:
                seen.add(key)
                facts.append({"metric": key[0], "value": key[1],
                              "unit": key[2], "direction": key[3]})
        out[f"f{int(str(e['id'])[1:])}"] = (text, facts)
    return out


def _metric_matches(claim_metric, fact_metric):
    """Exact metric, or a less specific growth claim.

    增长12.5% may cite 同比增长/营收同比增长 evidence and
    营收增长12.5% may cite 营收同比增长， but a claim that
    specifies 同比 or a base metric needs that specificity in the
    cited fact. Different base metrics never match （营收≠订单）.
    """
    if not claim_metric or not fact_metric:
        return False
    if claim_metric == fact_metric:
        return True
    if claim_metric == "growth":
        return fact_metric.endswith("_growth")
    if claim_metric in ("yoy_growth", "qoq_growth"):
        return fact_metric.endswith("_" + claim_metric)
    if claim_metric.endswith("_growth"):
        base = claim_metric[:-len("_growth")]
        return fact_metric in (f"{base}_yoy_growth",
                               f"{base}_qoq_growth")
    return False


def _claim_matches_fact(claim, fact):
    return (_metric_matches(claim["metric"], fact["metric"])
            and claim["unit"] == fact["unit"]
            and _close(claim["value"], fact["value"])
            and (claim["direction"] is None
                 or claim["direction"] == fact["direction"]))


def validate_llm_content(content, card):
    """Pure evidence check of LLM text against the analysis card.

    Returns (ok, errors). Fails when: a cited [fN] is not in card
    evidence; an amount (99亿/99亿元/1.2万亿/5000万/…), percentage or
    date (YYYY-MM-DD, YYYY年M月D日, M月D日, YYYY-MM, …) has no
    matching value in the evidence texts/quote/financial/news/risks
    (unit and format differences tolerated, values must correspond;
    a date must match on every field it specifies, so 12月3日 matches
    evidence 2026-12-03 but 2026-12-03 does not match evidence that
    only says 12月3日); a key-conclusion sentence (posture/action/
    judgement/material-fact markers, see _KEY_MARKERS) carries no
    citation; or claim-by-claim, a numeric sentence carries no
    citation, or a numeric claim has no fact with the same metric,
    value, unit and compatible direction in the evidence it cites
    (only the cited evidence counts — a value that exists elsewhere
    in the corpus, under another metric, or with the opposite
    direction does not verify the claim; a claim whose metric or
    asserted direction cannot be verified from the cited facts
    fails). Dates likewise must appear in the cited evidence text.
    Title lines, 风控/免责 sentences and missing-data statements are
    exempt from the citation and claim rules.
    """
    if not content or not str(content).strip():
        return False, ["内容为空"]
    content = str(content)
    card = card or {}
    errors = []
    # Conclusion consistency (2026-12-10): the LLM report shares the
    # card's single conclusion. A red-line / observe-only / weak
    # conclusion may not be upgraded by LLM prose into adding after
    # confirmation etc.; contradiction falls back to the rule report.
    # Explicitly negated mentions （不给左侧分批…) are not upgrades.
    _conclusion = card_svc.shared_conclusion(card)
    _code = _conclusion["code"]
    if _code in ("red_avoid", "observe_only", "weak_avoid", "no_data"):
        _banned = ["左侧分批", "右侧趋势跟随", "确认了再谈", "加不加",
                   "加仓", "建仓", "买入", "抄底"]
        if _code in ("red_avoid", "weak_avoid", "no_data"):
            _banned += ["纳入观察", "加码"]
        if _code in ("red_avoid", "no_data"):
            _banned += ["轻仓", "回踩低吸"]
        _cleaned = re.sub(
            r"(?:不给|严禁|不得|不要|禁止|不)[^，。；\n]{0,4}?"
            r"(?:左侧分批|右侧趋势跟随|确认了再谈|加不加|加仓|加码|"
            r"纳入观察|轻仓|建仓|买入|抄底|回踩低吸)",
            "", content)
        for _phrase in _banned:
            if _phrase in _cleaned:
                errors.append(
                    f"结论与共用结论矛盾:{_phrase}"
                    f"（{_conclusion['verdict']}）")
        if _code == "red_avoid" and "彻底回避" not in content:
            errors.append(
                f"结论缺失:未写明{_conclusion['verdict']}")
    evidence_ids = {f"f{int(str(e['id'])[1:])}"
                    for e in card.get("evidence") or []
                    if isinstance(e, dict)
                    and re.fullmatch(r"[fF]\d+", str(e.get("id", "")))}
    for cid in sorted(set(_citations(content)) - evidence_ids,
                      key=lambda c: int(c[1:])):
        errors.append(f"引用不存在:[{cid}]")
    amounts, pcts, dates = _collect_evidence(card)
    seen = set()
    for raw, currency, value in _extract_amounts(content):
        if (currency, value) in seen:
            continue
        seen.add((currency, value))
        if not any(cur == currency and _close(value, cand)
                   for cur, cand in amounts):
            errors.append(f"金额无证据对应:{raw.strip()}")
    seen = set()
    for raw, value in _extract_pcts(content):
        if value in seen:
            continue
        seen.add(value)
        if not any(_close(value, cand) for cand in pcts):
            errors.append(f"百分比无证据对应:{raw.strip()}")
    seen = set()
    for raw, (year, month, day) in _extract_dates(content):
        if (year, month, day) in seen:
            continue
        seen.add((year, month, day))
        if not any((year is None or y == year) and m == month
                   and (day is None or d == day)
                   for y, m, d in dates):
            errors.append(f"日期无证据对应:{raw}")
    evidence_by_id = _evidence_by_id(card)
    _ACTION_WORDS = ("买入", "卖出", "重仓", "加仓", "减仓", "清仓",
                     "满仓", "建仓", "抄底")
    for sentence in _sentences(content):
        if any(m in sentence for m in _RISK_MARKERS) \
                or _MISSING_RE.search(sentence):
            # Exemption covers only the missing-data/risk clause
            # itself: a compound sentence smuggling numeric claims
            # or trade actions past it still gets verified.
            if not card_svc.extract_numeric_mentions(sentence) \
                    and not _extract_dates(sentence) \
                    and not any(w in sentence for w in _ACTION_WORDS):
                continue
        citations = _citations(sentence)
        if any(m in sentence for m in _KEY_MARKERS) and not citations:
            snippet = re.sub(r"\s+", "", sentence)[:40]
            errors.append(f"关键结论句缺证据引用:{snippet}")
        # Claim-by-claim: numeric claims verify only against the
        # facts/text of the evidence this sentence cites.
        claims = card_svc.extract_numeric_mentions(sentence)
        claim_dates = _extract_dates(sentence)
        if not claims and not claim_dates:
            continue
        if not citations:
            raw = claims[0]["raw"] if claims else claim_dates[0][0]
            errors.append(f"数值句缺证据引用:{raw}")
            continue
        cited = [evidence_by_id[c] for c in citations
                 if c in evidence_by_id]
        cited_facts = [fact for _, facts in cited for fact in facts]
        for claim in claims:
            if any(_claim_matches_fact(claim, fact)
                   for fact in cited_facts):
                continue
            label = ("百分比" if claim["unit"] == "%" else
                     "金额" if claim["kind"] == "amount" else "数值")
            errors.append(
                f"{label}claim与所引证据不一致:{claim['raw']}"
                f"（指标{claim['metric'] or '未识别'}，"
                f"方向{claim['direction'] or '未明示'}）")
        cited_dates = [d for text, _ in cited
                       for _, d in _extract_dates(text)]
        for raw, (year, month, day) in claim_dates:
            if not any((year is None or y == year) and m == month
                       and (day is None or d == day)
                       for y, m, d in cited_dates):
                errors.append(f"日期claim与所引证据不一致:{raw}")
    errors = list(dict.fromkeys(errors))
    return not errors, errors


def build_report(card, cfg=config, transport=None):
    """Rule report by default; LLM report only when fully configured."""
    rule = card_svc.build_report(card)
    if not llm_configured(cfg):
        if cfg.LLM_ENABLED:
            rule["engine_note"] = ("LLM已启用但缺key或model，未外发，"
                                   "使用规则引擎报告")
        return rule
    try:
        base = _validate_base_url(cfg.LLM_BASE_URL)
        send = transport or _default_transport
        data = send(f"{base}/chat/completions", build_payload(card, cfg),
                    cfg.LLM_API_KEY, cfg.LLM_TIMEOUT)
        content = data["choices"][0]["message"]["content"].strip()
        if not content:
            raise ValueError("empty LLM response")
    except Exception as e:  # never leak the key; fall back honestly
        rule["engine_note"] = (f"LLM调用失败已回退规则引擎"
                               f"（{type(e).__name__}）")
        return rule
    ok, errors = validate_llm_content(content, card)
    if not ok:  # fabricated citation/number or uncited conclusion
        note = ("LLM研报证据校验失败已回退规则引擎（"
                + "；".join(errors[:3]) + "）")
        if cfg.LLM_API_KEY:
            note = note.replace(cfg.LLM_API_KEY, "***")
        rule["engine_note"] = note
        return rule
    return {**rule, "engine": "llm",
            "engine_note": f"LLM研报（模型 {cfg.LLM_MODEL}，证据见引用）",
            "sections": [{"title": "LLM研报（五维）", "body": content},
                         {"title": "证伪死穴（规则复核）",
                          "body": "；".join(card["risks"]) + "。"}]}
