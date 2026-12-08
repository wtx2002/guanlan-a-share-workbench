"""Sentiment temperature daily history."""
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import discipline, sentiment

TZ = ZoneInfo("Asia/Shanghai")


def _stock(code, price, prev=10.0, high=None, pct=None):
    return {"code": code, "name": code, "price": price,
            "prev_close": prev, "high": high if high is not None else price,
            "pct": pct if pct is not None else (price / prev - 1) * 100,
            "amount": 1e8}


def test_sentiment_compute_broken_and_consecutive(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    day1 = {"000001": _stock("000001", 11.0),
            "000002": _stock("000002", 10.5, high=11.0),
            "000003": _stock("000003", 9.0)}
    row1 = sentiment.record(
        day1, now=datetime(2026, 12, 4, 15, 0, tzinfo=TZ))
    assert row1["limit_up"] == 1
    assert row1["broken_board"] == 1
    assert row1["broken_rate_pct"] == 50.0
    assert row1["limit_down"] == 1
    assert row1["max_consecutive"] == 1
    day2 = {"000001": _stock("000001", 12.1, prev=11.0),
            "000002": _stock("000002", 10.0)}
    row2 = sentiment.record(
        day2, now=datetime(2026, 12, 7, 15, 0, tzinfo=TZ))
    assert row2["max_consecutive"] == 2
    hist = sentiment.history()
    assert [i["date"] for i in hist["items"]] == [
        "2026-12-04", "2026-12-07"]
    assert hist["current_percentile"] is None  # <5 days, no fake pct
    assert "炸板" in hist["basis"]


def test_sentiment_label_bands():
    assert sentiment.label(85) == "沸腾"
    assert sentiment.label(50) == "中性"
    assert sentiment.label(10) == "冰点"


def test_sentiment_golden_vector_shared_with_online():
    """Canonical口径 shared with the online workbench: same inputs
    must give the same temperature and position cap on both sides."""
    stocks = {}
    seq = iter(range(600000, 700000))

    def add(n, price, pct, high=None):
        for _ in range(n):
            code = str(next(seq))
            stocks[code] = _stock(code, price, high=high, pct=pct)

    add(60, 11.0, 10.0)                 # limit up
    add(25, 10.5, 5.0, high=11.0)       # broken board
    add(1915, 10.1, 1.0)                # other up
    add(3000, 9.915, -0.85)             # down, median -0.85
    row = sentiment.compute(stocks, "2026-12-08")
    assert (row["up"], row["down"]) == (2000, 3000)
    assert row["limit_up"] == 60 and row["broken_board"] == 25
    assert row["median_pct"] == -0.85
    assert row["temperature"] == 50.49
    assert discipline.sentiment_cap_pct(row["temperature"]) == 70.0
    for temp, cap in [(19.99, 30.0), (20, 50.0), (34.99, 50.0),
                      (35, 70.0), (42.2, 70.0), (59.99, 70.0),
                      (60, 85.0)]:
        assert discipline.sentiment_cap_pct(temp) == cap
    assert discipline.sentiment_cap_pct(None) is None
