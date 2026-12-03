"""Research evidence archive (reproducibility record).

evidence_archive stores each generated research report / board
snapshot with the strategy (scoring) version, config version,
market snapshot id, research as-of and a sha256 hash of the
canonical evidence payload, so an old report can be reopened and
checked against exactly the quotes/rules/evidence it used
(StockPro-style provenance). picks_snapshots gains the same
config_version / evidence_hash columns.

Revision ID: 0008_evidence_archive
Revises: 0007_market_snapshots
"""
from alembic import op

revision = "0008_evidence_archive"
down_revision = "0007_market_snapshots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS evidence_archive(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL,
        symbol TEXT DEFAULT '',
        research_as_of TEXT DEFAULT 'unknown',
        snapshot_id TEXT DEFAULT 'unknown',
        score_version TEXT DEFAULT 'unknown',
        config_version TEXT DEFAULT 'unknown',
        evidence_hash TEXT NOT NULL,
        payload TEXT NOT NULL,
        created_at INTEGER)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_evidence_archive_symbol"
        " ON evidence_archive(symbol, id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_evidence_archive_hash"
        " ON evidence_archive(evidence_hash)")
    for col in ("config_version", "evidence_hash"):
        try:
            op.execute(
                f"ALTER TABLE picks_snapshots ADD COLUMN {col} "
                "TEXT DEFAULT 'unknown'")
        except Exception:
            pass  # column already present on upgraded DBs


def downgrade():
    pass  # additive; keep archive history
