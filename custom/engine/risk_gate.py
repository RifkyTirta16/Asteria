"""Hardcoded deterministic risk engine for Fincept Futures AI & Whale Terminal.

NON-NEGOTIABLE DESIGN RULE:
- Zero LLM calls, zero network calls, zero probabilistic overrides.
- Every trade proposal must pass ALL deterministic capital-preservation gates
  before the PaperTrader will accept it.
- All failing checks are evaluated and reported in `rejection_reasons` so the
  operator and test suite see every violation transparently.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional, Sequence

from custom.engine.models import (
    ClosedTrade,
    PaperPosition,
    RiskConfig,
    RiskDecision,
    TradeProposal,
)

_RR_EPS = 1e-9
_CAP_EPS = 1e-9
_DD_EPS = 1e-12


def estimate_isolated_liquidation_price(
    entry_price: float,
    side: str,
    leverage: float,
    maintenance_margin_rate: float = 0.005,
) -> float:
    """Estimate conservative isolated-margin perpetual liquidation price.

    Assumes isolated margin = notional / leverage and maintenance margin
    approximated on entry notional:
    - LONG:  entry * (1 - (1 / leverage) + maintenance_margin_rate)
    - SHORT: entry * (1 + (1 / leverage) - maintenance_margin_rate)
    """
    if entry_price <= 0 or not math.isfinite(entry_price):
        raise ValueError(f"entry_price must be finite and positive, got {entry_price}")
    if leverage < 1.0 or not math.isfinite(leverage):
        raise ValueError(f"leverage must be finite and >= 1.0, got {leverage}")
    if not (0.0 < maintenance_margin_rate < 0.5):
        raise ValueError(
            f"maintenance_margin_rate must be in (0, 0.5), got {maintenance_margin_rate}"
        )

    if side == "LONG":
        return entry_price * (1.0 - (1.0 / leverage) + maintenance_margin_rate)
    if side == "SHORT":
        return entry_price * (1.0 + (1.0 / leverage) - maintenance_margin_rate)
    raise ValueError(f"side must be 'LONG' or 'SHORT', got {side!r}")


class RiskGate:
    """Deterministic Python risk gate enforcing hard capital-preservation rules."""

    def __init__(self, config: Optional[RiskConfig] = None) -> None:
        self.config: RiskConfig = config if config is not None else RiskConfig()

    def evaluate(
        self,
        proposal: TradeProposal,
        equity_usd: float,
        daily_start_equity_usd: float,
        open_positions: Sequence[PaperPosition],
        current_funding_hourly: Optional[float] = None,
        recent_closed_trades: Optional[Sequence[ClosedTrade]] = None,
        eval_time_utc: Optional[datetime] = None,
    ) -> RiskDecision:
        """Evaluate a TradeProposal against every hardcoded risk rule.

        Returns a `RiskDecision` with `approved=True` only when zero rules fail.
        """
        cfg = self.config
        rejection_reasons: list[str] = []
        warnings: list[str] = []
        if eval_time_utc is None:
            now_utc = datetime.now(timezone.utc)
        elif eval_time_utc.tzinfo is None:
            now_utc = eval_time_utc.replace(tzinfo=timezone.utc)
        else:
            now_utc = eval_time_utc.astimezone(timezone.utc)

        # --- 1. Account equity & daily max-drawdown kill-switch ---
        equity_valid = isinstance(equity_usd, (int, float)) and math.isfinite(equity_usd) and equity_usd > 0.0
        daily_start_valid = (
            isinstance(daily_start_equity_usd, (int, float))
            and math.isfinite(daily_start_equity_usd)
            and daily_start_equity_usd > 0.0
        )

        if not equity_valid:
            rejection_reasons.append(
                f"Account equity must be finite and positive (got {equity_usd})."
            )
        if not daily_start_valid:
            rejection_reasons.append(
                f"Daily start equity must be finite and positive (got {daily_start_equity_usd})."
            )

        daily_drawdown_pct = 0.0
        kill_switch_triggered = False
        if daily_start_valid and isinstance(equity_usd, (int, float)) and math.isfinite(equity_usd):
            raw_dd = (daily_start_equity_usd - equity_usd) / daily_start_equity_usd
            daily_drawdown_pct = max(0.0, raw_dd)
            if daily_drawdown_pct + _DD_EPS >= cfg.max_daily_drawdown_pct:
                kill_switch_triggered = True
                rejection_reasons.append(
                    f"Daily max drawdown kill-switch triggered: current drawdown "
                    f"{daily_drawdown_pct * 100:.2f}% >= {cfg.max_daily_drawdown_pct * 100:.2f}% limit."
                )

        # --- 1b. Consecutive-loss circuit breaker ---
        if cfg.max_consecutive_losses > 0 and recent_closed_trades:
            ordered_trades = sorted(
                recent_closed_trades,
                key=lambda t: t.closed_at_utc,
                reverse=True,
            )
            losing_streak = 0
            for trade in ordered_trades:
                if trade.realized_pnl_usd < 0.0:
                    losing_streak += 1
                else:
                    break
            if losing_streak >= cfg.max_consecutive_losses:
                kill_switch_triggered = True
                rejection_reasons.append(
                    f"Consecutive-loss kill-switch triggered: {losing_streak} consecutive losing "
                    f"trades >= limit {cfg.max_consecutive_losses}."
                )

        # --- 2. PASS signal handling ---
        if proposal.side == "PASS":
            rejection_reasons.append(
                f"Proposal for {proposal.symbol} is PASS; no position will be opened."
            )
            return RiskDecision(
                approved=False,
                symbol=proposal.symbol,
                side="PASS",
                entry_price=proposal.entry_price,
                stop_loss=proposal.stop_loss,
                take_profit=proposal.take_profit,
                requested_leverage=proposal.requested_leverage,
                risk_budget_usd=(equity_usd * cfg.max_risk_per_trade_pct) if equity_valid else 0.0,
                daily_drawdown_pct=daily_drawdown_pct,
                kill_switch_triggered=kill_switch_triggered,
                rejection_reasons=rejection_reasons,
                warnings=warnings,
            )

        # --- 3. Entry price, mandatory stop-loss, and mandatory take-profit geometry ---
        entry = proposal.entry_price
        sl = proposal.stop_loss
        tp = proposal.take_profit

        entry_valid = entry is not None and math.isfinite(entry) and entry > 0.0
        if not entry_valid:
            rejection_reasons.append(f"Entry price is missing or non-positive (got {entry}).")

        sl_valid = sl is not None and math.isfinite(sl) and sl > 0.0
        if not sl_valid:
            rejection_reasons.append(f"Mandatory stop-loss is missing or non-positive (got {sl}).")

        tp_valid = tp is not None and math.isfinite(tp) and tp > 0.0
        if not tp_valid:
            rejection_reasons.append(f"Mandatory take-profit is missing or non-positive (got {tp}).")

        stop_side_valid = False
        tp_side_valid = False
        stop_distance: Optional[float] = None
        stop_distance_pct: Optional[float] = None
        rr_ratio: Optional[float] = None

        if entry_valid and sl_valid:
            assert entry is not None and sl is not None
            if proposal.side == "LONG":
                if sl >= entry:
                    rejection_reasons.append(
                        f"Wrong-side stop-loss for LONG: stop_loss ({sl}) must be strictly below entry ({entry})."
                    )
                else:
                    stop_side_valid = True
            else:  # SHORT
                if sl <= entry:
                    rejection_reasons.append(
                        f"Wrong-side stop-loss for SHORT: stop_loss ({sl}) must be strictly above entry ({entry})."
                    )
                else:
                    stop_side_valid = True

            if stop_side_valid:
                stop_distance = abs(entry - sl)
                stop_distance_pct = stop_distance / entry

        if entry_valid and tp_valid:
            assert entry is not None and tp is not None
            if proposal.side == "LONG":
                if tp <= entry:
                    rejection_reasons.append(
                        f"Wrong-side take-profit for LONG: take_profit ({tp}) must be strictly above entry ({entry})."
                    )
                else:
                    tp_side_valid = True
            else:  # SHORT
                if tp >= entry:
                    rejection_reasons.append(
                        f"Wrong-side take-profit for SHORT: take_profit ({tp}) must be strictly below entry ({entry})."
                    )
                else:
                    tp_side_valid = True

        if stop_side_valid and tp_side_valid and stop_distance is not None and stop_distance > 0.0:
            assert entry is not None and tp is not None
            reward_distance = abs(tp - entry)
            rr_ratio = reward_distance / stop_distance
            if rr_ratio + _RR_EPS < cfg.min_rr_ratio:
                rejection_reasons.append(
                    f"Reward-to-risk ratio ({rr_ratio:.3f}) is below minimum required ({cfg.min_rr_ratio:.2f})."
                )

        # --- 4. ATR volatility floor & wide-stop sanity check ---
        if proposal.atr_value is not None:
            if not math.isfinite(proposal.atr_value) or proposal.atr_value <= 0.0:
                warnings.append(
                    f"Non-positive ATR value ({proposal.atr_value}) supplied; ATR stop-floor check skipped."
                )
            elif stop_distance is not None and stop_distance > 0.0:
                atr_multiple = stop_distance / proposal.atr_value
                if atr_multiple + _RR_EPS < cfg.min_atr_stop_multiplier:
                    rejection_reasons.append(
                        f"Stop-loss too tight ({atr_multiple:.2f}x ATR < {cfg.min_atr_stop_multiplier:.2f}x ATR floor): "
                        f"blocks noise-stop leverage inflation."
                    )
                elif atr_multiple > cfg.max_atr_stop_multiplier_warn:
                    warnings.append(
                        f"Stop-loss is unusually wide ({atr_multiple:.2f}x ATR > "
                        f"{cfg.max_atr_stop_multiplier_warn:.2f}x ATR warning threshold)."
                    )

        # --- 5. Requested leverage validation ---
        req_lev = proposal.requested_leverage
        req_lev_finite = isinstance(req_lev, (int, float)) and math.isfinite(req_lev)
        if not req_lev_finite or req_lev < 1.0:
            rejection_reasons.append(
                f"Requested leverage ({req_lev}) must be finite and >= 1.0x."
            )
            effective_leverage = 1.0
        elif req_lev > cfg.max_leverage + _CAP_EPS:
            rejection_reasons.append(
                f"Requested leverage ({req_lev:.2f}x) exceeds max_leverage cap ({cfg.max_leverage:.2f}x)."
            )
            effective_leverage = cfg.max_leverage
        else:
            effective_leverage = float(req_lev)

        # --- 6. Risk-budget position sizing & leverage-cap clamp ---
        risk_budget_usd = (equity_usd * cfg.max_risk_per_trade_pct) if equity_valid else 0.0
        position_size_coins = 0.0
        notional_usd = 0.0
        margin_required_usd = 0.0
        actual_risk_usd = 0.0
        actual_risk_pct = 0.0
        account_leverage = 0.0
        leverage_clamped = False

        if equity_valid and entry_valid and stop_side_valid and stop_distance is not None and stop_distance > 0.0:
            assert entry is not None
            raw_size_coins = risk_budget_usd / stop_distance
            raw_notional_usd = raw_size_coins * entry
            max_allowed_notional = equity_usd * effective_leverage

            if raw_notional_usd > max_allowed_notional + _CAP_EPS:
                leverage_clamped = True
                notional_usd = max_allowed_notional
                position_size_coins = notional_usd / entry
                actual_risk_usd = position_size_coins * stop_distance
                actual_risk_pct = actual_risk_usd / equity_usd
                warnings.append(
                    f"Position size clamped to {effective_leverage:.2f}x leverage cap: "
                    f"raw notional ${raw_notional_usd:,.2f} -> ${notional_usd:,.2f}, "
                    f"actual risk reduced to ${actual_risk_usd:,.2f} ({actual_risk_pct * 100:.2f}% of equity)."
                )
            else:
                notional_usd = raw_notional_usd
                position_size_coins = raw_size_coins
                actual_risk_usd = position_size_coins * stop_distance
                actual_risk_pct = actual_risk_usd / equity_usd

            margin_required_usd = notional_usd / effective_leverage
            account_leverage = notional_usd / equity_usd

        # --- 7. Max open positions, duplicate symbol, exposure cap, and available margin ---
        if len(open_positions) >= cfg.max_open_positions:
            rejection_reasons.append(
                f"Max open positions limit reached ({len(open_positions)}/{cfg.max_open_positions})."
            )

        if any(pos.symbol.upper() == proposal.symbol for pos in open_positions):
            rejection_reasons.append(
                f"Duplicate symbol blocked: an open {proposal.symbol} position already exists."
            )

        existing_notional = sum(pos.notional_usd for pos in open_positions)
        existing_margin = sum(pos.margin_locked_usd for pos in open_positions)
        projected_total_exposure_leverage = (
            (existing_notional + notional_usd) / equity_usd if equity_valid else 0.0
        )

        if equity_valid and projected_total_exposure_leverage > cfg.max_total_exposure_leverage + _CAP_EPS:
            rejection_reasons.append(
                f"Portfolio total exposure ({projected_total_exposure_leverage:.2f}x) exceeds "
                f"max_total_exposure_leverage ({cfg.max_total_exposure_leverage:.2f}x)."
            )

        fee_slippage_buffer_usd = notional_usd * cfg.entry_fee_slippage_buffer_pct
        if (
            equity_valid
            and margin_required_usd > 0.0
            and (existing_margin + margin_required_usd + fee_slippage_buffer_usd) > equity_usd + _CAP_EPS
        ):
            rejection_reasons.append(
                f"Insufficient margin+fee capacity: locked ${existing_margin:,.2f} + required margin "
                f"${margin_required_usd:,.2f} + fee/slippage buffer ${fee_slippage_buffer_usd:,.2f} "
                f"exceeds equity ${equity_usd:,.2f}."
            )

        # --- 7b. Portfolio Correlation / Beta Guard ---
        for cluster_name, cluster_symbols in cfg.correlated_clusters.items():
            cluster_set = {s.upper() for s in cluster_symbols}
            if proposal.symbol not in cluster_set:
                continue
            same_dir_positions = [
                pos
                for pos in open_positions
                if pos.symbol.upper() in cluster_set and pos.side == proposal.side
            ]
            if len(same_dir_positions) >= cfg.max_same_direction_correlated_positions:
                open_syms = ", ".join(pos.symbol for pos in same_dir_positions)
                rejection_reasons.append(
                    f"Correlated cluster limit reached ({cluster_name} {proposal.side}): "
                    f"{len(same_dir_positions)}/{cfg.max_same_direction_correlated_positions} "
                    f"same-direction positions already open ({open_syms})."
                )
            if equity_valid and actual_risk_usd > 0.0 and same_dir_positions:
                existing_cluster_risk = sum(
                    (
                        abs(pos.entry_fill_price - pos.stop_loss) * pos.size_coins
                        if (pos.stop_loss is not None and pos.stop_loss > 0.0)
                        else pos.margin_locked_usd
                    )
                    for pos in same_dir_positions
                )
                combined_cluster_risk = existing_cluster_risk + actual_risk_usd
                combined_cluster_risk_pct = combined_cluster_risk / equity_usd
                if combined_cluster_risk_pct > cfg.max_correlated_direction_risk_pct + _CAP_EPS:
                    rejection_reasons.append(
                        f"Correlated direction risk cap exceeded ({cluster_name} {proposal.side}): "
                        f"combined risk ${combined_cluster_risk:,.2f} "
                        f"({combined_cluster_risk_pct * 100:.2f}% of equity) exceeds max "
                        f"{cfg.max_correlated_direction_risk_pct * 100:.2f}%."
                    )

        # --- 7c. Post-stop whipsaw cooldown ---
        if cfg.cooldown_minutes_after_stop > 0 and recent_closed_trades and proposal.side in ("LONG", "SHORT"):
            matching_same_side = [
                t
                for t in recent_closed_trades
                if t.symbol.strip().upper() == proposal.symbol and t.side == proposal.side
            ]
            if matching_same_side:
                latest_trade = max(matching_same_side, key=lambda t: t.closed_at_utc)
                if latest_trade.close_reason in ("STOP_LOSS", "LIQUIDATION"):
                    closed_utc = (
                        latest_trade.closed_at_utc.replace(tzinfo=timezone.utc)
                        if latest_trade.closed_at_utc.tzinfo is None
                        else latest_trade.closed_at_utc.astimezone(timezone.utc)
                    )
                    elapsed_min = (now_utc - closed_utc).total_seconds() / 60.0
                    if 0.0 <= elapsed_min < float(cfg.cooldown_minutes_after_stop):
                        rejection_reasons.append(
                            f"Post-stop cooldown active on {proposal.symbol} {proposal.side}: "
                            f"{elapsed_min:.1f}m elapsed since {latest_trade.close_reason} "
                            f"(< {cfg.cooldown_minutes_after_stop}m cooldown)."
                        )

        # --- 8. Isolated Liquidation Buffer Guard ---
        est_liq: Optional[float] = None
        liq_buffer_pct: Optional[float] = None

        if entry_valid and stop_side_valid and stop_distance is not None:
            assert entry is not None and sl is not None
            # Check liquidation using requested leverage when >= 1.0 (or effective leverage if invalid)
            liq_leverage = float(req_lev) if (req_lev_finite and req_lev >= 1.0) else effective_leverage
            if (1.0 / liq_leverage) <= cfg.maintenance_margin_rate:
                rejection_reasons.append(
                    f"Leverage ({liq_leverage:.2f}x) leaves zero margin above maintenance margin rate "
                    f"({cfg.maintenance_margin_rate * 100:.2f}%)."
                )
            else:
                est_liq = estimate_isolated_liquidation_price(
                    entry_price=entry,
                    side=proposal.side,
                    leverage=liq_leverage,
                    maintenance_margin_rate=cfg.maintenance_margin_rate,
                )
                if proposal.side == "LONG":
                    liq_distance = entry - est_liq
                    if liq_distance <= 0.0 or sl <= est_liq:
                        liq_buffer_pct = (
                            (liq_distance - stop_distance) / liq_distance if liq_distance > 0.0 else -1.0
                        )
                        rejection_reasons.append(
                            f"Liquidation buffer violated: LONG stop-loss ({sl:.4f}) is at or below "
                            f"estimated isolated liquidation ({est_liq:.4f}) at {liq_leverage:.2f}x."
                        )
                    else:
                        liq_buffer_pct = 1.0 - (stop_distance / liq_distance)
                        if liq_buffer_pct + _RR_EPS < cfg.min_liquidation_buffer_pct:
                            rejection_reasons.append(
                                f"Liquidation buffer too thin ({liq_buffer_pct * 100:.1f}% < "
                                f"{cfg.min_liquidation_buffer_pct * 100:.1f}% required): LONG SL ({sl:.4f}) "
                                f"too close to estimated liquidation ({est_liq:.4f}) at {liq_leverage:.2f}x."
                            )
                else:  # SHORT
                    liq_distance = est_liq - entry
                    if liq_distance <= 0.0 or sl >= est_liq:
                        liq_buffer_pct = (
                            (liq_distance - stop_distance) / liq_distance if liq_distance > 0.0 else -1.0
                        )
                        rejection_reasons.append(
                            f"Liquidation buffer violated: SHORT stop-loss ({sl:.4f}) is at or above "
                            f"estimated isolated liquidation ({est_liq:.4f}) at {liq_leverage:.2f}x."
                        )
                    else:
                        liq_buffer_pct = 1.0 - (stop_distance / liq_distance)
                        if liq_buffer_pct + _RR_EPS < cfg.min_liquidation_buffer_pct:
                            rejection_reasons.append(
                                f"Liquidation buffer too thin ({liq_buffer_pct * 100:.1f}% < "
                                f"{cfg.min_liquidation_buffer_pct * 100:.1f}% required): SHORT SL ({sl:.4f}) "
                                f"too close to estimated liquidation ({est_liq:.4f}) at {liq_leverage:.2f}x."
                            )

        # --- 9. Extreme Adverse Funding Crowding Guard ---
        if current_funding_hourly is not None:
            if not math.isfinite(current_funding_hourly):
                rejection_reasons.append("Current hourly funding rate is non-finite.")
            else:
                adverse_funding = (
                    current_funding_hourly if proposal.side == "LONG" else -current_funding_hourly
                )
                if adverse_funding > cfg.max_abs_hourly_funding_rate + _DD_EPS:
                    apr_pct = adverse_funding * 24.0 * 365.0 * 100.0
                    rejection_reasons.append(
                        f"Extreme adverse funding crowding guard triggered: {proposal.side} pays "
                        f"{current_funding_hourly * 100:.4f}%/hr ({apr_pct:.1f}% APR), exceeding max "
                        f"{cfg.max_abs_hourly_funding_rate * 100:.4f}%/hr."
                    )
                elif adverse_funding > cfg.max_abs_hourly_funding_rate * 0.5:
                    apr_pct = adverse_funding * 24.0 * 365.0 * 100.0
                    warnings.append(
                        f"Elevated adverse funding: {proposal.side} pays "
                        f"{current_funding_hourly * 100:.4f}%/hr ({apr_pct:.1f}% APR)."
                    )

        # --- 10. Defensive positive-sizing check ---
        if not rejection_reasons and (
            position_size_coins <= 0.0 or notional_usd <= 0.0 or margin_required_usd <= 0.0
        ):
            rejection_reasons.append("Computed position size or margin is non-positive.")

        approved = len(rejection_reasons) == 0

        return RiskDecision(
            approved=approved,
            symbol=proposal.symbol,
            side=proposal.side,
            entry_price=entry,
            stop_loss=sl,
            take_profit=tp,
            rr_ratio=rr_ratio,
            stop_distance_usd=stop_distance,
            stop_distance_pct=stop_distance_pct,
            risk_budget_usd=risk_budget_usd,
            actual_risk_usd=actual_risk_usd,
            actual_risk_pct=actual_risk_pct,
            position_size_coins=position_size_coins,
            notional_usd=notional_usd,
            margin_required_usd=margin_required_usd,
            requested_leverage=float(req_lev) if req_lev_finite else 0.0,
            effective_leverage=effective_leverage,
            account_leverage=account_leverage,
            projected_total_exposure_leverage=projected_total_exposure_leverage,
            estimated_liquidation_price=est_liq,
            liquidation_buffer_pct=liq_buffer_pct,
            leverage_clamped=leverage_clamped,
            daily_drawdown_pct=daily_drawdown_pct,
            kill_switch_triggered=kill_switch_triggered,
            rejection_reasons=rejection_reasons,
            warnings=warnings,
        )


__all__ = ["RiskGate", "estimate_isolated_liquidation_price"]
