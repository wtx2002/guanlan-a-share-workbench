"""Collector round metrics for full-day intraday acceptance.

collector_rounds records every market-collection attempt (15s
poll): completeness (received/expected), quote lag
(collected_at - quote_time), duration, batch vs paginated-fallback
path and rejection/error, so a full trading day can be audited
(round completeness rate, quote lag p50/p95, fallback count,
lunch-break resume, final close round) instead of relying on a
single scan timing.

Revision ID: 0010_collector_rounds
Revises: 0009_picks_versions
"""
from alembic import op

revision = "0010_collector_rounds"
down_revision = "0009_picks_versions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS collector_rounds(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        started_at TEXT NOT NULL,
        finished_at TEXT DEFAULT '',
        ok INTEGER DEFAULT 0,
        source_path TEXT DEFAULT '',
        fallback_reason TEXT DEFAULT '',
        received INTEGER,
        expected INTEGER,
        quote_time TEXT DEFAULT '',
        collected_at TEXT DEFAULT '',
        quote_lag_secs REAL,
        duration_ms INTEGER,
        trading_phase TEXT DEFAULT '',
        error TEXT DEFAULT '')""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_collector_rounds_date"
        " ON collector_rounds(date, started_at)")


def downgrade():
    pass  # additive; keep acceptance history
