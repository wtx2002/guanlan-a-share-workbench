"""Turn32 merge: KB persona entries, price alerts, selftest/digest."""
import os
import sqlite3
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import database, main
from app.services import alerts as alert_svc
from app.services import knowledge as kb
from app.services import ops as ops_svc
from app.services.market import MarketState

TZ = ZoneInfo("Asia/Shanghai")
STOCKS = {"600519": {"symbol": "sh600519", "code": "600519",
                     "name": "贵州茅台", "price": 10.0, "pct": 1.0,
                     "amount": 1e9, "high": 10.5, "low": 9.5}}


def _fresh_stocks():
    qt = datetime.now(TZ).isoformat()
    return {code: {**row, "quote_time": qt}
            for code, row in STOCKS.items()}


def _fresh_db(tmp_path):
    database.init_db(str(tmp_path / "t.db"))


# ---- 1. knowledge base +6 persona entries: 104 -> 110 ----

def test_kb_persona_entries_110():
    data = kb.load_kb()
    assert len(data["entries"]) == 110
    assert len(kb.entries("ashare")) == 14
    for i in range(9, 15):
        entry = kb.get_entry(f"ashare-{i:02d}")
        assert entry and entry["category"] == "ashare"
        assert entry["subject"].startswith("人设")
        for field in ("title", "core", "rules", "scenarios",
                      "pitfalls", "system_mapping", "tags"):
            assert entry[field], (entry["id"], field)
    ids = [e["id"] for e in data["entries"]]
    assert ids.index("ashare-09") == ids.index("ashare-08") + 1
    assert ids.index("ashare-14") == ids.index("ashare-09") + 5
    md_path = os.path.join(os.path.dirname(kb.kb_path()),
                           "guanlan-knowledge-base.md")
    md = open(md_path, encoding="utf-8").read()
    assert md.count("\n### ") + md.startswith("### ") == 110 or \
        md.count("### ") == 110
    for i in range(9, 15):
        assert kb.get_entry(f"ashare-{i:02d}")["title"] in md


# ---- 2. price alerts: CRUD + evaluate once + validation ----

def test_price_alerts_crud_evaluate_once(tmp_path):
    _fresh_db(tmp_path)
    down = alert_svc.create("600519", "跌破", 9.5, note="支撑位",
                            stocks=STOCKS)
    assert down["symbol"] == "sh600519" and down["name"] == "贵州茅台"
    assert down["direction"] == "down" and not down["triggered"]
    up = alert_svc.create("sh600519", "up", 10.5, note="压力位",
                          stocks=STOCKS)
    fresh = _fresh_stocks()
    assert alert_svc.evaluate(fresh) == []  # 10.0 between 9.5/10.5
    dipped = {"600519": {**fresh["600519"], "price": 9.4}}
    hit = alert_svc.evaluate(dipped)
    assert [a["id"] for a in hit] == [down["id"]]
    assert hit[0]["triggered"] and hit[0]["triggered_price"] == 9.4
    assert alert_svc.evaluate(dipped) == []  # only once
    items = alert_svc.listing(dipped)
    assert len(items) == 2
    assert len(alert_svc.listing(dipped, include_triggered=False)) == 1
    assert alert_svc.remove(up["id"]) is True
    assert alert_svc.remove(up["id"]) is False
    assert [a["id"] for a in alert_svc.listing(dipped)] == [down["id"]]


def test_price_alerts_validation(tmp_path):
    _fresh_db(tmp_path)
    for args in [("600519", "sideways", 10), ("600519", "up", 0),
                 ("600519", "up", -1), ("abc", "up", 10),
                 ("600519", "up", "x")]:
        try:
            alert_svc.create(*args)
            raise AssertionError(f"should reject {args}")
        except ValueError:
            pass
    assert alert_svc.listing({}) == []


def test_migration_0003_fresh_and_preexisting_db(tmp_path):
    fresh = str(tmp_path / "fresh.db")
    database.init_db(fresh)
    conn = sqlite3.connect(fresh)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    version = conn.execute("SELECT version_num FROM alembic_version"
                           ).fetchone()[0]
    conn.close()
    assert "price_alerts" in tables and version == "0017_acceptance_reports"
    # Pre-Alembic style DB (only an old table) upgrades without data loss.
    old = str(tmp_path / "old.db")
    conn = sqlite3.connect(old)
    conn.execute("CREATE TABLE notes(id INTEGER PRIMARY KEY, ts INTEGER,"
                 " title TEXT, body TEXT, tags TEXT)")
    conn.execute("INSERT INTO notes VALUES(1,0,'旧笔记','x','[]')")
    conn.commit(); conn.close()
    database.init_db(old)
    assert database.list_notes()[0]["title"] == "旧笔记"
    assert database.list_price_alerts() == []


