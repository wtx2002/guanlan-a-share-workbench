"""Research hypotheses + picks snapshot scoring metadata.

research_hypotheses stores falsifiable per-stock research claims:
hypothesis text, confirmation / refutation conditions, later outcome,
status and evidence references, so a call can be audited after the
fact instead of remembered selectively.

picks_snapshots gains score_version / snapshot_id / research_as_of so
each daily board is attributable to the scoring version and market
snapshot that produced it; pre-existing rows default to 'unknown'
(never back-filled with a guessed version).

Revision ID: 0006_research_hypotheses
Revises: 0005_kb_imports
"""
import sqlalchemy as sa
from alembic import op

revision = "0006_research_hypotheses"
down_revision = "0005_kb_imports"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS research_hypotheses(
        id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT DEFAULT '',
        code TEXT DEFAULT '', hypothesis TEXT,
        confirm_conditions TEXT DEFAULT '',
        refute_conditions TEXT DEFAULT '', outcome TEXT DEFAULT '',
        status TEXT DEFAULT 'open', evidence_refs TEXT DEFAULT '[]',
        created_at INTEGER, updated_at INTEGER)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_hypotheses_symbol"
        " ON research_hypotheses(symbol)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_hypotheses_code"
        " ON research_hypotheses(code)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_research_hypotheses_status"
        " ON research_hypotheses(status)")
    # picks_snapshots normally exists from 0002; create defensively so
    # a partial/legacy DB still ends with the full column set.
    op.execute(
        """CREATE TABLE IF NOT EXISTS picks_snapshots(
          id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, board TEXT,
          payload TEXT, created_at INTEGER, UNIQUE(date, board))""")
    bind = op.get_bind()
    cols = {r[1] for r in bind.execute(
        sa.text("PRAGMA table_info(picks_snapshots)"))}
    for col in ("score_version", "snapshot_id", "research_as_of"):
        if col not in cols:
            op.execute(
                f"ALTER TABLE picks_snapshots ADD COLUMN {col}"
                " TEXT DEFAULT 'unknown'")


def downgrade():
    pass  # additive table/columns; keep research records
