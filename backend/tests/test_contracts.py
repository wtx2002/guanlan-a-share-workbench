"""Contract tests: fixed samples, no network.

Covers board constituents (cache/stale/invalid), LLM report gating
(default off / no key / fake transport / failure fallback / outbound
payload scope), collector file lock, and parser output shapes.
"""
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

import pytest

from app.services import analysis_card, boards
from app.services import llm_report
from app.services.collector_lock import CollectorLock
from app.sources import sina

QUOTE = {"symbol": "sh600519", "code": "600519", "name": "贵州茅台",
         "price": 1500.0, "pct": 1.25, "amount": 3.2e9}
ROWS = [dict(QUOTE), {"symbol": "sz000001", "code": "000001",
                      "name": "平安银行", "price": 11.0, "pct": 0.5,
                      "amount": 1e9}]


# ---- board constituents ----
def test_constituents_contract_and_cache():
    boards.clear_cache()
    calls = []
    def fetch(code):
        calls.append(code)
        return list(ROWS)
    r = boards.get_constituents(
        "new_blhy", board_meta={"name": "玻璃行业", "kind": "industry"},
        fetcher=fetch, now=1000.0)
    assert r["total"] == 2 and r["source"] == "sina_node"
    assert r["stale"] is False and r["error"] is None
    assert set(r) >= {"code", "name", "kind", "fetched_at", "items"}
    r2 = boards.get_constituents("new_blhy", fetcher=fetch, now=1010.0)
    assert r2["cached"] is True and calls == ["new_blhy"]


def test_constituents_stale_on_failure_and_no_cache_raises():
    boards.clear_cache()
    boards.get_constituents("gn_hwqc", fetcher=lambda c: list(ROWS),
                            now=1000.0)
    def boom(code):
        raise RuntimeError("source down")
    r = boards.get_constituents("gn_hwqc", fetcher=boom, force=True,
                                now=2000.0)
    assert r["stale"] is True and "source down" in r["error"]
    assert r["total"] == 2  # cached rows, labelled stale
    boards.clear_cache()
    with pytest.raises(RuntimeError):
        boards.get_constituents("gn_hwqc", fetcher=boom, now=2000.0)


def test_constituents_invalid_code_rejected():
    for bad in ("hs_a", "../etc", "new_", "", "bk0475"):
        with pytest.raises(ValueError):
            boards.get_constituents(bad, fetcher=lambda c: ROWS)
        with pytest.raises(ValueError):
            sina.fetch_board_constituents(bad)


