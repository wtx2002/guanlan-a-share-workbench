"""Knowledge-base book imports: documents, chunks, versioned index.

Imported texts are user-supplied local files stored only in the
user's own DB; nothing copyrighted is committed to the repo.
Each document carries a version (re-import bumps it), each chunk
keeps page/chapter citation, and kb_index_terms is the rebuildable
inverted index stamped with an index version.

Revision ID: 0005_kb_imports
Revises: 0004_alert_trigger_meta
"""
from alembic import op

revision = "0005_kb_imports"
down_revision = "0004_alert_trigger_meta"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS kb_documents(
        id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, filename TEXT,
        format TEXT, content_hash TEXT, version INTEGER DEFAULT 1,
        index_version INTEGER DEFAULT 0, chunk_count INTEGER DEFAULT 0,
        imported_at INTEGER)""")
    op.execute(
        """CREATE TABLE IF NOT EXISTS kb_chunks(
        id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER,
        seq INTEGER, page INTEGER, chapter TEXT, text TEXT,
        doc_version INTEGER DEFAULT 1, index_version INTEGER DEFAULT 0)""")
    op.execute(
        """CREATE TABLE IF NOT EXISTS kb_index_terms(
        term TEXT, chunk_id INTEGER, index_version INTEGER DEFAULT 0,
        PRIMARY KEY(term, chunk_id))""")


def downgrade():
    pass  # additive tables; keep user imports
