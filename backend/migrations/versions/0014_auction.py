"""Pre-open auction snapshots (09:15-09:30 capture).

Payload is the computed ranking bundle (top by pct/amount plus
watchlist rows) with its source/basis labels; one row per capture
minute, latest wins for display.

Revision ID: 0014_auction
Revises: 0013_positions
"""
from alembic import op

revision = "0014_auction"
down_revision = "0013_positions"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS auction_snapshots(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        captured_at TEXT NOT NULL,
        source TEXT NOT NULL,
        payload TEXT NOT NULL,
        UNIQUE(date, captured_at))""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_auction_date"
        " ON auction_snapshots(date, captured_at)")


def downgrade():
    pass
