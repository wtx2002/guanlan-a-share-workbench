"""Persisted daily intraday acceptance reports."""
from alembic import op

revision = "0017_acceptance_reports"
down_revision = "0016_discipline_plan"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    bind.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS acceptance_reports(
            date TEXT PRIMARY KEY,
            generated_at TEXT NOT NULL,
            payload TEXT NOT NULL,
            content_hash TEXT NOT NULL
        )""")


def downgrade():
    op.drop_table("acceptance_reports")
