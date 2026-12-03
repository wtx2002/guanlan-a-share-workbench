"""Initial schema: existing tables + settings/state/cooldown/watchlist.

Uses CREATE TABLE IF NOT EXISTS so upgrading a pre-Alembic database
(tables already present, no alembic_version row) is safe.

Revision ID: 0001_initial
Revises:
"""
from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TABLES = [
    """CREATE TABLE IF NOT EXISTS minute_aggregates(
      minute TEXT PRIMARY KEY, up INTEGER, down INTEGER, flat INTEGER,
      total_amount REAL, median_pct REAL, stock_count INTEGER)""",
    """CREATE TABLE IF NOT EXISTS anomaly_events(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, kind TEXT, code TEXT,
      name TEXT, payload TEXT)""",
    """CREATE TABLE IF NOT EXISTS news_events(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, source TEXT,
      score INTEGER, text TEXT, payload TEXT, hash TEXT UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS source_health(
      source TEXT PRIMARY KEY, ok INTEGER, last_success INTEGER,
      last_error TEXT, latency_ms INTEGER)""",
    """CREATE TABLE IF NOT EXISTS notes(
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER, title TEXT,
      body TEXT, tags TEXT)""",
    """CREATE TABLE IF NOT EXISTS symbol_cache(
      symbol TEXT PRIMARY KEY, code TEXT, name TEXT, updated_at INTEGER)""",
    # New in this revision: persisted settings / app state / cooldowns /
    # watchlist, so key state survives restarts (was memory-only).
    """CREATE TABLE IF NOT EXISTS settings(
      key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER)""",
    """CREATE TABLE IF NOT EXISTS app_state(
      key TEXT PRIMARY KEY, value TEXT, updated_at INTEGER)""",
    """CREATE TABLE IF NOT EXISTS alert_cooldowns(
      key TEXT PRIMARY KEY, ts INTEGER)""",
    """CREATE TABLE IF NOT EXISTS watchlist(
      symbol TEXT PRIMARY KEY, code TEXT, name TEXT, added_at INTEGER)""",
]


def upgrade():
    for ddl in TABLES:
        op.execute(ddl)


def downgrade():
    for name in ("watchlist", "alert_cooldowns", "app_state", "settings",
                 "symbol_cache", "notes", "source_health", "news_events",
                 "anomaly_events", "minute_aggregates"):
        op.execute(f"DROP TABLE IF EXISTS {name}")
