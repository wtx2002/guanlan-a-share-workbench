"""Trading calendar (XSHG), source records, evidence archive."""
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.collector import in_collect_window, in_trading_window
from app.services import (evidence_archive, picks_history, snapshot,
                          trading_calendar, trend)

TZ = ZoneInfo("Asia/Shanghai")


def test_national_day_next_trading_day():
    # Acceptance: first session after 2026-09-30 is 2026-10-08,
    # not 2026-10-01 (exchange_calendars XSHG).
    assert trading_calendar.next_trading_day("2026-09-30") == "2026-10-08"
    assert not trading_calendar.is_trading_day("2026-10-01")
    assert trading_calendar.is_trading_day("2026-10-08")
    assert picks_history.trading_days_after("2026-09-30", 3) == [
        "2026-10-08", "2026-10-09", "2026-10-12"]
    assert not picks_history.is_trading_day("2026-10-01")


def test_scheduler_and_phase_respect_holiday():
    holiday = datetime(2026, 10, 1, 10, 0, tzinfo=TZ)  # Thursday
    assert not in_trading_window(holiday)
    assert not in_collect_window(holiday)
    assert snapshot.trading_phase(holiday) == "holiday"
    session = datetime(2026, 10, 8, 10, 0, tzinfo=TZ)
    assert in_trading_window(session)
    assert snapshot.trading_phase(session) == "morning"


def test_source_records_fallback_reason(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    quote = {"symbol": "sz002439", "code": "002439", "price": 15.66,
             "pct": 6.46, "prev_close": 14.71, "amount": 2.3e9}
    bars = [{"date": f"2026-11-{d:02d}", "open": 12, "close": 12,
             "high": 12.5, "low": 11.5, "volume": 1,
             "raw_close": 12, "raw_high": 12.5, "raw_low": 11.5}
            for d in range(2, 27) if d not in (7, 8, 14, 15, 21, 22)]
    ctx = trend.fetch_trend_context(
        quote, moment=datetime(2026, 12, 3, 15, 0, tzinfo=TZ),
        daily_fetcher=lambda sym, count: (sym, bars, "sina"),
        ths_fetcher=lambda sym, *a: [
            {"time": "2026-12-02 15:00", "price": 14.71}],
        minute_fetcher=lambda sym, *a: [
            {"time": "2026-12-03 15:00", "price": 15.66,
             "high": 15.98, "low": 15.4}])
    records = {(r["segment"], r["source"]): r
               for r in ctx["source_records"]}
    assert records[("daily", "sina")]["granularity"] == "1d"
    assert "切新浪" in records[("daily", "sina")]["fallback_reason"]
    assert records[("intraday", "persisted_snapshot")]["status"] \
        == "empty"
    assert records[("intraday", "ths_time")]["status"] == "skipped"
    assert records[("intraday", "sina_15min")]["status"] == "used"
    assert records[("intraday", "sina_15min")]["granularity"] == "15min"


def test_evidence_archive_roundtrip_and_hash(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    payload = {"evidence": [{"id": "f1", "text": "营收99亿"}],
               "score": 57}
    meta = evidence_archive.archive(
        "research_report", payload, symbol="sz002439",
        research_as_of="2026-12-03T15:00:00+08:00",
        snapshot_id="snap1", score_version="v2")
    assert meta["config_version"] == evidence_archive.CONFIG_VERSION
    row = database.get_evidence_archive(meta["archive_id"])
    assert row["payload"] == payload
    assert evidence_archive.evidence_hash(row["payload"]) \
        == row["evidence_hash"] == meta["evidence_hash"]
    listed = database.list_evidence_archive(symbol="sz002439")
    assert listed and listed[0]["archive_id"] == meta["archive_id"]
    assert "payload" not in listed[0]


def test_picks_snapshot_records_config_and_hash(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(
        {"short": [{"code": "002439", "price": 15.66}], "long": [],
         "scoring_version": "v2", "snapshot_id": "s1",
         "as_of": "2026-12-03 15:00:00"}, date="2026-12-03")
    meta = database.get_picks_snapshot_meta("2026-12-03", "short")
    assert meta["config_version"] == evidence_archive.CONFIG_VERSION
    assert len(meta["evidence_hash"]) == 64
