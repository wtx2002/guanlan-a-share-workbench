"""Research hypotheses CRUD + picks scoring-version snapshots +
1/5/20 trading-day board performance vs benchmark."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import database
from app.api import research
from app.services import picks_history


def _fresh_db(tmp_path):
    database.init_db(str(tmp_path / "t.db"))


def _client():
    app = FastAPI()
    app.include_router(research.router)
    return TestClient(app)  # no lifespan: DB already initialised


def test_migration_0006_upgrades_legacy_picks_snapshot(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE picks_snapshots(id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, date TEXT, board TEXT, payload TEXT,"
        " created_at INTEGER, UNIQUE(date, board))")
    conn.execute(
        "INSERT INTO picks_snapshots(date,board,payload,created_at)"
        " VALUES('2026-12-01','short','[]',1)")
    conn.commit()
    conn.close()
    database.init_db(path)
    meta = database.get_picks_snapshot_meta("2026-12-01", "short")
    assert meta["score_version"] == "unknown"  # never back-filled
    assert meta["snapshot_id"] == "unknown"
    assert meta["research_as_of"] == "unknown"
    tables = {r[0] for r in database._db().execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "research_hypotheses" in tables
    version = database._db().execute(
        "SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == "0011_indexes_ttl_dedupe"


def test_hypothesis_crud_database(tmp_path):
    _fresh_db(tmp_path)
    item = database.create_hypothesis(
        symbol="SH600519", code="600519", hypothesis="量价齐升延续",
        confirm_conditions="放量站上MA20", refute_conditions="跌破前低",
        evidence_refs=[{"type": "news", "id": "n1"}])
    assert item["symbol"] == "sh600519" and item["status"] == "open"
    assert item["evidence_refs"][0]["id"] == "n1"
    assert item["created_at"] == item["updated_at"] > 0
    assert database.list_hypotheses(code="600519")[0]["id"] == item["id"]
    assert database.list_hypotheses(status="confirmed") == []
    updated = database.update_hypothesis(
        item["id"], status="refuted", outcome="跌破前低，假设失效")
    assert updated["status"] == "refuted"
    assert updated["outcome"].startswith("跌破前低")
    assert updated["hypothesis"] == "量价齐升延续"  # untouched field
    assert database.update_hypothesis(99999, status="closed") is None
    try:
        database.create_hypothesis(hypothesis="x", status="maybe")
        raise AssertionError("bad status accepted")
    except ValueError:
        pass
    assert database.delete_hypothesis(item["id"])
    assert database.get_hypothesis(item["id"]) is None


def test_hypothesis_api(tmp_path):
    _fresh_db(tmp_path)
    client = _client()
    r = client.post("/api/v1/research/hypotheses", json={
        "symbol": "sz000001", "hypothesis": "突破后回踩不破",
        "confirm_conditions": "回踩缩量", "refute_conditions": "放量破位",
        "evidence_refs": ["snapshot:abc"]})
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["code"] == "000001"  # derived from symbol
    assert item["status"] == "open"
    r = client.get("/api/v1/research/hypotheses",
                   params={"symbol": "sz000001"})
    assert [x["id"] for x in r.json()["items"]] == [item["id"]]
    r = client.patch(f"/api/v1/research/hypotheses/{item['id']}",
                     json={"status": "confirmed", "outcome": "回踩成立"})
    assert r.json()["status"] == "confirmed"
    assert client.get(
        f"/api/v1/research/hypotheses/{item['id']}").json(
        )["outcome"] == "回踩成立"
    # validation: no hypothesis / no symbol-or-code / bad status / 404
    assert client.post("/api/v1/research/hypotheses",
                       json={"symbol": "sz000001"}).status_code == 400
    assert client.post("/api/v1/research/hypotheses",
                       json={"hypothesis": "x"}).status_code == 400
    assert client.patch(f"/api/v1/research/hypotheses/{item['id']}",
                        json={"status": "nope"}).status_code == 400
    assert client.get("/api/v1/research/hypotheses/99999"
                      ).status_code == 404
    assert client.delete(
        f"/api/v1/research/hypotheses/{item['id']}").json() == {"ok": True}


def test_save_all_records_scoring_metadata(tmp_path):
    _fresh_db(tmp_path)
    picks = {"short": [{"code": "000001", "name": "甲", "score": 70,
                        "price": 10.0}],
             "long": [], "scoring_version": "v3.2",
             "snapshot_id": "snap123", "as_of": "2026-12-03 15:00:00"}
    result = picks_history.save_all(picks, date="2026-12-03")
    assert result["score_version"] == "v3.2"
    meta = database.get_picks_snapshot_meta("2026-12-03", "short")
    assert (meta["score_version"], meta["snapshot_id"],
            meta["research_as_of"]) == (
                "v3.2", "snap123", "2026-12-03 15:00:00")
    # missing metadata -> unknown; nested snapshot report is the
    # fallback current payloads actually carry
    picks_history.save_all(
        {"short": [], "long": [],
         "snapshot": {"snapshot_id": "nested1",
                      "quote_time": "2026-12-04T15:00:00"}},
        date="2026-12-04")
    meta = database.get_picks_snapshot_meta("2026-12-04", "short")
    assert meta["score_version"] == "unknown"
    assert meta["snapshot_id"] == "nested1"
    assert meta["research_as_of"] == "2026-12-04T15:00:00"
    picks_history.save_all({"short": [], "long": []}, date="2026-12-05")
    meta = database.get_picks_snapshot_meta("2026-12-05", "long")
    assert meta["score_version"] == meta["snapshot_id"] == "unknown"
    assert meta["research_as_of"] == "unknown"


def test_compute_performance_relative_and_insufficient():
    prices = [11.0] + [11.5] * 3 + [12.0] + [12.5] * 14 + [13.0]
    bench = [101.0] + [102.0] * 3 + [105.0] + [108.0] * 14 + [110.0]
    perf = picks_history.compute_performance(
        10.0, prices, benchmark_entry_price=100.0,
        benchmark_prices=bench)
    h = perf["horizons"]
    assert h["1"]["status"] == "ok"
    assert h["1"]["return_pct"] == 10.0
    assert h["1"]["relative_return_pct"] == 9.0
    assert h["5"]["relative_return_pct"] == 15.0
    assert h["20"]["relative_return_pct"] == 20.0
    # short series: longer horizons explicitly insufficient
    perf = picks_history.compute_performance(
        10.0, [11.0, 11.2], benchmark_entry_price=100.0,
        benchmark_prices=[101.0, 101.5])
    assert perf["horizons"]["1"]["status"] == "ok"
    assert perf["horizons"]["5"]["status"] == "insufficient_data"
    assert perf["horizons"]["20"]["relative_return_pct"] is None
    # no benchmark: absolute shown, relative insufficient
    perf = picks_history.compute_performance(10.0, prices)
    row = perf["horizons"]["5"]
    assert row["status"] == "insufficient_data"
    assert row["reason"] == "benchmark_missing"
    assert row["return_pct"] == 20.0
    assert row["relative_return_pct"] is None
    # gap keeps alignment: None at day5 is insufficient, not day6 price
    gapped = [11.0, 11.0, 11.0, 11.0, None, 99.0]
    perf = picks_history.compute_performance(
        10.0, gapped, benchmark_entry_price=100.0,
        benchmark_prices=[101.0] * 6)
    assert perf["horizons"]["5"]["status"] == "insufficient_data"
    # invalid entry price
    perf = picks_history.compute_performance(0, prices)
    assert perf["horizons"]["1"]["reason"] == "invalid_entry_price"


def _seed_boards():
    picks_history.save_all(
        {"short": [{"code": "000001", "symbol": "sz000001", "name": "甲",
                    "score": 70, "price": 10.0},
                   {"code": "000002", "symbol": "sz000002", "name": "乙",
                    "score": 65, "price": 20.0}],
         "long": [], "scoring_version": "v1", "snapshot_id": "s1",
         "as_of": "2026-12-01 15:00:00"}, date="2026-12-01")
    later = [("2026-12-02", 11.0), ("2026-12-03", 11.2),
             ("2026-12-04", 11.4), ("2026-12-07", 11.6),
             ("2026-12-08", 12.0)]  # Wed-Fri, Mon, Tue (weekend skipped)
    for date, price in later:  # 000002 drops off after entry day
        picks_history.save_all(
            {"short": [{"code": "000001", "name": "甲", "score": 71,
                        "price": price}], "long": []}, date=date)


def _unavailable_daily(symbol, count):
    raise RuntimeError("daily bars unavailable in test")


def test_board_performance_from_stored_snapshots(tmp_path):
    _fresh_db(tmp_path)
    _seed_boards()
    result = picks_history.board_performance(
        "short", "2026-12-01", benchmark_entry_price=100.0,
        benchmark_prices=[101.0, 102.0, 103.0, 104.0, 105.0],
        daily_fetcher=_unavailable_daily)
    assert result["score_version"] == "v1"
    assert result["price_source"] == "stored_snapshots"
    assert result["later_snapshot_dates"][-1] == "2026-12-08"
    assert result["missing_snapshot_dates"] == []
    assert result["calendar"]["target_dates"]["5"] == "2026-12-08"
    assert result["benchmark_source"] == "provided"
    first, second = result["items"]
    assert first["horizons"]["1"]["relative_return_pct"] == 9.0
    assert first["horizons"]["5"]["relative_return_pct"] == 15.0
    assert first["horizons"]["20"]["status"] == "insufficient_data"
    # dropped off the board + daily bars unavailable: no stored
    # price, explicitly insufficient (daily-bar tracking of dropouts
    # is covered in test_board_performance_calendar.py)
    assert second["horizons"]["1"]["status"] == "insufficient_data"
    assert second["price_source"] == "stored_snapshots"
    assert result["summary"]["5"]["count_ok"] == 1
    assert result["summary"]["5"]["avg_relative_return_pct"] == 15.0
    assert result["summary"]["20"]["status"] == "insufficient_data"
    assert picks_history.board_performance(
        "short", "2026-01-01",
        daily_fetcher=_unavailable_daily) is None


def test_performance_api(tmp_path, monkeypatch):
    _fresh_db(tmp_path)
    _seed_boards()
    # inject unavailable daily fetcher: stored-snapshot fallback,
    # no network in tests
    monkeypatch.setattr(research, "DAILY_FETCHER", _unavailable_daily)
    client = _client()
    r = client.get("/api/v1/research/picks/performance", params={
        "board": "short", "date": "2026-12-01",
        "benchmark_entry_price": 100,
        "benchmark_prices": "101,102,103,104,105"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["score_version"] == "v1"
    assert body["items"][0]["horizons"]["5"][
        "relative_return_pct"] == 15.0
    assert body["price_source"] == "stored_snapshots"
    assert body["calendar"]["target_dates"]["1"] == "2026-12-02"
    assert "insufficient_data" in body["method"]
    # caller-supplied prices via POST body
    r = client.post("/api/v1/research/picks/performance", json={
        "board": "short", "date": "2026-12-01",
        "prices": {"000001": [11.0] * 20, "000002": [22.0] * 20},
        "benchmark_entry_price": 100.0,
        "benchmark_prices": [101.0] * 20})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["price_source"] == "provided_prices"
    assert body["summary"]["20"]["count_ok"] == 2
    assert body["summary"]["20"]["avg_relative_return_pct"] == 9.0
    # errors: unknown board / missing snapshot / bad prices JSON
    assert client.get("/api/v1/research/picks/performance",
                      params={"board": "nope"}).status_code == 400
    assert client.get("/api/v1/research/picks/performance",
                      params={"date": "2026-01-01"}).status_code == 404
    assert client.get("/api/v1/research/picks/performance",
                      params={"prices": "not-json"}).status_code == 400
