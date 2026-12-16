"""Initial schema: shared market plane + private user plane (Fase 6).

Revision ID: fb01
Revises: 
Create Date: 2026-12-16 14:59:31
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "fb01"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Shared Market Plane (no user_id; written only by Ingestion Worker)
    op.create_table(
        "exchange_flow_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "recorded_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("net_inflow_eth", sa.Float(), nullable=True),
        sa.Column("net_inflow_usd_stablecoins", sa.Float(), nullable=True),
        sa.Column(
            "raw_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_exchange_flow_snapshots_recorded_at_utc"),
        "exchange_flow_snapshots",
        ["recorded_at_utc"],
        unique=False,
    )

    op.create_table(
        "market_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "recorded_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="ingestor"),
        sa.Column("mark_price", sa.Float(), nullable=False),
        sa.Column("index_price", sa.Float(), nullable=True),
        sa.Column(
            "funding_rate_hourly",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "open_interest_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "volume_24h_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column("spread_bps", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column(
            "imbalance_ratio",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column("regime_1h", sa.String(length=16), nullable=True),
        sa.Column(
            "raw_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_market_snapshots_recorded_at_utc"),
        "market_snapshots",
        ["recorded_at_utc"],
        unique=False,
    )
    op.create_index(
        op.f("ix_market_snapshots_symbol"), "market_snapshots", ["symbol"], unique=False
    )
    op.create_index(
        op.f("ix_market_snapshots_symbol_recorded"),
        "market_snapshots",
        ["symbol", "recorded_at_utc"],
        unique=False,
    )

    op.create_table(
        "orderbook_l2_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "recorded_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("best_bid", sa.Float(), nullable=False),
        sa.Column("best_ask", sa.Float(), nullable=False),
        sa.Column("spread_bps", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column(
            "imbalance_ratio",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "bid_depth_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "ask_depth_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "raw_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_orderbook_l2_snapshots_recorded_at_utc"),
        "orderbook_l2_snapshots",
        ["recorded_at_utc"],
        unique=False,
    )
    op.create_index(
        op.f("ix_orderbook_l2_snapshots_symbol"),
        "orderbook_l2_snapshots",
        ["symbol"],
        unique=False,
    )
    op.create_index(
        op.f("ix_orderbook_l2_symbol_recorded"),
        "orderbook_l2_snapshots",
        ["symbol", "recorded_at_utc"],
        unique=False,
    )

    op.create_table(
        "whale_delta_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "recorded_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("address", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("wallet_type", sa.String(length=32), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column(
            "delta_notional_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "new_notional_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_whale_delta_events_address"),
        "whale_delta_events",
        ["address"],
        unique=False,
    )
    op.create_index(
        op.f("ix_whale_delta_events_recorded_at_utc"),
        "whale_delta_events",
        ["recorded_at_utc"],
        unique=False,
    )
    op.create_index(
        op.f("ix_whale_delta_events_symbol"),
        "whale_delta_events",
        ["symbol"],
        unique=False,
    )
    op.create_index(
        op.f("ix_whale_delta_symbol_recorded"),
        "whale_delta_events",
        ["symbol", "recorded_at_utc"],
        unique=False,
    )

    op.create_table(
        "whale_position_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "recorded_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("address", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("wallet_type", sa.String(length=32), nullable=False),
        sa.Column(
            "account_value_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "total_notional_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "positions_json",
            sa.JSON(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_whale_position_snapshots_address"),
        "whale_position_snapshots",
        ["address"],
        unique=False,
    )
    op.create_index(
        op.f("ix_whale_position_snapshots_recorded_at_utc"),
        "whale_position_snapshots",
        ["recorded_at_utc"],
        unique=False,
    )
    op.create_index(
        op.f("ix_whale_position_address_recorded"),
        "whale_position_snapshots",
        ["address", "recorded_at_utc"],
        unique=False,
    )

    # Private User Plane (every table has user_id/account_id foreign key + index)
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="trader"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)

    op.create_table(
        "paper_accounts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column(
            "name",
            sa.String(length=128),
            nullable=False,
            server_default="Paper Account",
        ),
        sa.Column(
            "initial_equity",
            sa.Float(),
            nullable=False,
            server_default=sa.text("10000.0"),
        ),
        sa.Column(
            "cash_balance",
            sa.Float(),
            nullable=False,
            server_default=sa.text("10000.0"),
        ),
        sa.Column(
            "peak_equity",
            sa.Float(),
            nullable=False,
            server_default=sa.text("10000.0"),
        ),
        sa.Column(
            "risk_config_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "kill_switch_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_paper_accounts_user_id"), "paper_accounts", ["user_id"], unique=False
    )

    op.create_table(
        "refresh_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_refresh_sessions_user_id"),
        "refresh_sessions",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "user_llm_credentials",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("encrypted_key_ciphertext", sa.Text(), nullable=False),
        sa.Column("encrypted_dek", sa.Text(), nullable=False),
        sa.Column("key_hint_last4", sa.String(length=4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_user_llm_credentials_user_id"),
        "user_llm_credentials",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_user_llm_credentials_user_provider"),
        "user_llm_credentials",
        ["user_id", "provider"],
        unique=True,
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=128), nullable=True),
        sa.Column(
            "detail_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_audit_logs_user_id"), "audit_logs", ["user_id"], unique=False
    )

    op.create_table(
        "closed_trades",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "account_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column(
            "realized_pnl_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "total_fee_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "total_funding_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column("close_reason", sa.String(length=32), nullable=False),
        sa.Column(
            "closed_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_closed_trades_account_id"),
        "closed_trades",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_closed_trades_symbol"), "closed_trades", ["symbol"], unique=False
    )

    op.create_table(
        "copilot_tickets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "account_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("confirm_token", sa.String(length=64), nullable=False),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="PENDING_CONFIRMATION",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_at_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_copilot_tickets_account_id"),
        "copilot_tickets",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_copilot_tickets_symbol"), "copilot_tickets", ["symbol"], unique=False
    )
    op.create_index(
        op.f("ix_copilot_tickets_ticket_id"),
        "copilot_tickets",
        ["ticket_id"],
        unique=True,
    )

    op.create_table(
        "debate_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "account_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("stance", sa.String(length=16), nullable=False),
        sa.Column("verdict", sa.String(length=16), nullable=False),
        sa.Column(
            "result_json",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_debate_runs_account_id"),
        "debate_runs",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_debate_runs_symbol"), "debate_runs", ["symbol"], unique=False
    )

    op.create_table(
        "paper_positions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "account_id",
            sa.Integer(),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column(
            "size_coins",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "entry_price",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column("stop_loss", sa.Float(), nullable=True),
        sa.Column("take_profit", sa.Float(), nullable=True),
        sa.Column("liquidation_price", sa.Float(), nullable=True),
        sa.Column(
            "margin_locked_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "unrealized_pnl_usd",
            sa.Float(),
            nullable=False,
            server_default=sa.text("0.0"),
        ),
        sa.Column(
            "opened_at_utc",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["paper_accounts.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_paper_positions_account_id"),
        "paper_positions",
        ["account_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_paper_positions_symbol"), "paper_positions", ["symbol"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_paper_positions_symbol"), table_name="paper_positions")
    op.drop_index(op.f("ix_paper_positions_account_id"), table_name="paper_positions")
    op.drop_table("paper_positions")

    op.drop_index(op.f("ix_debate_runs_symbol"), table_name="debate_runs")
    op.drop_index(op.f("ix_debate_runs_account_id"), table_name="debate_runs")
    op.drop_table("debate_runs")

    op.drop_index(op.f("ix_copilot_tickets_ticket_id"), table_name="copilot_tickets")
    op.drop_index(op.f("ix_copilot_tickets_symbol"), table_name="copilot_tickets")
    op.drop_index(op.f("ix_copilot_tickets_account_id"), table_name="copilot_tickets")
    op.drop_table("copilot_tickets")

    op.drop_index(op.f("ix_closed_trades_symbol"), table_name="closed_trades")
    op.drop_index(op.f("ix_closed_trades_account_id"), table_name="closed_trades")
    op.drop_table("closed_trades")

    op.drop_index(op.f("ix_audit_logs_user_id"), table_name="audit_logs")
    op.drop_table("audit_logs")

    op.drop_index(op.f("ix_user_llm_credentials_user_provider"), table_name="user_llm_credentials")
    op.drop_index(op.f("ix_user_llm_credentials_user_id"), table_name="user_llm_credentials")
    op.drop_table("user_llm_credentials")

    op.drop_index(op.f("ix_refresh_sessions_user_id"), table_name="refresh_sessions")
    op.drop_table("refresh_sessions")

    op.drop_index(op.f("ix_paper_accounts_user_id"), table_name="paper_accounts")
    op.drop_table("paper_accounts")

    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_table("users")

    op.drop_index(op.f("ix_whale_position_address_recorded"), table_name="whale_position_snapshots")
    op.drop_index(op.f("ix_whale_position_snapshots_recorded_at_utc"), table_name="whale_position_snapshots")
    op.drop_index(op.f("ix_whale_position_snapshots_address"), table_name="whale_position_snapshots")
    op.drop_table("whale_position_snapshots")

    op.drop_index(op.f("ix_whale_delta_symbol_recorded"), table_name="whale_delta_events")
    op.drop_index(op.f("ix_whale_delta_events_symbol"), table_name="whale_delta_events")
    op.drop_index(op.f("ix_whale_delta_events_recorded_at_utc"), table_name="whale_delta_events")
    op.drop_index(op.f("ix_whale_delta_events_address"), table_name="whale_delta_events")
    op.drop_table("whale_delta_events")

    op.drop_index(op.f("ix_orderbook_l2_symbol_recorded"), table_name="orderbook_l2_snapshots")
    op.drop_index(op.f("ix_orderbook_l2_snapshots_symbol"), table_name="orderbook_l2_snapshots")
    op.drop_index(op.f("ix_orderbook_l2_snapshots_recorded_at_utc"), table_name="orderbook_l2_snapshots")
    op.drop_table("orderbook_l2_snapshots")

    op.drop_index(op.f("ix_market_snapshots_symbol_recorded"), table_name="market_snapshots")
    op.drop_index(op.f("ix_market_snapshots_symbol"), table_name="market_snapshots")
    op.drop_index(op.f("ix_market_snapshots_recorded_at_utc"), table_name="market_snapshots")
    op.drop_table("market_snapshots")

    op.drop_index(op.f("ix_exchange_flow_snapshots_recorded_at_utc"), table_name="exchange_flow_snapshots")
    op.drop_table("exchange_flow_snapshots")
