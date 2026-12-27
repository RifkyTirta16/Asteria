"""Regime attribution, trade enrichment and fold statistics."""

from __future__ import annotations

import math
import statistics
from datetime import datetime, timezone
from typing import Any, Literal, Optional, Sequence

from custom.data.schemas import RegimeLiteral
from custom.engine.backtester import _compute_buy_and_hold_pct
from custom.engine.models import BacktestBarDecisionRecord, BacktestTelemetry
from custom.research.ranging_models import (
    BarRegimeSummary,
    BuyAndHoldBenchmark,
    EnrichedTradeRecord,
    MultiFoldSuite,
    MultiFoldSummary,
    ProfileSignalStats,
    RegimeTradeBreakdown,
    SymbolPerformanceBreakdown,
    WalkForwardFoldResult,
)

_REGIME_KEYS: tuple[RegimeLiteral, ...] = ("ranging", "trending", "volatile_chop", "unknown")
_TRADE_BUCKETS: tuple[str, ...] = ("ranging", "trending", "volatile_chop", "unknown", "non_ranging")


def _ms_to_utc(timestamp_ms: int) -> datetime:
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)


def _safe_float(value: float, default: float = 0.0) -> float:
    return float(value) if math.isfinite(value) else default


def _safe_optional_float(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return float(value) if math.isfinite(value) else None


def _summarize_bar_regimes(records: Sequence[BacktestBarDecisionRecord]) -> BarRegimeSummary:
    counts: dict[str, int] = {k: 0 for k in _REGIME_KEYS}
    for rec in records:
        counts[rec.regime_1h] = counts.get(rec.regime_1h, 0) + 1
    total = len(records)
    pcts: dict[str, float] = {
        k: round((counts[k] / total) * 100.0, 2) if total > 0 else 0.0 for k in _REGIME_KEYS
    }
    return BarRegimeSummary(
        bars_evaluated=total,
        bar_regime_counts=counts,
        bar_regime_pct=pcts,
    )


def _summarize_profile_signals(records: Sequence[BacktestBarDecisionRecord]) -> ProfileSignalStats:
    analyst_reasons: dict[str, int] = {}
    skeptic_reasons: dict[str, int] = {}
    risk_cats: dict[str, int] = {}
    in_rng_analyst: dict[str, int] = {}
    in_rng_skeptic: dict[str, int] = {}

    skipped_open = 0
    analyst_eval = 0
    sig_long = 0
    sig_short = 0
    sig_pass = 0
    reg_blocked = 0
    sk_veto = 0
    rg_rej = 0
    cash_blk = 0
    approved = 0

    rng_bars = 0
    rng_skipped = 0
    rng_long = 0
    rng_short = 0
    rng_pass = 0
    rng_reg_blk = 0
    rng_sk_veto = 0
    rng_rg_rej = 0
    rng_approved = 0

    for r in records:
        is_rng = r.regime_1h == "ranging"
        if is_rng:
            rng_bars += 1

        if r.skipped_open_position:
            skipped_open += 1
            if is_rng:
                rng_skipped += 1
            continue

        analyst_eval += 1
        if r.analyst_stance == "LONG":
            sig_long += 1
            if is_rng:
                rng_long += 1
        elif r.analyst_stance == "SHORT":
            sig_short += 1
            if is_rng:
                rng_short += 1
        elif r.analyst_stance == "PASS":
            sig_pass += 1
            if is_rng:
                rng_pass += 1

        if r.regime_filter_blocked:
            reg_blocked += 1
            if is_rng:
                rng_reg_blk += 1

        if r.analyst_block_reason:
            analyst_reasons[r.analyst_block_reason] = analyst_reasons.get(r.analyst_block_reason, 0) + 1
            if is_rng:
                in_rng_analyst[r.analyst_block_reason] = in_rng_analyst.get(r.analyst_block_reason, 0) + 1

        if r.skeptic_vetoed:
            sk_veto += 1
            if is_rng:
                rng_sk_veto += 1
            for vr in r.skeptic_veto_reasons:
                skeptic_reasons[vr] = skeptic_reasons.get(vr, 0) + 1
                if is_rng:
                    in_rng_skeptic[vr] = in_rng_skeptic.get(vr, 0) + 1

        if r.risk_gate_approved is False:
            rg_rej += 1
            if is_rng:
                rng_rg_rej += 1
            for rc in r.risk_gate_rejection_categories:
                risk_cats[rc] = risk_cats.get(rc, 0) + 1

        if r.cash_buffer_blocked:
            cash_blk += 1

        if r.opened_position_id is not None:
            approved += 1
            if is_rng:
                rng_approved += 1

    return ProfileSignalStats(
        bars_evaluated=len(records),
        skipped_open_position=skipped_open,
        analyst_evaluated_bars=analyst_eval,
        signals_long=sig_long,
        signals_short=sig_short,
        signals_pass=sig_pass,
        regime_filter_blocked_count=reg_blocked,
        skeptic_vetoes=sk_veto,
        risk_gate_rejections=rg_rej,
        cash_buffer_blocked=cash_blk,
        approved_entries=approved,
        analyst_block_reasons=dict(sorted(analyst_reasons.items())),
        skeptic_veto_reasons=dict(sorted(skeptic_reasons.items())),
        risk_gate_rejection_categories=dict(sorted(risk_cats.items())),
        in_ranging_bars_evaluated=rng_bars,
        in_ranging_skipped_open_position=rng_skipped,
        in_ranging_signals_long=rng_long,
        in_ranging_signals_short=rng_short,
        in_ranging_signals_pass=rng_pass,
        in_ranging_regime_filter_blocked=rng_reg_blk,
        in_ranging_skeptic_vetoes=rng_sk_veto,
        in_ranging_risk_gate_rejections=rng_rg_rej,
        in_ranging_approved_entries=rng_approved,
        in_ranging_analyst_block_reasons=dict(sorted(in_rng_analyst.items())),
        in_ranging_skeptic_veto_reasons=dict(sorted(in_rng_skeptic.items())),
    )


def _enrich_trades(telemetry: BacktestTelemetry) -> list[EnrichedTradeRecord]:
    exit_regime_lookup: dict[tuple[datetime, str], RegimeLiteral] = {
        (rec.bar_close_utc, rec.symbol): rec.regime_1h for rec in telemetry.bar_records
    }
    enriched: list[EnrichedTradeRecord] = []
    for trade in telemetry.all_trades:
        meta = telemetry.entry_meta_by_position_id[trade.position_id]
        exit_window: Literal["in_sample", "out_of_sample"] = (
            "in_sample" if trade.closed_at_utc <= telemetry.split_utc else "out_of_sample"
        )
        holding_hours = max(0.0, (trade.closed_at_utc - trade.opened_at_utc).total_seconds() / 3600.0)
        exit_regime = exit_regime_lookup.get((trade.closed_at_utc, trade.symbol), "unknown")
        enriched.append(
            EnrichedTradeRecord(
                trade_id=trade.trade_id,
                position_id=trade.position_id,
                symbol=trade.symbol,
                side=trade.side,
                size_coins=trade.size_coins,
                entry_price=trade.entry_price,
                entry_fill_price=trade.entry_fill_price,
                exit_price=trade.exit_price,
                exit_fill_price=trade.exit_fill_price,
                stop_loss=trade.stop_loss,
                take_profit=trade.take_profit,
                liquidation_price=trade.liquidation_price,
                leverage=trade.leverage,
                entry_notional_usd=trade.entry_notional_usd,
                exit_notional_usd=trade.exit_notional_usd,
                margin_locked_usd=trade.margin_locked_usd,
                entry_fee_usd=trade.entry_fee_usd,
                exit_fee_usd=trade.exit_fee_usd,
                total_fee_usd=trade.total_fee_usd,
                total_funding_usd=trade.total_funding_usd,
                gross_pnl_usd=trade.gross_pnl_usd,
                realized_pnl_usd=trade.realized_pnl_usd,
                return_on_margin_pct=trade.return_on_margin_pct,
                bankruptcy_capped=trade.bankruptcy_capped,
                close_reason=trade.close_reason,
                thesis=trade.thesis,
                opened_at_utc=trade.opened_at_utc,
                closed_at_utc=trade.closed_at_utc,
                entry_bar_ts_ms=meta.entry_bar_ts_ms,
                entry_regime_1h=meta.entry_regime_1h,
                entry_adx_1h=meta.entry_adx_1h,
                entry_er_1h=meta.entry_er_1h,
                entry_trend_bias_1h=meta.entry_trend_bias_1h,
                entry_atr_pct_1h=meta.entry_atr_pct_1h,
                entry_regime_4h=meta.entry_regime_4h,
                entry_adx_4h=meta.entry_adx_4h,
                entry_trend_bias_4h=meta.entry_trend_bias_4h,
                entry_score=meta.entry_score,
                exit_regime_1h=exit_regime,
                holding_hours=round(holding_hours, 2),
                entry_in_sample=meta.entry_in_sample,
                exit_window=exit_window,
                crossed_split_boundary=(meta.entry_in_sample and exit_window == "out_of_sample"),
            )
        )
    return enriched


def _compute_regime_trade_breakdown(
    bucket: Literal["ranging", "trending", "volatile_chop", "unknown", "non_ranging"],
    trades: Sequence[EnrichedTradeRecord],
    *,
    initial_balance_usd: float,
    total_window_gross_loss_usd: float,
) -> RegimeTradeBreakdown:
    total = len(trades)
    wins = sum(1 for t in trades if t.realized_pnl_usd > 0.0)
    losses = sum(1 for t in trades if t.realized_pnl_usd < 0.0)
    breakeven = total - wins - losses
    win_rate = (wins / total * 100.0) if total > 0 else 0.0

    gross_profit = sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd > 0.0)
    gross_loss = abs(sum(t.realized_pnl_usd for t in trades if t.realized_pnl_usd < 0.0))
    gross_pnl = sum(t.gross_pnl_usd for t in trades)
    net_pnl = sum(t.realized_pnl_usd for t in trades)
    total_fees = sum(t.total_fee_usd for t in trades)
    total_funding = sum(t.total_funding_usd for t in trades)
    avg_rom = (sum(t.return_on_margin_pct for t in trades) / total) if total > 0 else 0.0
    avg_hold = (sum(t.holding_hours for t in trades) / total) if total > 0 else 0.0
    expectancy = (net_pnl / total) if total > 0 else 0.0

    if total == 0:
        pf: Optional[float] = None
        pf_note = "no_closed_trades"
    elif gross_loss == 0.0:
        pf = None
        pf_note = "no_losses_yet_unbounded" if gross_profit > 0.0 else "no_profit_or_loss"
    else:
        cand_pf = gross_profit / gross_loss
        pf = cand_pf if math.isfinite(cand_pf) else None
        pf_note = "computed" if pf is not None else "non_finite"

    close_reasons: dict[str, int] = {
        "STOP_LOSS": 0,
        "TAKE_PROFIT": 0,
        "LIQUIDATION": 0,
        "MANUAL": 0,
    }
    for t in trades:
        close_reasons[t.close_reason] = close_reasons.get(t.close_reason, 0) + 1

    # Standalone realized-trade equity curve DD contribution
    eq = initial_balance_usd
    peak = initial_balance_usd
    max_dd_usd = 0.0
    max_dd_pct = 0.0
    for t in sorted(trades, key=lambda item: (item.closed_at_utc, item.opened_at_utc)):
        eq += t.realized_pnl_usd
        if eq > peak:
            peak = eq
        if peak > 0.0:
            dd_usd = peak - eq
            dd_pct = (dd_usd / peak) * 100.0
            if dd_usd > max_dd_usd:
                max_dd_usd = dd_usd
            if dd_pct > max_dd_pct:
                max_dd_pct = dd_pct

    gross_loss_share = (
        round((gross_loss / total_window_gross_loss_usd) * 100.0, 2)
        if total_window_gross_loss_usd > 0.0
        else None
    )

    return RegimeTradeBreakdown(
        bucket=bucket,
        total_trades=total,
        wins=wins,
        losses=losses,
        breakeven=breakeven,
        win_rate_pct=_safe_float(win_rate),
        profit_factor=_safe_optional_float(pf),
        profit_factor_note=pf_note,
        expectancy_usd=_safe_float(expectancy),
        gross_pnl_usd=_safe_float(gross_pnl),
        net_pnl_usd=_safe_float(net_pnl),
        total_fees_usd=_safe_float(total_fees),
        total_funding_usd=_safe_float(total_funding),
        avg_return_on_margin_pct=_safe_float(avg_rom),
        avg_holding_hours=_safe_float(avg_hold),
        close_reasons=close_reasons,
        realized_curve_max_dd_usd=_safe_float(max_dd_usd),
        realized_curve_max_dd_pct=_safe_float(max_dd_pct),
        gross_loss_share_pct=gross_loss_share,
    )


