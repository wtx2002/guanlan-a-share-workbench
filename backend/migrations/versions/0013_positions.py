"""Manual positions for the trading-discipline engine.

Positions are user-entered records only (code/shares/cost/stop);
no broker account is connected and nothing here can place orders.
alert_state stores the last pushed discipline-alert keys per day so
the collector does not repeat the same webhook warning every round.

Revision ID: 0013_positions
Revises: 0012_briefings
"""
from alembic import op

revision = "0013_positions"
down_revision = "0012_briefings"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS positions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        code TEXT NOT NULL,
        name TEXT DEFAULT '',
        shares REAL NOT NULL,
        cost REAL NOT NULL,
        stop_loss REAL,
        note TEXT DEFAULT '',
        alert_state TEXT DEFAULT '',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_positions_code"
        " ON positions(code)")


def downgrade():
    pass  # additive; keep user-entered position history
