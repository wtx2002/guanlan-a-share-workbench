"""Unified research as-of + snapshot, volume baseline, long quality.

Sample under test: an item stamped 14:30 but first seen 15:30 must
not add points to a 15:00 board/card/replay.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import database, main
from app.api import analysis as analysis_api
from app.services import ai_analysis as ai
from app.services import capital as cap
from app.sources import sina
from app.state import state


def _stock(**kw):
    base = {"symbol": "sz000001", "code": "000001", "name": "测试股",
            "price": 10.0, "pct": 5.0, "amount": 2.5e9, "high": 10.0,
            "low": 9.5, "open": 9.6, "prev_close": 9.52,
            "turnover": 8.0, "per": 10.0, "pb": 1.2, "mktcap": 5e7,
            "nmc": 4e7, "quote_time": "2026-12-03 15:00:00"}
    base.update(kw)
    return base


def _batch_stock(**kw):
    """hq batch shape: no turnover/per/pb/mktcap keys at all."""
    row = _stock(**kw)
    for field in ("turnover", "per", "pb", "mktcap", "nmc"):
        row.pop(field, None)
    return row


def _late_news():
    return {"source": "announcement", "credibility": "official",
            "time": "2026-12-03 14:30:00",
            "first_seen_at": "2026-12-03 15:30:00",
            "text": "测试股拟回购股份", "score": 8, "hash": "late1",
            "stocks": [{"symbol": "sz000001", "name": "测试股"}]}


def _stub_fusion(monkeypatch, news_items=None):
    monkeypatch.setattr(
        ai.news_src, "fetch_all_news",
        lambda min_score=0: (list(news_items or []), {}))
    monkeypatch.setattr(
        ai.cap, "get_capital_maps",
        lambda stocks=None: {"trade_date": "2026-12-02",
                             "institution": {}, "connect": {},
                             "block": {}, "errors": {}})
    monkeypatch.setattr(database, "news_first_seen",
                        lambda h: "2026-12-03 15:30:00"
                        if h == "late1" else None)


# ---- 1) as-of evidence availability ----

def test_late_seen_news_no_points_at_1500_board():
    at15 = ai.build_picks([_stock()], {}, news_items=[_late_news()],
                          as_of="2026-12-03 15:00:00",
                          snapshot_id="snap-1500")
    top = at15["short"][0]
    assert top["breakdown"]["news"]["score"] == 0.0
    assert top["breakdown"]["news"]["evidence"] == []
    assert at15["research_as_of"].startswith("2026-12-03T15:00:00")
    assert at15["snapshot_id"] == "snap-1500"
    assert top["snapshot_id"] == "snap-1500"
    assert top["research_as_of"] == at15["research_as_of"]
    # Once actually seen (15:30) the same item scores, with the
    # availability time and snapshot stamped on the evidence.
    at1530 = ai.build_picks([_stock()], {}, news_items=[_late_news()],
                            as_of="2026-12-03 15:30:00",
                            snapshot_id="snap-1500")
    news = at1530["short"][0]["breakdown"]["news"]
    assert news["score"] == 4.0
    assert news["evidence"][0]["available_at"].startswith(
        "2026-12-03T15:30:00")
    assert news["evidence"][0]["snapshot_id"] == "snap-1500"
    # news_scores honours as_of directly too.
    assert ai.news_scores([_late_news()], [_stock()],
                          as_of="2026-12-03 15:00:00") == {}


def test_fetch_picks_prefers_collector_snapshot(monkeypatch):
    _stub_fusion(monkeypatch, [_late_news()])

    def _no_paginated(node="hs_a"):
        raise AssertionError("paginated quotes must not be re-pulled")

    monkeypatch.setattr(sina, "fetch_symbol_list_checked",
                        _no_paginated)
    bundle = {"stocks": {"000001": _stock()},
              "sectors": {"new_x": {"kind": "industry", "name": "电子",
                                    "pct": 2.0, "leader": "测试股",
                                    "leader_pct": 5.0}},
              "snapshot": {"ok": True, "snapshot_id": "collector-1",
                           "quote_time": "2026-12-03T15:00:00+08:00",
                           "collected_at": "2026-12-03T15:00:05+08:00"}}
    data = ai.fetch_picks(as_of="2026-12-03 15:00:00",
                          snapshot_id="collector-1",
                          collector_snapshot=bundle)
    assert data["snapshot_source"] == "collector_snapshot"
    assert data["snapshot_id"] == "collector-1"
    assert data["snapshot_id_match"] is True
    assert data["sector_source"] == "collector_snapshot"
    # 14:30 stamp / 15:30 first-seen: no news points at 15:00.
    assert data["short"][0]["breakdown"]["news"]["score"] == 0.0
    prov = data["short"][0]["field_provenance"]
    assert prov["price"]["source"] == "collector_snapshot"
    assert prov["per"]["status"] == "ok"


def test_fetch_picks_snapshot_provider_injection(monkeypatch):
    _stub_fusion(monkeypatch)
    bundle = {"stocks": [_stock()], "sectors": {},
              "snapshot": {"ok": True, "snapshot_id": "prov-1",
                           "quote_time": "2026-12-03T15:00:00+08:00"}}
    monkeypatch.setattr(sina, "fetch_sectors", lambda: ({}, {}))
    data = ai.fetch_picks(snapshot_provider=lambda: bundle)
    assert data["snapshot_id"] == "prov-1"
    assert data["snapshot_source"] == "collector_snapshot"


def test_batch_missing_fields_filled_with_provenance(monkeypatch):
    _stub_fusion(monkeypatch)
    supplement = [_stock(turnover=3.5, per=12.0, pb=1.5,
                         mktcap=6e7, quote_time=None)]
    monkeypatch.setattr(sina, "fetch_symbol_list_checked",
                        lambda node="hs_a": (supplement, 1))
    bundle = {"stocks": [_batch_stock()], "sectors": {},
              "snapshot": {"ok": True, "snapshot_id": "batch-1",
                           "quote_time": "2026-12-03T15:00:00+08:00"}}
    monkeypatch.setattr(sina, "fetch_sectors", lambda: ({}, {}))
    data = ai.fetch_picks(collector_snapshot=bundle)
    assert data["supplement_status"]["needed"] is True
    long_pick = data["long"][0]  # only rankable after PE/mktcap fill
    assert long_pick["per"] == 12.0 and long_pick["turnover"] == 3.5
    prov = long_pick["field_provenance"]
    for field in ("turnover", "per", "pb", "mktcap"):
        assert prov[field]["status"] == "filled"
        assert prov[field]["source"] == "sina_node_paginated"
        assert prov[field]["observed_at"]
    assert prov["price"]["source"] == "collector_snapshot"
    assert data["field_provenance"]["per"]["sources"] == [
        "sina_node_paginated"]


def test_fetch_picks_fallback_validated_batch_labelled(monkeypatch):
    _stub_fusion(monkeypatch)
    monkeypatch.setattr(database, "load_symbols",
                        lambda: ([{"symbol": "sz000001",
                                   "code": "000001",
                                   "name": "测试股"}], 0))
    monkeypatch.setattr(sina, "fetch_quotes_batch",
                        lambda symbols: [_batch_stock()])
    monkeypatch.setattr(sina, "fetch_symbol_list_checked",
                        lambda node="hs_a": ([_stock()], 1))
    monkeypatch.setattr(sina, "fetch_sectors", lambda: ({}, {}))
    previous = ai.set_snapshot_provider(None)
    try:
        data = ai.fetch_picks()
    finally:
        ai.set_snapshot_provider(previous)
    assert data["snapshot_source"] == "sina_hq_batch_validated"
    assert data["snapshot_id"]
    assert data["long"][0]["field_provenance"]["per"]["source"] == \
        "sina_node_paginated"


def test_fetch_picks_fallback_paginated_labelled(monkeypatch):
    _stub_fusion(monkeypatch)
    monkeypatch.setattr(database, "load_symbols", lambda: (None, 0))
    monkeypatch.setattr(sina, "fetch_symbol_list_checked",
                        lambda node="hs_a": ([_stock()], 1))
    monkeypatch.setattr(sina, "fetch_sectors", lambda: ({}, {}))
    previous = ai.set_snapshot_provider(None)
    try:
        data = ai.fetch_picks(as_of="2026-12-03 15:00:00")
    finally:
        ai.set_snapshot_provider(previous)
    assert data["snapshot_source"] == "sina_node_paginated_validated"
    assert data["research_as_of"].startswith("2026-12-03T15:00:00")


# ---- 2) volume-price baseline / relative strength / checkable fields ----

def _entry_stock(**kw):
    base = {"code": "000001", "name": "测试股", "price": 10.5,
            "pct": 5.0, "amount": 3e8, "high": 10.55, "low": 9.9,
            "open": 10.0, "prev_close": 10.0, "sector_pct": 2.0,
            "sector_name": "电子"}
    base.update(kw)
    return base


def test_baseline_half_ratio_never_triggers_entry():
    out = cap.volume_signals([_entry_stock()],
                             baseline={"000001": 6e8})  # ratio 0.5
    assert out["main_entry"] == []
    out = cap.volume_signals([_entry_stock()],
                             baseline={"000001": 2.5e8})  # ratio 1.2
    row = out["main_entry"][0]
    assert row["volume_ratio"] == 1.2
    assert row["volume_ratio_threshold"] == 1.2
    assert row["is_volume_expansion"] is True
    assert "同时间基线量比1.20倍" in row["reason"]


def test_no_baseline_absolute_basis_no_expansion_claim():
    row = cap.volume_signals([_entry_stock()])["main_entry"][0]
    assert row["volume_ratio"] is None
    assert row["is_volume_expansion"] is None
    assert "绝对成交额口径" in row["volume_basis"]
    assert "放量" not in row["reason"]


def test_relative_strength_and_checkable_fields():
    row = cap.volume_signals([_entry_stock()])["main_entry"][0]
    assert row["sector_pct"] == 2.0
    assert row["relative_strength"] == 3.0  # 5.0 - 2.0 pp
    assert row["near_high"] is True
    assert row["distance_to_high_pct"] == round(
        (1 - 10.5 / 10.55) * 100, 2)
    # sectors-param linkage by sector_code.
    stock = _entry_stock(sector_pct=None, sector_code="new_x")
    stock.pop("sector_pct")
    sectors = {"new_x": {"code": "new_x", "kind": "industry",
                         "name": "电子", "pct": 1.5}}
    row = cap.volume_signals([stock], sectors=sectors)["main_entry"][0]
    assert row["relative_strength"] == 3.5
    assert row["sector_name"] == "电子"
    # Spike-and-fade fields are checkable numbers, not just prose.
    fade = _entry_stock(pct=3.0, price=10.3, high=10.9)
    row = cap.volume_signals([fade])["main_exit"][0]
    assert row["high_pct"] == 9.0 and row["fade_pp"] == 6.0
    assert row["near_high"] is False
    assert row["distance_to_high_pct"] > 5


def test_volume_score_map_passes_baseline_and_sectors():
    half = ai.volume_score_map(
        [_entry_stock()], baseline={"000001": 6e8})
    assert half["000001"]["score"] == 0.0  # 量比0.5不加进场分
    assert half["000001"]["evidence"][0]["volume_ratio"] == 0.5
    vm = ai.volume_score_map([_entry_stock()],
                             baseline={"000001": 2e8})
    evidence = vm["000001"]["evidence"][0]
    assert vm["000001"]["score"] == 5.0
    assert evidence["volume_ratio"] == 1.5
    assert evidence["relative_strength"] == 3.0
    assert evidence["near_high"] is True


# ---- 3) long-board valuation screen + missing evidence ----

def test_long_pick_valuation_screen_and_missing_evidence():
    data = ai.build_picks([_stock(pct=2.0, turnover=2.0)], {},
                          as_of="2026-12-03 15:00:00",
                          snapshot_id="snap-1")
    pick = data["long"][0]
    assert any("估值初筛" in r for r in pick["reasons"])
    assert not any("安全边际" in r for r in pick["reasons"] + pick["risks"])
    assert "安全边际" not in data["model"] + data["disclaimer"]
    assert pick["financial_evidence"]["status"] == "missing"
    assert pick["financial_evidence"]["peer_percentile"] == "不可得"
    assert pick["financial_evidence"]["history_percentile"] == "不可得"
    missing = " ".join(pick["missing_evidence"])
    assert "现金流" in missing and "盈利质量" in missing
    assert "同业估值分位不可得" in missing
    assert "历史估值分位不可得" in missing


# ---- API: picks/card/report share as_of + snapshot_id ----

def test_api_picks_card_report_as_of_same_snapshot(monkeypatch):
    monkeypatch.setattr(state, "stocks", {"000001": _stock()})
    monkeypatch.setattr(state, "sectors", {})
    monkeypatch.setattr(state, "snapshot",
                        {"ok": True, "snapshot_id": "api-snap-1",
                         "quote_time": "2026-12-03T15:00:00+08:00"})
    monkeypatch.setattr(state, "news", [_late_news()])
    monkeypatch.setattr(state, "anomalies", [])
    monkeypatch.setattr(analysis_api.fin, "get_financial_check",
                        lambda code, quote=None: None)
    captured = {}

    def fake_get_picks(**kwargs):
        captured.update(kwargs)
        return {"research_as_of": "2026-12-03T15:00:00+08:00",
                "snapshot_id": kwargs["snapshot_id"], "short": [],
                "long": []}

    monkeypatch.setattr(main.ai, "get_picks", fake_get_picks)
    with TestClient(main.app) as client:
        r = client.get("/api/v1/analysis/picks",
                       params={"as_of": "2026-12-03 15:00:00"})
        assert r.status_code == 200
        assert r.json()["snapshot_id"] == "api-snap-1"
        assert captured["snapshot_id"] == "api-snap-1"
        assert captured["collector_snapshot"]["snapshot"][
            "snapshot_id"] == "api-snap-1"
        assert captured["as_of"].hour == 15

        card = client.get("/api/v1/stocks/sz000001/analysis-card",
                          params={"as_of": "2026-12-03 15:00:00"})
        assert card.status_code == 200
        body = card.json()
        assert body["snapshot_id"] == "api-snap-1"
        assert body["research_as_of"].startswith("2026-12-03T15:00:00")
        # 14:30-stamped, 15:30-first-seen news is not in the 15:00 card.
        assert body["sections"]["news"] == []

        report = client.get("/api/v1/stocks/sz000001/research-report",
                            params={"as_of": "2026-12-03 15:00:00"})
        assert report.status_code == 200
        assert report.json()["snapshot_id"] == "api-snap-1"
        assert report.json()["research_as_of"].startswith(
            "2026-12-03T15:00:00")

        bad = client.get("/api/v1/analysis/picks",
                         params={"as_of": "not-a-time"})
        assert bad.status_code == 400
