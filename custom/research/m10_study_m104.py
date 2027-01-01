"""M10-4 · Pre-registered unseen-data study (paper-only, $0 budget, zero auto-promotion).

Study 1 (Directional 1h):
  Tests the pre-registered M10.5 hypothesis on `BTC` 1h `regime_filtered` — whether
  SHORT average net PnL remains below LONG inside the same 1h market regime — on
  frozen unseen 1h+4h windows without altering the strategy or RiskGate.

Study 2 (Structural 4h, 550d disjoint history):
  Evaluates four frozen 4h structural hypotheses (`donchian_4h_trend`,
  `funding_carry_trend_4h`, `rel_strength_rotation_4h`, `vol_carry_breakout_4h`)
  on a 550.8-day zero-gap Hyperliquid 4h+hourly-funding dataset ending strictly
  before `m10ds-cb6a44205ebe` begins (`train=0.40`, `val=0.30`, `test=0.30`),
  using fresh $10,000 portfolio resets and 2x cost stress testing.

All logic, thresholds, and gates in this module are frozen BEFORE downloading or
evaluating unseen Hyperliquid data.
"""

from __future__ import annotations

import argparse
import bisect
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from math import fsum, isfinite
from pathlib import Path
import time
from typing import Any, Literal, Sequence

import httpx

from custom.data.historical import fetch_historical_candles, fetch_historical_funding
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.research import m10_benchmark as benchmark
from custom.research.m10_dataset import (
    build_versioned_dataset,
    load_and_verify_versioned_dataset,
    save_versioned_dataset,
)
from custom.research.m10_diagnostics import explain_trade, summarize
from custom.research.m10_strategy_lab import (
    _Bar4hState,
    _MIN_ATR_PCT,
    _RISK_PER_TRADE_PCT,
    _build_causal_4h_states,
)

M10_EXPERIMENT_ONLY = True
NO_AUTO_PROMOTION = True
PAPER_ONLY = True
WORKER_ACTIVATION_ALLOWED = False
BUDGET_APPROVED_USD = 0.0
MIN_SAMPLE_TRADES = 20
MAX_DRAWDOWN_LIMIT_PCT = 15.0

STUDY1_SCHEMA = "m10_4_directional_1h_v1"
STUDY2_SCHEMA = "m10_4_hypotheses_4h_v1"

_HOUR_MS = TIMEFRAME_INTERVAL_MS["1h"]
_FOUR_HOUR_MS = TIMEFRAME_INTERVAL_MS["4h"]

Hypothesis4hName = Literal[
    "donchian_4h_trend",
    "funding_carry_trend_4h",
    "rel_strength_rotation_4h",
    "vol_carry_breakout_4h",
]
STUDY2_HYPOTHESES: tuple[Hypothesis4hName, ...] = (
    "donchian_4h_trend",
    "funding_carry_trend_4h",
    "rel_strength_rotation_4h",
    "vol_carry_breakout_4h",
)

_VOL_CARRY_MIN_ATR_PCT = 0.008
_VOL_CARRY_MAX_ADVERSE_FUNDING = 0.00015
_VOL_CARRY_MAX_POSITIONS = 2
_VOL_CARRY_STOP_ATR_MULT = 2.5
_VOL_CARRY_TRAIL_TRIGGER_R = 1.5

Row = dict[str, Any]


@dataclass
class _Position4h:
    symbol: str
    side: Literal["long", "short"]
    qty: float
    entry_price: float
    initial_stop: float
    stop_price: float
    take_profit: float | None
    liq_price: float
    risk_distance: float
    entry_fee: float
    funding_usd: float = 0.0


def _parse_utc_ms(raw: str) -> int:
    text = raw.strip()
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return int(round(dt.timestamp() * 1000))


def _fmt_utc_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000.0, timezone.utc).strftime("%Y-%m-%d %H:%M")


def _side_stats(rows: list[Row]) -> Row:
    count = len(rows)
    wins = sum(1 for r in rows if r["net_usd"] > 0)
    losses = sum(1 for r in rows if r["net_usd"] < 0)
    price_usd = fsum(r["price_usd"] for r in rows)
    net_usd = fsum(r["net_usd"] for r in rows)
    return {
        "trades": count,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round((wins / count) * 100.0, 2) if count else None,
        "price_usd": round(price_usd, 4),
        "net_usd": round(net_usd, 4),
        "expectancy_usd": round(net_usd / count, 4) if count else None,
        "below_20_trades": count < MIN_SAMPLE_TRADES,
    }


def _directional_by_regime(rows: list[Row]) -> dict[str, dict[str, Row]]:
    regimes = sorted({str(r["regime_1h"]) for r in rows} | {"trending"})
    grouped: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        grouped[str(row["regime_1h"])].append(row)
    out: dict[str, dict[str, Row]] = {}
    for regime in regimes:
        subset = grouped.get(regime, [])
        out[regime] = {
            "LONG": _side_stats([r for r in subset if r["side"] == "LONG"]),
            "SHORT": _side_stats([r for r in subset if r["side"] == "SHORT"]),
        }
    return out


def _trending_verdict(by_regime: dict[str, dict[str, Row]]) -> Row:
    trending = by_regime.get("trending") or {
        "LONG": _side_stats([]),
        "SHORT": _side_stats([]),
    }
    long_s = trending["LONG"]
    short_s = trending["SHORT"]
    long_exp = long_s["expectancy_usd"]
    short_exp = short_s["expectancy_usd"]
    delta = (
        round(short_exp - long_exp, 4)
        if (long_exp is not None and short_exp is not None)
        else None
    )
    if long_s["trades"] < MIN_SAMPLE_TRADES or short_s["trades"] < MIN_SAMPLE_TRADES:
        verdict = "INSUFFICIENT_SAMPLE"
    elif short_exp < long_exp:
        verdict = "SHORT_UNDERPERFORMS_LONG"
    else:
        verdict = "NO_SHORT_UNDERPERFORMANCE"
    return {
        "regime": "trending",
        "verdict": verdict,
        "long_trades": long_s["trades"],
        "short_trades": short_s["trades"],
        "long_expectancy_usd": long_exp,
        "short_expectancy_usd": short_exp,
        "short_minus_long_expectancy_usd": delta,
        "delete_short_allowed": False,
    }


