"""Window metrics, drawdown, risk-adjusted returns and decision attribution."""

from __future__ import annotations

import bisect
import math
from datetime import datetime
from typing import Literal, Optional, Sequence

from custom.data.schemas import Candle
from custom.engine.models import BacktestSplitMetrics, ClosedTrade, DebateResult

_MIN_STATISTICAL_TRADES = 20


def _compute_max_drawdown_pct(equity_series: Sequence[float]) -> float:
    running_peak = 0.0
    max_dd = 0.0
    for eq in equity_series:
        if eq > running_peak:
            running_peak = eq
        if running_peak > 0.0:
            dd = (running_peak - eq) / running_peak
            if dd > max_dd:
                max_dd = dd
    return max_dd * 100.0


def _compute_sharpe_and_sortino(
    equity_series: Sequence[float],
) -> tuple[Optional[float], Optional[float]]:
    """Compute annualized Sharpe and Sortino ratios from hourly equity observations.

    Uses scale-normalized returns (`u_i = r_i / max(|r|)`) so squaring never overflows
    float64 on extreme single-bar jumps. Returns `(None, None)` if `< 2` hourly returns
    exist, if any equity or step return is non-finite, or if any previous equity `<= 0`.
    Zero-std / zero-downside-dev returns `0.0` when `|mean_r| <= 1e-12`, else `None`
    (preventing NaN/Infinity under strict JSON schemas).
    """
    if len(equity_series) < 3:
        return (None, None)

    returns: list[float] = []
    for i in range(1, len(equity_series)):
        prev_eq = equity_series[i - 1]
        curr_eq = equity_series[i]
        if not math.isfinite(prev_eq) or not math.isfinite(curr_eq) or prev_eq <= 0.0:
            return (None, None)
        r_i = (curr_eq - prev_eq) / prev_eq
        if not math.isfinite(r_i):
            return (None, None)
        returns.append(r_i)

    n = len(returns)
    if n < 2:
        return (None, None)

    ann_factor = math.sqrt(8760.0)
    eps = 1e-12
    scale = max(abs(r) for r in returns)
    if scale <= eps:
        return (0.0, 0.0)

    scaled = [r / scale for r in returns]
    mean_u = sum(scaled) / n
    abs_mean_r = abs(mean_u) * scale
    mean_is_tiny = math.isfinite(abs_mean_r) and abs_mean_r <= eps

    var_u = sum((u - mean_u) ** 2 for u in scaled) / (n - 1)
    std_u = math.sqrt(var_u)
    std_r = std_u * scale
    if std_u == 0.0 or (math.isfinite(std_r) and std_r <= eps):
        sharpe: Optional[float] = 0.0 if mean_is_tiny else None
    else:
        cand_sharpe = (mean_u / std_u) * ann_factor
        sharpe = cand_sharpe if math.isfinite(cand_sharpe) else None

    downside_u = math.sqrt(sum(min(0.0, u) ** 2 for u in scaled) / n)
    downside_r = downside_u * scale
    if downside_u == 0.0 or (math.isfinite(downside_r) and downside_r <= eps):
        sortino: Optional[float] = 0.0 if mean_is_tiny else None
    else:
        cand_sortino = (mean_u / downside_u) * ann_factor
        sortino = cand_sortino if math.isfinite(cand_sortino) else None

    return (sharpe, sortino)


