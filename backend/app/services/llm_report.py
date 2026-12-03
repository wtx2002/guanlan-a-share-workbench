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
"""
import json
import urllib.parse
import urllib.request

from .. import config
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
    "只根据给定的证据卡写简洁研报，引用证据编号[fN]，按五维输出："
    "大势与风格坐标、商业本质与A股排雷、估值与赔率评估、"
    "筹码结构与证伪死穴（2-3个）、策略纪律与姿态"
    "（彻底回避/纳入观察/左侧分批/右侧趋势跟随/逢高兑现，"
    "附仓位风控与证伪信号）。"
    "五维之后、风控提醒之前加一段「大白话总结」：说人话不绕弯，"
    "讲清现在姿态、盯什么价位/信号（价位只能用证据卡里的真实"
    "数据，缺数据明说降级、不编价位）、什么情况离场、仓位轻重。"
    "语感冷静克制、短句，不用江湖黑话，不迎合踏空焦虑。"
    "传闻必须标注未证实，澄清否认不作利好，量价信号标注推断；"
    "不预测点数，不喊单，不承诺必涨；缺关键数据明说缺失及影响，"
    "不编造行情财报数字；结尾只留一句风控提醒。")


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
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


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
    return {**rule, "engine": "llm",
            "engine_note": f"LLM研报（模型 {cfg.LLM_MODEL}，证据见引用）",
            "sections": [{"title": "LLM研报（五维）", "body": content},
                         {"title": "证伪死穴（规则复核）",
                          "body": "；".join(card["risks"]) + "。"}]}
