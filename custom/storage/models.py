"""Model SQLAlchemy 2.0 untuk lapisan penyimpanan Asteria (Fase 6).

Tabel dibagi menjadi dua lapangan tegas:
- **Shared Market Plane** (tidak ada `user_id`; ditulis HANYA oleh Ingestion Worker,
  dibaca oleh semua pengguna): pasar, orderbook L2, posisi whale, delta whale, aliran bursa.
- **Private User Plane** (setiap tabel wajib punya `user_id` + foreign key + index;
  di Postgrekas dipasang Row-Level Security pada Fase 6/9): pengguna, sesi refresh,
  kredensial LLM milik user (envelope enkripsi), akun paper, posisi, riwayat perdagangan,
  tiket copilot, jalur debat, audit log.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from custom.storage.db import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Shared Market Plane (ditulis oleh Ingestion Worker, dibaca oleh semua user)
# ---------------------------------------------------------------------------


class MarketSnapshot(Base):
    __tablename__ = "market_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="ingestor")
    mark_price: Mapped[float] = mapped_column(Float, nullable=False)
    index_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    funding_rate_hourly: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    open_interest_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    volume_24h_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    spread_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    imbalance_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    regime_1h: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    raw_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_market_snapshots_symbol_recorded", "symbol", "recorded_at_utc"),
    )


class OrderbookL2Snapshot(Base):
    __tablename__ = "orderbook_l2_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    best_bid: Mapped[float] = mapped_column(Float, nullable=False)
    best_ask: Mapped[float] = mapped_column(Float, nullable=False)
    spread_bps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    imbalance_ratio: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    bid_depth_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ask_depth_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    raw_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        Index("ix_orderbook_l2_symbol_recorded", "symbol", "recorded_at_utc"),
    )


class WhalePositionSnapshot(Base):
    __tablename__ = "whale_position_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    address: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    wallet_type: Mapped[str] = mapped_column(String(32), nullable=False)
    account_value_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_notional_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    positions_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    fetch_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_whale_position_address_recorded", "address", "recorded_at_utc"),
    )


class WhaleDeltaEvent(Base):
    __tablename__ = "whale_delta_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    address: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    wallet_type: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    delta_notional_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    new_notional_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    __table_args__ = (
        Index("ix_whale_delta_symbol_recorded", "symbol", "recorded_at_utc"),
    )


class ExchangeFlowSnapshot(Base):
    __tablename__ = "exchange_flow_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    net_inflow_eth: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    net_inflow_usd_stablecoins: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    raw_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)


# ---------------------------------------------------------------------------
# Private User Plane (wajib `user_id`; anti-IDOR di lapis repository + RLS PG)
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="trader")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    paper_accounts: Mapped[list["PaperAccount"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    refresh_sessions: Mapped[list["RefreshSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    llm_credentials: Mapped[list["UserLLMCredential"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    watchlist_items: Mapped[list["UserWatchlistItem"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    alert_rules: Mapped[list["UserAlertRule"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    alert_events: Mapped[list["UserAlertEvent"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    trade_journals: Mapped[list["TradeJournalEntry"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    automation_states: Mapped[list["AutomationState"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class RefreshSession(Base):
    __tablename__ = "refresh_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    token_hash: Mapped[str] = mapped_column(Text, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    user: Mapped["User"] = relationship(back_populates="refresh_sessions")


class UserLLMCredential(Base):
    """Envelope-encrypted BYOK LLM key milik user; nol plaintext di DB/log."""

    __tablename__ = "user_llm_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_key_ciphertext: Mapped[str] = mapped_column(Text, nullable=False)
    encrypted_dek: Mapped[str] = mapped_column(Text, nullable=False)
    key_hint_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="llm_credentials")

    __table_args__ = (
        Index("ix_user_llm_credentials_user_provider", "user_id", "provider", unique=True),
    )


class PaperAccount(Base):
    __tablename__ = "paper_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False, default="Paper Account")
    initial_equity: Mapped[float] = mapped_column(Float, nullable=False, default=10_000.0)
    cash_balance: Mapped[float] = mapped_column(Float, nullable=False, default=10_000.0)
    risk_day_utc: Mapped[Optional[str]] = mapped_column(String(10))
    day_start_equity: Mapped[Optional[float]] = mapped_column(Float)
    peak_equity: Mapped[float] = mapped_column(Float, nullable=False, default=10_000.0)
    risk_config_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    kill_switch_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="paper_accounts")
    positions: Mapped[list["PaperPosition"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    closed_trades: Mapped[list["ClosedTrade"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    copilot_tickets: Mapped[list["CopilotTicket"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )
    debate_runs: Mapped[list["DebateRun"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )


class PaperPosition(Base):
    __tablename__ = "paper_positions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    size_coins: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    entry_price: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    stop_loss: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    take_profit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    liquidation_price: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    last_funding_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    funding_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    automation_decision_id: Mapped[Optional[str]] = mapped_column(String(64))
    entry_fee_usd: Mapped[Optional[float]] = mapped_column(Float)
    margin_locked_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    unrealized_pnl_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    opened_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    account: Mapped["PaperAccount"] = relationship(back_populates="positions")


class ClosedTrade(Base):
    __tablename__ = "closed_trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    realized_pnl_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_fee_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    total_funding_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    close_reason: Mapped[str] = mapped_column(String(32), nullable=False)
    closed_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    account: Mapped["PaperAccount"] = relationship(back_populates="closed_trades")


class CopilotTicket(Base):
    __tablename__ = "copilot_tickets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ticket_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    confirm_token: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING_CONFIRMATION")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    account: Mapped["PaperAccount"] = relationship(back_populates="copilot_tickets")


class DebateRun(Base):
    __tablename__ = "debate_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), index=True, nullable=False)
    stance: Mapped[str] = mapped_column(String(16), nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    account: Mapped["PaperAccount"] = relationship(back_populates="debate_runs")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    target: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    detail_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="audit_logs")


class UserWatchlistItem(Base):
    __tablename__ = "user_watchlists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    note: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="watchlist_items")

    __table_args__ = (
        Index("ix_user_watchlists_user_symbol", "user_id", "symbol", unique=True),
    )


class UserAlertRule(Base):
    __tablename__ = "user_alert_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(24), index=True, nullable=False)
    condition: Mapped[str] = mapped_column(String(32), nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    note: Mapped[str] = mapped_column(String(160), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    last_triggered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="alert_rules")


class UserAlertEvent(Base):
    __tablename__ = "user_alert_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    rule_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("user_alert_rules.id", ondelete="SET NULL"), nullable=True
    )
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    condition: Mapped[str] = mapped_column(String(32), nullable=False)
    threshold: Mapped[float] = mapped_column(Float, nullable=False)
    observed_value: Mapped[float] = mapped_column(Float, nullable=False)
    message: Mapped[str] = mapped_column(String(240), nullable=False)
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    triggered_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="alert_events")


class TradeJournalEntry(Base):
    __tablename__ = "trade_journals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    closed_trade_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("closed_trades.id", ondelete="CASCADE"), index=True, nullable=False
    )
    strategy_tag: Mapped[str] = mapped_column(String(48), nullable=False, default="manual")
    emotion_tag: Mapped[str] = mapped_column(String(32), nullable=False, default="disciplined")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="trade_journals")

    __table_args__ = (
        Index("ix_trade_journals_user_trade", "user_id", "closed_trade_id", unique=True),
    )


class AutomationState(Base):
    """Per-account autonomous worker state, heartbeat, strategy, and AI budget config."""

    __tablename__ = "automation_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    bot_id: Mapped[str] = mapped_column(String(64), nullable=False, default="btc-1h-observer")
    state: Mapped[str] = mapped_column(String(24), nullable=False, default="stopped")
    mode: Mapped[str] = mapped_column(String(24), nullable=False, default="observe")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    strategy_name: Mapped[str] = mapped_column(String(64), nullable=False, default="regime_filtered")
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False, default="1.0")
    symbol: Mapped[str] = mapped_column(String(24), nullable=False, default="BTC")
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False, default="1h")
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    stale_after_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    next_evaluation_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_decision_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    reason: Mapped[str] = mapped_column(String(128), nullable=False, default="never_started")
    emergency_stop_ack_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_requires_opinion: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ai_currency: Mapped[str] = mapped_column(String(12), nullable=False, default="USD")
    ai_daily_limit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ai_monthly_limit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    ai_budget_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    advisor_provider: Mapped[Optional[str]] = mapped_column(String(16))
    ai_retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="automation_states")


class AutomationClaim(Base):
    """Lease-protected idempotent claim for a single (account, bot, symbol, timeframe, candle_close_at)."""

    __tablename__ = "automation_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    bot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    candle_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    owner_token: Mapped[str] = mapped_column(String(64), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="CLAIMED")
    decision_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_automation_claims_slot",
            "account_id",
            "bot_id",
            "symbol",
            "timeframe",
            "candle_close_at",
            unique=True,
        ),
    )


class AutomationDecision(Base):
    """Immutable per-candle autonomous decision journal (HOLD, REJECTED, OBSERVED, PAPER_ORDER)."""

    __tablename__ = "automation_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    decision_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    bot_id: Mapped[str] = mapped_column(String(64), nullable=False)
    symbol: Mapped[str] = mapped_column(String(24), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(16), nullable=False)
    candle_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    strategy_name: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    mode: Mapped[str] = mapped_column(String(24), nullable=False)
    snapshot_recorded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    signal: Mapped[str] = mapped_column(String(16), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    risk_approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    order_position_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    regime: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    factors_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    ai_usage_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )

    __table_args__ = (
        Index(
            "uq_automation_decisions_slot",
            "account_id",
            "bot_id",
            "symbol",
            "timeframe",
            "candle_close_at",
            unique=True,
        ),
        Index(
            "ix_automation_decisions_lookup",
            "user_id",
            "symbol",
            "timeframe",
            "regime",
            "strategy_version",
            "candle_close_at",
        ),
    )


class AutomationDecisionEvaluation(Base):
    """Separate post-hoc evaluation record linked to an immutable AutomationDecision (M4)."""

    __tablename__ = "automation_decision_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evaluation_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    decision_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("automation_decisions.decision_id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )
    horizon: Mapped[str] = mapped_column(String(24), nullable=False)
    position_status: Mapped[str] = mapped_column(String(32), nullable=False)
    pnl_after_fees_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    funding_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    fees_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    method_version: Mapped[str] = mapped_column(String(32), nullable=False, default="eval_v1")
    notes: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index(
            "uq_decision_eval_slot",
            "decision_id",
            "horizon",
            "method_version",
            unique=True,
        ),
        Index("ix_decision_eval_user_eval_at", "user_id", "evaluated_at"),
    )


class AIUsageRecord(Base):
    """Atomic per-account AI cost reservation, reconciliation, and uncertain-billing ledger (M4)."""

    __tablename__ = "ai_usage_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    usage_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(64), nullable=False)
    tariff_version: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(12), nullable=False, default="USD")
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reserved_cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    actual_cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    effective_cost: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RESERVED")
    billing_day_utc: Mapped[str] = mapped_column(String(10), nullable=False)
    billing_month_utc: Mapped[str] = mapped_column(String(7), nullable=False)
    reason: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    reconciled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_ai_usage_account_request", "account_id", "request_id", unique=True),
        Index("ix_ai_usage_account_day", "account_id", "billing_day_utc"),
        Index("ix_ai_usage_account_month", "account_id", "billing_month_utc"),
        Index("ix_ai_usage_user_created", "user_id", "created_at"),
    )


class AutomationEvent(Base):
    """Redacted per-account Mission Control activity timeline event."""

    __tablename__ = "automation_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    symbol: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    decision_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_automation_events_user_time_id", "user_id", "occurred_at", "id"),
    )


class AutomationCommand(Base):
    """Idempotent record of server-confirmed Mission Control automation commands (C3)."""

    __tablename__ = "automation_commands"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_accounts.id", ondelete="CASCADE"), index=True, nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    expected_version: Mapped[int] = mapped_column(Integer, nullable=False)
    resulting_version: Mapped[int] = mapped_column(Integer, nullable=False)
    resulting_state: Mapped[str] = mapped_column(String(24), nullable=False)
    response_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        Index("uq_automation_commands_account_req", "account_id", "request_id", unique=True),
    )


class ArenaRun(Base):
    """Persisted frozen-manifest Strategy Arena experiment isolated per user (M5)."""

    __tablename__ = "arena_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="completed")
    symbols_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    profiles_json: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    dataset_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    assumptions_fingerprint: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    incomplete: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    manifest_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    result_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    dataset_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True, nullable=False
    )

    __table_args__ = (Index("ix_arena_runs_user_created", "user_id", "created_at"),)


class TelegramPoller(Base):
    """A bot's public identity, last successful poll and durable update cursor."""

    __tablename__ = "telegram_pollers"

    bot_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    username: Mapped[str] = mapped_column(String(32), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_update: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class TelegramLink(Base):
    """One expiring challenge or verified private chat per owner."""

    __tablename__ = "telegram_links"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("telegram_pollers.bot_id"), nullable=False, index=True)
    start_digest: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    code_digest: Mapped[Optional[str]] = mapped_column(String(64))
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    chat_digest: Mapped[Optional[str]] = mapped_column(String(64), unique=True)
    chat_ciphertext: Mapped[Optional[str]] = mapped_column(Text)
    encrypted_dek: Mapped[Optional[str]] = mapped_column(Text)
    linked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notifications: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_status_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_notice_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_signature: Mapped[Optional[str]] = mapped_column(String(128))
    delivery_failed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class BacktestJob(Base):
    __tablename__ = "backtest_jobs"

    job_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    symbol: Mapped[str] = mapped_column(String(16), nullable=False)
    strategy_profile: Mapped[str] = mapped_column(String(64), nullable=False)
    days: Mapped[int] = mapped_column(Integer, nullable=False, default=7)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    result_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completed_at_utc: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_backtest_jobs_user_created", "user_id", "created_at_utc"),
    )


__all__ = [
    "Base",
    "User",
    "TelegramPoller",
    "TelegramLink",
    "BacktestJob",
    "RefreshSession",
    "UserLLMCredential",
    "PaperAccount",
    "PaperPosition",
    "ClosedTrade",
    "CopilotTicket",
    "DebateRun",
    "AuditLog",
    "UserWatchlistItem",
    "UserAlertRule",
    "UserAlertEvent",
    "TradeJournalEntry",
    "AutomationState",
    "AutomationClaim",
    "AutomationDecision",
    "AutomationDecisionEvaluation",
    "AIUsageRecord",
    "AutomationEvent",
    "AutomationCommand",
    "ArenaRun",
    "MarketSnapshot",
    "OrderbookL2Snapshot",
    "WhalePositionSnapshot",
    "WhaleDeltaEvent",
    "ExchangeFlowSnapshot",
    "_utc_now",
]
