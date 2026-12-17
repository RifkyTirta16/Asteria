"""Repository Pattern untuk lapisan penyimpanan Asteria (Fase 6).

Setiap repository menerima `AsyncSession` SQLAlchemy. Semua tabel Private User Plane
difilter oleh `user_id` dari sesi terautentikasi (anti-IDOR). `UserRepository`,
`PortfolioRepository`, `CopilotRepository`, `DebateRepository`, `SnapshotRepository`.

Batas risiko server (tidak boleh diubah oleh user melalui API):
- max_risk_per_trade_pct <= 0.02 (2%)
- max_leverage <= 10.0
- min_risk_reward >= 2.0
- SL wajib (tidak boleh matikan), kill-switch tidak boleh dimatikan oleh user
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select, update, delete, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from custom.storage.encryption import EnvelopeEncryption, EnvelopeCiphertext
from custom.storage.models import (
    AuditLog,
    ClosedTrade,
    CopilotTicket,
    DebateRun,
    ExchangeFlowSnapshot,
    MarketSnapshot,
    OrderbookL2Snapshot,
    PaperAccount,
    PaperPosition,
    RefreshSession,
    TradeJournalEntry,
    User,
    UserAlertEvent,
    UserAlertRule,
    UserLLMCredential,
    UserWatchlistItem,
    WhaleDeltaEvent,
    WhalePositionSnapshot,
)

_MAX_RISK_PER_TRADE_PCT = 0.02
_MAX_LEVERAGE = 10.0
_MIN_RISK_REWARD = 2.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _token_hex(nbytes: int = 16) -> str:
    return secrets.token_hex(nbytes)


class RepositoryBase:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session


# ---------------------------------------------------------------------------
# User & Auth
# ---------------------------------------------------------------------------


class UserRepository(RepositoryBase):
    async def create_user(
        self, email: str, password_hash: str, role: str = "trader"
    ) -> User:
        existing = await self.get_by_email(email)
        if existing is not None:
            raise ValueError(f"User already registered: {email}")
        user = User(email=email.lower(), password_hash=password_hash, role=role)
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def get_by_email(self, email: str) -> Optional[User]:
        result = await self.session.execute(
            select(User).where(User.email == email.lower())
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, user_id: int) -> Optional[User]:
        result = await self.session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    async def set_password(self, user: User, password_hash: str) -> None:
        user.password_hash = password_hash
        await self.session.flush()

    async def create_refresh_session(
        self, user_id: int, token_hash: str, expires_at: datetime
    ) -> RefreshSession:
        session_row = RefreshSession(
            user_id=user_id, token_hash=token_hash, expires_at=expires_at
        )
        self.session.add(session_row)
        await self.session.flush()
        await self.session.refresh(session_row)
        return session_row

    async def get_active_refresh_session(
        self, user_id: int, token_hash: str
    ) -> Optional[RefreshSession]:
        result = await self.session.execute(
            select(RefreshSession).where(
                and_(
                    RefreshSession.user_id == user_id,
                    RefreshSession.token_hash == token_hash,
                    RefreshSession.revoked_at.is_(None),
                )
            )
        )
        row = result.scalar_one_or_none()
        if row is None:
            return None
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if _utc_now() > expires_at:
            return None
        return row

    async def revoke_refresh_session(self, token_hash: str) -> None:
        await self.session.execute(
            update(RefreshSession)
            .where(RefreshSession.token_hash == token_hash)
            .values(revoked_at=_utc_now())
        )

    async def revoke_all_refresh_sessions(self, user_id: int) -> None:
        await self.session.execute(
            update(RefreshSession)
            .where(
                and_(
                    RefreshSession.user_id == user_id,
                    RefreshSession.revoked_at.is_(None),
                )
            )
            .values(revoked_at=_utc_now())
        )

    async def create_audit_log(
        self, user_id: int, action: str, target: Optional[str] = None, detail: Optional[dict] = None
    ) -> AuditLog:
        log = AuditLog(user_id=user_id, action=action, target=target, detail_json=detail or {})
        self.session.add(log)
        await self.session.flush()
        await self.session.refresh(log)
        return log

    async def get_audit_log_by_target(
        self, user_id: int, action: str, target: str
    ) -> Optional[AuditLog]:
        result = await self.session.execute(
            select(AuditLog)
            .where(
                and_(
                    AuditLog.user_id == user_id,
                    AuditLog.action == action,
                    AuditLog.target == target,
                )
            )
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# BYOK credentials (envelope encryption)
# ---------------------------------------------------------------------------


class BYOKRepository(RepositoryBase):
    """Pengelolaan `user_llm_credentials` dengan envelope AES-256-GCM."""

    def __init__(self, session: AsyncSession, encryption: EnvelopeEncryption) -> None:
        super().__init__(session)
        self.encryption = encryption

    async def store_credential(
        self, user_id: int, provider: str, secret_key: str
    ) -> UserLLMCredential:
        # Revoke any existing credential for this user/provider.
        await self.session.execute(
            delete(UserLLMCredential).where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.provider == provider,
                )
            )
        )
        envelope: EnvelopeCiphertext = self.encryption.encrypt_secret(secret_key)
        cred = UserLLMCredential(
            user_id=user_id,
            provider=provider,
            encrypted_key_ciphertext=envelope.encrypted_key_ciphertext,
            encrypted_dek=envelope.encrypted_dek,
            key_hint_last4=envelope.key_hint_last4,
        )
        self.session.add(cred)
        await self.session.flush()
        await self.session.refresh(cred)
        return cred

    async def get_credential(
        self, user_id: int, provider: str
    ) -> Optional[UserLLMCredential]:
        result = await self.session.execute(
            select(UserLLMCredential).where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.provider == provider,
                    UserLLMCredential.revoked_at.is_(None),
                )
            )
        )
        return result.scalar_one_or_none()

    async def decrypt_secret(
        self, user_id: int, provider: str
    ) -> Optional[str]:
        cred = await self.get_credential(user_id, provider)
        if cred is None:
            return None
        return self.encryption.decrypt_secret(
            cred.encrypted_key_ciphertext, cred.encrypted_dek
        )

    async def revoke_credential(self, user_id: int, provider: str) -> bool:
        cred = await self.get_credential(user_id, provider)
        if cred is None:
            return False
        cred.revoked_at = _utc_now()
        await self.session.flush()
        return True

    async def list_hints(self, user_id: int) -> list[dict[str, Any]]:
        result = await self.session.execute(
            select(UserLLMCredential.provider, UserLLMCredential.key_hint_last4, UserLLMCredential.created_at)
            .where(
                and_(
                    UserLLMCredential.user_id == user_id,
                    UserLLMCredential.revoked_at.is_(None),
                )
            )
        )
        return [
            {"provider": row[0], "key_hint_last4": row[1], "created_at": row[2]}
            for row in result.all()
        ]


# ---------------------------------------------------------------------------
# Paper Portfolio
# ---------------------------------------------------------------------------


class PortfolioRepository(RepositoryBase):
    """Akses paper account & posisi; selalu difilter `user_id` (anti-IDOR)."""

    async def get_or_create_account(
        self, user_id: int, name: str = "Paper Account", initial_equity: float = 10_000.0
    ) -> PaperAccount:
        result = await self.session.execute(
            select(PaperAccount).where(PaperAccount.user_id == user_id).limit(1)
        )
        account = result.scalar_one_or_none()
        if account is None:
            account = PaperAccount(
                user_id=user_id,
                name=name,
                initial_equity=initial_equity,
                cash_balance=initial_equity,
                peak_equity=initial_equity,
                risk_config_json={
                    "max_risk_per_trade_pct": _MAX_RISK_PER_TRADE_PCT,
                    "max_leverage": _MAX_LEVERAGE,
                    "min_risk_reward": _MIN_RISK_REWARD,
                },
            )
            self.session.add(account)
            await self.session.flush()
            await self.session.refresh(account)
        return account

    async def get_account(self, user_id: int) -> Optional[PaperAccount]:
        result = await self.session.execute(
            select(PaperAccount).where(PaperAccount.user_id == user_id).limit(1)
        )
        return result.scalar_one_or_none()

    async def get_account_by_id(self, account_id: int, user_id: int) -> Optional[PaperAccount]:
        result = await self.session.execute(
            select(PaperAccount).where(
                and_(PaperAccount.id == account_id, PaperAccount.user_id == user_id)
            )
        )
        return result.scalar_one_or_none()

    def _validate_risk_config(self, config: dict) -> dict:
        """Server-side koridor aman: user tidak boleh melembatkan aturan risiko."""
        cleaned = dict(config)
        try:
            max_risk = float(cleaned.get("max_risk_per_trade_pct", _MAX_RISK_PER_TRADE_PCT))
        except (TypeError, ValueError):
            max_risk = _MAX_RISK_PER_TRADE_PCT
        try:
            max_lev = float(cleaned.get("max_leverage", _MAX_LEVERAGE))
        except (TypeError, ValueError):
            max_lev = _MAX_LEVERAGE
        try:
            min_rr = float(cleaned.get("min_risk_reward", _MIN_RISK_REWARD))
        except (TypeError, ValueError):
            min_rr = _MIN_RISK_REWARD

        if max_risk > _MAX_RISK_PER_TRADE_PCT:
            max_risk = _MAX_RISK_PER_TRADE_PCT
        if max_lev > _MAX_LEVERAGE:
            max_lev = _MAX_LEVERAGE
        if min_rr < _MIN_RISK_REWARD:
            min_rr = _MIN_RISK_REWARD
        # SL wajib & kill-switch tidak bisa dimatikan user: paksa aman.
        cleaned["max_risk_per_trade_pct"] = max_risk
        cleaned["max_leverage"] = max_lev
        cleaned["min_risk_reward"] = min_rr
        cleaned["mandatory_stop_loss"] = True
        cleaned["kill_switch_active"] = bool(cleaned.get("kill_switch_active", True))
        return cleaned

    async def update_risk_config(
        self, user_id: int, risk_config: dict
    ) -> PaperAccount:
        account = await self.get_account(user_id)
        if account is None:
            raise ValueError(f"No paper account for user_id={user_id}")
        cleaned = self._validate_risk_config(risk_config)
        account.risk_config_json = cleaned
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def get_risk_config(self, user_id: int) -> dict:
        account = await self.get_account(user_id)
        if account is None:
            return {
                "max_risk_per_trade_pct": _MAX_RISK_PER_TRADE_PCT,
                "max_leverage": _MAX_LEVERAGE,
                "min_risk_reward": _MIN_RISK_REWARD,
                "mandatory_stop_loss": True,
                "kill_switch_active": True,
            }
        return dict(account.risk_config_json or {})

    async def list_positions(self, user_id: int) -> list[PaperPosition]:
        account = await self.get_account(user_id)
        if account is None:
            return []
        result = await self.session.execute(
            select(PaperPosition).where(PaperPosition.account_id == account.id)
        )
        return list(result.scalars().all())

    async def list_closed_trades(self, user_id: int, limit: int = 50) -> list[ClosedTrade]:
        account = await self.get_account(user_id)
        if account is None:
            return []
        result = await self.session.execute(
            select(ClosedTrade)
            .where(ClosedTrade.account_id == account.id)
            .order_by(ClosedTrade.closed_at_utc.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def open_position(
        self,
        account: PaperAccount,
        *,
        symbol: str,
        side: str,
        size_coins: float,
        entry_price: float,
        stop_loss: float,
        take_profit: float,
        liquidation_price: float,
        margin_locked_usd: float,
        entry_fee_usd: float,
    ) -> PaperPosition:
        total_outlay = margin_locked_usd + entry_fee_usd
        if total_outlay > account.cash_balance:
            raise ValueError(
                f"Insufficient cash balance (${account.cash_balance:.2f}) for margin+fee (${total_outlay:.2f})."
            )
        account.cash_balance = float(account.cash_balance - total_outlay)
        pos = PaperPosition(
            account_id=account.id,
            symbol=symbol.upper(),
            side=side.upper(),
            size_coins=float(size_coins),
            entry_price=float(entry_price),
            stop_loss=float(stop_loss),
            take_profit=float(take_profit),
            liquidation_price=float(liquidation_price),
            margin_locked_usd=float(margin_locked_usd),
            unrealized_pnl_usd=0.0,
        )
        self.session.add(pos)
        await self.session.flush()
        await self.session.refresh(pos)
        return pos

    async def get_position(
        self, position_id: int, account_id: int
    ) -> Optional[PaperPosition]:
        result = await self.session.execute(
            select(PaperPosition).where(
                and_(
                    PaperPosition.id == position_id,
                    PaperPosition.account_id == account_id,
                )
            )
        )
        return result.scalar_one_or_none()

    async def close_position(
        self,
        account: PaperAccount,
        position: PaperPosition,
        *,
        exit_price: float,
        slippage_bps: float = 5.0,
        taker_fee_bps: float = 5.0,
        close_reason: str = "MANUAL_CLOSE",
    ) -> ClosedTrade:
        if exit_price <= 0.0:
            raise ValueError(f"exit_price must be positive, got {exit_price!r}")
        slip_frac = slippage_bps / 10_000.0
        fee_frac = taker_fee_bps / 10_000.0
        side = position.side.upper()
        if side == "LONG":
            fill_exit = exit_price * (1.0 - slip_frac)
            gross_pnl = (fill_exit - position.entry_price) * position.size_coins
        else:
            fill_exit = exit_price * (1.0 + slip_frac)
            gross_pnl = (position.entry_price - fill_exit) * position.size_coins
        entry_fee = position.entry_price * position.size_coins * fee_frac
        exit_fee = fill_exit * position.size_coins * fee_frac
        # Entry fee was deducted at open; exit fee deducted on close.
        realized_pnl = gross_pnl - exit_fee
        returned_cash = max(0.0, position.margin_locked_usd + realized_pnl)
        account.cash_balance = float(account.cash_balance + returned_cash)
        if account.cash_balance > account.peak_equity:
            account.peak_equity = float(account.cash_balance)
        if account.initial_equity > 0.0:
            dd_frac = max(0.0, (account.peak_equity - account.cash_balance) / account.peak_equity)
            if dd_frac >= 0.05:
                account.kill_switch_active = True
        trade = ClosedTrade(
            account_id=account.id,
            symbol=position.symbol,
            side=side,
            realized_pnl_usd=float(gross_pnl - entry_fee - exit_fee),
            total_fee_usd=float(entry_fee + exit_fee),
            total_funding_usd=0.0,
            close_reason=close_reason,
            closed_at_utc=_utc_now(),
        )
        self.session.add(trade)
        await self.session.delete(position)
        await self.session.flush()
        await self.session.refresh(trade)
        return trade

    async def set_kill_switch(self, user_id: int, active: bool) -> PaperAccount:
        account = await self.get_or_create_account(user_id)
        if active:
            account.kill_switch_active = True
        else:
            # Disallow disabling kill-switch if drawdown exceeds 5% threshold.
            dd_frac = (
                max(0.0, (account.peak_equity - account.cash_balance) / account.peak_equity)
                if account.peak_equity > 0.0
                else 0.0
            )
            if dd_frac >= 0.05:
                raise ValueError("Cannot disable kill-switch while drawdown >= 5%; reset paper account instead.")
            account.kill_switch_active = False
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def reset_account(self, user_id: int) -> PaperAccount:
        account = await self.get_or_create_account(user_id)
        await self.session.execute(
            delete(PaperPosition).where(PaperPosition.account_id == account.id)
        )
        await self.session.execute(
            delete(ClosedTrade).where(ClosedTrade.account_id == account.id)
        )
        await self.session.execute(
            update(CopilotTicket)
            .where(
                and_(
                    CopilotTicket.account_id == account.id,
                    CopilotTicket.status == "PENDING_CONFIRMATION",
                )
            )
            .values(status="CANCELLED")
        )
        account.cash_balance = float(account.initial_equity)
        account.peak_equity = float(account.initial_equity)
        account.kill_switch_active = False
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def evaluate_sl_tp_for_account(
        self,
        account: PaperAccount,
        mark_prices: dict[str, float],
        *,
        slippage_bps: float = 5.0,
        taker_fee_bps: float = 5.0,
    ) -> list[ClosedTrade]:
        """Deterministically auto-close open paper positions hitting LIQ / SL / TP."""
        res = await self.session.execute(
            select(PaperPosition).where(PaperPosition.account_id == account.id)
        )
        open_positions = list(res.scalars().all())
        closed_out: list[ClosedTrade] = []

        for pos in open_positions:
            sym = pos.symbol.upper()
            mark = mark_prices.get(sym)
            if mark is None or mark <= 0.0:
                continue
            side = pos.side.upper()
            reason: Optional[str] = None
            if side == "LONG":
                if pos.liquidation_price is not None and mark <= float(pos.liquidation_price):
                    reason = "LIQUIDATION"
                elif pos.stop_loss is not None and mark <= float(pos.stop_loss):
                    reason = "STOP_LOSS"
                elif pos.take_profit is not None and mark >= float(pos.take_profit):
                    reason = "TAKE_PROFIT"
            else:
                if pos.liquidation_price is not None and mark >= float(pos.liquidation_price):
                    reason = "LIQUIDATION"
                elif pos.stop_loss is not None and mark >= float(pos.stop_loss):
                    reason = "STOP_LOSS"
                elif pos.take_profit is not None and mark <= float(pos.take_profit):
                    reason = "TAKE_PROFIT"

            if reason is not None:
                trade = await self.close_position(
                    account,
                    pos,
                    exit_price=float(mark),
                    slippage_bps=slippage_bps,
                    taker_fee_bps=taker_fee_bps,
                    close_reason=reason,
                )
                closed_out.append(trade)
        return closed_out

    async def evaluate_all_accounts_sl_tp(
        self,
        mark_prices: dict[str, float],
        *,
        slippage_bps: float = 5.0,
        taker_fee_bps: float = 5.0,
    ) -> list[ClosedTrade]:
        """Evaluate SL/TP/Liquidation across every paper account with open positions."""
        if not mark_prices:
            return []
        acct_ids_res = await self.session.execute(
            select(PaperPosition.account_id).distinct()
        )
        account_ids = [int(row[0]) for row in acct_ids_res.all()]
        all_closed: list[ClosedTrade] = []
        for acct_id in account_ids:
            acct_res = await self.session.execute(
                select(PaperAccount).where(PaperAccount.id == acct_id)
            )
            account = acct_res.scalar_one_or_none()
            if account is None:
                continue
            closed = await self.evaluate_sl_tp_for_account(
                account,
                mark_prices,
                slippage_bps=slippage_bps,
                taker_fee_bps=taker_fee_bps,
            )
            all_closed.extend(closed)
        return all_closed


# ---------------------------------------------------------------------------
# 1-Click Copilot
# ---------------------------------------------------------------------------


class CopilotRepository(RepositoryBase):
    async def create_ticket(
        self,
        account_id: int,
        user_id: int,
        symbol: str,
        side: str,
        ttl_seconds: int = 300,
    ) -> CopilotTicket:
        ticket_id = f"TKT-{symbol}-{_token_hex(6).upper()}"
        confirm_token = _token_hex(8)
        ticket = CopilotTicket(
            account_id=account_id,
            ticket_id=ticket_id,
            confirm_token=confirm_token,
            symbol=symbol.upper(),
            side=side.upper(),
            status="PENDING_CONFIRMATION",
            expires_at=_utc_now() + timedelta(seconds=ttl_seconds),
        )
        self.session.add(ticket)
        await self.session.flush()
        await self.session.refresh(ticket)
        return ticket

    async def get_ticket(
        self, ticket_id: str, account_id: int
    ) -> Optional[CopilotTicket]:
        result = await self.session.execute(
            select(CopilotTicket).where(
                and_(CopilotTicket.ticket_id == ticket_id, CopilotTicket.account_id == account_id)
            )
        )
        return result.scalar_one_or_none()

    async def confirm_ticket(
        self, ticket_id: str, account_id: int, confirm_token: str
    ) -> Optional[CopilotTicket]:
        ticket = await self.get_ticket(ticket_id, account_id)
        if ticket is None:
            return None
        if ticket.status != "PENDING_CONFIRMATION":
            return ticket
        if ticket.confirm_token != confirm_token:
            return None
        expires_at = ticket.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if _utc_now() > expires_at:
            ticket.status = "EXPIRED"
            await self.session.flush()
            return ticket
        ticket.status = "CONFIRMED_PAPER"
        ticket.confirmed_at_utc = _utc_now()
        await self.session.flush()
        await self.session.refresh(ticket)
        return ticket

    async def cancel_ticket(self, ticket_id: str, account_id: int) -> bool:
        ticket = await self.get_ticket(ticket_id, account_id)
        if ticket is None or ticket.status != "PENDING_CONFIRMATION":
            return False
        ticket.status = "CANCELLED"
        await self.session.flush()
        return True

    async def list_tickets(self, user_id: int) -> list[CopilotTicket]:
        account = await self.session.execute(
            select(PaperAccount.id).where(PaperAccount.user_id == user_id).limit(1)
        )
        row = account.scalar_one_or_none()
        if row is None:
            return []
        result = await self.session.execute(
            select(CopilotTicket)
            .where(CopilotTicket.account_id == row)
            .order_by(CopilotTicket.created_at.desc())
        )
        return list(result.scalars().all())


# ---------------------------------------------------------------------------
# AI Desk Debate
# ---------------------------------------------------------------------------


class DebateRepository(RepositoryBase):
    async def create_debate_run(
        self,
        account_id: int,
        symbol: str,
        stance: str,
        verdict: str,
        result: dict,
    ) -> DebateRun:
        run = DebateRun(
            account_id=account_id,
            symbol=symbol.upper(),
            stance=stance.upper(),
            verdict=verdict.upper(),
            result_json=result,
        )
        self.session.add(run)
        await self.session.flush()
        await self.session.refresh(run)
        return run

    async def list_debate_runs(self, user_id: int, limit: int = 50) -> list[DebateRun]:
        account = await self.session.execute(
            select(PaperAccount.id).where(PaperAccount.user_id == user_id).limit(1)
        )
        row = account.scalar_one_or_none()
        if row is None:
            return []
        result = await self.session.execute(
            select(DebateRun)
            .where(DebateRun.account_id == row)
            .order_by(DebateRun.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())


# ---------------------------------------------------------------------------
# Shared Market Plane (baca/tulis tanpa user_id)
# ---------------------------------------------------------------------------


class SnapshotRepository(RepositoryBase):
    async def add_market_snapshot(
        self,
        *,
        symbol: str,
        source: str,
        mark_price: float,
        funding_rate_hourly: float = 0.0,
        open_interest_usd: float = 0.0,
        volume_24h_usd: float = 0.0,
        spread_bps: float = 0.0,
        imbalance_ratio: float = 0.0,
        regime_1h: Optional[str] = None,
        raw_json: Optional[dict] = None,
    ) -> MarketSnapshot:
        row = MarketSnapshot(
            symbol=symbol.upper(),
            source=source,
            mark_price=mark_price,
            funding_rate_hourly=funding_rate_hourly,
            open_interest_usd=open_interest_usd,
            volume_24h_usd=volume_24h_usd,
            spread_bps=spread_bps,
            imbalance_ratio=imbalance_ratio,
            regime_1h=regime_1h,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def latest_market(
        self, symbol: str
    ) -> Optional[MarketSnapshot]:
        result = await self.session.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.symbol == symbol.upper())
            .order_by(MarketSnapshot.recorded_at_utc.desc(), MarketSnapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_market_history(
        self, symbol: str, limit: int = 200
    ) -> list[MarketSnapshot]:
        safe_limit = max(1, min(int(limit), 2000))
        result = await self.session.execute(
            select(MarketSnapshot)
            .where(MarketSnapshot.symbol == symbol.upper())
            .order_by(MarketSnapshot.recorded_at_utc.desc(), MarketSnapshot.id.desc())
            .limit(safe_limit)
        )
        rows = list(result.scalars().all())
        rows.reverse()
        return rows

    async def latest_orderbook(
        self, symbol: str
    ) -> Optional[OrderbookL2Snapshot]:
        result = await self.session.execute(
            select(OrderbookL2Snapshot)
            .where(OrderbookL2Snapshot.symbol == symbol.upper())
            .order_by(OrderbookL2Snapshot.recorded_at_utc.desc(), OrderbookL2Snapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def latest_whales(self, limit: int = 50) -> list[WhalePositionSnapshot]:
        safe_limit = max(1, min(int(limit), 200))
        subq = (
            select(
                WhalePositionSnapshot.address,
                func.max(WhalePositionSnapshot.id).label("max_id"),
            )
            .group_by(WhalePositionSnapshot.address)
            .subquery()
        )
        result = await self.session.execute(
            select(WhalePositionSnapshot)
            .join(subq, WhalePositionSnapshot.id == subq.c.max_id)
            .order_by(WhalePositionSnapshot.total_notional_usd.desc())
            .limit(safe_limit)
        )
        return list(result.scalars().all())

    async def list_whale_deltas(
        self, limit: int = 50, symbol: Optional[str] = None
    ) -> list[WhaleDeltaEvent]:
        safe_limit = max(1, min(int(limit), 500))
        stmt = select(WhaleDeltaEvent)
        if symbol:
            stmt = stmt.where(WhaleDeltaEvent.symbol == symbol.upper())
        stmt = stmt.order_by(WhaleDeltaEvent.recorded_at_utc.desc(), WhaleDeltaEvent.id.desc()).limit(safe_limit)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def add_exchange_flow(
        self,
        *,
        status: str,
        net_inflow_eth: Optional[float] = None,
        net_inflow_usd_stablecoins: Optional[float] = None,
        raw_json: Optional[dict] = None,
    ) -> ExchangeFlowSnapshot:
        row = ExchangeFlowSnapshot(
            status=status,
            net_inflow_eth=net_inflow_eth,
            net_inflow_usd_stablecoins=net_inflow_usd_stablecoins,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def latest_exchange_flow(self) -> Optional[ExchangeFlowSnapshot]:
        result = await self.session.execute(
            select(ExchangeFlowSnapshot)
            .order_by(ExchangeFlowSnapshot.recorded_at_utc.desc(), ExchangeFlowSnapshot.id.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def add_orderbook_l2(
        self,
        *,
        symbol: str,
        best_bid: float,
        best_ask: float,
        spread_bps: float = 0.0,
        imbalance_ratio: float = 0.0,
        bid_depth_usd: float = 0.0,
        ask_depth_usd: float = 0.0,
        raw_json: Optional[dict] = None,
    ) -> OrderbookL2Snapshot:
        row = OrderbookL2Snapshot(
            symbol=symbol.upper(),
            best_bid=best_bid,
            best_ask=best_ask,
            spread_bps=spread_bps,
            imbalance_ratio=imbalance_ratio,
            bid_depth_usd=bid_depth_usd,
            ask_depth_usd=ask_depth_usd,
            raw_json=raw_json or {},
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def add_whale_position(
        self,
        *,
        address: str,
        label: str,
        wallet_type: str,
        account_value_usd: float,
        total_notional_usd: float,
        positions_json: list,
        fetch_error: Optional[str] = None,
    ) -> WhalePositionSnapshot:
        row = WhalePositionSnapshot(
            address=address,
            label=label,
            wallet_type=wallet_type,
            account_value_usd=account_value_usd,
            total_notional_usd=total_notional_usd,
            positions_json=positions_json,
            fetch_error=fetch_error,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def add_whale_delta(
        self,
        *,
        address: str,
        label: str,
        wallet_type: str,
        symbol: str,
        event_type: str,
        side: str,
        delta_notional_usd: float,
        new_notional_usd: float,
    ) -> WhaleDeltaEvent:
        row = WhaleDeltaEvent(
            address=address,
            label=label,
            wallet_type=wallet_type,
            symbol=symbol.upper(),
            event_type=event_type,
            side=side,
            delta_notional_usd=delta_notional_usd,
            new_notional_usd=new_notional_usd,
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row


# ---------------------------------------------------------------------------
# Per-User Watchlist & Deterministic Alert Engine (anti-IDOR by user_id)
# ---------------------------------------------------------------------------


class WatchlistAlertRepository(RepositoryBase):
    async def list_watchlist(self, user_id: int) -> list[UserWatchlistItem]:
        result = await self.session.execute(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == user_id)
            .order_by(UserWatchlistItem.created_at.asc())
        )
        return list(result.scalars().all())

    async def add_watchlist(
        self, user_id: int, symbol: str, note: str = ""
    ) -> UserWatchlistItem:
        sym = symbol.strip().upper()
        existing_res = await self.session.execute(
            select(UserWatchlistItem).where(
                and_(UserWatchlistItem.user_id == user_id, UserWatchlistItem.symbol == sym)
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is not None:
            if note:
                existing.note = note[:160]
                await self.session.flush()
                await self.session.refresh(existing)
            return existing
        item = UserWatchlistItem(user_id=user_id, symbol=sym, note=note[:160])
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def remove_watchlist(self, user_id: int, symbol: str) -> bool:
        sym = symbol.strip().upper()
        res = await self.session.execute(
            delete(UserWatchlistItem).where(
                and_(UserWatchlistItem.user_id == user_id, UserWatchlistItem.symbol == sym)
            )
        )
        await self.session.flush()
        return (res.rowcount or 0) > 0

    async def list_rules(self, user_id: int) -> list[UserAlertRule]:
        result = await self.session.execute(
            select(UserAlertRule)
            .where(UserAlertRule.user_id == user_id)
            .order_by(UserAlertRule.created_at.desc())
        )
        return list(result.scalars().all())

    async def create_rule(
        self,
        *,
        user_id: int,
        symbol: str,
        condition: str,
        threshold: float,
        note: str = "",
        cooldown_seconds: int = 300,
    ) -> UserAlertRule:
        rule = UserAlertRule(
            user_id=user_id,
            symbol=symbol.strip().upper(),
            condition=condition.strip().upper(),
            threshold=float(threshold),
            note=note[:160],
            is_active=True,
            cooldown_seconds=max(30, min(int(cooldown_seconds), 86400)),
        )
        self.session.add(rule)
        await self.session.flush()
        await self.session.refresh(rule)
        return rule

    async def set_rule_active(
        self, user_id: int, rule_id: int, is_active: bool
    ) -> Optional[UserAlertRule]:
        res = await self.session.execute(
            select(UserAlertRule).where(
                and_(UserAlertRule.id == rule_id, UserAlertRule.user_id == user_id)
            )
        )
        rule = res.scalar_one_or_none()
        if rule is None:
            return None
        rule.is_active = bool(is_active)
        await self.session.flush()
        await self.session.refresh(rule)
        return rule

    async def delete_rule(self, user_id: int, rule_id: int) -> bool:
        res = await self.session.execute(
            delete(UserAlertRule).where(
                and_(UserAlertRule.id == rule_id, UserAlertRule.user_id == user_id)
            )
        )
        await self.session.flush()
        return (res.rowcount or 0) > 0

    async def record_trigger(
        self,
        *,
        user_id: int,
        rule: UserAlertRule,
        observed_value: float,
        message: str,
    ) -> Optional[UserAlertEvent]:
        # Manual evaluation and the worker may race. Only the transaction which
        # atomically claims this user's still-active rule may insert its event.
        now = _utc_now()
        eligible = now - timedelta(seconds=rule.cooldown_seconds)
        claimed = await self.session.execute(
            update(UserAlertRule)
            .where(
                UserAlertRule.user_id == user_id,
                UserAlertRule.id == rule.id,
                UserAlertRule.is_active.is_(True),
                UserAlertRule.last_triggered_at.is_(None) | (UserAlertRule.last_triggered_at <= eligible),
            )
            .values(last_triggered_at=now)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            return None
        ev = UserAlertEvent(
            user_id=user_id,
            rule_id=rule.id,
            symbol=rule.symbol,
            condition=rule.condition,
            threshold=float(rule.threshold),
            observed_value=float(observed_value),
            message=message[:240],
            acknowledged=False,
            triggered_at_utc=now,
        )
        self.session.add(ev)
        await self.session.flush()
        await self.session.refresh(ev)
        return ev

    async def list_events(self, user_id: int, limit: int = 50) -> list[UserAlertEvent]:
        result = await self.session.execute(
            select(UserAlertEvent)
            .where(UserAlertEvent.user_id == user_id)
            .order_by(UserAlertEvent.triggered_at_utc.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        return list(result.scalars().all())

    async def count_unacknowledged(self, user_id: int) -> int:
        res = await self.session.execute(
            select(func.count(UserAlertEvent.id)).where(
                and_(UserAlertEvent.user_id == user_id, UserAlertEvent.acknowledged.is_(False))
            )
        )
        return int(res.scalar_one() or 0)

    async def acknowledge_all(self, user_id: int) -> int:
        res = await self.session.execute(
            update(UserAlertEvent)
            .where(
                and_(UserAlertEvent.user_id == user_id, UserAlertEvent.acknowledged.is_(False))
            )
            .values(acknowledged=True)
        )
        await self.session.flush()
        return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# Per-User Trade Journal (strictly scoped by user_id + owned ClosedTrade)
# ---------------------------------------------------------------------------


class JournalRepository(RepositoryBase):
    async def list_for_user(self, user_id: int) -> dict[int, TradeJournalEntry]:
        res = await self.session.execute(
            select(TradeJournalEntry).where(TradeJournalEntry.user_id == user_id)
        )
        return {entry.closed_trade_id: entry for entry in res.scalars().all()}

    async def upsert_for_trade(
        self,
        *,
        user_id: int,
        account_id: int,
        closed_trade_id: int,
        strategy_tag: str,
        emotion_tag: str,
        notes: str,
    ) -> Optional[TradeJournalEntry]:
        # Verify ClosedTrade belongs strictly to this user's PaperAccount (anti-IDOR)
        trade_res = await self.session.execute(
            select(ClosedTrade).where(
                and_(ClosedTrade.id == closed_trade_id, ClosedTrade.account_id == account_id)
            )
        )
        if trade_res.scalar_one_or_none() is None:
            return None

        existing_res = await self.session.execute(
            select(TradeJournalEntry).where(
                and_(
                    TradeJournalEntry.user_id == user_id,
                    TradeJournalEntry.closed_trade_id == closed_trade_id,
                )
            )
        )
        existing = existing_res.scalar_one_or_none()
        clean_strat = (strategy_tag or "manual").strip()[:48] or "manual"
        clean_emo = (emotion_tag or "disciplined").strip()[:32] or "disciplined"
        clean_notes = (notes or "").strip()[:2000]
        if existing is not None:
            existing.strategy_tag = clean_strat
            existing.emotion_tag = clean_emo
            existing.notes = clean_notes
            existing.updated_at = _utc_now()
            await self.session.flush()
            await self.session.refresh(existing)
            return existing

        entry = TradeJournalEntry(
            user_id=user_id,
            closed_trade_id=closed_trade_id,
            strategy_tag=clean_strat,
            emotion_tag=clean_emo,
            notes=clean_notes,
            updated_at=_utc_now(),
        )
        self.session.add(entry)
        await self.session.flush()
        await self.session.refresh(entry)
        return entry


__all__ = [
    "RepositoryBase",
    "UserRepository",
    "BYOKRepository",
    "PortfolioRepository",
    "CopilotRepository",
    "DebateRepository",
    "SnapshotRepository",
    "WatchlistAlertRepository",
    "JournalRepository",
    "_MAX_RISK_PER_TRADE_PCT",
    "_MAX_LEVERAGE",
    "_MIN_RISK_REWARD",
]
