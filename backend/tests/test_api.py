import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import database, main
from app.services import stock_search


def test_api_endpoints(monkeypatch):
    stock_search._fail_ts = 0.0
    # No network in tests: empty symbol cache + empty full listing;
    # search then falls back to whatever live rows exist.
    monkeypatch.setattr(database, "load_symbol_cache", lambda: ([], 0))
    monkeypatch.setattr(stock_search.sina, "fetch_symbol_list",
                        lambda node="hs_a": [])
    with TestClient(main.app) as client:
        main.state.stocks = {"600519": {
            "symbol": "sh600519", "code": "600519", "name": "贵州茅台",
            "price": 1500.0, "pct": 1.25, "amount": 3.2e9,
            "high": 1510.0, "low": 1480.0, "open": 1490.0,
            "prev_close": 1481.5}}
        main.state.sectors = {"new_a": {
            "code": "new_a", "kind": "industry", "name": "酿酒行业",
            "count": 20, "pct": 2.1, "amount": 5e10,
            "leader": "贵州茅台", "leader_pct": 1.25,
            "leader_symbol": "sh600519"}}
        r = client.get("/api/v1/market/overview")
        assert r.status_code == 200 and r.json()["up"] == 1
        r = client.get("/api/v1/quotes?q=600519")
        assert r.json()["total"] == 1
        r = client.get("/api/v1/stocks/sh600519")
        assert r.json()["quote"]["name"] == "贵州茅台"
        r = client.get("/api/v1/boards?kind=industry")
        assert r.json()["items"][0]["name"] == "酿酒行业"
        assert client.get("/api/v1/anomalies").status_code == 200
        assert client.get("/api/v1/events").status_code == 200
        assert client.get("/api/v1/system/sources").status_code == 200
        # listing source down (mocked empty) -> 502, not a fake 404
        assert client.get("/api/v1/stocks/sh000001").status_code == 502
