"""Sentiment temperature daily history."""
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import sentiment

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
