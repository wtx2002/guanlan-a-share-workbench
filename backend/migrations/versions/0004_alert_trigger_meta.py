"""Alert trigger metadata: touch vs cross, snapshot id, quote time.

Revision ID: 0004_alert_trigger_meta
Revises: 0003_price_alerts
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_alert_trigger_meta"
down_revision = "0003_price_alerts"
branch_labels = None
depends_on = None


def _columns():
    bind = op.get_bind()
    return {r[1] for r in bind.execute(
        sa.text("PRAGMA table_info(price_alerts)"))}


def upgrade():
    cols = _columns()
    if "trigger_mode" not in cols:
        op.execute("ALTER TABLE price_alerts ADD COLUMN"
                   " trigger_mode TEXT DEFAULT 'touch'")
    if "triggered_snapshot_id" not in cols:
        op.execute("ALTER TABLE price_alerts ADD COLUMN"
                   " triggered_snapshot_id TEXT")
    if "triggered_quote_time" not in cols:
        op.execute("ALTER TABLE price_alerts ADD COLUMN"
                   " triggered_quote_time TEXT")


def downgrade():
    pass  # additive columns; keep data
