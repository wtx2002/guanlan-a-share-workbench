import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import main
from app.services import backtest as bt
from app.services import knowledge as kb


def test_knowledge_load_search_tag():
    data = kb.load_kb()
    assert len(data["entries"]) == 110
    assert len(kb.entries("book")) == 15
    assert len(kb.entries("person")) == 12
    assert kb.entries(q="CANSLIM")
    tags, related = kb.tag_event("某公司业绩预增并签订重大合同", "")
    assert "业绩" in tags and related
    tags, related = kb.tag_event("", "new_limit_up")
    assert "涨停" in tags and related
    assert kb.get_entry("book-01")["title"]
    assert kb.get_entry("nope") is None


def _bars(n=200):
    bars, price = [], 10.0
    for i in range(n):
        drift = 0.004 if i > 60 else -0.001
        price *= (1 + drift + (0.01 if i % 37 == 0 else 0))
        bars.append({"date": f"2026-01-{(i % 28) + 1:02d}",
                     "open": price * 0.999, "close": price,
                     "high": price * 1.01, "low": price * 0.99,
                     "volume": 1000 + (5000 if i % 37 == 0 else 0)})
    return bars


def test_backtest_strategies_and_metrics():
    bars = _bars()
    for strategy in bt.STRATEGIES:
        r = bt.run_backtest(bars, strategy)
        assert r["bars"] == 200
        assert len(r["equity_curve"]) == 200
        assert r["max_drawdown_pct"] <= 0
        assert 0 <= r["win_rate"] <= 100
        assert "不代表未来" in r["disclaimer"]
    assert bt.normalize_symbol("600519") == "sh600519"
    assert bt.normalize_symbol("000001") == "sz000001"
    rows = bt.parse_tencent(
        '{"data":{"sh600519":{"qfqday":[["2026-01-01","10","11","12","9","100"]]}}}',
        "sh600519")
    assert rows[0]["close"] == 11.0


def test_m2_m3_api():
    with TestClient(main.app) as client:
        r = client.get("/api/v1/knowledge?category=ashare")
        assert r.status_code == 200 and len(r.json()["items"]) == 14
        r = client.get("/api/v1/knowledge/book-03")
        assert "CANSLIM" in r.json()["title"]
        assert client.get("/api/v1/knowledge/nope").status_code == 404
        main.state.news = [{"source": "announcement", "score": 8,
                            "text": "公司业绩预增，签订重大合同",
                            "time": "2026-12-03", "keywords": [],
                            "stocks": []}]
        r = client.get("/api/v1/events/analysis")
        item = r.json()["news"][0]
        assert item["related_knowledge"] and item["tags"]
        r = client.post("/api/v1/notes", json={
            "title": "复盘", "body": "异动后未追高", "tags": ["复盘"]})
        note_id = r.json()["id"]
        r = client.get("/api/v1/notes")
        assert any(n["id"] == note_id for n in r.json()["items"])
        assert client.delete(f"/api/v1/notes/{note_id}").status_code == 200
        r = client.get("/api/v1/backtest/strategies")
        assert len(r.json()["items"]) == 4
        assert client.get(
            "/api/v1/backtest?symbol=600519&strategy=bad").status_code == 400
