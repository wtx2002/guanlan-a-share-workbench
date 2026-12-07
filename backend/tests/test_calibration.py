"""Pick win-rate self-calibration by dimension."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import calibration, picks_history, trading_calendar


def _picks(items):
    return {"short": items, "long": [], "scoring_version": "v2",
            "snapshot_id": "s", "as_of": "2026-11-02 10:00:00"}


def _item(code, symbol, market_score):
    return {"code": code, "symbol": symbol, "name": code,
            "price": 10.0, "score": 70, "pct": 1.0,
            "breakdown": {
                "market": {"score": market_score, "missing": False},
                "news": {"score": 0, "missing": True},
                "institution": {"score": 50, "missing": False},
                "volume": {"score": 50, "missing": False}}}


def test_calibration_buckets_and_suggestion(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    dates = trading_calendar.trading_days_after("2026-10-30", 25)[:25]
    prices = {"sz000001": {}, "sz000002": {}, "sh000001": {}}
    for date in dates:
        picks_history.save_all(_picks([
            _item("000001", "sz000001", 90),
            _item("000002", "sz000002", 10)]), date=date)
        for i, day in enumerate(
                trading_calendar.trading_days_after(date, 20), 1):
            prices["sz000001"][day] = 10.0 * (1 + 0.01 * i)
            prices["sz000002"][day] = 10.0 * (1 - 0.01 * i)
            prices["sh000001"][day] = 100.0
        prices["sh000001"][date] = 100.0

    def fetcher(symbol, count):
        bars = [{"date": d, "close": c, "raw_close": c}
                for d, c in sorted(prices.get(symbol, {}).items())]
        if not bars:
            raise RuntimeError(symbol)
        return symbol, bars, "synthetic"

    result = calibration.evaluate(daily_fetcher=fetcher)
    market5 = result["dimensions"]["market"]["horizons"]["5"]
    assert market5["high"]["count"] >= 20
    assert market5["high"]["win_rate_pct"] == 100.0
    assert market5["low"]["win_rate_pct"] == 0.0
    assert result["dimensions"]["news"]["horizons"]["5"]["low"][
        "count"] == 0  # missing dimension excluded
    assert any(s["dimension"] == "market"
               and s["action"] == "consider_increase"
               for s in result["suggestions"])


def test_calibration_insufficient(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    result = calibration.evaluate(
        daily_fetcher=lambda s, c: (_ for _ in ()).throw(
            RuntimeError("no")))
    assert result["status"] == "insufficient_data"
    assert result["suggestions"] == []


def test_discipline_attribution_none_group_normalized(monkeypatch):
    # Regression: None close_reason/plan_source mixed with str keys
    # made sorted(groups.items()) raise TypeError.
    closed = [
        {"realized_pct": 5.0, "realized_pnl": 50.0,
         "close_reason": None, "plan_source": None},
        {"realized_pct": 1.0, "realized_pnl": 10.0,
         "close_reason": "", "plan_source": ""},
        {"realized_pct": -2.0, "realized_pnl": -20.0,
         "close_reason": "止损", "plan_source": "长线榜"},
    ]
    monkeypatch.setattr(database, "list_positions",
                        lambda status=None: closed)
    attr = calibration.discipline_attribution()
    by_reason = {row["group"]: row
                 for row in attr["by_close_reason"]}
    assert by_reason["未标注"]["count"] == 2
    assert by_reason["止损"]["count"] == 1
    by_source = {row["group"]: row
                 for row in attr["by_plan_source"]}
    assert by_source["未标注"]["count"] == 2
    assert by_source["长线榜"]["count"] == 1