def _reconcile_close(actual: float, expected: float, label: str) -> None:
    if not isfinite(actual) or abs(actual - expected) > 1e-5:
        raise ValueError(f"Unreconciled {label}: {actual} != {expected}")


# ---------------------------------------------------------------------------
# Study 1 — Pre-registered M10.5 directional study (BTC 1h regime_filtered)
# ---------------------------------------------------------------------------


def evaluate_directional_window(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    *,
    label: str,
    eval_start_ms: int,
    eval_end_ms: int | None = None,
) -> tuple[Row, list[Row]]:
    """Replay BTC 1h `regime_filtered` over `[eval_start_ms, eval_end_ms]` with zero lookahead."""
    if "BTC" not in dataset:
        raise ValueError("Study 1 requires BTC in dataset")
    candles_1h = dataset["BTC"]["candles"]["1h"]
    timeline = [c.timestamp_ms for c in candles_1h]
    if not timeline:
        raise ValueError("Empty BTC 1h timeline")

    last_ms = timeline[-1] if eval_end_ms is None else eval_end_ms
    if eval_start_ms not in timeline:
        raise ValueError(f"eval_start_ms {_fmt_utc_ms(eval_start_ms)} not found in BTC 1h timeline")
    if last_ms not in timeline or last_ms <= eval_start_ms:
        raise ValueError(f"Invalid eval_end_ms {_fmt_utc_ms(last_ms)} for window {label}")

    start_idx = timeline.index(eval_start_ms)
    end_idx = timeline.index(last_ms)
    if start_idx < 55:
        raise ValueError(f"Insufficient warmup bars before {_fmt_utc_ms(eval_start_ms)}: {start_idx}")

    bars = end_idx - start_idx + 1
    split = {"start_ms": eval_start_ms, "end_ms": last_ms, "bars": bars}

    engine, window = benchmark.prepare_window(dataset, ["BTC"], "regime_filtered", start_idx, last_ms, 1)
    report, trace = engine.run_detailed(window, symbols=["BTC"])
    metrics = report.overall
    benchmark.check_window(metrics, split)

    stress_engine, stress_window = benchmark.prepare_window(
        dataset,
        ["BTC"],
        "regime_filtered",
        start_idx,
        last_ms,
        int(benchmark._PROTOCOL["stress_multiplier"]),
    )
    stress_metrics = stress_engine.run(stress_window, symbols=["BTC"]).overall
    benchmark.check_window(stress_metrics, split)

    rows: list[Row] = []
    seen: set[str] = set()
    for trade in trace.all_trades:
        meta = trace.entry_meta_by_position_id.get(trade.position_id)
        if meta is None or trade.position_id in seen:
            raise ValueError("Missing or duplicate entry context")
        if not metrics.start_utc < trade.opened_at_utc <= trade.closed_at_utc <= metrics.end_utc:
            raise ValueError("Trade outside evaluation window")
        seen.add(trade.position_id)
        rows.append(explain_trade(trade, meta))

    if len(rows) != metrics.total_trades or len(rows) != len(trace.entry_meta_by_position_id):
        raise ValueError("Incomplete trade ledger")

    rows.sort(key=lambda r: (r["opened_utc"], r["symbol"], r["side"], r["closed_utc"]))
    totals = summarize(rows)
    _reconcile_close(totals["net_usd"], report.final_equity_usd - report.initial_balance_usd, "equity")
    _reconcile_close(totals["fees_usd"], metrics.total_fees_usd, "fees")
    _reconcile_close(totals["funding_usd"], metrics.total_funding_usd, "funding")

    by_regime = _directional_by_regime(rows)
    window_summary: Row = {
        "label": label,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "dataset_complete": bool(manifest.get("complete", False)),
        "eval_start_ms": eval_start_ms,
        "eval_end_ms": last_ms,
        "eval_start_utc": _fmt_utc_ms(eval_start_ms),
        "eval_end_exclusive_utc": _fmt_utc_ms(last_ms + _HOUR_MS),
        "bars": bars,
        "warmup_bars": start_idx,
        "return_pct": round(metrics.net_return_pct, 4),
        "buy_and_hold_pct": round(metrics.buy_and_hold_return_pct, 4),
        "stress_return_pct": round(stress_metrics.net_return_pct, 4),
        "stress_trades": stress_metrics.total_trades,
        "max_drawdown_pct": round(metrics.max_drawdown_pct, 4),
        "summary": {
            "trades": totals["trades"],
            "wins": totals["wins"],
            "losses": totals["losses"],
            "negative_price_losses": totals["negative_price_losses"],
            "execution_flips": totals["execution_flips"],
            "funding_flips": totals["funding_flips"],
            "price_usd": round(totals["price_usd"], 4),
            "slippage_usd": round(totals["slippage_usd"], 4),
            "fees_usd": round(totals["fees_usd"], 4),
            "funding_usd": round(totals["funding_usd"], 4),
            "floor_usd": round(totals["floor_usd"], 4),
            "net_usd": round(totals["net_usd"], 4),
            "expectancy_usd": (
                round(totals["expectancy_usd"], 4) if totals["expectancy_usd"] is not None else None
            ),
            "below_20_trades": totals["below_20_trades"],
        },
        "by_side": {
            "LONG": _side_stats([r for r in rows if r["side"] == "LONG"]),
            "SHORT": _side_stats([r for r in rows if r["side"] == "SHORT"]),
        },
        "by_regime_side": by_regime,
        "trending_verdict": _trending_verdict(by_regime),
    }
    return window_summary, rows


