"""Historical replay quotes: persisted market_snapshots.

Sample under test: querying as_of 15:00 while the collector already
holds 15:30 quotes must rank/card/report on the 15:00 snapshot, and
with no snapshot at/before the cutoff must say insufficient_data
instead of dressing current quotes up as historical ones.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

import pytest
from fastapi.testclient import TestClient

from app import database, main
from app.api import analysis as analysis_api
from app.collector import Collector
from app.services import ai_analysis as ai
from app.state import state

_IDS = ("hist-replay-1459", "hist-replay-1500", "hist-replay-1530",
        "hist-replay-db-1459", "hist-replay-db-1500",
        "hist-replay-db-1530", "hist-replay-throttle-a",
        "hist-replay-throttle-b", "hist-replay-throttle-c")


@pytest.fixture(autouse=True)
def _clean_snapshots():
    database.init_db(os.environ["GUANLAN_DB"])
    for snapshot_id in _IDS:
        database.delete_market_snapshot(snapshot_id)
    yield
    for snapshot_id in _IDS:
        database.delete_market_snapshot(snapshot_id)


def _stock(price, quote_time, **kw):
    base = {"symbol": "sz000001", "code": "000001", "name": "测试股",
            "price": price, "pct": 5.0, "amount": 2.5e9,
            "high": price, "low": 9.5, "open": 9.6,
            "prev_close": 9.52, "quote_time": quote_time}
    base.update(kw)
    return base


def _save(snapshot_id, quote_time, price):
    # Batch-shaped row (no turnover/per/pb/mktcap): replay must not
    # fill those from post-cutoff supplement data.
    assert database.save_market_snapshot(
        snapshot_id, quote_time,
        [_stock(price, quote_time)],
        sectors={"new_x": {"kind": "industry", "name": "电子",
                           "pct": 2.0, "leader": "测试股",
                           "leader_pct": 5.0}},
        snapshot={"ok": True, "snapshot_id": snapshot_id,
                  "quote_time": quote_time},
        collected_at=quote_time, trading_phase="afternoon")


def _stub_fusion(monkeypatch):
    monkeypatch.setattr(
        ai.news_src, "fetch_all_news",
        lambda min_score=0: ([], {}))
    monkeypatch.setattr(
        ai.cap, "get_capital_maps",
        lambda stocks=None: {"trade_date": "2026-12-02",
                             "institution": {}, "connect": {},
                             "block": {}, "errors": {}})

    def _no_supplement(node="hs_a"):
        raise AssertionError(
            "post-cutoff supplement must not be fetched in replay")

    monkeypatch.setattr(ai.sina, "fetch_symbol_list_checked",
                        _no_supplement)
    monkeypatch.setattr(analysis_api.fin, "get_financial_check",
                        lambda code, quote=None: None)


def _collector_at_1530(monkeypatch):
    monkeypatch.setattr(state, "stocks", {
        "000001": _stock(11.0, "2026-12-03 15:30:00",
                         turnover=8.0, per=10.0, pb=1.2,
                         mktcap=5e7, nmc=4e7)})
    monkeypatch.setattr(state, "sectors", {})
    monkeypatch.setattr(state, "snapshot", {
        "ok": True, "snapshot_id": "collector-1530",
        "quote_time": "2026-12-03T15:30:00+08:00"})
    monkeypatch.setattr(state, "news", [{
        "source": "announcement", "credibility": "official",
        "time": "2026-12-03 14:30:00",
        "first_seen_at": "2026-12-03 15:30:00",
        "text": "测试股拟回购股份", "score": 8, "hash": "late1",
        "stocks": [{"symbol": "sz000001", "name": "测试股"}]}])
    monkeypatch.setattr(state, "anomalies", [])


def test_db_snapshot_as_of_nearest_at_or_before_cutoff():
    _save("hist-replay-db-1459", "2020-01-02 14:59:00", 9.0)
    _save("hist-replay-db-1500", "2020-01-02 15:00:00", 10.0)
    _save("hist-replay-db-1530", "2020-01-02 15:30:00", 11.0)
    at1500 = database.get_market_snapshot_as_of("2020-01-02 15:00:00")
    assert at1500["snapshot_id"] == "hist-replay-db-1500"
    assert at1500["stocks"][0]["price"] == 10.0
    # Between snapshots: nearest at/before, never the later one.
    at1510 = database.get_market_snapshot_as_of(
        "2020-01-02T15:10:00+08:00")
    assert at1510["snapshot_id"] == "hist-replay-db-1500"
    assert database.get_market_snapshot_as_of(
        "2020-01-02 14:58:00") is None


def test_api_replay_1500_uses_historical_not_1530(monkeypatch):
    _save("hist-replay-1500", "2026-12-03 15:00:00", 10.0)
    _save("hist-replay-1530", "2026-12-03 15:30:00", 11.0)
    _collector_at_1530(monkeypatch)
    _stub_fusion(monkeypatch)
    with TestClient(main.app) as client:
        board = client.get("/api/v1/analysis/picks",
                           params={"as_of": "2026-12-03 15:00:00"})
        assert board.status_code == 200
        data = board.json()
        assert data["insufficient_data"] is False
        assert data["snapshot_id"] == "hist-replay-1500"
        assert data["snapshot_source"] == "market_snapshots_db"
        assert data["short"][0]["price"] == 10.0
        assert data["short"][0]["snapshot_id"] == "hist-replay-1500"
        # Supplement skipped in replay; fields labelled missing.
        assert data["supplement_status"]["skipped"] is True
        prov = data["short"][0]["field_provenance"]
        assert prov["per"]["status"] == "missing"
        assert prov["price"]["source"] == "market_snapshots_db"

        card = client.get("/api/v1/stocks/sz000001/analysis-card",
                          params={"as_of": "2026-12-03 15:00:00"})
        assert card.status_code == 200
        body = card.json()
        assert body["insufficient_data"] is False
        assert body["snapshot_id"] == "hist-replay-1500"
        assert body["quote"]["price"] == 10.0
        assert body["quote"]["field_provenance"]["per"]["status"] \
            == "missing"
        # 14:30-stamped, 15:30-first-seen news stays out of 15:00.
        assert body["sections"]["news"] == []
        assert "财报按披露日" in body["as_of_note"]

        report = client.get(
            "/api/v1/stocks/sz000001/research-report",
            params={"as_of": "2026-12-03 15:00:00"})
        assert report.status_code == 200
        rep = report.json()
        assert rep["snapshot_id"] == "hist-replay-1500"
        text = " ".join(s["body"] for s in rep["sections"])
        assert "现价10.0" in text and "现价11" not in text


def test_api_replay_no_historical_snapshot_insufficient(monkeypatch):
    # Collector holds only post-cutoff (2026) quotes and no persisted
    # snapshot exists at/before the 2020 cutoff.
    _collector_at_1530(monkeypatch)
    _stub_fusion(monkeypatch)
    with TestClient(main.app) as client:
        board = client.get("/api/v1/analysis/picks",
                           params={"as_of": "2020-01-02 15:00:00"})
        assert board.status_code == 200
        data = board.json()
        assert data["insufficient_data"] is True
        assert data["data_status"] == "insufficient_data"
        assert data["snapshot_id"] is None
        assert data["short"] == [] and data["long"] == []

        card = client.get("/api/v1/stocks/sz000001/analysis-card",
                          params={"as_of": "2020-01-02 15:00:00"})
        assert card.status_code == 200
        body = card.json()
        assert body["insufficient_data"] is True
        assert body["snapshot_id"] is None
        assert body["quote"]["price"] is None
        assert body["score"] is None
        assert "财报按披露日" in body["as_of_note"]

        report = client.get(
            "/api/v1/stocks/sz000001/research-report",
            params={"as_of": "2020-01-02 15:00:00"})
        assert report.status_code == 200
        rep = report.json()
        assert rep["insufficient_data"] is True
        assert rep["snapshot_id"] is None
        text = " ".join(s["body"] for s in rep["sections"])
        assert "insufficient_data" in text and "11.0" not in text


def test_collector_persist_throttled_one_per_minute():
    collector = Collector(state)

    def report(snapshot_id, quote_time):
        return {"ok": True, "snapshot_id": snapshot_id,
                "quote_time": quote_time, "collected_at": quote_time,
                "trading_phase": "afternoon"}

    rows = [_stock(10.0, "2020-01-02 15:00:05")]
    assert collector._persist_snapshot_throttled(
        report("hist-replay-throttle-a", "2020-01-02T15:00:05+08:00"),
        rows, {}, []) is True
    # Same quote minute: throttled even with a different snapshot_id.
    assert collector._persist_snapshot_throttled(
        report("hist-replay-throttle-b", "2020-01-02T15:00:50+08:00"),
        rows, {}, []) is False
    assert database.get_market_snapshot_as_of(
        "2020-01-02 15:00:59")["snapshot_id"] \
        == "hist-replay-throttle-a"
    # Next minute persists again.
    assert collector._persist_snapshot_throttled(
        report("hist-replay-throttle-c", "2020-01-02T15:01:05+08:00"),
        rows, {}, []) is True
