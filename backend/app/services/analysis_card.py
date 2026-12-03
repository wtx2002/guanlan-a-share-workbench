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
from . import evidence as evidence_mod
from . import financial as financial_mod
from . import knowledge as kb

CLARIFY_WORDS = ("澄清", "否认", "不实", "未涉及", "无相关")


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
    score = _num(card.get("score"))
    pct = _num(q.get("pct"))
    amount_yi = _num(q.get("amount")) / 1e8
    price, high, low = (_num(q.get("price")), _num(q.get("high")),
                        _num(q.get("low")))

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

    if score >= 65:
        posture = "现在姿态是纳入观察、等右侧确认，没确认之前别抢跑追高"
    elif score >= 50:
        posture = "现在姿态是中性观察，先看着，不急着动手，也不急着否定"
    else:
        posture = "现在姿态是高危回避，先躲开，别想着捡便宜"

    watch = []
    if price > 0:
        watch.append(f"现价{_fmt_price(price)}")
    if high > 0:
        watch.append(f"盯日内高点{_fmt_price(high)}，"
                     "放量站稳才算确认（量价推断）")
    if low > 0:
        watch.append(f"盯日内低点{_fmt_price(low)}，跌破收不回就证伪")
    if high <= 0 and low <= 0:
        watch.append("缺日内高低点数据，不编具体价位，"
                     "只盯放量站稳、跌破收不回这类信号，"
                     "数据补齐再定价位")

    exit_bits = []
    if low > 0:
        exit_bits.append(f"跌破日内低点{_fmt_price(low)}收不回")
    else:
        exit_bits.append("跌破关键位收不回")
    exit_bits.append("或逻辑被证伪")
    if any(label == "传闻未证实" for label in labels):
        exit_bits.append("或传闻被公司澄清")
    exit_text = ("要是" + "、".join(exit_bits)
                 + "，就离场，别向下摊平；单票浮亏到7%-8%硬止损")
    if pct >= 9:
        exit_text += "；高位情绪沸腾时更要想着兑现，别把纸面盈利当落袋"

    if score < 50:
        position = "仓位：先空仓观察、不开新仓，已有仓位触发离场条件就走"
    elif downgrades:
        position = (f"仓位只能轻，{'、'.join(downgrades)}，"
                    "判断降级，别重仓、别加码")
    elif score >= 65:
        position = "仓位也只能轻仓、单票设上限，确认了再谈加不加，不重仓押注"
    else:
        position = "仓位轻仓或空仓观察，不加码"

    return (f"{posture}。盯：{'；'.join(watch)}。"
            f"离场：{exit_text}。{position}。")


def build_card(quote, financial=None, news=None, anomalies=None,
               capital=None, as_of=None, capital_state=None,
               financial_state=None, snapshot_id=None):
    # Shared evidence layer: as-of filter + syndication dedupe +
    # clarification linking, identical rules to the picks board.
    news = evidence_mod.link_clarifications(
        evidence_mod.dedupe_news(evidence_mod.as_of_filter(news or [], as_of)
                       if as_of else (news or [])))
    anomalies = anomalies or []
    evidence = []

    def ev(kind, text):
        evidence.append({"id": f"f{len(evidence) + 1}", "kind": kind,
                         "text": text})
        return evidence[-1]["id"]

    pct = quote.get("pct") or 0
    amount_yi = (quote.get("amount") or 0) / 1e8
    ev("quote", f"{quote.get('name')}({quote.get('code')}) 现价"
                f"{quote.get('price')} 涨跌{pct}% 成交{amount_yi:.2f}亿")

    score = 50.0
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
        if label in ("官方公告", "公司口径", "媒体快讯") \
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
    if any(n["label"] == "传闻未证实" for n in news_section):
        risks.append("存在传闻未证实信息，防公司澄清证伪")
    if any("澄清" in n["label"] for n in news_section):
        risks.append("公司已澄清否认相关传闻，不作利好解读")
    if not risks:
        risks.append("无显著单项风险标记，仍须结合仓位与止损纪律")

    score = round(max(0, min(100, score)), 1)
    verdict = ("纳入观察，右侧趋势跟随待确认" if score >= 65 else
               "中性观察" if score >= 50 else "高危回避区，偏弱不追")
    card = {
        "symbol": quote.get("symbol"), "code": quote.get("code"),
        "name": quote.get("name"), "quote": quote,
        "score": score, "verdict": verdict,
        "sections": {"financial": fin_section, "news": news_section,
                     "anomalies": anom_section, "capital": cap_section},
        "knowledge": {"tags": tags, "related": related},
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
    cite = lambda *ids: "".join(f"[{i}]" for i in ids if i in ev_ids)
    fin_ids = [e["id"] for e in card["evidence"] if e["kind"] == "financial"]
    news_ids = [e["id"] for e in card["evidence"] if e["kind"] == "news"]
    cap_ids = [e["id"] for e in card["evidence"] if e["kind"] == "capital"]
    q = card["quote"]
    pct = q.get("pct") or 0
    amount_yi = (q.get("amount") or 0) / 1e8
    fin = card["sections"]["financial"]

    # 1 辨水情：只有单股量价时明说缺大盘/板块风格全貌。
    style = ("单股强势、成交放大" if pct >= 3 and amount_yi >= 3 else
             "单股偏弱" if pct < 0 else "单股中性")
    dim1 = (f"{card['name']}({card['code']}) 现价{q.get('price')}，"
            f"涨跌{pct}%，成交{amount_yi:.2f}亿，{style}。{cite('f1')}"
            "本卡缺大盘水情与板块风格数据，不以单股强弱冒充大势判断；"
            "政策风向须以成交额等真金白银验证，量价信号为推断，"
            "非真实账户数据。")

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
            + "证伪死穴：" + "；".join(card["risks"][:3]) + "。")

    # 5 落纪律：姿态+确认/证伪信号+仓位风控。
    dim5 = (f"综合分{card['score']}，姿态：{card['verdict']}。"
            "放量站稳日内高点且板块同步走强才算确认；跌破日内低点"
            "或关键位不能收回则逻辑证伪。单票仓位设上限，"
            "执行7%-8%硬止损，不向下摊平，不迎合踏空焦虑追高。")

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
            "score": card["score"], "verdict": card["verdict"],
            "plain_summary": plain_summary,
            "sections": sections, "evidence": card["evidence"],
            "knowledge": card["knowledge"], "risks": card["risks"],
            "disclaimer": "概率与情景判断，非投资建议，不构成买卖指令。"}
