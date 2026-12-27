"""Add M4 AI Memory & Budget tables and decision metadata columns.

Revision ID: fb04
Revises: fb03
Create Date: 2026-12-28 00:35:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "fb04"
down_revision: Union[str, None] = "fb03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ai_usage_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("usage_id", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("tariff_version", sa.String(length=32), nullable=False),
        sa.Column("currency", sa.String(length=12), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reserved_cost", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("actual_cost", sa.Float(), nullable=True),
        sa.Column("effective_cost", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'RESERVED'"), nullable=False),
        sa.Column("billing_day_utc", sa.String(length=10), nullable=False),
        sa.Column("billing_month_utc", sa.String(length=7), nullable=False),
        sa.Column("reason", sa.String(length=240), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_ai_usage_records_usage_id"), "ai_usage_records", ["usage_id"], unique=True)
    op.create_index(op.f("ix_ai_usage_records_user_id"), "ai_usage_records", ["user_id"], unique=False)
    op.create_index(op.f("ix_ai_usage_records_account_id"), "ai_usage_records", ["account_id"], unique=False)
    op.create_index(op.f("ix_ai_usage_records_created_at"), "ai_usage_records", ["created_at"], unique=False)
    op.create_index(
        "uq_ai_usage_account_request", "ai_usage_records", ["account_id", "request_id"], unique=True
    )
    op.create_index(
        "ix_ai_usage_account_day", "ai_usage_records", ["account_id", "billing_day_utc"], unique=False
    )
    op.create_index(
        "ix_ai_usage_account_month", "ai_usage_records", ["account_id", "billing_month_utc"], unique=False
    )
    op.create_index(
        "ix_ai_usage_user_created", "ai_usage_records", ["user_id", "created_at"], unique=False
    )

    op.create_table(
        "automation_decision_evaluations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("evaluation_id", sa.String(length=64), nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horizon", sa.String(length=24), nullable=False),
        sa.Column("position_status", sa.String(length=32), nullable=False),
        sa.Column("pnl_after_fees_usd", sa.Float(), nullable=True),
        sa.Column("funding_usd", sa.Float(), nullable=True),
        sa.Column("fees_usd", sa.Float(), nullable=True),
        sa.Column(
            "method_version", sa.String(length=32), server_default=sa.text("'eval_v1'"), nullable=False
        ),
        sa.Column("notes", sa.String(length=240), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["automation_decisions.decision_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_automation_decision_evaluations_evaluation_id"),
        "automation_decision_evaluations",
        ["evaluation_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_automation_decision_evaluations_decision_id"),
        "automation_decision_evaluations",
        ["decision_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_automation_decision_evaluations_user_id"),
        "automation_decision_evaluations",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_automation_decision_evaluations_account_id"),
        "automation_decision_evaluations",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_automation_decision_evaluations_evaluated_at"),
        "automation_decision_evaluations",
        ["evaluated_at"],
        unique=False,
    )
    op.create_index(
        "uq_decision_eval_slot",
        "automation_decision_evaluations",
        ["decision_id", "horizon", "method_version"],
        unique=True,
    )
    op.create_index(
        "ix_decision_eval_user_eval_at",
        "automation_decision_evaluations",
        ["user_id", "evaluated_at"],
        unique=False,
    )

    with op.batch_alter_table("automation_states") as batch_op:
        batch_op.add_column(
            sa.Column("ai_requires_opinion", sa.Boolean(), server_default=sa.false(), nullable=False)
        )
        batch_op.add_column(
            sa.Column("ai_budget_version", sa.Integer(), server_default=sa.text("1"), nullable=False)
        )
        batch_op.add_column(
            sa.Column("ai_retention_days", sa.Integer(), server_default=sa.text("90"), nullable=False)
        )

    with op.batch_alter_table("automation_decisions") as batch_op:
        batch_op.add_column(sa.Column("regime", sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column("factors_json", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("ai_usage_id", sa.Integer(), nullable=True))

    op.create_index(
        "ix_automation_decisions_lookup",
        "automation_decisions",
        ["user_id", "symbol", "timeframe", "regime", "strategy_version", "candle_close_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_automation_decisions_lookup", table_name="automation_decisions")

    with op.batch_alter_table("automation_decisions") as batch_op:
        batch_op.drop_column("ai_usage_id")
        batch_op.drop_column("factors_json")
        batch_op.drop_column("regime")

    with op.batch_alter_table("automation_states") as batch_op:
        batch_op.drop_column("ai_retention_days")
        batch_op.drop_column("ai_budget_version")
        batch_op.drop_column("ai_requires_opinion")

    op.drop_index("ix_decision_eval_user_eval_at", table_name="automation_decision_evaluations")
    op.drop_index("uq_decision_eval_slot", table_name="automation_decision_evaluations")
    op.drop_index(
        op.f("ix_automation_decision_evaluations_evaluated_at"),
        table_name="automation_decision_evaluations",
    )
    op.drop_index(
        op.f("ix_automation_decision_evaluations_account_id"),
        table_name="automation_decision_evaluations",
    )
    op.drop_index(
        op.f("ix_automation_decision_evaluations_user_id"),
        table_name="automation_decision_evaluations",
    )
    op.drop_index(
        op.f("ix_automation_decision_evaluations_decision_id"),
        table_name="automation_decision_evaluations",
    )
    op.drop_index(
        op.f("ix_automation_decision_evaluations_evaluation_id"),
        table_name="automation_decision_evaluations",
    )
    op.drop_table("automation_decision_evaluations")

    op.drop_index("ix_ai_usage_user_created", table_name="ai_usage_records")
    op.drop_index("ix_ai_usage_account_month", table_name="ai_usage_records")
    op.drop_index("ix_ai_usage_account_day", table_name="ai_usage_records")
    op.drop_index("uq_ai_usage_account_request", table_name="ai_usage_records")
    op.drop_index(op.f("ix_ai_usage_records_created_at"), table_name="ai_usage_records")
    op.drop_index(op.f("ix_ai_usage_records_account_id"), table_name="ai_usage_records")
    op.drop_index(op.f("ix_ai_usage_records_user_id"), table_name="ai_usage_records")
    op.drop_index(op.f("ix_ai_usage_records_usage_id"), table_name="ai_usage_records")
    op.drop_table("ai_usage_records")