def test_alerts_api():
    with TestClient(main.app) as client:
        main.state.stocks = _fresh_stocks()
        r = client.post("/api/v1/alerts", json={
            "symbol": "sh600519", "direction": "down", "price": 10.5,
            "name": "贵州茅台", "note": "支撑位"})
        assert r.status_code == 201, r.text
        alert_id = r.json()["id"]
        try:
            # GET 只读不触发；采集器评估（POST evaluate）才触发
            items = client.get("/api/v1/alerts").json()["items"]
            assert not [a for a in items if a["id"] == alert_id][0]["triggered"]
            assert client.post(
                "/api/v1/alerts/evaluate").json()["count"] == 1
            items = client.get("/api/v1/alerts").json()["items"]
            mine = [a for a in items if a["id"] == alert_id][0]
            assert mine["triggered"] and mine["current_price"] == 10.0
            assert "不自动下单" in client.get(
                "/api/v1/alerts").json()["disclaimer"]
            assert client.post("/api/v1/alerts", json={
                "symbol": "sh600519", "direction": "bad",
                "price": 1}).status_code == 400
            assert client.post(
                "/api/v1/alerts/evaluate").json()["count"] == 0
        finally:
            assert client.delete(
                f"/api/v1/alerts/{alert_id}").status_code == 200
        assert client.delete(f"/api/v1/alerts/{alert_id}").status_code == 404


# ---- 3. selftest + watchlist-only digest ----

def test_selftest_structure(tmp_path):
    _fresh_db(tmp_path)
    database.save_health("sina_market", True, int(time.time()))
    database.save_health("news", False, int(time.time()), error="boom")
    state = MarketState()
    state.stocks = dict(STOCKS)
    state.collecting = True
    state.collector_role = "collector"
    state.updated_at = datetime.now(TZ).isoformat()
    state.quote_time = state.updated_at  # 新鲜度看源报价时间
    r = ops_svc.selftest(state)
    checks = {c["name"]: c for c in r["checks"]}
    assert set(checks) == {"database", "quotes_freshness", "collector",
                           "sources", "knowledge"}
    assert checks["database"]["ok"]
    assert checks["database"]["counts"]["price_alerts"] == 0
    assert checks["quotes_freshness"]["ok"]
    assert checks["collector"]["ok"] and checks["collector"]["role"] == "collector"
    assert not checks["sources"]["ok"] and "news" in checks["sources"]["detail"]
    assert checks["knowledge"]["entries"] == 110
    assert r["ok"] is False  # one unhealthy source fails overall


def test_push_digest_watchlist_only(tmp_path):
    _fresh_db(tmp_path)
    now = int(time.time())
    state = MarketState()
    qt = datetime.fromtimestamp(now, TZ).isoformat()
    state.stocks = {**{c: {**r, "quote_time": qt}
                       for c, r in STOCKS.items()},
                    "000001": {"symbol": "sz000001", "code": "000001",
                               "name": "平安银行", "price": 11.0,
                               "quote_time": qt}}
    # Empty watchlist: nothing leaks from the full market.
    database.save_anomaly(now, {"kind": "surge", "code": "600519",
                                "name": "贵州茅台", "pct": 3.0, "ts": now})
    empty = ops_svc.push_digest(state, now_ts=now)
    assert empty["watchlist_count"] == 0
    assert empty["anomalies"] == [] and empty["news"] == []
    assert empty["alerts"] == []

    database.add_watch("sh600519", "600519", "贵州茅台")
    database.save_anomaly(now, {"kind": "surge", "code": "000001",
                                "name": "平安银行", "pct": 4.0, "ts": now})
    database.save_anomaly(now - 3600, {"kind": "surge", "code": "600519",
                                       "name": "贵州茅台", "pct": 5.0,
                                       "ts": now - 3600})  # out of window
    news = [
        {"source": "announcement", "credibility": "official", "score": 8,
         "time": "t", "text": "茅台公告利好", "hash": "h1",
         "stocks": [{"symbol": "sh600519", "name": "贵州茅台"}]},
        {"source": "rumor", "credibility": "rumor_unverified", "score": 9,
         "time": "t", "text": "茅台传闻", "hash": "h2",
         "stocks": [{"symbol": "sh600519", "name": "贵州茅台"}]},
        {"source": "sina", "credibility": "media", "score": 8,
         "time": "t", "text": "平安新闻", "hash": "h3",
         "stocks": [{"symbol": "sz000001", "name": "平安银行"}]},
    ]
    for item in news:
        database.save_news(now, item)
    alert_svc.create("sh600519", "down", 10.5, stocks=state.stocks)
    alert_svc.create("sz000001", "down", 11.5, stocks=state.stocks)

    r = ops_svc.push_digest(state, minutes=30, now_ts=now)
    assert r["watchlist_count"] == 1
    assert [a["code"] for a in r["anomalies"]] == ["600519"]
    assert [n["text"] for n in r["news"]] == ["茅台公告利好"]  # 传闻/非自选剔除
    assert [a["code"] for a in r["alerts"]] == ["600519"]
    assert "自选异动 1 条" in r["summary"]


def test_selftest_digest_api():
    with TestClient(main.app) as client:
        r = client.get("/api/v1/system/selftest")
        assert r.status_code == 200
        assert {c["name"] for c in r.json()["checks"]} >= {
            "database", "quotes_freshness", "collector", "sources"}
        r = client.get("/api/v1/push/digest?minutes=30&limit=10")
        assert r.status_code == 200
        body = r.json()
        assert body["window_minutes"] == 30
        watch_codes = {w["code"] for w in body["watchlist"]}
        assert all(a["code"] in watch_codes for a in body["anomalies"])
        assert client.get("/api/v1/push/digest?minutes=1").status_code == 422
