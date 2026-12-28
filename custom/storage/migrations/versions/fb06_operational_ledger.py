"""UTC risk baseline, per-position funding and decision linkage for M6.5."""

import sqlalchemy as sa
from alembic import op

revision = "fb06"
down_revision = "fb05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("paper_accounts", sa.Column("risk_day_utc", sa.String(10)))
    op.add_column("paper_accounts", sa.Column("day_start_equity", sa.Float()))
    op.add_column("paper_positions", sa.Column("last_funding_at", sa.DateTime(timezone=True)))
    op.add_column("paper_positions", sa.Column("funding_usd", sa.Float(), nullable=False, server_default="0"))
    op.add_column("paper_positions", sa.Column("automation_decision_id", sa.String(64)))
    op.add_column("paper_positions", sa.Column("entry_fee_usd", sa.Float()))
    op.add_column("automation_states", sa.Column("advisor_provider", sa.String(16)))


def downgrade() -> None:
    op.drop_column("automation_states", "advisor_provider")
    for name in ("entry_fee_usd", "automation_decision_id", "funding_usd", "last_funding_at"):
        op.drop_column("paper_positions", name)
    op.drop_column("paper_accounts", "day_start_equity")
    op.drop_column("paper_accounts", "risk_day_utc")