def _classify_analyst_block_reason(debate: DebateResult) -> str:
    """Categorize Analyst PASS reason deterministically from emitted risk_flags."""
    flags = debate.analyst_opinion.risk_flags
    if any("Valid ATR-14 unavailable" in f for f in flags):
        return "atr_unavailable"
    if any("exceeds liquidity safety threshold" in f for f in flags):
        return "spread_veto"
    if any("HTF/MTF non-alignment" in f for f in flags):
        return "htf_mtf_non_alignment"
    if any(
        "HTF chop blocked" in f
        or "HTF trend strength insufficient" in f
        or "HTF efficiency insufficient" in f
        for f in flags
    ):
        return "htf_weak_or_chop"
    if any("Climax volatility shock blocked" in f for f in flags):
        return "climax_volatility_shock"
    if any("ATR% too low" in f for f in flags):
        return "atr_too_low"
    if any("Blowoff extension blocked" in f for f in flags):
        return "blowoff_extension"
    if any("Adverse funding crowding blocked" in f for f in flags):
        return "adverse_funding_crowding"
    if any(
        "Range mean reversion blocked" in f or "not extended enough" in f or "no mean-reversion edge" in f
        for f in flags
    ):
        return "range_mean_reversion_filter"
    if any("Composite score" in f for f in flags):
        return "score_or_di_insufficient"
    if any("stop-loss is non-positive" in f or "take-profit is non-positive" in f for f in flags):
        return "non_positive_sl_tp"
    if any("Regime filter blocked chop/range" in f for f in flags):
        return "regime_filter_chop_range"
    return "baseline_score_or_htf_conflict"


def _classify_skeptic_veto_reasons(debate: DebateResult) -> list[str]:
    """Categorize Bear Skeptic VETO triggers from thesis."""
    if not debate.vetoed_by_skeptic:
        return []
    thesis = debate.skeptic_opinion.thesis
    reasons: list[str] = []
    if "Choppy/ranging 1h regime" in thesis:
        reasons.append("skeptic_ranging_veto")
    if "Counter-trend HTF conflict" in thesis:
        reasons.append("counter_trend_htf_veto")
    if "Adverse funding crowding VETO" in thesis:
        reasons.append("adverse_funding_veto")
    if "Extreme volatility shock" in thesis:
        reasons.append("extreme_atr_veto")
    if "Severe spread widening" in thesis:
        reasons.append("spread_veto")
    if "whale divergence" in thesis.lower():
        reasons.append("whale_divergence_veto")
    if "compounding caution flags" in thesis:
        reasons.append("compounding_cautions_veto")
    if not reasons:
        reasons.append("other_skeptic_veto")
    return reasons


def _classify_risk_rejection_reasons(reasons: Sequence[str]) -> list[str]:
    """Categorize RiskGate rejection_reasons against exact RiskGate prefixes."""
    categories: list[str] = []
    for reason in reasons:
        if reason.startswith("Daily max drawdown kill-switch"):
            categories.append("daily_dd_kill_switch")
        elif reason.startswith("Consecutive-loss kill-switch"):
            categories.append("consecutive_loss_kill_switch")
        elif reason.startswith("Reward-to-risk ratio"):
            categories.append("min_rr_ratio")
        elif reason.startswith("Stop-loss too tight"):
            categories.append("min_atr_stop")
        elif reason.startswith("Requested leverage"):
            categories.append("requested_leverage")
        elif reason.startswith("Max open positions limit"):
            categories.append("max_open_positions")
        elif reason.startswith("Duplicate symbol blocked"):
            categories.append("duplicate_symbol")
        elif reason.startswith("Portfolio total exposure"):
            categories.append("max_total_exposure")
        elif reason.startswith("Insufficient margin+fee capacity"):
            categories.append("margin_fee_capacity")
        elif reason.startswith("Correlated cluster limit reached"):
            categories.append("correlated_cluster_count")
        elif reason.startswith("Correlated direction risk cap exceeded"):
            categories.append("correlated_cluster_risk")
        elif reason.startswith("Post-stop cooldown active"):
            categories.append("post_stop_cooldown")
        elif reason.startswith("Liquidation buffer"):
            categories.append("liquidation_buffer")
        elif reason.startswith("Extreme adverse funding crowding"):
            categories.append("extreme_adverse_funding")
        else:
            categories.append("other_risk_gate")
    return categories


