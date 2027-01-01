"""Autonomous Core worker for closed-candle observation and opt-in paper execution (C2/C3).

Strictly separate from `custom/workers/market_ingestor.py`:
- Starts stopped by default in `observe` mode (zero balance mutation, zero AI cost).
- Evaluates strictly CLOSED candles; never chases missed historical candles after restart.
- Enforces lease-based idempotent claims `(account_id, bot_id, symbol, timeframe, candle_close_at)`.
- Re-checks account state, kill-switch, and deterministic RiskGate inside the commit transaction
  before any simulated paper order is opened.
- PAPER_TRADING_ONLY=True & LIVE_EXECUTION_HARD_DISABLED=True are enforced unconditionally.
"""

from __future__ import annotations

import inspect
import math
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Final, Optional, Sequence

from sqlalchemy import and_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from custom.api.services.accounts import (
    SLIPPAGE_BPS,
    TAKER_FEE_BPS,
    compute_domain_isolated_equity,
    ensure_utc,
    orm_positions_to_domain,
    risk_config_from_account,
)
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import (
    Candle,
    MarketWhaleSnapshot,
)
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.deterministic import evaluate_strategy
from custom.engine.models import RiskConfig, StrategyProfileLiteral, TradeProposal
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.risk_gate import RiskGate
from custom.logging import get_logger
from custom.storage.models import AutomationState, PaperAccount
from custom.storage.repos.ai_memory import AIMemoryRepository, redact_memory_text
from custom.storage.repositories import AutomationRepository, PortfolioRepository, StaleClaimOwnershipError

logger = get_logger(__name__)

PAPER_AUTOMATION_ONLY: Final[bool] = True

_VALID_PROFILES: frozenset[str] = frozenset(
    {"regime_filtered", "baseline_legacy", "range_mean_reversion", "structural_trend_v2"}
)


class AIAdvisorTimeoutError(TimeoutError):
    """Raised when an AI provider call times out with uncertain billing status."""


@dataclass(frozen=True)
class AIAdviceOutcome:
    proposal: Optional[TradeProposal]
    input_tokens: int
    output_tokens: int
    summary_note: str = ""


@dataclass(frozen=True)
class CycleResult:
    status: str
    decision_id: Optional[str] = None
    outcome: Optional[str] = None
    order_position_id: Optional[int] = None
    reason: str = ""
    closed_positions_count: int = 0
    ai_used: bool = False
    ai_usage_status: Optional[str] = None


def validate_closed_candles(
    candles: Sequence[Candle],
    timeframe: str,
    now_utc: datetime,
    *,
    max_candle_age_seconds: int = 3900,
    min_candles: int = 25,
) -> tuple[Optional[list[Candle]], Optional[datetime], Optional[str]]:
    """Validate ordering, completeness, finiteness, and freshness of closed candles.

    Returns `(closed_candles, latest_candle_close_utc, error_reason)`.
    Never substitutes zero for missing/invalid prices and never returns unclosed candles.
    """
    tf = timeframe.strip().lower()
    interval_ms = TIMEFRAME_INTERVAL_MS.get(tf)
    if interval_ms is None:
        return None, None, f"Unsupported timeframe '{timeframe}'."

    if not candles:
        return None, None, "Candle series is empty."

    now = ensure_utc(now_utc)
    now_ms = int(now.timestamp() * 1000)

    closed: list[Candle] = []
    prev_ts: Optional[int] = None
    for candle in candles:
        if prev_ts is not None and candle.timestamp_ms <= prev_ts:
            return None, None, "Candle timestamps are not strictly ascending."
        for val in (candle.open, candle.high, candle.low, candle.close):
            if not math.isfinite(val) or val <= 0.0:
                return None, None, "Candle contains non-finite or non-positive OHLC price."
        if candle.high < candle.low or not math.isfinite(candle.volume) or candle.volume < 0.0:
            return None, None, "Candle contains invalid high/low or volume values."
        prev_ts = candle.timestamp_ms
        if candle.timestamp_ms + interval_ms <= now_ms:
            closed.append(candle)

    if len(closed) < min_candles:
        return None, None, f"Insufficient closed candles ({len(closed)} < {min_candles})."

    # Check gap integrity across the recent evaluation tail (last 10 closed candles).
    tail = closed[-10:]
    for idx in range(1, len(tail)):
        delta = tail[idx].timestamp_ms - tail[idx - 1].timestamp_ms
        if delta != interval_ms:
            return (
                None,
                None,
                f"Detected candle data gap ({delta}ms != expected {interval_ms}ms); entry blocked.",
            )

    latest_close_ms = closed[-1].timestamp_ms + interval_ms
    age_seconds = (now_ms - latest_close_ms) / 1000.0
    if age_seconds < 0.0:
        return None, None, "Latest candle is not yet closed."
    if age_seconds > float(max_candle_age_seconds):
        return (
            None,
            None,
            f"Latest closed candle is stale ({age_seconds:.0f}s > {max_candle_age_seconds}s); "
            "missed historical candles are not chased.",
        )

    latest_close_utc = datetime.fromtimestamp(latest_close_ms / 1000.0, tz=timezone.utc)
    return closed, latest_close_utc, None


