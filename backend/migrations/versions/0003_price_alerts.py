"""Price alerts (turn32 merge): 大白话支撑/压力位可创建预警，只提醒不下单。

Revision ID: 0003_price_alerts
Revises: 0002_history
"""
from alembic import op

revision = "0003_price_alerts"
down_revision = "0002_history"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """CREATE TABLE IF NOT EXISTS price_alerts(
          id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, code TEXT,
          name TEXT, direction TEXT, price REAL, note TEXT,
          active INTEGER DEFAULT 1, triggered_at INTEGER,
          triggered_price REAL, created_at INTEGER)""")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_price_alerts_code"
        " ON price_alerts(code)")


def downgrade():
    op.execute("DROP INDEX IF EXISTS ix_price_alerts_code")
    op.execute("DROP TABLE IF EXISTS price_alerts")
