"""Pre-open auction capture/ranking with honest source labels."""
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import auction

TZ = ZoneInfo("Asia/Shanghai")
ROWS = [
    {"code": "000525", "symbol": "sz000525", "name": "红太阳",
     "price": 5.99, "prev_close": 5.70, "volume": 1e7,
     "amount": 6e7},
    {"code": "600519", "symbol": "sh600519", "name": "贵州茅台",
     "price": 1485.0, "prev_close": 1500.0, "volume": 1e5,
     "amount": 1.5e8},
    {"code": "000001", "symbol": "sz000001", "name": "停牌",
     "price": 0, "prev_close": 10.0, "volume": 0, "amount": 0},
]


def test_auction_build_rankings_and_labels(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    payload = auction.capture(
        ROWS, watchlist_codes=["000525"],
        captured_at=datetime(2026, 12, 7, 9, 20, tzinfo=TZ),
        prev_volumes={"000525": 1e8, "600519": 1e6})
    assert payload["phase"] == "indicative"
    assert payload["source"] == "sina_hq_indicative"
    assert "非交易所官方" in payload["basis"]
    assert payload["stock_count"] == 2
    assert payload["top_pct"][0]["code"] == "000525"
    assert payload["top_amount"][0]["code"] == "600519"
    assert payload["watchlist"][0]["volume_ratio_pct"] == 10.0
    stored = auction.latest()
    assert stored["stored"] is True
    assert stored["date"] == "2026-12-07"


def test_auction_window_and_degrade(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    assert auction.in_auction_window(
        datetime(2026, 12, 7, 9, 20, tzinfo=TZ)) is True
    assert auction.in_auction_window(
        datetime(2026, 12, 5, 9, 20, tzinfo=TZ)) is False
    empty = auction.latest(state_stocks={})
    assert empty["degraded"] is True
    assert empty["stock_count"] == 0
