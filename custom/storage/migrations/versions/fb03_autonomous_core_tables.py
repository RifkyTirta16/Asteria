"""Add Autonomous Core tables: automation states, claims, decisions, events & commands.

Revision ID: fb03
Revises: fb02
Create Date: 2026-12-27 23:35:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "fb03"
down_revision: Union[str, None] = "fb02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "automation_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("bot_id", sa.String(length=64), server_default=sa.text("'btc-1h-observer'"), nullable=False),
        sa.Column("state", sa.String(length=24), server_default=sa.text("'stopped'"), nullable=False),
        sa.Column("mode", sa.String(length=24), server_default=sa.text("'observe'"), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "strategy_name",
            sa.String(length=64),
            server_default=sa.text("'regime_filtered'"),
            nullable=False,
        ),
        sa.Column("strategy_version", sa.String(length=32), server_default=sa.text("'1.0'"), nullable=False),
        sa.Column("symbol", sa.String(length=24), server_default=sa.text("'BTC'"), nullable=False),
        sa.Column("timeframe", sa.String(length=16), server_default=sa.text("'1h'"), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stale_after_seconds", sa.Integer(), server_default=sa.text("120"), nullable=False),
        sa.Column("next_evaluation_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_decision_json", sa.JSON(), nullable=True),
        sa.Column("reason", sa.String(length=128), server_default=sa.text("'never_started'"), nullable=False),
        sa.Column("emergency_stop_ack_required", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("ai_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("ai_currency", sa.String(length=12), server_default=sa.text("'USD'"), nullable=False),
        sa.Column("ai_daily_limit", sa.Float(), nullable=True),
        sa.Column("ai_monthly_limit", sa.Float(), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("account_id", name="uq_automation_states_account_id"),
    )
    op.create_index(op.f("ix_automation_states_user_id"), "automation_states", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_automation_states_account_id"), "automation_states", ["account_id"], unique=True
    )

    op.create_table(
        "automation_claims",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("candle_close_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("owner_token", sa.String(length=64), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=24), server_default=sa.text("'CLAIMED'"), nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_automation_claims_user_id"), "automation_claims", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_automation_claims_account_id"), "automation_claims", ["account_id"], unique=False
    )
    op.create_index(
        "uq_automation_claims_slot",
        "automation_claims",
        ["account_id", "bot_id", "symbol", "timeframe", "candle_close_at"],
        unique=True,
    )

    op.create_table(
        "automation_decisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("bot_id", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False),
        sa.Column("candle_close_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("strategy_name", sa.String(length=64), nullable=False),
        sa.Column("strategy_version", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column("snapshot_recorded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("signal", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("risk_approved", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("reason", sa.String(length=240), nullable=False),
        sa.Column("order_position_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("decision_id", name="uq_automation_decisions_decision_id"),
    )
    op.create_index(
        op.f("ix_automation_decisions_decision_id"),
        "automation_decisions",
        ["decision_id"],
        unique=True,
    )
    op.create_index(
        op.f("ix_automation_decisions_user_id"), "automation_decisions", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_automation_decisions_account_id"), "automation_decisions", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_automation_decisions_created_at"), "automation_decisions", ["created_at"], unique=False
    )
    op.create_index(
        "uq_automation_decisions_slot",
        "automation_decisions",
        ["account_id", "bot_id", "symbol", "timeframe", "candle_close_at"],
        unique=True,
    )

    op.create_table(
        "automation_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=True),
        sa.Column("reason", sa.String(length=240), nullable=False),
        sa.Column("decision_id", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_automation_events_event_id"),
    )
    op.create_index(
        op.f("ix_automation_events_event_id"), "automation_events", ["event_id"], unique=True
    )
    op.create_index(op.f("ix_automation_events_user_id"), "automation_events", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_automation_events_account_id"), "automation_events", ["account_id"], unique=False
    )
    op.create_index(
        op.f("ix_automation_events_occurred_at"), "automation_events", ["occurred_at"], unique=False
    )
    op.create_index(
        "ix_automation_events_user_time_id",
        "automation_events",
        ["user_id", "occurred_at", "id"],
        unique=False,
    )

    op.create_table(
        "automation_commands",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("expected_version", sa.Integer(), nullable=False),
        sa.Column("resulting_version", sa.Integer(), nullable=False),
        sa.Column("resulting_state", sa.String(length=24), nullable=False),
        sa.Column("response_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["account_id"], ["paper_accounts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_automation_commands_user_id"), "automation_commands", ["user_id"], unique=False
    )
    op.create_index(
        op.f("ix_automation_commands_account_id"), "automation_commands", ["account_id"], unique=False
    )
    op.create_index(
        "uq_automation_commands_account_req",
        "automation_commands",
        ["account_id", "request_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_automation_commands_account_req", table_name="automation_commands")
    op.drop_index(op.f("ix_automation_commands_account_id"), table_name="automation_commands")
    op.drop_index(op.f("ix_automation_commands_user_id"), table_name="automation_commands")
    op.drop_table("automation_commands")

    op.drop_index("ix_automation_events_user_time_id", table_name="automation_events")
    op.drop_index(op.f("ix_automation_events_occurred_at"), table_name="automation_events")
    op.drop_index(op.f("ix_automation_events_account_id"), table_name="automation_events")
    op.drop_index(op.f("ix_automation_events_user_id"), table_name="automation_events")
    op.drop_index(op.f("ix_automation_events_event_id"), table_name="automation_events")
    op.drop_table("automation_events")

    op.drop_index("uq_automation_decisions_slot", table_name="automation_decisions")
    op.drop_index(op.f("ix_automation_decisions_created_at"), table_name="automation_decisions")
    op.drop_index(op.f("ix_automation_decisions_account_id"), table_name="automation_decisions")
    op.drop_index(op.f("ix_automation_decisions_user_id"), table_name="automation_decisions")
    op.drop_index(op.f("ix_automation_decisions_decision_id"), table_name="automation_decisions")
    op.drop_table("automation_decisions")

    op.drop_index("uq_automation_claims_slot", table_name="automation_claims")
    op.drop_index(op.f("ix_automation_claims_account_id"), table_name="automation_claims")
    op.drop_index(op.f("ix_automation_claims_user_id"), table_name="automation_claims")
    op.drop_table("automation_claims")

    op.drop_index(op.f("ix_automation_states_account_id"), table_name="automation_states")
    op.drop_index(op.f("ix_automation_states_user_id"), table_name="automation_states")
    op.drop_table("automation_states")
