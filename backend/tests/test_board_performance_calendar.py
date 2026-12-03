"""Board performance trading-calendar alignment.

Regression contract:
* a missing stored snapshot day is a None gap (insufficient_data),
  never filled by shifting the next snapshot into its position;
* a stock that dropped off the board is still tracked via
  independent daily bars (injected fetcher, bar date = actual
  trading day);
* weekends are not trading days;
* benchmark falls back to index daily bars (source named) only when
  the caller supplied neither entry nor prices.
All daily data is injected; no network.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import picks_history

# 2026-12-01 Tue, 02 Wed, 03 Thu, 04 Fri, 05 Sat, 06 Sun, 07 Mon,
# 08 Tue, 09 Wed, 10 Thu, 11 Fri


def _fresh_db(tmp_path):
    database.init_db(str(tmp_path / "t.db"))


def _unavailable_daily(symbol, count):
    raise RuntimeError("daily bars unavailable in test")


def _save(date, items):
    picks_history.save_all(
        {"short": items, "long": [], "scoring_version": "v1",
         "snapshot_id": f"s-{date}", "as_of": f"{date} 15:00:00"},
        date=date)


def _item(code, price, score=70):
    return {"code": code, "symbol": f"sz{code}", "name": code,
            "score": score, "price": price}


def test_missing_snapshot_day_is_gap_not_shifted(tmp_path):
    _fresh_db(tmp_path)
    _save("2026-12-01", [_item("000001", 10.0)])
    # 2026-12-02 (entry+1 trading day) snapshot missing; the next
    # stored snapshot must NOT become the day-1 price.
    for date, price in [("2026-12-03", 99.0), ("2026-12-04", 11.4),
                        ("2026-12-07", 11.6), ("2026-12-08", 12.0)]:
        _save(date, [_item("000001", price)])
    result = picks_history.board_performance(
        "short", "2026-12-01", benchmark_entry_price=100.0,
        benchmark_prices=[101.0, 102.0, 103.0, 104.0, 105.0],
        daily_fetcher=_unavailable_daily)
    assert result["price_source"] == "stored_snapshots"
    assert result["missing_snapshot_dates"] == ["2026-12-02"]
    assert result["calendar"]["missing_snapshot_dates"] == \
        ["2026-12-02"]
    day1 = result["items"][0]["horizons"]["1"]
    assert day1["status"] == "insufficient_data"
    assert day1["date"] == "2026-12-02"
    assert day1["gap"] is True
    assert day1["price"] is None  # not the 99.0 next-snapshot price
    assert day1["return_pct"] is None
    assert "missing_snapshot_gap" in day1["reason"]
    # later horizons stay on their own calendar dates, unshifted
    day5 = result["items"][0]["horizons"]["5"]
    assert day5["date"] == "2026-12-08"
    assert day5["status"] == "ok"
    assert day5["price"] == 12.0
    assert day5["relative_return_pct"] == 15.0


def _daily_fetcher(bars_by_symbol, calls=None):
    def fetch(symbol, count):
        if calls is not None:
            calls.append(symbol)
        if symbol not in bars_by_symbol:
            raise RuntimeError(f"no bars for {symbol}")
        bars = [{"date": d, "close": c}
                for d, c in bars_by_symbol[symbol]]
        return symbol, bars, "fake_daily"
    return fetch


def test_dropped_stock_tracked_via_daily_bars(tmp_path):
    _fresh_db(tmp_path)
    _save("2026-12-01", [_item("000001", 10.0),
                         _item("000002", 20.0, score=65)])
    # 000002 drops off the board after entry day
    _save("2026-12-02", [_item("000001", 11.0)])
    _save("2026-12-08", [_item("000001", 12.0)])
    fetcher = _daily_fetcher({
        "sz000001": [("2026-12-01", 10.0), ("2026-12-02", 11.0),
                     ("2026-12-08", 12.0)],
        "sz000002": [("2026-12-01", 20.0), ("2026-12-02", 22.0),
                     ("2026-12-03", 22.5), ("2026-12-04", 23.0),
                     ("2026-12-07", 23.5), ("2026-12-08", 24.0)],
    })
    result = picks_history.board_performance(
        "short", "2026-12-01", benchmark_entry_price=100.0,
        benchmark_prices=[101.0, 102.0, 103.0, 104.0, 105.0],
        daily_fetcher=fetcher)
    assert result["price_source"] == "daily_bars"
    dropped = result["items"][1]
    assert dropped["code"] == "000002"
    assert dropped["price_source"] == "daily_bars"
    assert dropped["price_source_detail"] == "fake_daily"
    assert dropped["horizons"]["1"]["status"] == "ok"
    assert dropped["horizons"]["1"]["return_pct"] == 10.0
    assert dropped["horizons"]["1"]["relative_return_pct"] == 9.0
    assert dropped["horizons"]["5"]["date"] == "2026-12-08"
    assert dropped["horizons"]["5"]["return_pct"] == 20.0
    assert dropped["horizons"]["5"]["relative_return_pct"] == 15.0
    assert result["summary"]["5"]["count_ok"] == 2


def test_weekend_is_not_a_trading_day(tmp_path):
    # calendar unit level: Fri entry -> Mon is +1, weekend skipped
    assert picks_history.trading_days_after("2026-12-04", 5) == [
        "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10",
        "2026-12-11"]
    assert not picks_history.is_trading_day("2026-12-05")  # Sat
    assert not picks_history.is_trading_day("2026-12-06")  # Sun
    assert picks_history.is_trading_day("2026-12-07")  # Mon
    _fresh_db(tmp_path)
    _save("2026-12-04", [_item("000001", 10.0)])  # Friday entry
    _save("2026-12-05", [_item("000001", 99.0)])  # Saturday: ignored
    _save("2026-12-07", [_item("000001", 11.0)])  # Monday = day 1
    result = picks_history.board_performance(
        "short", "2026-12-04", benchmark_entry_price=100.0,
        benchmark_prices=[101.0],
        daily_fetcher=_unavailable_daily)
    assert result["calendar"]["target_dates"]["1"] == "2026-12-07"
    assert result["missing_snapshot_dates"] == []  # weekend no gap
    day1 = result["items"][0]["horizons"]["1"]
    assert day1["status"] == "ok"
    assert day1["price"] == 11.0  # Monday, not Saturday's 99.0
    assert day1["relative_return_pct"] == 9.0


def test_benchmark_from_index_daily_when_not_provided(tmp_path):
    _fresh_db(tmp_path)
    _save("2026-12-01", [_item("000001", 10.0)])
    calls = []
    fetcher = _daily_fetcher({
        "sz000001": [("2026-12-02", 11.0), ("2026-12-08", 12.0)],
        "sh000001": [("2026-12-01", 100.0), ("2026-12-02", 101.0),
                     ("2026-12-08", 105.0)],
    }, calls=calls)
    result = picks_history.board_performance(
        "short", "2026-12-01", daily_fetcher=fetcher)
    assert result["benchmark_provided"] is False
    assert result["benchmark_available"] is True
    assert result["benchmark_source"] == \
        "index_daily:sh000001:fake_daily"
    assert result["benchmark_symbol"] == "sh000001"
    assert result["benchmark_entry_price"] == 100.0
    horizons = result["items"][0]["horizons"]
    assert horizons["1"]["relative_return_pct"] == 9.0
    assert horizons["5"]["relative_return_pct"] == 15.0

    # provided benchmark keeps the original basis: index not fetched
    calls.clear()
    result = picks_history.board_performance(
        "short", "2026-12-01", benchmark_entry_price=200.0,
        benchmark_prices=[202.0, 202.0, 202.0, 202.0, 210.0],
        daily_fetcher=fetcher)
    assert result["benchmark_provided"] is True
    assert result["benchmark_source"] == "provided"
    assert "sh000001" not in calls
    assert result["items"][0]["horizons"]["1"][
        "relative_return_pct"] == 9.0
    assert result["items"][0]["horizons"]["5"][
        "relative_return_pct"] == 15.0


def test_calendar_discloses_holiday_limitation(tmp_path):
    _fresh_db(tmp_path)
    _save("2026-12-04", [_item("000001", 10.0)])
    result = picks_history.board_performance(
        "short", "2026-12-04", benchmark_entry_price=100.0,
        benchmark_prices=[101.0],
        daily_fetcher=_unavailable_daily)
    calendar = result["calendar"]
    assert calendar["basis"] == \
        "exchange_calendars_XSHG_sessions"
    assert calendar["known_holidays"] == []  # none fabricated
    assert "exchange_calendars 4.13.4" in \
        calendar["known_holiday_coverage"]
    assert "XSHG" in result["method"]
    # an injected known holiday is honoured (fixture date only,
    # not a claim about the real holiday calendar)
    assert picks_history.trading_days_after(
        "2026-12-04", 1, known_holidays={"2026-12-07"}) == \
        ["2026-12-08"]


def test_provided_prices_path_stays_positional(tmp_path):
    _fresh_db(tmp_path)
    _save("2026-12-01", [_item("000001", 10.0)])

    def forbidden(symbol, count):
        raise AssertionError("daily fetcher must not be called")

    result = picks_history.board_performance(
        "short", "2026-12-01",
        prices_by_code={"000001": [11.0] * 20},
        benchmark_entry_price=100.0,
        benchmark_prices=[101.0] * 20,
        daily_fetcher=forbidden)
    assert result["price_source"] == "provided_prices"
    assert result["benchmark_source"] == "provided"
    assert result["items"][0]["horizons"]["20"][
        "relative_return_pct"] == 9.0