def _compute_buy_and_hold_pct(
    candles_by_ts: dict[int, Candle],
    sorted_ts: list[int],
    start_ts: int,
    end_ts: int,
) -> Optional[float]:
    if not sorted_ts:
        return None
    s_idx = bisect.bisect_left(sorted_ts, start_ts)
    if s_idx >= len(sorted_ts):
        return None
    e_idx = bisect.bisect_right(sorted_ts, end_ts) - 1
    if e_idx < s_idx:
        return None
    start_px = candles_by_ts[sorted_ts[s_idx]].close
    end_px = candles_by_ts[sorted_ts[e_idx]].close
    if start_px <= 0.0:
        return None
    return ((end_px - start_px) / start_px) * 100.0


def _build_split_metrics(
    window_name: Literal["overall", "in_sample", "out_of_sample"],
    start_utc: datetime,
    end_utc: datetime,
    bars_evaluated: int,
    start_equity: float,
    end_equity: float,
    equity_series: Sequence[float],
    trades: Sequence[ClosedTrade],
    buy_and_hold_return_pct: float,
) -> BacktestSplitMetrics:
    total_trades = len(trades)
    wins = sum(1 for t in trades if t.realized_pnl_usd > 0.0)
    losses = sum(1 for t in trades if t.realized_pnl_usd < 0.0)
    win_rate_pct = (wins / total_trades * 100.0) if total_trades > 0 else 0.0

    gross_profit = sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd > 0.0)
    gross_loss = abs(sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd < 0.0))
    net_realized = sum(t.realized_pnl_usd for t in trades)

    if total_trades == 0:
        profit_factor: Optional[float] = None
        profit_factor_note = "no_closed_trades"
    elif gross_loss == 0.0:
        profit_factor = None
        profit_factor_note = "no_losses_yet_unbounded" if gross_profit > 0.0 else "no_profit_or_loss"
    else:
        profit_factor = gross_profit / gross_loss
        profit_factor_note = "computed"

    expectancy_usd = (net_realized / total_trades) if total_trades > 0 else 0.0
    net_return_pct = ((end_equity - start_equity) / start_equity) * 100.0 if start_equity > 0.0 else 0.0
    if not math.isfinite(net_return_pct):
        raise ValueError("Non-finite split net_return_pct computed from equity series.")
    max_dd_pct = _compute_max_drawdown_pct(equity_series)
    sharpe_ratio, sortino_ratio = _compute_sharpe_and_sortino(equity_series)
    total_fees = sum(t.total_fee_usd for t in trades)
    total_funding = sum(t.total_funding_usd for t in trades)
    excess_vs_bh = net_return_pct - buy_and_hold_return_pct
    if not math.isfinite(excess_vs_bh):
        raise ValueError("Non-finite split excess_return_vs_bh_pct computed from equity series.")

    warnings: list[str] = []
    if total_trades < _MIN_STATISTICAL_TRADES:
        warnings.append(
            f"LOW_SAMPLE_SIZE: {total_trades} closed trade(s) in {window_name} window "
            f"(< {_MIN_STATISTICAL_TRADES} minimum for statistical significance)."
        )

    return BacktestSplitMetrics(
        window_name=window_name,
        start_utc=start_utc,
        end_utc=end_utc,
        bars_evaluated=bars_evaluated,
        total_trades=total_trades,
        wins=wins,
        losses=losses,
        win_rate_pct=win_rate_pct,
        profit_factor=profit_factor,
        profit_factor_note=profit_factor_note,
        expectancy_usd=expectancy_usd,
        net_return_pct=net_return_pct,
        max_drawdown_pct=max_dd_pct,
        total_fees_usd=total_fees,
        total_funding_usd=total_funding,
        buy_and_hold_return_pct=buy_and_hold_return_pct,
        excess_return_vs_bh_pct=excess_vs_bh,
        sharpe_ratio=sharpe_ratio,
        sortino_ratio=sortino_ratio,
        warnings=warnings,
    )
