"""Alembic single-track schema: no embedded DDL in database.py,
fresh DB gets all tables from migrations, pre-Alembic DB upgrades
without losing rows."""
import sqlite3

from app import database


def test_no_embedded_ddl():
    assert not hasattr(database, "SCHEMA")


def test_fresh_db_tables_from_migrations(tmp_path):
    database.init_db(str(tmp_path / "fresh.db"))
    tables = {r[0] for r in database._db().execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"minute_aggregates", "anomaly_events", "news_events",
            "source_health", "notes", "symbol_cache", "settings",
            "app_state", "alert_cooldowns", "watchlist",
            "picks_snapshots", "price_alerts"} <= tables
    cols = [r[1] for r in database._db().execute("PRAGMA table_info(notes)")]
    assert "symbol" in cols  # from migration 0002, not embedded DDL


def test_pre_alembic_db_upgrade_keeps_data(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE notes(id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " ts INTEGER, title TEXT, body TEXT, tags TEXT)")
    conn.execute("INSERT INTO notes(ts,title,body,tags)"
                 " VALUES(1,'old','keep','[]')")
    conn.commit()
    conn.close()
    database.init_db(path)
    notes = database.list_notes()
    assert notes and notes[0]["title"] == "old"
    version = database._db().execute(
        "SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == "0006_research_hypotheses"
