"""Persist per-user backtest jobs across API restarts."""

import sqlalchemy as sa
from alembic import op

revision = "fb08"
down_revision = "fb07"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "backtest_jobs",
        sa.Column("job_id", sa.String(32), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("strategy_profile", sa.String(64), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at_utc", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_backtest_jobs_user_id", "backtest_jobs", ["user_id"])
    op.create_index("ix_backtest_jobs_user_created", "backtest_jobs", ["user_id", "created_at_utc"])


def downgrade() -> None:
    op.drop_table("backtest_jobs")
