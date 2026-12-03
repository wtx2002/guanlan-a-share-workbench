import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"
os.environ["GUANLAN_DB"] = os.path.join(
    os.path.dirname(__file__), "test_guanlan.db")

from fastapi.testclient import TestClient

from app import database, main
from app.services import stock_search

DAS = {"symbol": "sz002421", "code": "002421", "name": "达实智能",
       "price": 3.5, "pct": 1.2, "amount": 2.0e8, "high": 3.6,
       "low": 3.4, "open": 3.45, "prev_close": 3.46}


def test_rank_rows_fuzzy():
    rows = [DAS,
            {"symbol": "sz002422", "code": "002422", "name": "科伦药业",
             "amount": 9e8},
            {"symbol": "sh600519", "code": "600519", "name": "贵州茅台",
             "amount": 3e9}]
    assert stock_search.rank_rows(rows, "达实智能")[0]["code"] == "002421"
    assert stock_search.rank_rows(rows, "达实")[0]["code"] == "002421"
    assert stock_search.rank_rows(rows, "002421")[0]["name"] == "达实智能"
    assert stock_search.rank_rows(rows, "sz002421")[0]["code"] == "002421"
    assert stock_search.rank_rows(rows, "不存在的股") == []


def test_search_empty_snapshot_full_listing(monkeypatch):
    """Off-hours regression: empty snapshot must still find 达实智能."""
    stock_search._fail_ts = 0.0
    monkeypatch.setattr(database, "load_symbol_cache", lambda: ([], 0))
    monkeypatch.setattr(stock_search.sina, "fetch_symbol_list",
                        lambda node="hs_a": [DAS])
    with TestClient(main.app) as client:
        main.state.stocks = {}
        for q in ("达实智能", "002421", "达实", "sz002421"):
            r = client.get("/api/v1/quotes", params={"q": q})
            assert r.status_code == 200, q
            assert r.json()["items"][0]["code"] == "002421", q
            assert r.json()["items"][0]["name"] == "达实智能", q
        r = client.get("/api/v1/stocks/sz002421")
        assert r.status_code == 200
        assert r.json()["quote"]["name"] == "达实智能"


def test_search_fresh_symbol_cache(monkeypatch):
    symbols = [{"symbol": f"sz{300000 + i}", "code": str(300000 + i),
                "name": f"样本{i}"} for i in range(3000)]
    symbols.append({"symbol": "sz002421", "code": "002421",
                    "name": "达实智能"})
    monkeypatch.setattr(database, "load_symbol_cache",
                        lambda: (symbols, int(time.time())))
    monkeypatch.setattr(stock_search.sina, "fetch_quotes_batch",
                        lambda matched: [DAS])
    monkeypatch.setattr(
        stock_search.sina, "fetch_symbol_list",
        lambda node="hs_a": (_ for _ in ()).throw(
            AssertionError("must use cache, not full listing")))
    with TestClient(main.app) as client:
        main.state.stocks = {}
        r = client.get("/api/v1/quotes", params={"q": "达实智能"})
        assert r.json()["items"][0]["code"] == "002421"
        assert r.json()["items"][0]["price"] == 3.5
        # single search must not pollute the full-market state
        # (diagnosis P0-5: summary flipped to 1 stock)
        assert "002421" not in main.state.stocks