def _default_proposal_evaluator(
    strategy_name: str,
    risk_cfg: RiskConfig,
    snapshot: MarketWhaleSnapshot,
    symbol: str,
) -> TradeProposal:
    profile: StrategyProfileLiteral = (
        strategy_name  # type: ignore[assignment]
        if strategy_name in _VALID_PROFILES
        else "regime_filtered"
    )
    debate = evaluate_strategy(
        strategy_profile=profile,
        risk_config=risk_cfg,
        analyst_config={"id": "analyst", "name": "Deterministic Analyst"},
        skeptic_config={"id": "skeptic", "name": "Deterministic Bear Skeptic"},
        snapshot=snapshot,
        symbol=symbol.upper(),
        requested_leverage=min(3.0, risk_cfg.max_leverage),
        notes=[],
    )
    return debate.proposal


async def evaluate_account_closed_candle(
    session: AsyncSession,
    *,
    user_id: int,
    account_id: int,
    candles: Sequence[Candle],
    now_utc: Optional[datetime] = None,
    snapshot: MarketWhaleSnapshot,
    monitor_positions: bool = True,
    observe_version: Optional[int] = None,
    trusted_mark_price: Optional[float] = None,
    lease_seconds: int = 60,
    max_candle_age_seconds: int = 3900,
    proposal_fn: Optional[Callable[[str, RiskConfig, MarketWhaleSnapshot, str], TradeProposal]] = None,
    ai_advisor_fn: Optional[
        Callable[[str, RiskConfig, MarketWhaleSnapshot, str], AIAdviceOutcome | Awaitable[AIAdviceOutcome]]
    ] = None,
    ai_provider: str = "gemini",
    ai_model: str = "gemini-3.5-flash-lite",
    ai_max_input_tokens: int = 2000,
    ai_max_output_tokens: int = 512,
    before_commit_hook: Optional[Callable[[], None]] = None,
) -> CycleResult:
    """Execute one atomic closed-candle autonomous cycle for a single account."""
    if not (
        PAPER_TRADING_ONLY and PAPER_COPILOT_ONLY and LIVE_EXECUTION_HARD_DISABLED and PAPER_AUTOMATION_ONLY
    ):
        raise RuntimeError("LIVE_EXECUTION_HARD_DISABLED invariant violated.")

    now = ensure_utc(now_utc) if now_utc is not None else datetime.now(timezone.utc)
    started = time.monotonic()
    auto_repo = AutomationRepository(session)
    port_repo = PortfolioRepository(session)

    state_row = await auto_repo.get_or_create_state(user_id, account_id)
    account = await port_repo.get_account_by_id(account_id, user_id)
    if account is None:
        return CycleResult(status="missing_account", reason="Paper account not found for user.")

    def observation_allowed(row):
        return observe_version is None or (
            row.mode == "observe" and row.version == observe_version and not row.ai_enabled
            and not row.emergency_stop_ack_required and row.state == "running"
        )

    if not observation_allowed(state_row):
        return CycleResult(status="skipped_policy")

    # Stopped accounts never open entries and do not consume candle claims.
    if state_row.state == "stopped":
        return CycleResult(status="skipped_stopped", reason=state_row.reason)

    symbol = state_row.symbol.upper()
    timeframe = state_row.timeframe.lower()
    interval_ms = TIMEFRAME_INTERVAL_MS.get(timeframe, 3_600_000)

    # 1. Validate closed candles before any entry evaluation.
    closed_candles, candle_close_utc, validation_err = validate_closed_candles(
        candles,
        timeframe,
        now,
        max_candle_age_seconds=max_candle_age_seconds,
    )

    # Always monitor existing open positions whenever a valid trusted mark price exists
    # (even when paused or degraded due to stale/gapped candles).
    effective_mark: Optional[float] = None
    if trusted_mark_price is not None and math.isfinite(trusted_mark_price) and trusted_mark_price > 0.0:
        effective_mark = float(trusted_mark_price)
    elif closed_candles:
        effective_mark = snapshot.markets[symbol].mark_price

    closed_trades = []
    if observe_version is None and monitor_positions and effective_mark is not None:
        closed_trades = await port_repo.evaluate_sl_tp_for_account(
            account,
            {symbol: effective_mark},
            slippage_bps=SLIPPAGE_BPS,
            taker_fee_bps=TAKER_FEE_BPS,
        )

    if validation_err is not None or closed_candles is None or candle_close_utc is None:
        reason = validation_err or "Invalid market candle data."
        if state_row.state == "running":
            state_row.state = "degraded"
            state_row.version = int(state_row.version) + 1
            state_row.reason = "stale_market_data"
            state_row.heartbeat_at = now
            state_row.updated_at = now
            await auto_repo.record_event(
                user_id=user_id,
                account_id=account_id,
                kind="stale_blocked",
                symbol=symbol,
                reason=reason,
                occurred_at=now,
            )
        await session.commit()
        return CycleResult(
            status="blocked_stale",
            outcome="BLOCKED_STALE",
            reason=reason,
            closed_positions_count=len(closed_trades),
        )

    # Paused & degraded states monitor open positions and refresh heartbeat, never open entries.
    if state_row.state in ("paused", "degraded"):
        state_row.heartbeat_at = now
        state_row.next_evaluation_at = candle_close_utc + timedelta(milliseconds=interval_ms)
        state_row.updated_at = now
        await session.commit()
        return CycleResult(
            status=f"monitored_{state_row.state}",
            reason=state_row.reason,
            closed_positions_count=len(closed_trades),
        )

    market = snapshot.markets[symbol]
    funding_rate_hourly = market.funding_rate_hourly
    spread_bps = market.orderbook.spread_bps
    expected_version = state_row.version
    policy = (
        state_row.ai_enabled,
        state_row.ai_requires_opinion,
        state_row.advisor_provider,
        state_row.ai_daily_limit,
        state_row.ai_monthly_limit,
    )
    # 2. Claim single evaluation slot with lease & ownership token.
    claimed, owner_token, claim = await auto_repo.claim_candle_slot(
        user_id=user_id,
        account_id=account_id,
        bot_id=state_row.bot_id,
        symbol=symbol,
        timeframe=timeframe,
        candle_close_at=candle_close_utc,
        lease_seconds=lease_seconds,
        now_utc=now,
    )
    if not claimed or owner_token is None or claim is None:
        state_row.heartbeat_at = now
        state_row.next_evaluation_at = candle_close_utc + timedelta(milliseconds=interval_ms)
        await session.commit()
        return CycleResult(
            status="already_claimed",
            reason="Closed candle slot already claimed or completed.",
            closed_positions_count=len(closed_trades),
        )

    # Persist lease acquisition before running strategy so a competing worker sees the active lease.
    await session.commit()

    # 3. Evaluate deterministic signal & RiskGate (zero LLM calls).
    next_eval_utc = candle_close_utc + timedelta(milliseconds=interval_ms)
    try:
        # 4. Re-read account & automation state fresh right before finalizing / opening paper position.
        acct_stmt = select(PaperAccount).where(
            and_(PaperAccount.id == account_id, PaperAccount.user_id == user_id)
        )
        state_stmt = select(AutomationState).where(
            and_(AutomationState.id == state_row.id, AutomationState.user_id == user_id)
        )
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            acct_stmt = acct_stmt.with_for_update()
            state_stmt = state_stmt.with_for_update()

        async def locked_rows():
            if session.bind.dialect.name == "sqlite":
                # Obtain SQLite's writer lock before re-reading both records.
                await session.execute(
                    update(PaperAccount)
                    .where(PaperAccount.id == account_id, PaperAccount.user_id == user_id)
                    .values(cash_balance=PaperAccount.cash_balance)
                )
            return (
                (await session.execute(acct_stmt.execution_options(populate_existing=True))).scalar_one(),
                (await session.execute(state_stmt.execution_options(populate_existing=True))).scalar_one(),
            )

        def still_running(row):
            return (
                row.state == "running"
                and observation_allowed(row)
                and row.version == expected_version
                and policy
                == (
                    row.ai_enabled,
                    row.ai_requires_opinion,
                    row.advisor_provider,
                    row.ai_daily_limit,
                    row.ai_monthly_limit,
                )
            )

        fresh_account, fresh_state = await locked_rows()
        risk_cfg = risk_config_from_account(fresh_account.risk_config_json)
        evaluator = proposal_fn or _default_proposal_evaluator
        mark_px = market.mark_price

        mem_repo = AIMemoryRepository(session)
        ai_used = False
        ai_usage_id: Optional[int] = None
        ai_usage_status: Optional[str] = None
        ai_fallback_reason: Optional[str] = None
        proposal: Optional[TradeProposal] = None

        if fresh_state.ai_enabled and ai_advisor_fn is None:
            ai_fallback_reason = "Advisor unavailable. Check provider, BYOK and both spending limits."
        if (
            still_running(fresh_state)
            and fresh_state.ai_enabled
            and ai_advisor_fn is not None
            and not fresh_account.kill_switch_active
        ):
            budget_req_id = f"cycle-{claim.id}-{candle_close_utc.strftime('%Y%m%dT%H%M')}"
            reservation = await mem_repo.reserve_ai_budget(
                user_id=user_id,
                account_id=account_id,
                request_id=budget_req_id,
                provider=ai_provider,
                model=ai_model,
                max_input_tokens=ai_max_input_tokens,
                max_output_tokens=ai_max_output_tokens,
                now_utc=now,
            )
            ai_usage_status = reservation.status
            if reservation.usage_record is not None:
                ai_usage_id = reservation.usage_record.id
            await session.commit()

            if not reservation.allowed or reservation.usage_record is None or reservation.replay:
                ai_fallback_reason = "prior_reservation" if reservation.replay else reservation.reason
            else:
                usage_uid = reservation.usage_record.usage_id
                try:
                    advice = ai_advisor_fn(fresh_state.strategy_name, risk_cfg, snapshot, symbol)
                    if inspect.isawaitable(advice):
                        advice = await advice
                    reconciled = await mem_repo.reconcile_ai_usage(
                        user_id=user_id,
                        usage_id=usage_uid,
                        outcome="settled",
                        input_tokens=advice.input_tokens,
                        output_tokens=advice.output_tokens,
                        reason=advice.summary_note or "AI advisor response reconciled.",
                        now_utc=now,
                    )
                    ai_usage_status = reconciled.status if reconciled is not None else "SETTLED"
                    ai_used = True
                    proposal = advice.proposal
                except TimeoutError:
                    reconciled = await mem_repo.reconcile_ai_usage(
                        user_id=user_id,
                        usage_id=usage_uid,
                        outcome="uncertain_billing",
                        reason="Provider AI timeout. Reservasi ditahan.",
                        now_utc=now,
                    )
                    ai_usage_status = reconciled.status if reconciled is not None else "UNCERTAIN_BILLING"
                    ai_fallback_reason = redact_memory_text("Provider AI timeout. Reservasi ditahan.")
                except Exception as exc:
                    reconciled = await mem_repo.reconcile_ai_usage(
                        user_id=user_id,
                        usage_id=usage_uid,
                        outcome="uncertain_billing",
                        reason=f"Provider AI gagal ({type(exc).__name__}); reservasi ditahan.",
                        now_utc=now,
                    )
                    ai_usage_status = reconciled.status if reconciled is not None else "UNCERTAIN_BILLING"
                    ai_fallback_reason = redact_memory_text(
                        f"Provider AI gagal ({type(exc).__name__}); reservasi ditahan."
                    )

            # Re-read locked rows cleanly after reservation/reconciliation transaction boundary.
            await session.commit()
            fresh_account, fresh_state = await locked_rows()
            risk_cfg = risk_config_from_account(fresh_account.risk_config_json)

        if proposal is None:
            if fresh_state.ai_enabled and fresh_state.ai_requires_opinion and not ai_used:
                hold_note = ai_fallback_reason or "Opini AI wajib tidak tersedia."
                proposal = TradeProposal(
                    symbol=symbol,
                    side="PASS",
                    entry_price=mark_px,
                    thesis=redact_memory_text(f"HOLD wajib AI: {hold_note}"),
                )
            else:
                proposal = evaluator(fresh_state.strategy_name, risk_cfg, snapshot, symbol)

        tf_ind = snapshot.markets[symbol].timeframes.get(timeframe)
        regime_label = tf_ind.regime if tf_ind is not None else None

        orm_positions = await port_repo.list_positions(user_id)
        domain_positions = orm_positions_to_domain(orm_positions, {symbol: mark_px})
        equity_usd = compute_domain_isolated_equity(float(fresh_account.cash_balance), domain_positions)

        slip_frac = SLIPPAGE_BPS / 10_000.0
        fill_entry = mark_px * (1 + slip_frac if proposal.side == "LONG" else 1 - slip_frac)
        if fresh_state.mode == "paper" and proposal.side != "PASS":
            proposal = proposal.model_copy(update={"entry_price": fill_entry})
        risk_decision = RiskGate(risk_cfg).evaluate(
            proposal=proposal,
            equity_usd=equity_usd,
            **await port_repo.risk_inputs(fresh_account, equity_usd, now),
            open_positions=domain_positions,
            current_funding_hourly=funding_rate_hourly,
            eval_time_utc=now,
        )

        signal_label = "HOLD" if proposal.side == "PASS" else proposal.side
        order_position_id: Optional[int] = None
        outcome = "HOLD"
        reason = proposal.thesis or "No directional edge on closed candle."

        # Check concurrent stop / kill-switch right before any entry mutation.
        age_at_execution = (now - ensure_utc(snapshot.collected_at_utc)).total_seconds() + (
            time.monotonic() - started
        )
        if not still_running(fresh_state):
            outcome = "BLOCKED_STOPPED"
            reason = "Bot state or advisor policy changed before execution."
        elif not 0 <= age_at_execution <= 120:
            outcome = "BLOCKED_STALE"
            reason = "Market snapshot expired before execution."
        elif proposal.side == "PASS":
            outcome = "HOLD"
            reason = proposal.thesis or f"HOLD {symbol} {timeframe}: no qualifying deterministic setup."
        elif fresh_state.mode == "observe":
            outcome = "OBSERVED"
            gate_note = (
                "RiskGate approved (observe-only, no balance mutation)."
                if risk_decision.approved
                else f"RiskGate rejected: {'; '.join(risk_decision.rejection_reasons)}"
            )
            reason = f"Observe {proposal.side} {symbol}: {gate_note}"
        elif fresh_state.mode == "paper":
            if fresh_account.kill_switch_active:
                outcome = "BLOCKED_STOPPED"
                reason = "Account kill-switch active; automated paper entry blocked."
            elif not risk_decision.approved:
                outcome = "REJECTED"
                reason = "RiskGate rejected: " + "; ".join(risk_decision.rejection_reasons)
            else:
                entry_fee = risk_decision.notional_usd * (TAKER_FEE_BPS / 10_000.0)
                try:
                    pos = await port_repo.open_position(
                        fresh_account,
                        symbol=symbol,
                        side=proposal.side,
                        size_coins=risk_decision.position_size_coins,
                        entry_price=fill_entry,
                        stop_loss=float(risk_decision.stop_loss),
                        take_profit=float(risk_decision.take_profit),
                        liquidation_price=float(risk_decision.estimated_liquidation_price),
                        margin_locked_usd=risk_decision.margin_required_usd,
                        entry_fee_usd=entry_fee,
                    )
                    order_position_id = pos.id
                    outcome = "PAPER_ORDER"
                    reason = (
                        f"Paper {proposal.side} {symbol} opened @ {fill_entry:.2f} "
                        f"(margin ${risk_decision.margin_required_usd:.2f}, paper-only)."
                    )
                except ValueError as exc:
                    outcome = "REJECTED"
                    reason = f"Paper ledger rejected order: {exc}"
        else:
            outcome = "BLOCKED_STOPPED"
            reason = f"Unsupported mode '{fresh_state.mode}'; execution blocked."

        factors_payload = {
            "mark_price": mark_px,
            "spread_bps": spread_bps,
            "funding_rate_hourly": funding_rate_hourly,
            "atr_pct": tf_ind.atr_pct if tf_ind is not None else None,
            "adx_14": tf_ind.adx_14 if tf_ind is not None else None,
            "efficiency_ratio_20": tf_ind.efficiency_ratio_20 if tf_ind is not None else None,
            "trend_bias": tf_ind.trend_bias if tf_ind is not None else None,
            "equity_usd": equity_usd,
            "risk_approved": risk_decision.approved,
            "risk_rejection_reasons": list(risk_decision.rejection_reasons),
            "ai_enabled": bool(fresh_state.ai_enabled),
            "ai_used": ai_used,
            "ai_usage_status": ai_usage_status,
            "ai_fallback_reason": ai_fallback_reason,
        }

        # 5. Persist final decision, event, and claim completion atomically with any ledger change.
        decision_row = await auto_repo.finalize_claim_and_record(
            state_row=fresh_state,
            claim=claim,
            owner_token=owner_token,
            signal=signal_label,
            outcome=outcome,
            risk_approved=risk_decision.approved,
            reason=reason,
            snapshot_recorded_at=snapshot.collected_at_utc,
            order_position_id=order_position_id,
            next_evaluation_at=next_eval_utc if still_running(fresh_state) else None,
            now_utc=now,
            regime=regime_label,
            factors=factors_payload,
            ai_usage_id=ai_usage_id,
        )

        if order_position_id is not None:
            pos.automation_decision_id = decision_row.decision_id

        if before_commit_hook is not None:
            before_commit_hook()

        await session.commit()
        return CycleResult(
            status="completed",
            decision_id=decision_row.decision_id,
            outcome=outcome,
            order_position_id=order_position_id,
            reason=decision_row.reason,
            closed_positions_count=len(closed_trades),
            ai_used=ai_used,
            ai_usage_status=ai_usage_status,
        )
    except StaleClaimOwnershipError as exc:
        await session.rollback()
        logger.warning("Rolled back cycle due to stale claim ownership: %s", exc)
        return CycleResult(status="lost_ownership", reason=str(exc))
    except Exception as exc:
        await session.rollback()
        logger.warning("Autonomous cycle rolled back cleanly on error: %s", type(exc).__name__)
        raise


__all__ = [
    "PAPER_AUTOMATION_ONLY",
    "AIAdviceOutcome",
    "AIAdvisorTimeoutError",
    "CycleResult",
    "validate_closed_candles",
    "evaluate_account_closed_candle",
]
