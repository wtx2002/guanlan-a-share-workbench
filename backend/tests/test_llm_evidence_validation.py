"""LLM report evidence validation: fabricated citations/numbers and
uncited key conclusions must fall back to the rule report.

Fixed samples, fake transport, no network. LLM stays default-off /
no-key rule-only (also covered in test_contracts.py).
"""
import copy
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app.services import analysis_card, llm_report
from app.services.llm_report import validate_llm_content

QUOTE = {"symbol": "sh600519", "code": "600519", "name": "贵州茅台",
         "price": 1500.0, "pct": 1.25, "amount": 3.2e9}
# f1 = quote evidence, f2 = this news evidence.
NEWS = [{"text": "公司公告订单金额99.0亿元，同比增长12.5%，"
                 "补贴5000万元，市值1.2万亿元，日期2026-12-03",
         "credibility": "official", "score": 9, "stocks": []}]


def _card():
    card = analysis_card.build_card(QUOTE, news=copy.deepcopy(NEWS))
    assert [e["id"] for e in card["evidence"]] == ["f1", "f2"]
    return card


def _cfg(**kw):
    base = dict(LLM_ENABLED=False, LLM_API_KEY="", LLM_MODEL="",
                LLM_BASE_URL="https://api.openai.com/v1", LLM_TIMEOUT=5)
    base.update(kw)
    return types.SimpleNamespace(**base)


def _llm_cfg():
    return _cfg(LLM_ENABLED=True, LLM_API_KEY="test-key",
                LLM_MODEL="test-model")


def _transport(content):
    return lambda *a: {"choices": [{"message": {"content": content}}]}


# ---- the required simulation: invented 99亿 order + [f999] ----
def test_invented_99yi_order_with_f999_is_blocked():
    # Card without the order in evidence: both checks must fire.
    card = analysis_card.build_card(QUOTE)
    ok, errors = validate_llm_content(
        "公司获得99亿订单，姿态纳入观察[f999]。", card)
    assert not ok
    assert any("f999" in e for e in errors)
    assert any("99亿" in e for e in errors)


def test_f999_blocked_even_when_amount_exists_in_evidence():
    ok, errors = validate_llm_content(
        "公司订单金额99亿，姿态纳入观察[f999]。", _card())
    assert not ok and any("引用不存在" in e for e in errors)


def test_validation_failure_falls_back_to_rule_without_key_leak():
    r = llm_report.build_report(
        _card(), cfg=_llm_cfg(),
        transport=_transport("公司获得99亿订单，姿态纳入观察[f999]。"))
    assert r["engine"] == "rule"
    assert "证据校验失败" in r["engine_note"]
    assert "f999" in r["engine_note"]
    assert "test-key" not in json.dumps(r, ensure_ascii=False)
    assert all("f999" not in s["body"] for s in r["sections"])


# ---- legal citation + evidence amount passes ----
def test_legal_citation_and_evidence_amount_passes():
    content = ("大势与风格坐标\n"
               "公司订单金额99亿，同比增长12.50%，公告日期2026-12-03，"
               "姿态纳入观察[f2]。\n"
               "风控提醒：逻辑证伪就走，高位不兑现只是纸面富贵。")
    ok, errors = validate_llm_content(content, _card())
    assert ok, errors
    r = llm_report.build_report(_card(), cfg=_llm_cfg(),
                                transport=_transport(content))
    assert r["engine"] == "llm"
    assert r["sections"][0]["body"] == content


def test_amount_unit_and_format_tolerance():
    card = _card()
    # 99亿 vs evidence 99.0亿元; 0.5亿 vs 5000万元;
    # 12000亿 vs 1.2万亿元; 成交32亿 from quote.amount; 现价1500元.
    for text in ("订单金额99亿元[f2]。", "补贴0.5亿[f2]。",
                 "市值12000亿[f2]。", "成交32亿，姿态纳入观察[f1]。",
                 "现价1500元，姿态纳入观察[f1]。"):
        ok, errors = validate_llm_content(text, card)
        assert ok, (text, errors)


