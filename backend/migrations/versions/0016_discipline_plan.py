"""discipline plan / take-profit / close attribution columns"""
import sqlalchemy as sa
from alembic import op

revision = "0016_discipline_plan"
down_revision = "0015_sentiment"
branch_labels = None
depends_on = None

COLUMNS = [
    ("industry", sa.Text()),
    ("take_profit_pct", sa.Float()),
    ("take_profit_price", sa.Float()),
    ("trailing_activate_pct", sa.Float()),
    ("trailing_drawdown_pct", sa.Float()),
    ("peak_price", sa.Float()),
    ("plan_reason", sa.Text()),
    ("plan_hold_days", sa.Integer()),
    ("plan_position_pct", sa.Float()),
    ("plan_invalidation", sa.Text()),
    ("plan_source", sa.Text()),
    ("plan_score", sa.Float()),
    ("plan_breakdown", sa.Text()),
    ("status", sa.Text()),
    ("closed_at", sa.Text()),
    ("close_price", sa.Float()),
    ("close_reason", sa.Text()),
    ("realized_pnl", sa.Float()),
    ("realized_pct", sa.Float()),
]


def upgrade():
    bind = op.get_bind()
    cols = {row[1] for row in bind.exec_driver_sql(
        "PRAGMA table_info(positions)")}
    for name, type_ in COLUMNS:
        if name not in cols:
            op.add_column("positions", sa.Column(name, type_))
    bind.exec_driver_sql(
        "UPDATE positions SET status='open' WHERE status IS NULL")


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column("positions", name)
