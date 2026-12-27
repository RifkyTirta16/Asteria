"""Paper positions, account balances and trade lifecycle."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import and_, delete, select, update

from custom.storage.models import ClosedTrade, CopilotTicket, PaperAccount, PaperPosition
from custom.storage.repos.base import (
    _MAX_LEVERAGE,
    _MAX_RISK_PER_TRADE_PCT,
    _MIN_RISK_REWARD,
    RepositoryBase,
    _utc_now,
)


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
            select(PaperAccount).where(and_(PaperAccount.id == account_id, PaperAccount.user_id == user_id))
        )
        return result.scalar_one_or_none()

    def _validate_risk_config(self, config: dict) -> dict:
        """Server-side koridor aman: user tidak boleh melembatkan aturan risiko."""
        cleaned = dict(config)
        try:
            max_risk = float(cleaned.get("max_risk_per_trade_pct", _MAX_RISK_PER_TRADE_PCT))
        except TypeError, ValueError:
            max_risk = _MAX_RISK_PER_TRADE_PCT
        try:
            max_lev = float(cleaned.get("max_leverage", _MAX_LEVERAGE))
        except TypeError, ValueError:
            max_lev = _MAX_LEVERAGE
        try:
            min_rr = float(cleaned.get("min_risk_reward", _MIN_RISK_REWARD))
        except TypeError, ValueError:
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

    async def update_risk_config(self, user_id: int, risk_config: dict) -> PaperAccount:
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

    async def get_position(self, position_id: int, account_id: int) -> Optional[PaperPosition]:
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
                raise ValueError(
                    "Cannot disable kill-switch while drawdown >= 5%; reset paper account instead."
                )
            account.kill_switch_active = False
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def reset_account(self, user_id: int) -> PaperAccount:
        account = await self.get_or_create_account(user_id)
        await self.session.execute(delete(PaperPosition).where(PaperPosition.account_id == account.id))
        await self.session.execute(delete(ClosedTrade).where(ClosedTrade.account_id == account.id))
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
        res = await self.session.execute(select(PaperPosition).where(PaperPosition.account_id == account.id))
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
        acct_ids_res = await self.session.execute(select(PaperPosition.account_id).distinct())
        account_ids = [int(row[0]) for row in acct_ids_res.all()]
        all_closed: list[ClosedTrade] = []
        for acct_id in account_ids:
            acct_res = await self.session.execute(select(PaperAccount).where(PaperAccount.id == acct_id))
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
