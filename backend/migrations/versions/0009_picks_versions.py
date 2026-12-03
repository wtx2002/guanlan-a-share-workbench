"""Picks snapshots: same-day multiple versions.

Drops UNIQUE(date, board) (which made a second intraday save
overwrite the first board) and adds a per date+board `version`
sequence. Existing rows keep their id/payload and become version 1
(they were unique per date+board, so no renumbering is needed).

Revision ID: 0009_picks_versions
Revises: 0008_evidence_archive
"""
from alembic import op
import sqlalchemy as sa

revision = "0009_picks_versions"
down_revision = "0008_evidence_archive"
branch_labels = None
depends_on = None

_COLS = ("id", "date", "board", "payload", "created_at",
         "score_version", "snapshot_id", "research_as_of",
         "config_version", "evidence_hash")


def upgrade():
    bind = op.get_bind()
    cols = {r[1] for r in bind.execute(
        sa.text("PRAGMA table_info(picks_snapshots)"))}
    if not cols:
        op.execute(
            """CREATE TABLE picks_snapshots(
              id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT,
              board TEXT, payload TEXT, created_at INTEGER,
              score_version TEXT DEFAULT 'unknown',
              snapshot_id TEXT DEFAULT 'unknown',
              research_as_of TEXT DEFAULT 'unknown',
              config_version TEXT DEFAULT 'unknown',
              evidence_hash TEXT DEFAULT 'unknown',
              version INTEGER DEFAULT 1)""")
    else:
        # Rebuild without UNIQUE(date, board); copy only columns the
        # old table actually has (legacy DBs may predate 0006/0008).
        op.execute(
            """CREATE TABLE picks_snapshots_new(
              id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT,
              board TEXT, payload TEXT, created_at INTEGER,
              score_version TEXT DEFAULT 'unknown',
              snapshot_id TEXT DEFAULT 'unknown',
              research_as_of TEXT DEFAULT 'unknown',
              config_version TEXT DEFAULT 'unknown',
              evidence_hash TEXT DEFAULT 'unknown',
              version INTEGER DEFAULT 1)""")
        have = [c for c in _COLS if c in cols]
        op.execute(
            f"INSERT INTO picks_snapshots_new({','.join(have)},version)"
            f" SELECT {','.join(have)},1 FROM picks_snapshots")
        op.execute("DROP TABLE picks_snapshots")
        op.execute(
            "ALTER TABLE picks_snapshots_new RENAME TO picks_snapshots")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_picks_snapshots_date_board"
        " ON picks_snapshots(date, board, version)")


def downgrade():
    pass  # keep version history; unique constraint not restored
