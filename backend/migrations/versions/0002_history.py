"""History features merged from turn21 comparison: picks snapshots +
notes linked to a stock symbol.

Revision ID: 0002_history
Revises: 0001_initial
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_history"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS picks_snapshots(
          id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, board TEXT,
          payload TEXT, created_at INTEGER, UNIQUE(date, board))""")
    bind = op.get_bind()
    cols = {r[1] for r in bind.execute(sa.text("PRAGMA table_info(notes)"))}
    if cols and "symbol" not in cols:
        op.execute("ALTER TABLE notes ADD COLUMN symbol TEXT DEFAULT ''")


def downgrade():
    op.execute("DROP TABLE IF EXISTS picks_snapshots")
