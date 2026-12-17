"""Add Gelombang 3 & 4 private user tables: watchlist, alert rules/events & trade journals.

Revision ID: fb02
Revises: fb01
Create Date: 2026-12-17 22:30:00
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "fb02"
down_revision: Union[str, None] = "fb01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_watchlists",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("note", sa.String(length=160), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_watchlists_user_id"), "user_watchlists", ["user_id"], unique=False)
    op.create_index(
        "ix_user_watchlists_user_symbol",
        "user_watchlists",
        ["user_id", "symbol"],
        unique=True,
    )

    op.create_table(
        "user_alert_rules",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("condition", sa.String(length=32), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("note", sa.String(length=160), server_default=sa.text("''"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("cooldown_seconds", sa.Integer(), server_default=sa.text("300"), nullable=False),
        sa.Column("last_triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_alert_rules_user_id"), "user_alert_rules", ["user_id"], unique=False)
    op.create_index(op.f("ix_user_alert_rules_symbol"), "user_alert_rules", ["symbol"], unique=False)

    op.create_table(
        "user_alert_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("rule_id", sa.Integer(), nullable=True),
        sa.Column("symbol", sa.String(length=24), nullable=False),
        sa.Column("condition", sa.String(length=32), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("observed_value", sa.Float(), nullable=False),
        sa.Column("message", sa.String(length=240), nullable=False),
        sa.Column("acknowledged", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "triggered_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["rule_id"], ["user_alert_rules.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_alert_events_user_id"), "user_alert_events", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_user_alert_events_triggered_at_utc"),
        "user_alert_events",
        ["triggered_at_utc"],
        unique=False,
    )

    op.create_table(
        "trade_journals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("closed_trade_id", sa.Integer(), nullable=False),
        sa.Column("strategy_tag", sa.String(length=48), server_default=sa.text("'manual'"), nullable=False),
        sa.Column("emotion_tag", sa.String(length=32), server_default=sa.text("'disciplined'"), nullable=False),
        sa.Column("notes", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["closed_trade_id"], ["closed_trades.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_trade_journals_user_id"), "trade_journals", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_trade_journals_closed_trade_id"),
        "trade_journals",
        ["closed_trade_id"],
        unique=False,
    )
    op.create_index(
        "ix_trade_journals_user_trade",
        "trade_journals",
        ["user_id", "closed_trade_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_trade_journals_user_trade", table_name="trade_journals")
    op.drop_index(op.f("ix_trade_journals_closed_trade_id"), table_name="trade_journals")
    op.drop_index(op.f("ix_trade_journals_user_id"), table_name="trade_journals")
    op.drop_table("trade_journals")

    op.drop_index(op.f("ix_user_alert_events_triggered_at_utc"), table_name="user_alert_events")
    op.drop_index(op.f("ix_user_alert_events_user_id"), table_name="user_alert_events")
    op.drop_table("user_alert_events")

    op.drop_index(op.f("ix_user_alert_rules_symbol"), table_name="user_alert_rules")
    op.drop_index(op.f("ix_user_alert_rules_user_id"), table_name="user_alert_rules")
    op.drop_table("user_alert_rules")

    op.drop_index("ix_user_watchlists_user_symbol", table_name="user_watchlists")
    op.drop_index(op.f("ix_user_watchlists_user_id"), table_name="user_watchlists")
    op.drop_table("user_watchlists")