def test_constituents_api_contract(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    boards.clear_cache()
    monkeypatch.setattr(boards.sina, "fetch_board_constituents",
                        lambda code: list(ROWS))
    with TestClient(main.app) as client:
        r = client.get("/api/v1/boards/new_blhy/constituents")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert body["items"][0]["symbol"] == "sh600519"
        assert client.get(
            "/api/v1/boards/hs_a/constituents").status_code == 400
        health = client.get("/api/v1/health").json()
        assert health["collector_role"] in (
            "collector", "readonly", "disabled")


# ---- parser shapes (fixed samples) ----
def test_parse_node_page_shape():
    sample = json.dumps([{
        "symbol": "sh600876", "code": "600876", "name": "凯盛新能",
        "trade": "5.870", "changepercent": 2.802, "amount": 15645173,
        "high": "5.940", "low": "5.700", "open": "5.740",
        "settlement": "5.710", "turnoverratio": 0.679, "per": -4.134,
        "pb": 2.015, "mktcap": 379011.2, "nmc": 232261.2}])
    rows = sina.parse_node_page(sample)
    assert rows[0]["price"] == 5.87 and rows[0]["pct"] == 2.802
    assert set(rows[0]) == {"symbol", "code", "name", "price", "pct",
                            "amount", "high", "low", "open",
                            "prev_close", "turnover", "per", "pb",
                            "mktcap", "nmc"}


def test_parse_sector_table_shape():
    val = ",".join(["new_blhy", "玻璃行业", "19", "0", "0", "0.786",
                    "0", "4358969237", "sh600876", "2.802", "0", "0",
                    "凯盛新能"])
    out = sina.parse_sector_table(
        'var S_Finance_bankuai_sinaindustry = {"new_blhy":"%s"};' % val,
        "industry")
    b = out["new_blhy"]
    assert b["count"] == 19 and b["leader"] == "凯盛新能"
    assert b["leader_symbol"] == "sh600876" and b["kind"] == "industry"


# ---- LLM report gating ----
def _cfg(**kw):
    base = dict(LLM_ENABLED=False, LLM_API_KEY="", LLM_MODEL="",
                LLM_BASE_URL="https://api.openai.com/v1", LLM_TIMEOUT=5)
    base.update(kw)
    return types.SimpleNamespace(**base)


def _card():
    return analysis_card.build_card(
        QUOTE, news=[{"text": "网传大订单", "credibility":
                      "rumor_unverified", "score": 9, "stocks": []}])


def test_llm_default_off_uses_rule_and_never_calls_transport():
    def transport(*a):
        raise AssertionError("must not be called when disabled")
    r = llm_report.build_report(_card(), cfg=_cfg(), transport=transport)
    assert r["engine"] == "rule" and "不外发" in r["engine_note"]


def test_llm_enabled_without_key_or_model_stays_rule():
    for cfg in (_cfg(LLM_ENABLED=True),
                _cfg(LLM_ENABLED=True, LLM_API_KEY="x"),
                _cfg(LLM_ENABLED=True, LLM_MODEL="m")):
        r = llm_report.build_report(_card(), cfg=cfg)
        assert r["engine"] == "rule" and "未外发" in r["engine_note"]


def test_llm_enabled_fake_transport_and_payload_scope():
    seen = {}
    def transport(url, payload, key, timeout):
        seen.update(url=url, payload=payload, key=key)
        return {"choices": [{"message": {"content": "研报正文[f1]"}}]}
    cfg = _cfg(LLM_ENABLED=True, LLM_API_KEY="test-key",
               LLM_MODEL="test-model")
    r = llm_report.build_report(_card(), cfg=cfg, transport=transport)
    assert r["engine"] == "llm"
    assert r["sections"][0]["body"] == "研报正文[f1]"
    assert "非投资建议" in r["disclaimer"]
    # plain_summary always carries the deterministic rule version.
    assert r["plain_summary"] and "仓位" in r["plain_summary"]
    assert seen["url"].endswith("/chat/completions")
    blob = json.dumps(seen["payload"], ensure_ascii=False)
    assert "传闻未证实" in blob  # credibility label travels with news
    # Prompt requires the plain-language segment before 风控提醒.
    system = seen["payload"]["messages"][0]["content"]
    assert "大白话总结" in system and "什么情况离场" in system
    assert "仓位轻重" in system and "不编价位" in system
    assert system.index("大白话总结") < system.index("结尾只留一句风控提醒")
    for forbidden in ("watchlist", "notes", "backup", "test-key"):
        assert forbidden not in blob


def test_llm_failure_falls_back_to_rule_without_key_leak():
    def transport(*a):
        raise RuntimeError("boom with test-key inside")
    cfg = _cfg(LLM_ENABLED=True, LLM_API_KEY="test-key",
               LLM_MODEL="test-model")
    r = llm_report.build_report(_card(), cfg=cfg, transport=transport)
    assert r["engine"] == "rule" and "回退" in r["engine_note"]
    assert "test-key" not in json.dumps(r, ensure_ascii=False)


def test_llm_base_url_guard():
    cfg = _cfg(LLM_ENABLED=True, LLM_API_KEY="k", LLM_MODEL="m",
               LLM_BASE_URL="http://example.com/v1")
    r = llm_report.build_report(_card(), cfg=cfg,
                                transport=lambda *a: {})
    assert r["engine"] == "rule"  # non-https remote rejected, fallback


# ---- collector lock ----
def test_collector_lock_single_holder(tmp_path):
    path = str(tmp_path / "c.lock")
    a, b = CollectorLock(path), CollectorLock(path)
    assert a.acquire() is True
    assert a.acquire() is True  # idempotent for holder
    assert b.acquire() is False  # second worker is read-only
    a.release()
    assert b.acquire() is True  # released lock can be taken over
    b.release()
    assert not b.held


def test_collector_lock_blocking_timeout(tmp_path):
    path = str(tmp_path / "init.lock")
    a, b = CollectorLock(path), CollectorLock(path)
    assert a.acquire(blocking=True, timeout=1) is True
    assert b.acquire(blocking=True, timeout=0.3) is False
    a.release()
    assert b.acquire(blocking=True, timeout=1) is True
    b.release()


def test_rule_report_persona_five_dimensions():
    card = _card()
    r = analysis_card.build_report(card)
    titles = [s["title"] for s in r["sections"]]
    assert titles == ["大势与风格坐标", "商业本质与A股排雷",
                      "估值与赔率评估", "筹码结构与证伪死穴",
                      "策略纪律与姿态", "大白话总结", "风控提醒"]
    blob = "".join(s["body"] for s in r["sections"])
    assert "排雷" in blob and "证伪" in blob
    assert "传闻" in blob  # rumor labelled, never a positive
    for banned in ("必涨", "稳赚", "主力洗盘", "庄家吸筹"):
        assert banned not in blob
    # plain_summary field == section body == card field, four elements.
    plain = r["plain_summary"]
    assert plain == r["sections"][-2]["body"] == card["plain_summary"]
    for element in ("现在姿态", "盯", "离场", "仓位"):
        assert element in plain


def test_plain_summary_uses_real_levels():
    quote = {"symbol": "sh600000", "code": "600000", "name": "样本股",
             "price": 10.5, "pct": 6.0, "amount": 5e9,
             "high": 10.8, "low": 9.9, "prev_close": 9.91}
    financial = {"reportName": "样本报告",
                 "counts": {"ok": 3, "warn": 0, "bad": 0},
                 "items": [{"label": "经营现金流", "value": "健康",
                            "status": "ok"}]}
    card = analysis_card.build_card(quote, financial=financial)
    plain = card["plain_summary"]
    assert card["score"] >= 65 and "纳入观察" in plain
    assert "现价10.5" in plain
    assert "盯日内高点10.8" in plain and "量价推断" in plain
    assert "盯日内低点9.9" in plain and "跌破日内低点9.9收不回" in plain
    assert "离场" in plain and "仓位也只能轻仓" in plain


def test_plain_summary_downgrades_without_data_and_avoids_weak():
    # Fixture quote has no high/low; rumor + missing financials.
    plain = _card()["plain_summary"]
    assert "缺日内高低点数据" in plain and "不编具体价位" in plain
    assert "盯日内高点" not in plain  # no invented level
    assert "财报排雷还没做完" in plain and "有传闻未证实" in plain
    assert "判断降级" in plain and "仓位只能轻" in plain
    assert "传闻被公司澄清" in plain  # clarification = falsification
    weak = analysis_card.build_card(
        {"symbol": "sz000002", "code": "000002", "name": "弱势样本",
         "price": 5.0, "pct": -5.0, "amount": 1e7,
         "high": 5.2, "low": 4.8})
    assert weak["score"] < 50
    assert "高危回避" in weak["plain_summary"]
    assert "空仓观察" in weak["plain_summary"]
