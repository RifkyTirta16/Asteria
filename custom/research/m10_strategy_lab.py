"""Pre-registered M10 structural 4h hypothesis lab (paper-only, $0, zero auto-promotion).

Evaluates three structurally distinct hypotheses strictly separated from workers
under the exact `m10_baseline_v2` protocol (`_PROTOCOL`, `_checked_windows`, and
`evaluate_candidate_vs_baseline`) with zero lookahead and 2x cost stress testing.
"""

from __future__ import annotations

import argparse
import bisect
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Literal, Sequence

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.research.m10_benchmark import (
    _HOUR_MS,
    _PROTOCOL,
    _checked_windows,
    evaluate_candidate_vs_baseline,
)
from custom.research.m10_dataset import load_and_verify_versioned_dataset

M10_EXPERIMENT_ONLY = True
NO_AUTO_PROMOTION = True
PAPER_ONLY = True
LAB_SCHEMA_VERSION = "m10_hypothesis_lab_v1"

HypothesisName = Literal[
    "donchian_4h_trend",
    "funding_carry_trend_4h",
    "rel_strength_rotation_4h",
]
DEFAULT_HYPOTHESES: tuple[HypothesisName, ...] = (
    "donchian_4h_trend",
    "funding_carry_trend_4h",
    "rel_strength_rotation_4h",
)

_FOUR_HOUR_MS = TIMEFRAME_INTERVAL_MS["4h"]
_RISK_PER_TRADE_PCT = 0.015
_MIN_ATR_PCT = 0.006


@dataclass
class _Position:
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


@dataclass(frozen=True)
class _Bar4hState:
    close: float
    ema20: float
    ema50: float
    atr14: float
    atr_pct: float
    prior_20_high: float
    prior_20_low: float
    prior_10_high: float
    prior_10_low: float
    score_18: float


