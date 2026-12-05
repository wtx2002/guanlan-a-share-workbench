"""Daily market-sentiment history (limit counts, broken boards,
consecutive-limit height, breadth, amount, temperature).

limit_up_codes is kept so consecutive height can be derived by
intersecting successive trading days' limit-up sets.

Revision ID: 0015_sentiment
Revises: 0014_auction
"""
from alembic import op

revision = "0015_sentiment"
down_revision = "0014_auction"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS sentiment_daily(
        date TEXT PRIMARY KEY,
        limit_up INTEGER NOT NULL,
        limit_down INTEGER NOT NULL,
        broken_board INTEGER NOT NULL,
        broken_rate_pct REAL,
        max_consecutive INTEGER NOT NULL,
        up INTEGER NOT NULL,
        down INTEGER NOT NULL,
        flat INTEGER NOT NULL,
        total_amount REAL NOT NULL,
        median_pct REAL,
        temperature REAL NOT NULL,
        limit_up_codes TEXT NOT NULL,
        updated_at TEXT NOT NULL)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_sentiment_date"
        " ON sentiment_daily(date)")


def downgrade():
    pass