def test_invented_amount_pct_date_blocked_despite_valid_citation():
    card = _card()
    for text, needle in (
            ("订单金额88亿，姿态纳入观察[f2]。", "金额"),
            ("同比增长99.9%，姿态纳入观察[f2]。", "百分比"),
            ("公告日期2026-12-04，姿态纳入观察[f2]。", "日期"),
            ("公告日期12月4日，姿态纳入观察[f2]。", "日期")):
        ok, errors = validate_llm_content(text, card)
        assert not ok and any(needle in e for e in errors), text


def test_pct_and_date_formats_from_quote_and_news():
    card = _card()
    # Quote pct 1.25; news date 2026-12-03 cited as 12月3日 /
    # 2026年12月3日 (subset fields match).
    for text in ("涨跌1.25%，姿态纳入观察[f1]。",
                 "12月3日公告订单，姿态纳入观察[f2]。",
                 "2026年12月3日公告订单，姿态纳入观察[f2]。"):
        ok, errors = validate_llm_content(text, card)
        assert ok, (text, errors)


def test_date_year_not_invented_from_month_day_evidence():
    card = _card()
    card["sections"]["news"][0]["text"] = "12月3日公告订单金额99.0亿元"
    card["evidence"][1]["text"] = "[官方公告] 12月3日公告订单金额99.0亿元"
    ok, _ = validate_llm_content("12月3日公告订单[f2]。", card)
    assert ok
    ok, errors = validate_llm_content(
        "2026-12-03公告订单[f2]。", card)
    assert not ok and any("日期" in e for e in errors)


# ---- key-conclusion citation binding ----
def test_uncited_key_conclusion_fails_cited_passes():
    card = _card()
    ok, errors = validate_llm_content("结论：纳入观察，仓位只能轻。", card)
    assert not ok and any("关键结论句缺证据引用" in e for e in errors)
    ok, errors = validate_llm_content(
        "结论：纳入观察，仓位只能轻[f1]。", card)
    assert ok, errors
    # Citation right after the full stop binds the previous sentence.
    ok, errors = validate_llm_content(
        "姿态纳入观察。[f1]量价信号为推断。", card)
    assert ok, errors


def test_titles_and_risk_sentences_not_overkilled():
    content = ("# 大势与风格坐标\n"
               "**商业本质与A股排雷**\n"
               "订单情况：\n"
               "策略纪律与姿态：纳入观察，仓位轻[f2]。\n"
               "大白话总结\n"
               "现在姿态纳入观察，离场看证伪信号[f1]。\n"
               "风控提醒：逻辑证伪就走，不构成投资建议。")
    ok, errors = validate_llm_content(content, _card())
    assert ok, errors


def test_heading_with_uncited_conclusion_still_fails():
    ok, errors = validate_llm_content(
        "策略纪律与姿态：纳入观察，仓位轻。", _card())
    assert not ok and any("关键结论句" in e for e in errors)


def test_missing_data_sentence_needs_no_citation():
    ok, errors = validate_llm_content(
        "缺财报核查数据，排雷未完成，判断降级。", _card())
    assert ok, errors


# ---- gating unchanged + purity ----
def test_default_off_and_no_key_stay_rule():
    def transport(*a):
        raise AssertionError("must not be called")
    r = llm_report.build_report(_card(), cfg=_cfg(), transport=transport)
    assert r["engine"] == "rule"
    r = llm_report.build_report(_card(), cfg=_cfg(LLM_ENABLED=True),
                                transport=transport)
    assert r["engine"] == "rule" and "未外发" in r["engine_note"]


def test_validate_is_pure_and_deterministic():
    card = _card()
    snapshot = copy.deepcopy(card)
    content = "公司订单金额99亿，姿态纳入观察[f2]。"
    assert validate_llm_content(content, card) == \
        validate_llm_content(content, card) == (True, [])
    assert card == snapshot
    assert validate_llm_content("", card)[0] is False
    assert validate_llm_content(None, card)[0] is False
