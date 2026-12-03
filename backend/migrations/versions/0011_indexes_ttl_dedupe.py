"""Indexes for hot event tables + evidence_archive dedupe.

Diagnosis Phase 3 (table/column names verified against 0001/0005/
0008/0010):
- anomaly_events had zero secondary indexes: history/stats/days and
  /api/v1/ready full-scanned it. Add (ts), (code, ts), (kind, ts).
- news_events: add (ts) for recent-since / TTL pruning.
- kb_chunks(document_id) and kb_index_terms(chunk_id): re-import
  deletes and index rebuilds scanned both tables (the terms PK is
  (term, chunk_id), which cannot serve chunk_id lookups).
- evidence_archive: repeated research-report GETs inserted a fresh
  row per view. Dedupe existing rows by (symbol, evidence_hash)
  keeping the earliest archive_id, then enforce it with a UNIQUE
  index so save_evidence_archive can INSERT OR IGNORE.

Retention pruning itself is runtime behaviour
(database.prune_expired + GUANLAN_*_RETENTION_DAYS), not schema.

Revision ID: 0011_indexes_ttl_dedupe
Revises: 0010_collector_rounds
"""
from alembic import op

revision = "0011_indexes_ttl_dedupe"
down_revision = "0010_collector_rounds"
branch_labels = None
depends_on = None

INDEXES = [
    ("idx_anomaly_events_ts", "anomaly_events(ts)"),
    ("idx_anomaly_events_code_ts", "anomaly_events(code, ts)"),
    ("idx_anomaly_events_kind_ts", "anomaly_events(kind, ts)"),
    ("idx_news_events_ts", "news_events(ts)"),
    ("idx_kb_chunks_document", "kb_chunks(document_id)"),
    ("idx_kb_index_terms_chunk", "kb_index_terms(chunk_id)"),
]


def upgrade():
    # Guard on table existence: legacy/partial DBs upgraded from a
    # mid-chain revision may lack some tables (same tolerance as
    # the CREATE TABLE IF NOT EXISTS style of earlier revisions).
    import sqlalchemy as sa
    bind = op.get_bind()
    tables = {r[0] for r in bind.execute(sa.text(
        "SELECT name FROM sqlite_master WHERE type='table'"))}
    for name, target in INDEXES:
        if target.split("(")[0] in tables:
            op.execute(
                f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
    if "evidence_archive" not in tables:
        return
    # Normalise NULL symbols so the unique key below is total
    # (NULLs never compare equal in a UNIQUE index).
    op.execute(
        "UPDATE evidence_archive SET symbol='' WHERE symbol IS NULL")
    op.execute(
        "DELETE FROM evidence_archive WHERE id NOT IN ("
        " SELECT MIN(id) FROM evidence_archive"
        " GROUP BY symbol, evidence_hash)")
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS"
        " uq_evidence_archive_symbol_hash"
        " ON evidence_archive(symbol, evidence_hash)")


def downgrade():
    op.execute(
        "DROP INDEX IF EXISTS uq_evidence_archive_symbol_hash")
    for name, _target in INDEXES:
        op.execute(f"DROP INDEX IF EXISTS {name}")