def _ema_series(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    out = [values[0]]
    for val in values[1:]:
        out.append(alpha * val + (1.0 - alpha) * out[-1])
    return out


def _atr_series(candles: list[Candle], period: int = 14) -> list[float]:
    if not candles:
        return []
    trs: list[float] = [candles[0].high - candles[0].low]
    for idx in range(1, len(candles)):
        prev_close = candles[idx - 1].close
        c = candles[idx]
        trs.append(max(c.high - c.low, abs(c.high - prev_close), abs(c.low - prev_close)))
    out: list[float] = []
    running = trs[0]
    for idx, tr in enumerate(trs):
        if idx == 0:
            running = tr
        elif idx < period:
            running = ((running * idx) + tr) / (idx + 1)
        else:
            running = ((running * (period - 1)) + tr) / period
        out.append(running)
    return out


def _build_causal_4h_states(candles: list[Candle]) -> dict[int, _Bar4hState]:
    """Map each closed 4h bar's close timestamp (ms) to strictly causal indicator state."""
    closes = [c.close for c in candles]
    ema20 = _ema_series(closes, 20)
    ema50 = _ema_series(closes, 50)
    atr14 = _atr_series(candles, 14)
    states: dict[int, _Bar4hState] = {}
    for idx, bar in enumerate(candles):
        if idx < 20:
            continue
        prior20 = candles[idx - 20 : idx]
        prior10 = candles[idx - 10 : idx]
        atr_val = max(atr14[idx], 1e-9)
        atr_pct = atr_val / max(bar.close, 1e-9)
        base_18 = candles[idx - 18].close
        score_18 = ((bar.close / base_18) - 1.0) / max(atr_pct, 0.005)
        close_ts = bar.timestamp_ms + _FOUR_HOUR_MS
        states[close_ts] = _Bar4hState(
            close=bar.close,
            ema20=ema20[idx],
            ema50=ema50[idx],
            atr14=atr_val,
            atr_pct=atr_pct,
            prior_20_high=max(b.high for b in prior20),
            prior_20_low=min(b.low for b in prior20),
            prior_10_high=max(b.high for b in prior10),
            prior_10_low=min(b.low for b in prior10),
            score_18=score_18,
        )
    return states


def _compute_buy_and_hold_pct(
    candles_1h: dict[str, list[Candle]],
    symbols: list[str],
    first_idx: int,
    last_idx: int,
) -> float:
    rets: list[float] = []
    for sym in symbols:
        bars = candles_1h[sym]
        start_p = bars[first_idx].open
        end_p = bars[last_idx].close
        if start_p > 0:
            rets.append(((end_p / start_p) - 1.0) * 100.0)
    return sum(rets) / len(rets) if rets else 0.0


def _simulate_4h_hypothesis(
    dataset: dict[str, dict[str, Any]],
    symbols: list[str],
    hypothesis: HypothesisName,
    first_idx: int,
    end_ms: int,
    *,
    multiplier: int = 1,
) -> dict[str, Any]:
    """Run one zero-lookahead 1h-mark / 4h-signal simulation on a single window."""
    stop_ms = end_ms + _HOUR_MS
    slip = (_PROTOCOL["slippage_bps"] * multiplier) / 10_000.0
    fee = (_PROTOCOL["taker_fee_bps"] * multiplier) / 10_000.0
    leverage = float(_PROTOCOL["requested_leverage"])
    initial_balance = float(_PROTOCOL["initial_balance_usd"])

    candles_1h: dict[str, list[Candle]] = {}
    states_4h: dict[str, dict[int, _Bar4hState]] = {}
    funding_ts: dict[str, list[int]] = {}
    funding_rates: dict[str, list[float]] = {}

    for sym in symbols:
        raw = dataset[sym]
        c1 = [c for c in raw["candles"]["1h"] if c.timestamp_ms + _HOUR_MS <= stop_ms]
        c4 = [c for c in raw["candles"]["4h"] if c.timestamp_ms + _FOUR_HOUR_MS <= stop_ms]
        candles_1h[sym] = c1
        states_4h[sym] = _build_causal_4h_states(c4)
        f_pts: list[FundingHistoryPoint] = sorted(
            (f for f in raw["funding"] if f.timestamp_ms < stop_ms),
            key=lambda p: p.timestamp_ms,
        )
        funding_ts[sym] = [p.timestamp_ms for p in f_pts]
        funding_rates[sym] = [float(p.funding_rate_hourly) for p in f_pts]

    timeline = [c.timestamp_ms for c in candles_1h[symbols[0]]]
    last_idx = len(timeline) - 1
    if last_idx < first_idx:
        raise ValueError("Simulation window has zero bars")

    balance = initial_balance
    positions: dict[str, _Position] = {}
    trade_pnls: list[float] = []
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

    def _bar_funding(sym: str, bar_open_ms: int) -> float:
        ts_list = funding_ts[sym]
        idx = bisect.bisect_left(ts_list, bar_open_ms)
        if idx < len(ts_list) and (ts_list[idx] // _HOUR_MS) * _HOUR_MS == bar_open_ms:
            return funding_rates[sym][idx]
        return 0.0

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
        trade_pnls.append(net_trade_pnl)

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
        qty_by_risk = risk_usd / stop_dist
        qty_by_lev = max_notional / exec_entry
        qty = min(qty_by_risk, qty_by_lev)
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
        positions[sym] = _Position(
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
        bar_close_ms = bar_open_ms + _HOUR_MS

        # 1. Conservative intra-bar exit precedence: LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT
        for sym in list(positions.keys()):
            pos = positions[sym]
            bar = candles_1h[sym][i]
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

        # 2. Accrue real hourly funding on remaining open positions
        for sym, pos in positions.items():
            rate = _bar_funding(sym, bar_open_ms)
            notional = pos.qty * candles_1h[sym][i].close
            delta = -notional * rate if pos.side == "long" else notional * rate
            pos.funding_usd += delta
            balance += delta
            total_funding += delta

        # 3. Evaluate hypothesis signals strictly on closed 4h boundaries (skip final bar)
        if i < last_idx and bar_close_ms % _FOUR_HOUR_MS == 0:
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

                # Exit positions whose rank or trend invalidated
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

        # 4. Close remaining positions at end of evaluation window
        if i == last_idx:
            for sym in list(positions.keys()):
                _close_pos(sym, candles_1h[sym][i].close)

        # 5. Update mark-to-market equity and drawdown
        unrealized = 0.0
        for sym, pos in positions.items():
            mark = candles_1h[sym][i].close
            unrealized += (mark - pos.entry_price) * pos.qty if pos.side == "long" else (pos.entry_price - mark) * pos.qty
        equity = max(0.0, balance + unrealized)
        if equity > peak_equity:
            peak_equity = equity
        if peak_equity > 0:
            dd = ((peak_equity - equity) / peak_equity) * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

    total_trades = len(trade_pnls)
    wins = sum(1 for p in trade_pnls if p > 0.0)
    gross_win = sum(p for p in trade_pnls if p > 0.0)
    gross_loss = abs(sum(p for p in trade_pnls if p < 0.0))
    profit_factor: float | None = None
    if gross_loss > 0.0:
        profit_factor = round(gross_win / gross_loss, 4)
    elif gross_win > 0.0:
        profit_factor = 99.0

    net_return_pct = ((balance - initial_balance) / initial_balance) * 100.0
    bh_pct = _compute_buy_and_hold_pct(candles_1h, symbols, first_idx, last_idx)
    win_rate = (wins / total_trades) * 100.0 if total_trades else 0.0
    expectancy = (sum(trade_pnls) / total_trades) if total_trades else 0.0

    return {
        "bars_evaluated": (last_idx - first_idx) + 1,
        "net_return_pct": round(net_return_pct, 4),
        "buy_and_hold_return_pct": round(bh_pct, 4),
        "max_drawdown_pct": round(max_dd_pct, 4),
        "total_trades": total_trades,
        "win_rate_pct": round(win_rate, 2),
        "profit_factor": profit_factor,
        "total_fees_usd": round(total_fees, 4),
        "total_funding_usd": round(total_funding, 4),
        "expectancy_usd": round(expectancy, 4),
    }


def run_hypothesis_suite(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    baseline_scorecard: dict[str, Any],
    *,
    hypotheses: Sequence[HypothesisName] = DEFAULT_HYPOTHESES,
) -> dict[str, Any]:
    """Evaluate all pre-registered 4h hypotheses against a verified m10_baseline_v2 scorecard."""
    val_start, test_start = _checked_windows(dataset, manifest, train_ratio=None)
    if baseline_scorecard.get("dataset_hash") != manifest.get("dataset_hash"):
        raise ValueError("Baseline scorecard dataset_hash does not match dataset bundle")

    symbols = list(manifest["symbols"])
    val = manifest["splits"]["val"]
    test = manifest["splits"]["test"]
    evaluation = baseline_scorecard["evaluation"]
    results: list[dict[str, Any]] = []

    for name in hypotheses:
        val_res = _simulate_4h_hypothesis(dataset, symbols, name, val_start, val["end_ms"], multiplier=1)
        oos_res = _simulate_4h_hypothesis(dataset, symbols, name, test_start, test["end_ms"], multiplier=1)
        stress_res = _simulate_4h_hypothesis(
            dataset,
            symbols,
            name,
            test_start,
            test["end_ms"],
            multiplier=int(_PROTOCOL["stress_multiplier"]),
        )
        candidate_payload = {
            "dataset_hash": manifest["dataset_hash"],
            "evaluation": evaluation,
            "oos_return_pct": oos_res["net_return_pct"],
            "oos_trades": oos_res["total_trades"],
            "oos_max_drawdown_pct": oos_res["max_drawdown_pct"],
        }
        gate = evaluate_candidate_vs_baseline(candidate_payload, baseline_scorecard)
        results.append(
            {
                "hypothesis": name,
                "validation_return_pct": val_res["net_return_pct"],
                "validation_trades": val_res["total_trades"],
                "oos_return_pct": oos_res["net_return_pct"],
                "oos_buy_and_hold_pct": oos_res["buy_and_hold_return_pct"],
                "oos_max_drawdown_pct": oos_res["max_drawdown_pct"],
                "oos_trades": oos_res["total_trades"],
                "oos_win_rate_pct": oos_res["win_rate_pct"],
                "oos_profit_factor": oos_res["profit_factor"],
                "oos_fees_usd": oos_res["total_fees_usd"],
                "oos_funding_usd": oos_res["total_funding_usd"],
                "oos_expectancy_usd": oos_res["expectancy_usd"],
                "stress_return_pct": stress_res["net_return_pct"],
                "stress_trades": stress_res["total_trades"],
                "gate_passed": gate["passed"],
                "gate_failed_checks": gate["failed_checks"],
            }
        )

    best = max(results, key=lambda r: r["oos_return_pct"]) if results else None
    return {
        "schema_version": LAB_SCHEMA_VERSION,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "symbols": symbols,
        "evaluation": evaluation,
        "baseline_best_oos_profile": baseline_scorecard.get("best_oos_profile"),
        "baseline_best_oos_return_pct": baseline_scorecard.get("best_oos_return_pct"),
        "hypotheses": results,
        "best_hypothesis": best["hypothesis"] if best else None,
        "best_hypothesis_oos_return_pct": best["oos_return_pct"] if best else None,
        "paper_only": PAPER_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
        "worker_activation_allowed": False,
        "budget_approved_usd": 0.0,
    }


def render_hypothesis_markdown(report: dict[str, Any]) -> str:
    """Render a candid Bahasa Indonesia Markdown summary of M10 4h hypotheses."""
    evaluation = report["evaluation"]

    def _utc(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")

    val_s = evaluation["validation"]
    test_s = evaluation["test"]
    lines = [
        "# Hasil Eksperimen Hipotesis Struktural 4H · M10",
        "",
        f"- **Dataset**: `{report['dataset_id']}` ({', '.join(report['symbols'])})",
        f"- **SHA-256**: `{report['dataset_hash']}`",
        f"- **Validasi**: `{_utc(val_s['start_ms'])}` → `{_utc(val_s['end_ms'] + _HOUR_MS)}` UTC ({val_s['bars']} bar 1h)",
        f"- **Uji akhir**: `{_utc(test_s['start_ms'])}` → `{_utc(test_s['end_ms'] + _HOUR_MS)}` UTC ({test_s['bars']} bar 1h)",
        f"- **Pembanding baseline terbaik (1h)**: `{report['baseline_best_oos_profile']}` ({report['baseline_best_oos_return_pct']:+.2f}%)",
        "- **Anggaran**: **$0** · **`NO_AUTO_PROMOTION = True`** · **Paper-Only**",
        "",
        "| Hipotesis (4h) | Validasi | Trx | Uji akhir | Trx | Biaya ganda | Max DD | Win Rate | PF | Gerbang |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in report["hypotheses"]:
        pf = f"{row['oos_profit_factor']:.2f}" if row["oos_profit_factor"] is not None else "—"
        gate_label = "LULUS" if row["gate_passed"] else f"GAGAL ({', '.join(row['gate_failed_checks'])})"
        lines.append(
            f"| `{row['hypothesis']}` | {row['validation_return_pct']:+.2f}% | {row['validation_trades']} | "
            f"{row['oos_return_pct']:+.2f}% | {row['oos_trades']} | {row['stress_return_pct']:+.2f}% | "
            f"{row['oos_max_drawdown_pct']:.2f}% | {row['oos_win_rate_pct']:.1f}% | {pf} | {gate_label} |"
        )
    lines.extend(
        [
            "",
            "## Catatan Kejujuran Riset",
            "",
            "- Semua aturan dan parameter dibekukan sebelum dijalankan pada data nyata (tanpa *tuning* pasca-uji).",
            "- Worker produksi/paper tidak diubah. Bahkan bila ada kandidat lolos gerbang, aktivasi memerlukan tinjauan pemilik dan bukti lintas beberapa periode baru.",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--baseline-json", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, required=True)
    parser.add_argument("--out-md", type=Path, required=True)
    args = parser.parse_args(argv)

    manifest, dataset = load_and_verify_versioned_dataset(args.dataset)
    baseline_scorecard = json.loads(args.baseline_json.read_text(encoding="utf-8"))
    report = run_hypothesis_suite(dataset, manifest, baseline_scorecard)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    args.out_md.write_text(render_hypothesis_markdown(report), encoding="utf-8")
    print(
        f"M10_HYPOTHESIS_OK: dataset={report['dataset_id']} "
        f"best={report['best_hypothesis']} ({report['best_hypothesis_oos_return_pct']}%)"
    )
    return 0


__all__ = [
    "DEFAULT_HYPOTHESES",
    "LAB_SCHEMA_VERSION",
    "M10_EXPERIMENT_ONLY",
    "NO_AUTO_PROMOTION",
    "PAPER_ONLY",
    "main",
    "render_hypothesis_markdown",
    "run_hypothesis_suite",
]

if __name__ == "__main__":
    raise SystemExit(main())