def _filter_trades_for_window(
    trades: Sequence[EnrichedTradeRecord],
    window: Literal["overall", "in_sample", "out_of_sample"],
) -> list[EnrichedTradeRecord]:
    if window == "overall":
        return list(trades)
    return [t for t in trades if t.exit_window == window]


def _build_trade_regime_map(
    trades: Sequence[EnrichedTradeRecord],
    *,
    initial_balance_usd: float,
) -> dict[str, dict[str, RegimeTradeBreakdown]]:
    out: dict[str, dict[str, RegimeTradeBreakdown]] = {}
    for window in ("overall", "in_sample", "out_of_sample"):
        win_trades = _filter_trades_for_window(trades, window)  # type: ignore[arg-type]
        win_gross_loss = abs(sum(t.realized_pnl_usd for t in win_trades if t.realized_pnl_usd < 0.0))
        buckets: dict[str, RegimeTradeBreakdown] = {}
        for bucket in _TRADE_BUCKETS:
            if bucket == "non_ranging":
                b_trades = [t for t in win_trades if t.entry_regime_1h != "ranging"]
            else:
                b_trades = [t for t in win_trades if t.entry_regime_1h == bucket]
            buckets[bucket] = _compute_regime_trade_breakdown(
                bucket,  # type: ignore[arg-type]
                b_trades,
                initial_balance_usd=initial_balance_usd,
                total_window_gross_loss_usd=win_gross_loss,
            )
        out[window] = buckets
    return out