def run_study1_directional(
    windows_spec: Sequence[tuple[str, dict[str, Any], dict[str, dict[str, Any]], int, int | None]],
) -> Row:
    """Run Study 1 across one or more unseen BTC 1h windows and pool directional counts."""
    window_results: list[Row] = []
    pooled_rows: list[Row] = []
    for label, manifest, dataset, start_ms, end_ms in windows_spec:
        res, rows = evaluate_directional_window(
            dataset,
            manifest,
            label=label,
            eval_start_ms=start_ms,
            eval_end_ms=end_ms,
        )
        window_results.append(res)
        pooled_rows.extend(rows)

    pooled_totals = summarize(pooled_rows)
    pooled_by_regime = _directional_by_regime(pooled_rows)
    return {
        "schema_version": STUDY1_SCHEMA,
        "symbol": "BTC",
        "timeframe": "1h",
        "profile": "regime_filtered",
        "protocol": dict(benchmark._PROTOCOL),
        "windows": window_results,
        "pooled": {
            "total_bars": sum(w["bars"] for w in window_results),
            "trades": pooled_totals["trades"],
            "wins": pooled_totals["wins"],
            "losses": pooled_totals["losses"],
            "negative_price_losses": pooled_totals["negative_price_losses"],
            "execution_flips": pooled_totals["execution_flips"],
            "funding_flips": pooled_totals["funding_flips"],
            "price_usd": round(pooled_totals["price_usd"], 4),
            "slippage_usd": round(pooled_totals["slippage_usd"], 4),
            "fees_usd": round(pooled_totals["fees_usd"], 4),
            "funding_usd": round(pooled_totals["funding_usd"], 4),
            "floor_usd": round(pooled_totals["floor_usd"], 4),
            "net_usd": round(pooled_totals["net_usd"], 4),
            "by_side": {
                "LONG": _side_stats([r for r in pooled_rows if r["side"] == "LONG"]),
                "SHORT": _side_stats([r for r in pooled_rows if r["side"] == "SHORT"]),
            },
            "by_regime_side": pooled_by_regime,
            "trending_verdict": _trending_verdict(pooled_by_regime),
        },
        "delete_short_allowed": False,
        "budget_approved_usd": BUDGET_APPROVED_USD,
        "paper_only": PAPER_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
        "worker_activation_allowed": WORKER_ACTIVATION_ALLOWED,
    }


# ---------------------------------------------------------------------------
# Study 2 — Pre-registered 550d native 4h structural hypotheses
# ---------------------------------------------------------------------------


def _compute_buy_and_hold_4h_pct(
    candles_4h: dict[str, list[Candle]],
    symbols: list[str],
    first_idx: int,
    last_idx: int,
) -> float:
    rets: list[float] = []
    for sym in symbols:
        bars = candles_4h[sym]
        start_p = bars[first_idx].open
        end_p = bars[last_idx].close
        if start_p > 0:
            rets.append(((end_p / start_p) - 1.0) * 100.0)
    return sum(rets) / len(rets) if rets else 0.0


