"""Claim-by-claim LLM validation: a numeric claim must match a
structured fact (metric/value/unit/direction) of the evidence it
cites. Right value under the wrong metric （营收写成订单）, opposite
direction （上涨写成下跌）, or citing the wrong evidence must fail
and fall back to the rule report.

Fixed samples, fake transport, no network.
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
# f1 = quote, f2 = revenue + rise, f3 = order (different evidence).
NEWS = [
    {"text": "公司营收99亿元，股价上涨4%，日期2026-12-03",
     "credibility": "official", "score": 9, "stocks": []},
    {"text": "公司订单金额88亿元，同比增长12.5%",
     "credibility": "official", "score": 9, "stocks": []},
]


def _card():
    card = analysis_card.build_card(QUOTE, news=copy.deepcopy(NEWS))
    assert [e["id"] for e in card["evidence"]] == ["f1", "f2", "f3"]
    return card


def _llm_cfg():
    return types.SimpleNamespace(
        LLM_ENABLED=True, LLM_API_KEY="test-key",
        LLM_MODEL="test-model",
        LLM_BASE_URL="https://api.openai.com/v1", LLM_TIMEOUT=5)


def _transport(content):
    return lambda *a: {"choices": [{"message": {"content": content}}]}


def test_quote_evidence_facts_cover_price_pct_direction_amount():
    facts = _card()["evidence"][0]["facts"]
    assert {"metric": "price", "value": 1500.0, "unit": "元",
            "direction": "up"} in facts
    assert {"metric": "pct_change", "value": 1.25, "unit": "%",
            "direction": "up"} in facts
    assert {"metric": "turnover_amount", "value": 3.2e9, "unit": "元",
            "direction": None} in facts
    # News evidence facts are structured too.
    f2 = _card()["evidence"][1]["facts"]
    assert {"metric": "revenue", "value": 99e8, "unit": "元",
            "direction": None} in f2
    assert {"metric": "pct_change", "value": 4.0, "unit": "%",
            "direction": "up"} in f2


def test_revenue_written_as_order_is_blocked():
    card = _card()
    # Value 99亿 exists in cited f2, but as 营收, not 订单.
    for text in ("公司订单99亿[f2]。", "公司获得99亿订单[f2]。",
                 "订单金额99亿元，姿态纳入观察[f2]。"):
        ok, errors = validate_llm_content(text, card)
        assert not ok, text
        assert any("claim与所引证据不一致" in e for e in errors), text


def test_rise_written_as_fall_is_blocked():
    card = _card()
    # f2 says 上涨4%; f1 quote pct is +1.25% (direction up).
    for text in ("股价下跌4%[f2]。", "股价跌幅4%[f2]。",
                 "股价下跌1.25%，姿态纳入观察[f1]。"):
        ok, errors = validate_llm_content(text, card)
        assert not ok, text
        assert any("claim与所引证据不一致" in e for e in errors), text


def test_correct_metric_and_direction_pass():
    card = _card()
    for text in ("公司营收99亿元，股价上涨4%[f2]。",
                 "营收99亿，涨幅4%，姿态纳入观察[f2]。",
                 "现价1500元，涨跌1.25%，成交32亿[f1]。",
                 "股价上涨1.25%[f1]。",
                 "订单金额88亿，同比增长12.50%[f3]。"):
        ok, errors = validate_llm_content(text, card)
        assert ok, (text, errors)


def test_citing_wrong_evidence_is_blocked():
    card = _card()
    # 订单88亿 / 同比增长12.5% live in f3, not in cited f2/f1, even
    # though the values exist elsewhere in the corpus.
    for text in ("订单金额88亿[f2]。", "同比增长12.5%[f2]。",
                 "营收99亿[f3]。", "股价上涨4%[f3]。",
                 "12月3日公告营收[f3]。"):
        ok, errors = validate_llm_content(text, card)
        assert not ok, text
    # The same claims pass when they cite the right evidence.
    ok, errors = validate_llm_content(
        "订单金额88亿，同比增长12.5%[f3]。", card)
    assert ok, errors


def test_numeric_sentence_without_citation_is_blocked():
    card = _card()
    # Correct metric/value/direction, but no citation at all.
    ok, errors = validate_llm_content("公司营收99亿元。", card)
    assert not ok
    assert any("数值句缺证据引用" in e for e in errors)


def test_unverifiable_metric_claim_is_blocked():
    card = _card()
    # Bare amount with no identifiable metric cannot be verified
    # against the cited facts, even though 99亿 is in f2.
    ok, errors = validate_llm_content("金额达99亿[f2]。", card)
    assert not ok
    assert any("未识别" in e for e in errors)


def test_build_report_falls_back_to_rule_on_claim_mismatch():
    content = "公司订单99亿，股价下跌4%，姿态纳入观察[f2]。"
    r = llm_report.build_report(_card(), cfg=_llm_cfg(),
                                transport=_transport(content))
    assert r["engine"] == "rule"
    assert "证据校验失败" in r["engine_note"]
    assert "test-key" not in json.dumps(r, ensure_ascii=False)
    assert all(content not in s["body"] for s in r["sections"])
    # And a claim-correct report is accepted as LLM.
    good = "公司营收99亿元，股价上涨4%，姿态纳入观察[f2]。"
    r = llm_report.build_report(_card(), cfg=_llm_cfg(),
                                transport=_transport(good))
    assert r["engine"] == "llm"
    assert r["sections"][0]["body"] == good
