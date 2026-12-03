"""Same-day picks versions + calendar-uncovered performance pause."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["GUANLAN_NO_COLLECT"] = "1"

from app import database
from app.services import picks_history, trading_calendar


def _picks(codes):
    return {"short": [{"code": c, "name": c, "price": 10.0,
                       "score": 50} for c in codes],
            "long": [], "scoring_version": "v2",
            "snapshot_id": "s", "as_of": "2026-12-03 10:00:00"}


def test_same_day_two_saves_both_versions_kept(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    r1 = picks_history.save_all(_picks(["000001", "000002"]),
                                date="2026-12-03")
    r2 = picks_history.save_all(_picks(["000002", "000003"]),
                                date="2026-12-03")
    assert r1["versions"]["short"]["version"] == 1
    assert r2["versions"]["short"]["version"] == 2
    assert (r1["versions"]["short"]["version_id"]
            != r2["versions"]["short"]["version_id"])
    versions = database.list_picks_versions("2026-12-03", "short")
    assert [v["version"] for v in versions] == [1, 2]
    # First version not overwritten; default read is latest.
    assert [i["code"] for i in database.get_picks_snapshot(
        "2026-12-03", "short", version=1)] == ["000001", "000002"]
    assert [i["code"] for i in database.get_picks_snapshot(
        "2026-12-03", "short")] == ["000002", "000003"]
    # Intraday before/after comparison within the same day.
    diff = picks_history.compare("short", "2026-12-03", "2026-12-03",
                                 version_from=1, version_to=2)
    assert diff["version_from"] == 1 and diff["version_to"] == 2
    assert [x["code"] for x in diff["new"]] == ["000003"]
    assert [x["code"] for x in diff["dropped"]] == ["000001"]
    # list_picks_snapshots carries both versions.
    assert len([s for s in database.list_picks_snapshots("short")
                if s["date"] == "2026-12-03"]) == 2


def test_calendar_uncovered_after_2027():
    # Coverage extended through 2027 (State Council 2027 schedule).
    assert trading_calendar.is_covered("2027-12-31")
    assert not trading_calendar.is_covered("2028-01-03")
    assert trading_calendar.next_trading_day("2027-12-31") is None
    assert trading_calendar.trading_days_after(
        "2027-12-30", 5) == ["2027-12-31"]
    assert picks_history.trading_days_after("2028-01-03", 3) == []
    info = trading_calendar.calendar_info()
    assert info["coverage_end"] == "2027-12-31"


def test_performance_paused_past_coverage(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(_picks(["000001"]), date="2027-12-30")
    result = picks_history.board_performance(
        "short", "2027-12-30",
        prices_by_code={"000001": [11.0] * 20},
        benchmark_entry_price=100.0,
        benchmark_prices=[101.0] * 20)
    cal = result["calendar"]
    assert cal["calendar_uncovered"] is True
    assert cal["status"] == "日历未覆盖"
    assert cal["target_dates"] == {"1": "2027-12-31"}
    horizons = result["items"][0]["horizons"]
    assert horizons["1"]["status"] == "ok"  # covered horizon computes
    for h in ("5", "20"):
        assert horizons[h]["status"] == "insufficient_data"
        assert "calendar_uncovered" in horizons[h]["reason"]
        assert "日历未覆盖" in horizons[h]["reason"]
        assert horizons[h]["return_pct"] is None
    assert result["summary"]["5"]["status"] == "insufficient_data"


def test_performance_entry_past_coverage_all_paused(tmp_path):
    database.init_db(str(tmp_path / "t.db"))
    picks_history.save_all(_picks(["000001"]), date="2028-01-03")
    result = picks_history.board_performance(
        "short", "2028-01-03",
        prices_by_code={"000001": [11.0] * 20},
        benchmark_entry_price=100.0,
        benchmark_prices=[101.0] * 20)
    assert result["calendar"]["status"] == "日历未覆盖"
    assert result["calendar"]["target_dates"] == {}
    for h in ("1", "5", "20"):
        row = result["items"][0]["horizons"][h]
        assert row["status"] == "insufficient_data"
        assert "calendar_uncovered" in row["reason"]


def test_legacy_unique_table_migrates_to_versions(tmp_path):
    # Pre-0009 DB: UNIQUE(date,board), no version column, one row.
    import sqlite3
    path = str(tmp_path / "legacy.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE picks_snapshots(id INTEGER PRIMARY KEY"
        " AUTOINCREMENT, date TEXT, board TEXT, payload TEXT,"
        " created_at INTEGER, UNIQUE(date, board))")
    conn.execute(
        "INSERT INTO picks_snapshots(date,board,payload,created_at)"
        " VALUES('2026-12-03','short','[{\"code\":\"000001\"}]',1)")
    conn.execute(
        "CREATE TABLE alembic_version(version_num VARCHAR(32)"
        " NOT NULL PRIMARY KEY)")
    conn.execute("INSERT INTO alembic_version VALUES"
                 "('0008_evidence_archive')")
    conn.commit()
    conn.close()
    database.init_db(path)
    meta = database.get_picks_snapshot_meta("2026-12-03", "short")
    assert meta["version"] == 1
    assert meta["items"] == [{"code": "000001"}]
    ver = database.save_picks_snapshot(
        "2026-12-03", "short", [{"code": "000002"}])
    assert ver["version"] == 2
    assert len(database.list_picks_versions(
        "2026-12-03", "short")) == 2
