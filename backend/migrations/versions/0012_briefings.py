"""Locked daily briefings (09:10 pre-open / 15:10 post-close).

briefings stores each generated briefing snapshot plus the SHA-256
of its canonical JSON payload, so a later reader can verify the
record was not edited after generation (the 09:15 lock-and-verify
mechanism: content is frozen at generation time, hash recomputed
on read). UNIQUE(date, kind) makes the scheduler idempotent --
one pre-open and one post-close briefing per trading day.

Revision ID: 0012_briefings
Revises: 0011_indexes_ttl_dedupe
"""
from alembic import op

revision = "0012_briefings"
down_revision = "0011_indexes_ttl_dedupe"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS briefings(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        date TEXT NOT NULL,
        kind TEXT NOT NULL,
        generated_at TEXT NOT NULL,
        payload TEXT NOT NULL,
        content_hash TEXT NOT NULL,
        pushed INTEGER DEFAULT 0,
        UNIQUE(date, kind))""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_briefings_date"
        " ON briefings(date, kind)")


def downgrade():
    pass  # additive; keep briefing history
