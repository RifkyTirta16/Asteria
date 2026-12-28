"""Paper positions, account balances and trade lifecycle."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional, Sequence

from sqlalchemy import and_, delete, select, update

from custom.storage.models import ClosedTrade, CopilotTicket, PaperAccount, PaperPosition
from custom.storage.repos.base import (
    _MAX_LEVERAGE,
    _MAX_RISK_PER_TRADE_PCT,
    _MIN_RISK_REWARD,
    RepositoryBase,
    _utc_now,
)

_DD_EPS = 1e-12


def compute_isolated_equity(
    cash_balance: float,
    open_positions: Sequence[PaperPosition],
    mark_prices: Optional[dict[str, float]] = None,
) -> tuple[float, float, float]:
    """Return `(equity_usd, total_locked_margin, total_unrealized_pnl)` using isolated-margin floor."""
    total_locked = 0.0
    total_upnl = 0.0
    isolated_positions_equity = 0.0
    upper_marks = {k.upper(): v for k, v in mark_prices.items()} if mark_prices else None

    for pos in open_positions:
        margin = max(0.0, float(pos.margin_locked_usd))
        mark_override = upper_marks.get(pos.symbol.upper()) if upper_marks else None
        if mark_override is not None and math.isfinite(mark_override) and mark_override > 0.0:
            if pos.side.upper() == "LONG":
                upnl = (float(mark_override) - float(pos.entry_price)) * float(pos.size_coins)
            else:
                upnl = (float(pos.entry_price) - float(mark_override)) * float(pos.size_coins)
        else:
            raw_upnl = float(pos.unrealized_pnl_usd or 0.0)
            upnl = raw_upnl if math.isfinite(raw_upnl) else 0.0
        total_locked += margin
        total_upnl += upnl
        isolated_positions_equity += max(0.0, margin + upnl)

    return float(cash_balance) + isolated_positions_equity, total_locked, total_upnl


def utc_baseline(account: PaperAccount, equity: float, now: datetime | None = None) -> float:
    """Carry the last marked equity across a UTC day boundary, including locked margin."""
    day = (now or _utc_now()).astimezone(timezone.utc).date().isoformat()
    if account.risk_day_utc != day or account.day_start_equity is None:
        account.risk_day_utc = day
        account.day_start_equity = equity
    return float(account.day_start_equity)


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
                risk_day_utc=_utc_now().date().isoformat(),
                day_start_equity=initial_equity,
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

    async def lock_account(self, user_id: int) -> PaperAccount:
        """Serialize user mutations with worker ledger writes and discard any stale ORM read."""
        account = await self.get_or_create_account(user_id)
        if self.session.bind.dialect.name == "sqlite":
            await self.session.execute(update(PaperAccount).where(
                PaperAccount.id == account.id, PaperAccount.user_id == user_id
            ).values(cash_balance=PaperAccount.cash_balance))
        await self.session.refresh(account, with_for_update=True)
        return account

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

        if not math.isfinite(max_risk) or max_risk <= 0.0 or max_risk > _MAX_RISK_PER_TRADE_PCT:
            max_risk = _MAX_RISK_PER_TRADE_PCT
        if not math.isfinite(max_lev) or max_lev < 1.0 or max_lev > _MAX_LEVERAGE:
            max_lev = _MAX_LEVERAGE
        if not math.isfinite(min_rr) or min_rr < _MIN_RISK_REWARD:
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

    async def risk_inputs(self, account: PaperAccount, equity: float, now: datetime | None = None) -> dict:
        return {
            "daily_start_equity_usd": utc_baseline(account, equity, now),
            "recent_closed_trades": await self.list_closed_trades(account.user_id, limit=25),
        }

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
        for field_name, val in (
            ("size_coins", size_coins),
            ("entry_price", entry_price),
            ("stop_loss", stop_loss),
            ("take_profit", take_profit),
            ("liquidation_price", liquidation_price),
            ("margin_locked_usd", margin_locked_usd),
        ):
            if not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0.0:
                raise ValueError(f"{field_name} must be finite and positive, got {val!r}")
        if not isinstance(entry_fee_usd, (int, float)) or not math.isfinite(entry_fee_usd) or entry_fee_usd < 0.0:
            raise ValueError(f"entry_fee_usd must be finite and >= 0, got {entry_fee_usd!r}")

        total_outlay = float(margin_locked_usd) + float(entry_fee_usd)
        if total_outlay > account.cash_balance + 1e-9:
            raise ValueError(
                f"Insufficient cash balance (${account.cash_balance:.2f}) for margin+fee (${total_outlay:.2f})."
            )
        account.cash_balance = max(0.0, float(account.cash_balance - total_outlay))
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
            entry_fee_usd=entry_fee_usd,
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
        if not isinstance(exit_price, (int, float)) or not math.isfinite(exit_price) or exit_price <= 0.0:
            raise ValueError(f"exit_price must be finite and positive, got {exit_price!r}")
        if not math.isfinite(slippage_bps) or slippage_bps < 0.0:
            raise ValueError(f"slippage_bps must be finite and >= 0, got {slippage_bps!r}")
        if not math.isfinite(taker_fee_bps) or taker_fee_bps < 0.0:
            raise ValueError(f"taker_fee_bps must be finite and >= 0, got {taker_fee_bps!r}")
        slip_frac = slippage_bps / 10_000.0
        fee_frac = taker_fee_bps / 10_000.0
        side = position.side.upper()
        if side == "LONG":
            fill_exit = exit_price * (1.0 - slip_frac)
            gross_pnl = (fill_exit - position.entry_price) * position.size_coins
        else:
            fill_exit = exit_price * (1.0 + slip_frac)
            gross_pnl = (position.entry_price - fill_exit) * position.size_coins
        entry_fee = position.entry_fee_usd
        if entry_fee is None:
            entry_fee = position.entry_price * position.size_coins * fee_frac
        if account.risk_day_utc != _utc_now().date().isoformat() or account.day_start_equity is None:
            before = await self.list_positions(account.user_id)
            utc_baseline(account, compute_isolated_equity(account.cash_balance, before)[0])
        exit_fee = fill_exit * position.size_coins * fee_frac
        # Entry fee was deducted at open; exit fee deducted on close.
        # Isolated-margin zero-floor bankruptcy cap keeps final_cash - initial == sum(realized_pnl_usd).
        returned_cash = max(0.0, position.margin_locked_usd + gross_pnl - exit_fee)
        net_realized_pnl = returned_cash - position.margin_locked_usd - entry_fee + position.funding_usd
        account.cash_balance = float(account.cash_balance + returned_cash)

        trade = ClosedTrade(
            account_id=account.id,
            symbol=position.symbol,
            side=side,
            realized_pnl_usd=float(net_realized_pnl),
            total_fee_usd=float(entry_fee + exit_fee),
            total_funding_usd=position.funding_usd,
            close_reason=close_reason,
            closed_at_utc=_utc_now(),
        )
        # The order and its evaluation share one transaction. A stale second closer must roll back.
        if position.automation_decision_id:
            from custom.storage.repos.ai_memory import AIMemoryRepository

            await AIMemoryRepository(self.session).record_evaluation(
                user_id=account.user_id, decision_id=position.automation_decision_id,
                evaluated_at=trade.closed_at_utc, horizon="closed", method_version="ledger_v1",
                position_status={"STOP_LOSS":"CLOSED_SL", "TAKE_PROFIT":"CLOSED_TP",
                                 "LIQUIDATION":"CLOSED_LIQ"}.get(close_reason,"CLOSED_MANUAL"),
                pnl_after_fees_usd=trade.realized_pnl_usd, funding_usd=trade.total_funding_usd,
                fees_usd=trade.total_fee_usd,
            )
        self.session.add(trade)
        await self.session.delete(position)
        await self.session.flush()

        rem_res = await self.session.execute(
            select(PaperPosition).where(PaperPosition.account_id == account.id)
        )
        remaining_positions = list(rem_res.scalars().all())
        equity_after, _, _ = compute_isolated_equity(account.cash_balance, remaining_positions)
        if equity_after > account.peak_equity:
            account.peak_equity = float(equity_after)
        baseline = utc_baseline(account, equity_after)
        if baseline > 0.0:
            dd_frac = max(0.0, (baseline - equity_after) / baseline)
            if dd_frac + _DD_EPS >= 0.05:
                account.kill_switch_active = True

        await self.session.flush()
        await self.session.refresh(trade)
        return trade

    async def set_kill_switch(self, user_id: int, active: bool) -> PaperAccount:
        account = await self.lock_account(user_id)
        if active:
            account.kill_switch_active = True
        else:
            # Disallow disabling kill-switch if total isolated equity drawdown >= 5%.
            pos_res = await self.session.execute(
                select(PaperPosition).where(PaperPosition.account_id == account.id)
            )
            open_positions = list(pos_res.scalars().all())
            equity_now, _, _ = compute_isolated_equity(account.cash_balance, open_positions)
            baseline = utc_baseline(account, equity_now)
            dd_frac = (
                max(0.0, (baseline - equity_now) / baseline)
                if baseline > 0.0
                else 0.0
            )
            if dd_frac + _DD_EPS >= 0.05:
                raise ValueError(
                    "Cannot disable kill-switch while drawdown >= 5%; reset paper account instead."
                )
            account.kill_switch_active = False
        await self.session.flush()
        await self.session.refresh(account)
        return account

    async def reset_account(self, user_id: int) -> PaperAccount:
        account = await self.lock_account(user_id)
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
        account.day_start_equity = float(account.initial_equity)
        account.risk_day_utc = _utc_now().date().isoformat()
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
            if mark is None or not isinstance(mark, (int, float)) or not math.isfinite(mark) or mark <= 0.0:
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

    async def mark_and_fund(
        self, account: PaperAccount, marks: dict[str, float], rates: dict[str, float], now: datetime
    ) -> None:
        """One signed simulated payment per observed UTC hour, no invented gap backfill."""
        positions = await self.list_positions(account.user_id)
        baseline = utc_baseline(account, compute_isolated_equity(account.cash_balance, positions)[0], now)
        hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
        for position in positions:
            mark = marks.get(position.symbol)
            if mark is None or not math.isfinite(mark) or mark <= 0:
                continue
            signed_size = position.size_coins * (1 if position.side == "LONG" else -1)
            position.unrealized_pnl_usd = (mark - position.entry_price) * signed_size
            rate = rates.get(position.symbol)
            if rate is None or not math.isfinite(rate) or position.opened_at_utc.replace(tzinfo=timezone.utc) >= hour:
                continue
            payment = -signed_size * mark * rate
            changed = await self.session.execute(
                update(PaperPosition).where(
                    PaperPosition.id == position.id, PaperPosition.account_id == account.id,
                    PaperPosition.last_funding_at.is_(None) | (PaperPosition.last_funding_at < hour)
                ).values(last_funding_at=hour, funding_usd=PaperPosition.funding_usd + payment)
                .execution_options(synchronize_session=False)
            )
            if changed.rowcount == 1:
                account.cash_balance += payment
                await self.session.refresh(position)
        equity = compute_isolated_equity(account.cash_balance, positions)[0]
        account.peak_equity = max(account.peak_equity, equity)
        if baseline > 0 and (baseline - equity) / baseline + _DD_EPS >= 0.05:
            account.kill_switch_active = True

    async def evaluate_all_accounts_sl_tp(
        self,
        mark_prices: dict[str, float],
        *,
        funding_rates: Optional[dict[str, float]] = None,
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
            acct_res = await self.session.execute(select(PaperAccount).where(PaperAccount.id == acct_id).with_for_update())
            account = acct_res.scalar_one_or_none()
            if account is None:
                continue
            if funding_rates is not None:
                await self.mark_and_fund(account, mark_prices, funding_rates, _utc_now())
            closed = await self.evaluate_sl_tp_for_account(
                account,
                mark_prices,
                slippage_bps=slippage_bps,
                taker_fee_bps=taker_fee_bps,
            )
            all_closed.extend(closed)
        return all_closed
