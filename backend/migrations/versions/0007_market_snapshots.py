"""Persisted full-market quote snapshots for historical replay.

market_snapshots stores the collector's validated snapshot bundle
(stocks + sectors + snapshot report, zlib-compressed JSON payload)
throttled to about one row per minute. Replay (board / stock card /
research report with ?as_of=) reads the nearest snapshot with
as_of <= the requested moment; as_of is the snapshot quote_time
(Asia/Shanghai, 'YYYY-MM-DD HH:MM:SS'), never the later collection
or query time, so a 15:00 replay cannot silently use 15:30 quotes.
Retention/prune lives in app.database.save_market_snapshot
(7 days of market data relative to the newest saved snapshot).

Revision ID: 0007_market_snapshots
Revises: 0006_research_hypotheses
"""
from alembic import op

revision = "0007_market_snapshots"
down_revision = "0006_research_hypotheses"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS market_snapshots(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        snapshot_id TEXT UNIQUE NOT NULL,
        as_of TEXT NOT NULL,
        quote_time TEXT,
        collected_at TEXT,
        trading_phase TEXT DEFAULT '',
        stock_count INTEGER DEFAULT 0,
        payload BLOB NOT NULL,
        created_at INTEGER)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_market_snapshots_as_of"
        " ON market_snapshots(as_of)")


def downgrade():
    pass  # additive table; keep replay history