def _build_per_symbol_attribution(
    trades: Sequence[EnrichedTradeRecord],
    *,
    symbols: Sequence[str],
    initial_balance_usd: float,
    bh: BuyAndHoldBenchmark,
) -> dict[str, dict[str, SymbolPerformanceBreakdown]]:
    bh_by_win = {
        "overall": bh.per_symbol_overall_pct,
        "in_sample": bh.per_symbol_in_sample_pct,
        "out_of_sample": bh.per_symbol_out_of_sample_pct,
    }
    out: dict[str, dict[str, SymbolPerformanceBreakdown]] = {}
    for window in ("overall", "in_sample", "out_of_sample"):
        win_trades = _filter_trades_for_window(trades, window)  # type: ignore[arg-type]
        sym_map: dict[str, SymbolPerformanceBreakdown] = {}
        for sym in symbols:
            s_trades = [t for t in win_trades if t.symbol == sym]
            sym_gross_loss = abs(sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd < 0.0))
            by_regime: dict[str, RegimeTradeBreakdown] = {}
            for bucket in _TRADE_BUCKETS:
                if bucket == "non_ranging":
                    b_trades = [t for t in s_trades if t.entry_regime_1h != "ranging"]
                else:
                    b_trades = [t for t in s_trades if t.entry_regime_1h == bucket]
                by_regime[bucket] = _compute_regime_trade_breakdown(
                    bucket,  # type: ignore[arg-type]
                    b_trades,
                    initial_balance_usd=initial_balance_usd,
                    total_window_gross_loss_usd=sym_gross_loss,
                )

            total = len(s_trades)
            wins = sum(1 for t in s_trades if t.realized_pnl_usd > 0.0)
            losses = sum(1 for t in s_trades if t.realized_pnl_usd < 0.0)
            wr = (wins / total * 100.0) if total > 0 else 0.0
            gp = sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd > 0.0)
            gl = abs(sum(t.realized_pnl_usd for t in s_trades if t.realized_pnl_usd < 0.0))
            gross_pnl = sum(t.gross_pnl_usd for t in s_trades)
            net_pnl = sum(t.realized_pnl_usd for t in s_trades)
            fees = sum(t.total_fee_usd for t in s_trades)
            funding = sum(t.total_funding_usd for t in s_trades)
            exp = (net_pnl / total) if total > 0 else 0.0

            if total == 0:
                pf: Optional[float] = None
                pf_note = "no_closed_trades"
            elif gl == 0.0:
                pf = None
                pf_note = "no_losses_yet_unbounded" if gp > 0.0 else "no_profit_or_loss"
            else:
                cand_pf = gp / gl
                pf = cand_pf if math.isfinite(cand_pf) else None
                pf_note = "computed" if pf is not None else "non_finite"

            ret_on_init = (net_pnl / initial_balance_usd) * 100.0 if initial_balance_usd > 0.0 else 0.0
            sym_bh = bh_by_win[window].get(sym, 0.0)
            sym_map[sym] = SymbolPerformanceBreakdown(
                symbol=sym,
                total_trades=total,
                wins=wins,
                losses=losses,
                win_rate_pct=_safe_float(wr),
                profit_factor=_safe_optional_float(pf),
                profit_factor_note=pf_note,
                expectancy_usd=_safe_float(exp),
                gross_pnl_usd=_safe_float(gross_pnl),
                net_pnl_usd=_safe_float(net_pnl),
                total_fees_usd=_safe_float(fees),
                total_funding_usd=_safe_float(funding),
                return_on_initial_balance_pct=_safe_float(ret_on_init),
                buy_and_hold_return_pct=_safe_float(sym_bh),
                excess_vs_symbol_bh_pct=_safe_float(ret_on_init - sym_bh),
                by_entry_regime=by_regime,
            )
        out[window] = sym_map
    return out