def _simulate_4h_native(
    dataset: dict[str, dict[str, Any]],
    symbols: list[str],
    hypothesis: Hypothesis4hName,
    first_idx: int,
    end_ms: int,
    *,
    multiplier: int = 1,
) -> Row:
    """Zero-lookahead native 4h-bar simulator with exact hourly funding accrual."""
    stop_ms = end_ms + _FOUR_HOUR_MS
    slip = (benchmark._PROTOCOL["slippage_bps"] * multiplier) / 10_000.0
    fee = (benchmark._PROTOCOL["taker_fee_bps"] * multiplier) / 10_000.0
    leverage = float(benchmark._PROTOCOL["requested_leverage"])
    initial_balance = float(benchmark._PROTOCOL["initial_balance_usd"])

    candles_4h: dict[str, list[Candle]] = {}
    states_4h: dict[str, dict[int, _Bar4hState]] = {}
    funding_ts: dict[str, list[int]] = {}
    funding_rates: dict[str, list[float]] = {}

    for sym in symbols:
        raw = dataset[sym]
        c4 = [c for c in raw["candles"]["4h"] if c.timestamp_ms + _FOUR_HOUR_MS <= stop_ms]
        candles_4h[sym] = c4
        states_4h[sym] = _build_causal_4h_states(c4)
        f_pts: list[FundingHistoryPoint] = sorted(
            (f for f in raw["funding"] if f.timestamp_ms < stop_ms),
            key=lambda p: p.timestamp_ms,
        )
        funding_ts[sym] = [p.timestamp_ms for p in f_pts]
        funding_rates[sym] = [float(p.funding_rate_hourly) for p in f_pts]

    timeline = [c.timestamp_ms for c in candles_4h[symbols[0]]]
    for sym in symbols[1:]:
        if [c.timestamp_ms for c in candles_4h[sym]] != timeline:
            raise ValueError(f"Unaligned 4h timeline for {sym}")

    last_idx = len(timeline) - 1
    if last_idx < first_idx:
        raise ValueError("4h simulation window has zero bars")
    if timeline[last_idx] != end_ms:
        raise ValueError(f"4h window end mismatch: {timeline[last_idx]} != {end_ms}")

    balance = initial_balance
    positions: dict[str, _Position4h] = {}
    trade_records: list[tuple[str, float]] = []
    total_fees = 0.0
    total_funding = 0.0
    peak_equity = initial_balance
    max_dd_pct = 0.0

    def _avg_funding_24h(sym: str, before_ms: int) -> float:
        ts_list = funding_ts[sym]
        hi = bisect.bisect_left(ts_list, before_ms)
        if hi == 0:
            return 0.0
        lo = max(0, hi - 24)
        window_rates = funding_rates[sym][lo:hi]
        return sum(window_rates) / len(window_rates)

    def _accrue_funding_window(sym: str, start_ts_ms: int, end_ts_ms: int) -> float:
        ts_list = funding_ts[sym]
        lo = bisect.bisect_left(ts_list, start_ts_ms)
        hi = bisect.bisect_left(ts_list, end_ts_ms)
        if hi <= lo:
            return 0.0
        return sum(funding_rates[sym][lo:hi])

    def _close_pos(sym: str, raw_exit_price: float) -> None:
        nonlocal balance, total_fees
        pos = positions.pop(sym)
        if pos.side == "long":
            exec_exit = raw_exit_price * (1.0 - slip)
            gross_pnl = (exec_exit - pos.entry_price) * pos.qty
        else:
            exec_exit = raw_exit_price * (1.0 + slip)
            gross_pnl = (pos.entry_price - exec_exit) * pos.qty
        exit_fee = pos.qty * exec_exit * fee
        total_fees += exit_fee
        balance += gross_pnl - exit_fee
        net_trade_pnl = gross_pnl - pos.entry_fee - exit_fee + pos.funding_usd
        trade_records.append(("LONG" if pos.side == "long" else "SHORT", net_trade_pnl))

    def _open_pos(
        sym: str,
        side: Literal["long", "short"],
        raw_price: float,
        stop_dist: float,
        tp_dist: float | None,
    ) -> None:
        nonlocal balance, total_fees
        if sym in positions or stop_dist <= 0.0 or balance <= 10.0:
            return
        exec_entry = raw_price * (1.0 + slip) if side == "long" else raw_price * (1.0 - slip)
        if exec_entry <= 0.0:
            return
        risk_usd = balance * _RISK_PER_TRADE_PCT
        max_notional = (balance * leverage) / max(1, len(symbols))
        qty = min(risk_usd / stop_dist, max_notional / exec_entry)
        if qty * exec_entry < 10.0:
            return
        entry_fee = qty * exec_entry * fee
        if entry_fee >= balance * 0.25:
            return
        balance -= entry_fee
        total_fees += entry_fee
        liq_buffer = 0.90 / leverage
        if side == "long":
            stop_price = max(exec_entry * 0.01, exec_entry - stop_dist)
            tp_price = (exec_entry + tp_dist) if tp_dist is not None else None
            liq_price = exec_entry * (1.0 - liq_buffer)
        else:
            stop_price = exec_entry + stop_dist
            tp_price = max(exec_entry * 0.01, exec_entry - tp_dist) if tp_dist is not None else None
            liq_price = exec_entry * (1.0 + liq_buffer)
        positions[sym] = _Position4h(
            symbol=sym,
            side=side,
            qty=qty,
            entry_price=exec_entry,
            initial_stop=stop_price,
            stop_price=stop_price,
            take_profit=tp_price,
            liq_price=liq_price,
            risk_distance=stop_dist,
            entry_fee=entry_fee,
        )

    for i in range(first_idx, last_idx + 1):
        bar_open_ms = timeline[i]
        bar_close_ms = bar_open_ms + _FOUR_HOUR_MS

        # 1. Conservative intra-bar exit precedence: LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT
        for sym in list(positions.keys()):
            pos = positions[sym]
            bar = candles_4h[sym][i]
            if pos.side == "long":
                if bar.low <= pos.liq_price:
                    _close_pos(sym, pos.liq_price)
                elif bar.low <= pos.stop_price:
                    _close_pos(sym, pos.stop_price)
                elif pos.take_profit is not None and bar.high >= pos.take_profit:
                    _close_pos(sym, pos.take_profit)
            else:
                if bar.high >= pos.liq_price:
                    _close_pos(sym, pos.liq_price)
                elif bar.high >= pos.stop_price:
                    _close_pos(sym, pos.stop_price)
                elif pos.take_profit is not None and bar.low <= pos.take_profit:
                    _close_pos(sym, pos.take_profit)

        # 2. Accrue all real hourly funding points inside [bar_open_ms, bar_close_ms)
        for sym, pos in positions.items():
            sum_rate = _accrue_funding_window(sym, bar_open_ms, bar_close_ms)
            notional = pos.qty * candles_4h[sym][i].close
            delta = -notional * sum_rate if pos.side == "long" else notional * sum_rate
            pos.funding_usd += delta
            balance += delta
            total_funding += delta

        # 3. Evaluate hypothesis rules strictly on closed 4h bar (skip final bar)
        if i < last_idx:
            sym_states: dict[str, _Bar4hState] = {}
            for sym in symbols:
                st = states_4h[sym].get(bar_close_ms)
                if st is not None:
                    sym_states[sym] = st

            if hypothesis == "donchian_4h_trend":
                for sym, st in sym_states.items():
                    avg_f = _avg_funding_24h(sym, bar_close_ms)
                    if sym in positions:
                        pos = positions[sym]
                        if pos.side == "long":
                            pos.stop_price = max(pos.stop_price, st.prior_10_low)
                            if st.close < st.prior_10_low:
                                _close_pos(sym, st.close)
                        else:
                            pos.stop_price = min(pos.stop_price, st.prior_10_high)
                            if st.close > st.prior_10_high:
                                _close_pos(sym, st.close)
                    elif st.atr_pct >= _MIN_ATR_PCT:
                        if (
                            st.close > st.ema50
                            and st.ema20 > st.ema50
                            and st.close > st.prior_20_high
                            and avg_f < 0.0002
                        ):
                            _open_pos(sym, "long", st.close, 3.0 * st.atr14, None)
                        elif (
                            st.close < st.ema50
                            and st.ema20 < st.ema50
                            and st.close < st.prior_20_low
                            and avg_f > -0.0002
                        ):
                            _open_pos(sym, "short", st.close, 3.0 * st.atr14, None)

            elif hypothesis == "funding_carry_trend_4h":
                for sym, st in sym_states.items():
                    avg_f = _avg_funding_24h(sym, bar_close_ms)
                    if sym in positions:
                        pos = positions[sym]
                        if pos.side == "long":
                            r_gain = (st.close - pos.entry_price) / max(pos.risk_distance, 1e-9)
                            if r_gain >= 1.5:
                                pos.stop_price = max(
                                    pos.stop_price,
                                    pos.entry_price,
                                    st.close - 2.5 * st.atr14,
                                )
                        else:
                            r_gain = (pos.entry_price - st.close) / max(pos.risk_distance, 1e-9)
                            if r_gain >= 1.5:
                                pos.stop_price = min(
                                    pos.stop_price,
                                    pos.entry_price,
                                    st.close + 2.5 * st.atr14,
                                )
                    elif st.atr_pct >= _MIN_ATR_PCT:
                        if st.close > st.ema50 and st.close > st.prior_10_high and avg_f <= 0.00005:
                            dist = 3.0 * st.atr14
                            _open_pos(sym, "long", st.close, dist, 4.0 * dist)
                        elif st.close < st.ema50 and st.close < st.prior_10_low and avg_f >= 0.00005:
                            dist = 3.0 * st.atr14
                            _open_pos(sym, "short", st.close, dist, 4.0 * dist)

            elif hypothesis == "rel_strength_rotation_4h" and len(sym_states) >= 2:
                ranked = sorted(sym_states.items(), key=lambda kv: kv[1].score_18, reverse=True)
                leader_sym, leader_st = ranked[0]
                laggard_sym, laggard_st = ranked[-1]

                for sym in list(positions.keys()):
                    pos = positions[sym]
                    st = sym_states.get(sym)
                    if st is None:
                        continue
                    if pos.side == "long" and (sym == laggard_sym or st.close < st.ema50):
                        _close_pos(sym, st.close)
                    elif pos.side == "short" and (sym == leader_sym or st.close > st.ema50):
                        _close_pos(sym, st.close)

                has_long = any(p.side == "long" for p in positions.values())
                has_short = any(p.side == "short" for p in positions.values())
                if not has_long and leader_st.close > leader_st.ema50 and leader_st.score_18 > 0.75:
                    _open_pos(leader_sym, "long", leader_st.close, 3.0 * leader_st.atr14, None)
                if (
                    not has_short
                    and laggard_sym != leader_sym
                    and laggard_st.close < laggard_st.ema50
                    and laggard_st.score_18 < -0.75
                ):
                    _open_pos(laggard_sym, "short", laggard_st.close, 3.0 * laggard_st.atr14, None)

            elif hypothesis == "vol_carry_breakout_4h":
                for sym, st in sym_states.items():
                    if sym in positions:
                        pos = positions[sym]
                        if pos.side == "long":
                            r_gain = (st.close - pos.entry_price) / max(pos.risk_distance, 1e-9)
                            if r_gain >= _VOL_CARRY_TRAIL_TRIGGER_R:
                                pos.stop_price = max(pos.stop_price, pos.entry_price, st.prior_10_low)
                        else:
                            r_gain = (pos.entry_price - st.close) / max(pos.risk_distance, 1e-9)
                            if r_gain >= _VOL_CARRY_TRAIL_TRIGGER_R:
                                pos.stop_price = min(pos.stop_price, pos.entry_price, st.prior_10_high)
                for sym, st in sym_states.items():
                    if sym in positions or len(positions) >= _VOL_CARRY_MAX_POSITIONS:
                        continue
                    if st.atr_pct < _VOL_CARRY_MIN_ATR_PCT:
                        continue
                    avg_f = _avg_funding_24h(sym, bar_close_ms)
                    if (
                        st.close > st.prior_20_high
                        and st.ema20 > st.ema50
                        and avg_f <= _VOL_CARRY_MAX_ADVERSE_FUNDING
                    ):
                        _open_pos(sym, "long", st.close, _VOL_CARRY_STOP_ATR_MULT * st.atr14, None)
                    elif (
                        st.close < st.prior_20_low
                        and st.ema20 < st.ema50
                        and avg_f >= -_VOL_CARRY_MAX_ADVERSE_FUNDING
                    ):
                        _open_pos(sym, "short", st.close, _VOL_CARRY_STOP_ATR_MULT * st.atr14, None)

        # 4. Close remaining positions at end of window
        if i == last_idx:
            for sym in list(positions.keys()):
                _close_pos(sym, candles_4h[sym][i].close)

        # 5. Update mark-to-market equity and drawdown
        unrealized = 0.0
        for sym, pos in positions.items():
            mark = candles_4h[sym][i].close
            unrealized += (
                (mark - pos.entry_price) * pos.qty
                if pos.side == "long"
                else (pos.entry_price - mark) * pos.qty
            )
        equity = max(0.0, balance + unrealized)
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > 0:
            dd = ((peak_equity - equity) / peak_equity) * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

    trade_pnls = [pnl for _, pnl in trade_records]
    total_trades = len(trade_pnls)
    wins = [p for p in trade_pnls if p > 0]
    losses = [p for p in trade_pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    pf: float | None = round(gross_profit / gross_loss, 4) if gross_loss > 0 else None
    net_pnl = balance - initial_balance
    net_return_pct = (net_pnl / initial_balance) * 100.0
    _reconcile_close(fsum(trade_pnls), net_pnl, "4h equity")

    long_pnls = [pnl for side, pnl in trade_records if side == "LONG"]
    short_pnls = [pnl for side, pnl in trade_records if side == "SHORT"]
    return {
        "bars_evaluated": last_idx - first_idx + 1,
        "return_pct": round(net_return_pct, 4),
        "buy_and_hold_pct": round(_compute_buy_and_hold_4h_pct(candles_4h, symbols, first_idx, last_idx), 4),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "trades": total_trades,
        "win_rate_pct": round((len(wins) / total_trades) * 100.0, 2) if total_trades else 0.0,
        "profit_factor": pf,
        "expectancy_usd": round(net_pnl / total_trades, 4) if total_trades else 0.0,
        "fees_usd": round(total_fees, 4),
        "funding_usd": round(total_funding, 4),
        "long_trades": len(long_pnls),
        "long_net_usd": round(fsum(long_pnls), 4),
        "short_trades": len(short_pnls),
        "short_net_usd": round(fsum(short_pnls), 4),
    }


def evaluate_m104_gate(card: Row) -> tuple[bool, list[str]]:
    checks = {
        "sufficient_sample_val": card["validation_trades"] >= MIN_SAMPLE_TRADES,
        "sufficient_sample_test": card["oos_trades"] >= MIN_SAMPLE_TRADES,
        "positive_validation": card["validation_return_pct"] > 0.0,
        "positive_oos": card["oos_return_pct"] > 0.0,
        "positive_stress_2x": card["stress_return_pct"] > 0.0,
        "max_drawdown_within_limit": (
            card["validation_max_drawdown_pct"] <= MAX_DRAWDOWN_LIMIT_PCT
            and card["oos_max_drawdown_pct"] <= MAX_DRAWDOWN_LIMIT_PCT
        ),
    }
    failed = [name for name, ok in checks.items() if not ok]
    return len(failed) == 0, failed


def run_study2_4h(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    *,
    hypotheses: Sequence[Hypothesis4hName] = STUDY2_HYPOTHESES,
) -> Row:
    """Run Study 2 across the frozen 550d 4h dataset (`train=warmup`, `val`, `test`, `2x stress`)."""
    if manifest.get("complete") is not True:
        raise ValueError("Study 2 requires a complete zero-gap dataset")
    if manifest.get("primary_timeframe") != "4h":
        raise ValueError("Study 2 requires a 4h primary_timeframe manifest")

    symbols = list(manifest["symbols"])
    splits = manifest["splits"]
    val_split = splits["val"]
    test_split = splits["test"]
    val_start_idx = int(splits["train"]["bars"])
    test_start_idx = val_start_idx + int(val_split["bars"])

    results: list[Row] = []
    for hyp in hypotheses:
        val_m = _simulate_4h_native(dataset, symbols, hyp, val_start_idx, int(val_split["end_ms"]), multiplier=1)
        oos_m = _simulate_4h_native(
            dataset, symbols, hyp, test_start_idx, int(test_split["end_ms"]), multiplier=1
        )
        stress_m = _simulate_4h_native(
            dataset,
            symbols,
            hyp,
            test_start_idx,
            int(test_split["end_ms"]),
            multiplier=int(benchmark._PROTOCOL["stress_multiplier"]),
        )
        if val_m["bars_evaluated"] != int(val_split["bars"]):
            raise ValueError(f"Validation bar count mismatch for {hyp}")
        if oos_m["bars_evaluated"] != int(test_split["bars"]):
            raise ValueError(f"Test bar count mismatch for {hyp}")

        card: Row = {
            "hypothesis": hyp,
            "validation_return_pct": val_m["return_pct"],
            "validation_buy_and_hold_pct": val_m["buy_and_hold_pct"],
            "validation_max_drawdown_pct": val_m["max_drawdown_pct"],
            "validation_trades": val_m["trades"],
            "validation_win_rate_pct": val_m["win_rate_pct"],
            "validation_profit_factor": val_m["profit_factor"],
            "validation_long_trades": val_m["long_trades"],
            "validation_long_net_usd": val_m["long_net_usd"],
            "validation_short_trades": val_m["short_trades"],
            "validation_short_net_usd": val_m["short_net_usd"],
            "oos_return_pct": oos_m["return_pct"],
            "oos_buy_and_hold_pct": oos_m["buy_and_hold_pct"],
            "oos_max_drawdown_pct": oos_m["max_drawdown_pct"],
            "oos_trades": oos_m["trades"],
            "oos_win_rate_pct": oos_m["win_rate_pct"],
            "oos_profit_factor": oos_m["profit_factor"],
            "oos_expectancy_usd": oos_m["expectancy_usd"],
            "oos_fees_usd": oos_m["fees_usd"],
            "oos_funding_usd": oos_m["funding_usd"],
            "oos_long_trades": oos_m["long_trades"],
            "oos_long_net_usd": oos_m["long_net_usd"],
            "oos_short_trades": oos_m["short_trades"],
            "oos_short_net_usd": oos_m["short_net_usd"],
            "stress_return_pct": stress_m["return_pct"],
            "stress_trades": stress_m["trades"],
        }
        passed, failed = evaluate_m104_gate(card)
        card["gate_passed"] = passed
        card["gate_failed_checks"] = failed
        results.append(card)

    return {
        "schema_version": STUDY2_SCHEMA,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "dataset_complete": True,
        "symbols": symbols,
        "evaluation": {
            "train": dict(splits["train"]),
            "validation": dict(val_split),
            "test": dict(test_split),
            **benchmark._PROTOCOL,
        },
        "hypotheses": results,
        "passed_count": sum(1 for r in results if r["gate_passed"]),
        "total_hypotheses": len(results),
        "budget_approved_usd": BUDGET_APPROVED_USD,
        "paper_only": PAPER_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
        "worker_activation_allowed": WORKER_ACTIVATION_ALLOWED,
    }


# ---------------------------------------------------------------------------
# Markdown Renderers
# ---------------------------------------------------------------------------


def _fmt_usd_opt(val: float | None) -> str:
    return f"{val:+.2f}" if val is not None else "—"


def render_study1_markdown(report: Row) -> str:
    lines = [
        "# M10-4 · Study 1 — Uji Arah LONG vs SHORT (BTC 1 jam `regime_filtered`)",
        "",
        "Hipotesis pra-terdaftar dari M10.5: apakah rata-rata hasil bersih `SHORT` BTC tetap lebih rendah "
        "daripada `LONG` di dalam rezim 1 jam yang sama (`trending`). Kedua arah selalu dilaporkan.",
        "",
        "## Ringkasan per jendela (belum pernah dilihat)",
        "",
        "| Jendela | Dataset | Periode evaluasi UTC | Jam | Trx | Return | Biaya 2× | DD maks. | Harga | Slippage | Biaya | Funding | Bersih |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for w in report["windows"]:
        s = w["summary"]
        lines.append(
            f"| {w['label']} | `{w['dataset_id']}` | {w['eval_start_utc']} → {w['eval_end_exclusive_utc']} "
            f"| {w['bars']} | {s['trades']} | {w['return_pct']:+.2f}% | {w['stress_return_pct']:+.2f}% "
            f"| {w['max_drawdown_pct']:.2f}% | {s['price_usd']:+.2f} | {s['slippage_usd']:.2f} "
            f"| {s['fees_usd']:.2f} | {s['funding_usd']:+.2f} | {s['net_usd']:+.2f} |"
        )
    lines.extend(
        [
            "",
            "## Perbandingan LONG vs SHORT pada rezim `trending`",
            "",
            "| Cakupan | LONG (trx / bersih / avg USD) | SHORT (trx / bersih / avg USD) | Selisih SHORT−LONG | Verdict |",
            "| --- | ---: | ---: | ---: | --- |",
        ]
    )
    entries = [(w["label"], w["by_regime_side"]["trending"], w["trending_verdict"]) for w in report["windows"]]
    entries.append(("Gabungan (U1 + U2)", report["pooled"]["by_regime_side"]["trending"], report["pooled"]["trending_verdict"]))
    for label, sides, verdict in entries:
        l_row = sides["LONG"]
        s_row = sides["SHORT"]
        lines.append(
            f"| {label} | {l_row['trades']} / {l_row['net_usd']:+.2f} / {_fmt_usd_opt(l_row['expectancy_usd'])} "
            f"| {s_row['trades']} / {s_row['net_usd']:+.2f} / {_fmt_usd_opt(s_row['expectancy_usd'])} "
            f"| {_fmt_usd_opt(verdict['short_minus_long_expectancy_usd'])} | `{verdict['verdict']}` |"
        )

    p = report["pooled"]
    lines.extend(
        [
            "",
            "## Gabungan tahap rugi pertama (U1 + U2)",
            "",
            f"- Total transaksi: **{p['trades']}** ({p['losses']} rugi, {p['wins']} menang) · "
            f"Rugi sejak harga: **{p['negative_price_losses']}** · "
            f"Berbalik rugi setelah eksekusi: **{p['execution_flips']}** · "
            f"Berbalik rugi karena funding: **{p['funding_flips']}**.",
            "- `PAPER ONLY` · `NO_AUTO_PROMOTION=True` · `delete_short_allowed=False` · Anggaran USD 0.",
        ]
    )
    return "\n".join(lines) + "\n"


def render_study2_markdown(report: Row) -> str:
    ev = report["evaluation"]
    val = ev["validation"]
    test = ev["test"]
    lines = [
        "# M10-4 · Study 2 — Evaluasi 4 Hipotesis Struktural 4H (550 Hari Disjoint)",
        "",
        f"Dataset `{report['dataset_id']}` (`{', '.join(report['symbols'])}`) · SHA-256 `{report['dataset_hash']}`",
        "",
        f"- **Warmup (indikator saja):** {_fmt_utc_ms(ev['train']['start_ms'])} → {_fmt_utc_ms(ev['train']['end_ms'] + _FOUR_HOUR_MS)} UTC ({ev['train']['bars']} bar 4j)",
        f"- **Validasi (saldo reset):** {_fmt_utc_ms(val['start_ms'])} → {_fmt_utc_ms(val['end_ms'] + _FOUR_HOUR_MS)} UTC ({val['bars']} bar 4j)",
        f"- **Uji Akhir OOS (saldo reset):** {_fmt_utc_ms(test['start_ms'])} → {_fmt_utc_ms(test['end_ms'] + _FOUR_HOUR_MS)} UTC ({test['bars']} bar 4j)",
        "",
        "Protokol biaya: saldo awal USD 10.000, leverage maks. 3×, taker 5 bps, slippage 5 bps, stres 2× (10 bps/10 bps), funding historis per jam.",
        "",
        "## Hasil utama",
        "",
        "| Hipotesis (4j) | Validasi | Trx | Uji Akhir | Trx | Biaya 2× | Beli & Tahan | PF | DD Maks. | Gerbang |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for h in report["hypotheses"]:
        pf_text = f"{h['oos_profit_factor']:.2f}" if h["oos_profit_factor"] is not None else "—"
        gate_text = "LULUS" if h["gate_passed"] else f"GAGAL ({', '.join(h['gate_failed_checks'])})"
        lines.append(
            f"| `{h['hypothesis']}` | {h['validation_return_pct']:+.2f}% | {h['validation_trades']} "
            f"| {h['oos_return_pct']:+.2f}% | {h['oos_trades']} | {h['stress_return_pct']:+.2f}% "
            f"| {h['oos_buy_and_hold_pct']:+.2f}% | {pf_text} | {h['oos_max_drawdown_pct']:.2f}% | {gate_text} |"
        )
    lines.extend(
        [
            "",
            "## Rincian arah & biaya (Uji Akhir OOS)",
            "",
            "| Hipotesis (4j) | LONG (trx / USD) | SHORT (trx / USD) | Win rate | Biaya USD | Funding USD | Expectancy USD |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for h in report["hypotheses"]:
        lines.append(
            f"| `{h['hypothesis']}` | {h['oos_long_trades']} / {h['oos_long_net_usd']:+.2f} "
            f"| {h['oos_short_trades']} / {h['oos_short_net_usd']:+.2f} "
            f"| {h['oos_win_rate_pct']:.1f}% | {h['oos_fees_usd']:.2f} "
            f"| {h['oos_funding_usd']:+.2f} | {h['oos_expectancy_usd']:+.2f} |"
        )
    lines.extend(
        [
            "",
            f"**Ringkasan gerbang M10-4:** **{report['passed_count']}/{report['total_hypotheses']}** hipotesis lulus keenam kriteria.",
            "Simulasi saja (`PAPER ONLY`, `NO_AUTO_PROMOTION=True`, `worker_activation_allowed=False`, anggaran USD 0).",
        ]
    )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _write_outputs(out_json: Path, out_md: Path, payload: Row, markdown: str) -> None:
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    out_md.write_text(markdown, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_freeze = sub.add_parser("freeze-4h", help="Freeze real Hyperliquid 4h + hourly funding bundle")
    p_freeze.add_argument("--symbols", default="BTC,ETH,SOL")
    p_freeze.add_argument("--start-utc", required=True)
    p_freeze.add_argument("--end-utc", required=True)
    p_freeze.add_argument("--train-ratio", type=float, default=0.4)
    p_freeze.add_argument("--val-ratio", type=float, default=0.3)
    p_freeze.add_argument("--out-dir", type=Path, default=Path("runtime/m10_datasets"))
    p_freeze.add_argument("--manifest-copy", type=Path, default=None)

    p_s1 = sub.add_parser("run-study1", help="Run Study 1 (BTC 1h directional study)")
    p_s1.add_argument("--dataset-u1", type=Path, required=True)
    p_s1.add_argument("--u1-eval-start-utc", required=True)
    p_s1.add_argument("--u1-eval-end-utc", default=None)
    p_s1.add_argument("--dataset-u2", type=Path, required=True)
    p_s1.add_argument("--u2-eval-start-utc", required=True)
    p_s1.add_argument("--u2-eval-end-utc", default=None)
    p_s1.add_argument("--out-json", type=Path, required=True)
    p_s1.add_argument("--out-md", type=Path, required=True)

    p_s2 = sub.add_parser("run-study2", help="Run Study 2 (4h structural hypotheses on 550d dataset)")
    p_s2.add_argument("--dataset", type=Path, required=True)
    p_s2.add_argument("--out-json", type=Path, required=True)
    p_s2.add_argument("--out-md", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "freeze-4h":
        symbols = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip())
        start_ms = _parse_utc_ms(args.start_utc)
        end_ms = _parse_utc_ms(args.end_utc)
        funding_end_ms = end_ms + _FOUR_HOUR_MS - 1
        raw_dataset: dict[str, dict[str, Any]] = {}
        with httpx.Client(timeout=20.0) as client:
            for idx, sym in enumerate(symbols):
                if idx > 0:
                    time.sleep(0.25)
                candles_4h = fetch_historical_candles(
                    sym,
                    "4h",
                    start_time_ms=start_ms,
                    end_time_ms=end_ms,
                    client=client,
                )
                funding = fetch_historical_funding(
                    sym,
                    start_time_ms=start_ms,
                    end_time_ms=funding_end_ms,
                    client=client,
                )
                raw_dataset[sym] = {"candles": {"4h": candles_4h}, "funding": funding}
        manifest, bundle = build_versioned_dataset(
            raw_dataset,
            symbols=symbols,
            timeframes=("4h",),
            train_ratio=args.train_ratio,
            val_ratio=args.val_ratio,
            source="hyperliquid_closed_4h",
            created_at_utc=datetime.fromtimestamp(end_ms / 1000.0, timezone.utc),
        )
        manifest_path, bundle_path = save_versioned_dataset(args.out_dir, manifest, bundle)
        if args.manifest_copy is not None:
            args.manifest_copy.parent.mkdir(parents=True, exist_ok=True)
            args.manifest_copy.write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")
        print(
            f"M10_4_FREEZE_4H_OK id={manifest['dataset_id']} hash={manifest['dataset_hash']} "
            f"complete={manifest['complete']} bundle={bundle_path}"
        )
        return 0

    if args.cmd == "run-study1":
        m1, d1 = load_and_verify_versioned_dataset(args.dataset_u1)
        m2, d2 = load_and_verify_versioned_dataset(args.dataset_u2)
        report = run_study1_directional(
            [
                (
                    "U1",
                    m1,
                    d1,
                    _parse_utc_ms(args.u1_eval_start_utc),
                    _parse_utc_ms(args.u1_eval_end_utc) if args.u1_eval_end_utc else None,
                ),
                (
                    "U2",
                    m2,
                    d2,
                    _parse_utc_ms(args.u2_eval_start_utc),
                    _parse_utc_ms(args.u2_eval_end_utc) if args.u2_eval_end_utc else None,
                ),
            ]
        )
        _write_outputs(args.out_json, args.out_md, report, render_study1_markdown(report))
        print(
            f"M10_4_STUDY1_OK pooled_trades={report['pooled']['trades']} "
            f"verdict={report['pooled']['trending_verdict']['verdict']}"
        )
        return 0

    if args.cmd == "run-study2":
        manifest, dataset = load_and_verify_versioned_dataset(args.dataset)
        report = run_study2_4h(dataset, manifest)
        _write_outputs(args.out_json, args.out_md, report, render_study2_markdown(report))
        print(
            f"M10_4_STUDY2_OK dataset={report['dataset_id']} "
            f"passed={report['passed_count']}/{report['total_hypotheses']}"
        )
        return 0

    parser.error(f"Unknown command: {args.cmd}")
    return 2


__all__ = [
    "BUDGET_APPROVED_USD",
    "M10_EXPERIMENT_ONLY",
    "NO_AUTO_PROMOTION",
    "PAPER_ONLY",
    "STUDY1_SCHEMA",
    "STUDY2_HYPOTHESES",
    "STUDY2_SCHEMA",
    "WORKER_ACTIVATION_ALLOWED",
    "evaluate_directional_window",
    "evaluate_m104_gate",
    "main",
    "render_study1_markdown",
    "render_study2_markdown",
    "run_study1_directional",
    "run_study2_4h",
]


if __name__ == "__main__":
    raise SystemExit(main())