def _compute_window_bh(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str],
    start_ts: int,
    end_ts: int,
) -> tuple[dict[str, float], float]:
    per_sym: dict[str, float] = {}
    for sym in symbols:
        c_1h = sorted(list((dataset[sym].get("candles") or {}).get("1h") or []), key=lambda c: c.timestamp_ms)
        by_ts = {c.timestamp_ms: c for c in c_1h}
        ts_list = [c.timestamp_ms for c in c_1h]
        val = _compute_buy_and_hold_pct(by_ts, ts_list, start_ts, end_ts)
        if val is not None and math.isfinite(val):
            per_sym[sym] = round(val, 4)
    port_bh = (sum(per_sym.values()) / len(per_sym)) if per_sym else 0.0
    return per_sym, round(port_bh, 4)


def _summarize_fold_suite(
    scheme: Literal["anchored_expanding", "rolling_window"],
    folds: Sequence[WalkForwardFoldResult],
) -> MultiFoldSuite:
    n = len(folds)
    reg_rets = [f.regime_filtered_oos.net_return_pct for f in folds]
    base_rets = [f.baseline_legacy_oos.net_return_pct for f in folds]
    summary = MultiFoldSummary(
        scheme=scheme,
        total_folds=n,
        regime_filtered_positive_oos_folds=sum(1 for r in reg_rets if r > 0.0),
        baseline_legacy_positive_oos_folds=sum(1 for r in base_rets if r > 0.0),
        regime_filtered_mean_oos_return_pct=round(sum(reg_rets) / n, 4) if n else 0.0,
        baseline_legacy_mean_oos_return_pct=round(sum(base_rets) / n, 4) if n else 0.0,
        regime_filtered_median_oos_return_pct=round(statistics.median(reg_rets), 4) if n else 0.0,
        baseline_legacy_median_oos_return_pct=round(statistics.median(base_rets), 4) if n else 0.0,
        regime_filtered_worst_oos_dd_pct=round(
            max((f.regime_filtered_oos.max_drawdown_pct for f in folds), default=0.0), 4
        ),
        baseline_legacy_worst_oos_dd_pct=round(
            max((f.baseline_legacy_oos.max_drawdown_pct for f in folds), default=0.0), 4
        ),
        regime_filtered_total_oos_trades=sum(f.regime_filtered_oos.total_trades for f in folds),
        baseline_legacy_total_oos_trades=sum(f.baseline_legacy_oos.total_trades for f in folds),
    )
    return MultiFoldSuite(scheme=scheme, folds=list(folds), summary=summary)
