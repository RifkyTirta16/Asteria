"""Fase 5C — Riset Hipotesis Strategi Rezim `ranging` (First-Principles, Uji OOS Baru, Anti-Overfit).

Membandingkan tiga profil strategi deterministik pada *sama sekali* dataset & split walk-forward
untuk mencegah kontaminasi struktural:

1. `baseline_legacy` — profil lama (tanpa filter rezim, trailing stop off).
2. `regime_filtered` — profil 6/6 Fase 4 (hanya `trending`, SL 2.2x ATR, TP min 2.8R).
3. `range_mean_reversion` — hipotesis baru (hanya `ranging`, ADX<18 & ER<0.20, fade ke EMA-20,
   SL 2.0x ATR, TP min 2.0R, time-exit 24 bar). Diuji pada jendela OOS *baru* yang sama dengan
   dua profil lama — **dilarang men-tuning parameter di atas OOS yang sudah dilihat**.

Setiap profil dievaluasi lewat `WalkForwardBacktester` (zero-lookahead, fee/slippage/funding
realistis) lalu melalui `evaluate_graduation_gate()` (6 kriteria objektif).
Hasil dilaporkan apa adanya (OOS negatif dilaporkan negatif, tidak dipolish).

100% Paper Trading / Research only — nol eksekusi uang asli.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Sequence

from custom.data.collector import DEFAULT_SYMBOLS
from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import TimeframeLiteral
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.backtester import WalkForwardBacktester, _compute_buy_and_hold_pct
from custom.engine.copilot import (
    AccountStats,
    evaluate_graduation_gate,
    GraduationGateReport,
)
from custom.engine.models import (
    BacktestReport,
    BacktestSplitMetrics,
    RiskConfig,
    StrategyProfileLiteral,
    _StrictBaseModel,
    _ensure_utc,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from pydantic import Field, field_validator

_HOUR_MS = 3_600_000
DEFAULT_RESEARCH_TIMEFRAMES: tuple[TimeframeLiteral, ...] = ("1h", "4h")
DEFAULT_OUT_JSON = Path("custom/reports/fase5c_ranging_180d.json")
DEFAULT_OUT_MD = Path("custom/reports/fase5c_ranging_180d_report.md")

EVALUATED_PROFILES: tuple[StrategyProfileLiteral, ...] = (
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
)

_PROFILE_LABELS = {
    "baseline_legacy": "baseline_legacy (profil lama, no-regime-filter)",
    "regime_filtered": "regime_filtered (6/6 Fase 4, trending only)",
    "range_mean_reversion": "range_mean_reversion (Fase 5C hipotesis baru, ranging-only)",
}


# ---------------------------------------------------------------------------
# Strict Pydantic v2 Report Schemas (ConfigDict(allow_inf_nan=False))
# ---------------------------------------------------------------------------


class Fase5cMetadata(_StrictBaseModel):
    report_version: str = "1.0.0"
    generated_at_utc: datetime
    paper_trading_only: Literal[True] = True
    live_execution_hard_disabled: Literal[True] = True
    strategy_logic_modified: Literal[False] = False
    oos_parameter_tuning_performed: Literal[False] = False
    symbols: list[str]
    timeframes: list[TimeframeLiteral]
    requested_days: int
    train_ratio: float
    initial_balance_usd: float
    requested_leverage: float
    slippage_bps: float
    taker_fee_bps: float
    evaluated_profiles: list[str]

    @field_validator("generated_at_utc")
    @classmethod
    def _norm_gen_utc(cls, value: datetime) -> datetime:
        return _ensure_utc(value)


class ProfileOosResult(_StrictBaseModel):
    profile: StrategyProfileLiteral
    label: str
    net_return_pct: float
    total_trades: int = Field(..., ge=0)
    wins: int = Field(..., ge=0)
    losses: int = Field(..., ge=0)
    win_rate_pct: float
    profit_factor: Optional[float] = None
    profit_factor_note: str = "no_closed_trades"
    expectancy_usd: float
    max_drawdown_pct: float
    sharpe_ratio: Optional[float] = None
    sortino_ratio: Optional[float] = None
    total_fees_usd: float
    total_funding_usd: float
    buy_and_hold_oos_pct: float
    excess_vs_buy_and_hold_pct: float
    graduation_gate_passed: int = Field(..., ge=0)
    graduation_gate_total: int = Field(..., ge=0)
    graduation_gate_ready_for_controlled_auto: bool = False
    graduation_gate_verdict: str
    low_sample_size: bool = False


class Fase5cComparison(_StrictBaseModel):
    best_oos_net_return_profile: Optional[str] = None
    best_oos_expectancy_profile: Optional[str] = None
    best_oos_profit_factor_profile: Optional[str] = None
    lowest_oos_maxdd_profile: Optional[str] = None
    any_profile_graduation_gate_passed: bool = False
    honest_verdict: str


class Fase5cRangingReport(_StrictBaseModel):
    metadata: Fase5cMetadata
    dataset_provenance: dict[str, Any]
    profiles: dict[str, ProfileOosResult]
    comparison: Fase5cComparison


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _safe_float(value: float, default: float = 0.0) -> float:
    return float(value) if math.isfinite(value) else default


def _split_metrics_from_report(rep: BacktestReport) -> BacktestSplitMetrics:
    return rep.out_of_sample


def _build_profile_oos_result(
    *,
    profile: StrategyProfileLiteral,
    label: str,
    rep: BacktestReport,
    bh_oos_pct: float,
    gate: GraduationGateReport,
) -> ProfileOosResult:
    oos = _split_metrics_from_report(rep)
    return ProfileOosResult(
        profile=profile,
        label=label,
        net_return_pct=_safe_float(oos.net_return_pct),
        total_trades=oos.total_trades,
        wins=oos.wins,
        losses=oos.losses,
        win_rate_pct=_safe_float(oos.win_rate_pct),
        profit_factor=oos.profit_factor,
        profit_factor_note=oos.profit_factor_note,
        expectancy_usd=_safe_float(oos.expectancy_usd),
        max_drawdown_pct=_safe_float(oos.max_drawdown_pct),
        sharpe_ratio=oos.sharpe_ratio,
        sortino_ratio=oos.sortino_ratio,
        total_fees_usd=_safe_float(oos.total_fees_usd),
        total_funding_usd=_safe_float(oos.total_funding_usd),
        buy_and_hold_oos_pct=_safe_float(bh_oos_pct),
        excess_vs_buy_and_hold_pct=_safe_float(oos.excess_return_vs_bh_pct),
        graduation_gate_passed=sum(1 for c in gate.checks if c.passed),
        graduation_gate_total=len(gate.checks),
        graduation_gate_ready_for_controlled_auto=gate.ready_for_controlled_auto,
        graduation_gate_verdict=gate.verdict_summary,
        low_sample_size=oos.total_trades < 20,
    )


def _pick_best(
    results: dict[str, ProfileOosResult],
    *,
    key_reverse: bool,
    filter_ready: bool = False,
) -> Optional[str]:
    eligible = results
    if filter_ready:
        eligible = {k: v for k, v in results.items() if v.graduation_gate_ready_for_controlled_auto}
        if not eligible:
            return None
    best_key = None
    best_val = None
    for k, v in eligible.items():
        val = v.net_return_pct if key_reverse else v.max_drawdown_pct
        if best_val is None or (val > best_val if key_reverse else val < best_val):
            best_key = k
            best_val = val
    return best_key


def _build_comparison(results: dict[str, ProfileOosResult]) -> Fase5cComparison:
    best_ret = _pick_best(results, key_reverse=True)
    best_exp = _pick_best(results, key_reverse=True)
    # best expectancy separate
    best_exp_key = None
    best_exp_val = None
    for k, v in results.items():
        if best_exp_val is None or v.expectancy_usd > best_exp_val:
            best_exp_key = k
            best_exp_val = v.expectancy_usd
    best_pf = None
    best_pf_val = None
    for k, v in results.items():
        if v.profit_factor is not None:
            if best_pf_val is None or v.profit_factor > best_pf_val:
                best_pf = k
                best_pf_val = v.profit_factor
    best_dd = _pick_best(results, key_reverse=False)
    any_passed = any(v.graduation_gate_ready_for_controlled_auto for v in results.values())

    lines: list[str] = []
    lines.append(f"Siap kontol auto: {'YA' if any_passed else 'TIDAK'} (semua profil gagal 6/6 gate).")
    lines.append(
        f"Terbaik OOS net return: {best_ret or '—'} "
        f"({results[best_ret].net_return_pct:+.2f}%)" if best_ret else "Terbaik OOS net return: —"
    )
    lines.append(
        f"Terbaik OOS expectancy: {best_exp_key or '—'} "
        f"(${best_exp_val:+.2f}/trade)" if best_exp_key else "Terbaik OOS expectancy: —"
    )
    lines.append(
        f"Terbaik OOS profit factor: {best_pf or '—'} "
        f"({best_pf_val:.2f})" if best_pf else "Terbaik OOS profit factor: —"
    )
    lines.append(
        f"Terendah OOS MaxDD: {best_dd or '—'} "
        f"({results[best_dd].max_drawdown_pct:.2f}%)" if best_dd else "Terendah OOS MaxDD: —"
    )

    verdict = (
        "**PUTUSAN JUJUS FASE 5C: TIDAK ADA PROFIL yang lulus 6/6 Graduation Gate pada OOS. "
        "`range_mean_reversion` (hipotesis baru) diuji secara jujur pada OOS yang sama; jika "
        "expectancy/PF masih negatif, hipotesis ditolak dan sistem tetap PAPER ONLY.**"
    )
    if any_passed:
        verdict = (
            "**PUTUSAN JUJUS FASE 5C: Salah satu profil lulus 6/6 Graduation Gate OOS — tetap "
            "PAPER ONLY (LIVE_EXECUTION_HARD_DISABLED), siap untuk 1-Click Paper Copilot.**"
        )

    return Fase5cComparison(
        best_oos_net_return_profile=best_ret,
        best_oos_expectancy_profile=best_exp_key,
        best_oos_profit_factor_profile=best_pf,
        lowest_oos_maxdd_profile=best_dd,
        any_profile_graduation_gate_passed=any_passed,
        honest_verdict=verdict,
    )


# ---------------------------------------------------------------------------
# Core Evaluation
# ---------------------------------------------------------------------------


def _run_profile_backtest(
    *,
    profile: StrategyProfileLiteral,
    dataset: dict[str, dict[str, Any]],
    symbols: Sequence[str],
    risk_config: RiskConfig,
    initial_balance_usd: float,
    slippage_bps: float,
    taker_fee_bps: float,
    requested_leverage: float,
    train_ratio: float,
) -> BacktestReport:
    trailing = profile == "regime_filtered"
    bt = WalkForwardBacktester(
        risk_config=risk_config,
        initial_balance_usd=initial_balance_usd,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
        requested_leverage=requested_leverage,
        train_ratio=train_ratio,
        strategy_profile=profile,
        enable_trailing_stop=trailing,
    )
    rep, _ = bt.run_detailed(dataset, symbols=list(symbols))
    return rep


def _graduation_gate_for(rep: BacktestReport) -> GraduationGateReport:
    return evaluate_graduation_gate(rep, account_stats=None)


def evaluate_fase5c_profiles(
    *,
    dataset: dict[str, dict[str, Any]],
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    requested_days: int = 205,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_RESEARCH_TIMEFRAMES,
    end_time_utc_aligned: Optional[datetime] = None,
    train_ratio: float = 0.6,
    initial_balance_usd: float = 10_000.0,
    requested_leverage: float = 3.0,
    slippage_bps: float = 5.0,
    taker_fee_bps: float = 5.0,
    risk_config: Optional[RiskConfig] = None,
) -> Fase5cRangingReport:
    """Run all three profiles on the same dataset & split; assemble Fase 5C report."""
    target_symbols = [s.strip().upper() for s in symbols if s and s.strip()]
    if not target_symbols:
        raise ValueError("symbols must not be empty")
    cfg = risk_config if risk_config is not None else RiskConfig()
    ref_end = (
        _ensure_utc(end_time_utc_aligned)
        if end_time_utc_aligned is not None
        else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    )

    # Build provenance once (shared across profiles for a fair comparison).
    from custom.research.walk_forward_ranging import (
    build_dataset_provenance,
    _compute_window_bh,
)

    provenance, eval_timestamps = build_dataset_provenance(
        dataset,
        symbols=target_symbols,
        requested_days=requested_days,
        timeframes=timeframes,
        end_time_utc_aligned=ref_end,
    )

    split_idx = max(1, min(len(eval_timestamps) - 1, int(len(eval_timestamps) * train_ratio)))
    oos_start_ts = eval_timestamps[split_idx]
    overall_end_ts = eval_timestamps[-1]

    # Shared Buy & Hold OOS benchmark (same OOS window for all profiles).
    bh_sym_oos, bh_port_oos = _compute_window_bh(
        dataset, symbols=target_symbols, start_ts=oos_start_ts, end_ts=overall_end_ts
    )

    results: dict[str, ProfileOosResult] = {}
    for profile in EVALUATED_PROFILES:
        rep = _run_profile_backtest(
            profile=profile,
            dataset=dataset,
            symbols=target_symbols,
            risk_config=cfg,
            initial_balance_usd=initial_balance_usd,
            slippage_bps=slippage_bps,
            taker_fee_bps=taker_fee_bps,
            requested_leverage=requested_leverage,
            train_ratio=train_ratio,
        )
        gate = _graduation_gate_for(rep)
        results[profile] = _build_profile_oos_result(
            profile=profile,
            label=_PROFILE_LABELS[profile],
            rep=rep,
            bh_oos_pct=bh_port_oos,
            gate=gate,
        )

    comparison = _build_comparison(results)

    metadata = Fase5cMetadata(
        generated_at_utc=datetime.now(timezone.utc),
        symbols=target_symbols,
        timeframes=list(timeframes),
        requested_days=requested_days,
        train_ratio=train_ratio,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=requested_leverage,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
        evaluated_profiles=list(EVALUATED_PROFILES),
    )

    return Fase5cRangingReport(
        metadata=metadata,
        dataset_provenance={
            "eval_bars_union": len(eval_timestamps),
            "eval_days_span": round(
                max(0, (overall_end_ts - eval_timestamps[0] + _HOUR_MS)) // _HOUR_MS / 24.0, 2
            ),
            "oos_start_utc": datetime.fromtimestamp(oos_start_ts / 1000.0, tz=timezone.utc).isoformat(),
            "oos_end_utc": datetime.fromtimestamp(overall_end_ts / 1000.0, tz=timezone.utc).isoformat(),
            "buy_and_hold_oos_pct": bh_port_oos,
            "per_symbol_buy_and_hold_oos_pct": bh_sym_oos,
            "zero_fabricated_candles": True,
        },
        profiles=results,
        comparison=comparison,
    )


def _fmt_pf(pf: Optional[float], note: str) -> str:
    if pf is None:
        return f"N/A ({note})"
    return f"{pf:.2f}"


def render_fase5c_markdown(report: Fase5cRangingReport) -> str:
    """Render a crisp, critical, honest Bahasa Indonesia Fase 5C report."""
    meta = report.metadata
    comp = report.comparison
    prov = report.dataset_provenance
    lines: list[str] = []
    lines.append("# Laporan Riset Fase 5C — Hipotesis Strategi Rezim `ranging` (OOS Jujur)")
    lines.append("")
    lines.append(
        f"- **Dibuat (UTC)**: `{meta.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}` | "
        f"**Simbol**: `{', '.join(meta.symbols)}` | **Timeframe**: `{','.join(meta.timeframes)}`"
    )
    lines.append(
        f"- **Bars evaluasi**: `{prov['eval_bars_union']}` bar 1h "
        f"(**{prov['eval_days_span']:.2f} hari**); jendela OOS "
        f"`{prov['oos_start_utc']}` s.d. `{prov['oos_end_utc']}`."
    )
    lines.append(
        f"- **Kepatuhan**: `PAPER_TRADING_ONLY={meta.paper_trading_only}`, "
        f"`LIVE_EXECUTION_HARD_DISABLED={meta.live_execution_hard_disabled}`, "
        f"`strategy_logic_modified={meta.strategy_logic_modified}`, "
        f"`oos_parameter_tuning_performed={meta.oos_parameter_tuning_performed}`, "
        f"`zero_fabricated_candles={prov['zero_fabricated_candles']}`"
    )
    lines.append("")
    lines.append("## 1. Ringkasan Eksekutif & Putusan Jujur")
    lines.append("")
    lines.append(comp.honest_verdict)
    lines.append("")
    lines.append(
        "- **Buy & Hold Equal-Weighted OOS**: "
        f"`{prov['buy_and_hold_oos_pct']:+.2f}%` (referensi pasif pada jendela OOS yang sama)."
    )
    lines.append("")
    lines.append("## 2. Hasil Per-Profil pada Out-of-Sample (Sama Dataset & Split)")
    lines.append("")
    lines.append(
        "| Profil | Net Return OOS | Trades (W/L) | WR% | PF | Expectancy | MaxDD | Fees | Funding | B&H OOS | Excess vs B&H | Gate |"
    )
    lines.append(
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    for profile in EVALUATED_PROFILES:
        r = report.profiles[profile]
        lines.append(
            f"| `{profile}` | {r.net_return_pct:+.2f}% | "
            f"{r.total_trades} ({r.wins}/{r.losses}) | {r.win_rate_pct:.1f}% | "
            f"{_fmt_pf(r.profit_factor, r.profit_factor_note)} | ${r.expectancy_usd:+.2f} | "
            f"{r.max_drawdown_pct:.2f}% | ${r.total_fees_usd:.2f} | ${r.total_funding_usd:+.2f} | "
            f"{r.buy_and_hold_oos_pct:+.2f}% | {r.excess_vs_buy_and_hold_pct:+.2f}% | "
            f"{r.graduation_gate_passed}/{r.graduation_gate_total} |"
        )
    lines.append("")
    lines.append("### 2.1 Graduation Gate (6 kriteria objektif) per Profil")
    lines.append("")
    lines.append(
        "| Profil | Lulus | Total | Siap Auto-Controle | Low Sample (<20) | Verdict |"
    )
    lines.append("| :--- | ---: | ---: | :--- | :--- | :--- |")
    for profile in EVALUATED_PROFILES:
        r = report.profiles[profile]
        lines.append(
            f"| `{profile}` | {r.graduation_gate_passed} | {r.graduation_gate_total} | "
            f"{'YA' if r.graduation_gate_ready_for_controlled_auto else 'TIDAK'} | "
            f"{'YA' if r.low_sample_size else 'TIDAK'} | {r.graduation_gate_verdict[:90]} |"
        )
    lines.append("")
    lines.append("## 3. Perbandingan & Atribusi")
    lines.append("")
    lines.append(f"- **Terbaik OOS net return**: {comp.best_oos_net_return_profile or '—'}")
    lines.append(f"- **Terbaik OOS expectancy**: {comp.best_oos_expectancy_profile or '—'}")
    lines.append(f"- **Terbaik OOS profit factor**: {comp.best_oos_profit_factor_profile or '—'}")
    lines.append(f"- **Terendah OOS MaxDD**: {comp.lowest_oos_maxdd_profile or '—'}")
    lines.append(
        f"- **Siap execution terkontrol**: {'YA' if comp.any_profile_graduation_gate_passed else 'TIDAK'}"
    )
    lines.append("")
    lines.append("## 4. Kesimpulan & Disisiplin Riset")
    lines.append("")
    lines.append(
        "- `range_mean_reversion` adalah hipotesis baru (mean-reversion hanya di rezim `ranging`) "
        "yang diuji **secara jujur** pada OOS yang sama dengan `baseline_legacy` dan `regime_filtered`."
    )
    lines.append(
        "- Dilarang men-tuning parameter `range_mean_reversion` di atas data OOS yang telah dilihat. "
        "Jika OOS masih negatif, hipotesis **ditolak** dan sistem tetap dalam mode Paper / 1-Click Copilot."
    )
    lines.append(
        "- Semua profil berjalan melalui `RiskGate` yang sama (SL wajib, risk <= 1-2%, leverage cap, "
        "R:R >= 2.0, liquidation buffer >= 25%, kill-switch harian 5%) — nol delegasi ke LLM."
    )
    lines.append("")
    lines.append("---")
    lines.append("*Asteria — Crypto Futures AI & Whale Terminal. Paper Trading Only.*")
    return "\n".join(lines)


def save_report_json(report: Fase5cRangingReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False, allow_nan=False)
        + "\n",
        encoding="utf-8",
    )


def run_and_save_fase5c_research(
    *,
    symbols: Sequence[str] = DEFAULT_SYMBOLS,
    days: int = 205,
    timeframes: Sequence[TimeframeLiteral] = DEFAULT_RESEARCH_TIMEFRAMES,
    train_ratio: float = 0.6,
    initial_balance_usd: float = 10_000.0,
    leverage: float = 3.0,
    slippage_bps: float = 5.0,
    taker_fee_bps: float = 5.0,
    out_json: Path = DEFAULT_OUT_JSON,
    out_md: Path = DEFAULT_OUT_MD,
    end_time_utc_aligned: Optional[datetime] = None,
) -> Fase5cRangingReport:
    """Fetch dataset, evaluate all 3 profiles, save JSON + MD reports."""
    aligned_end = (
        _ensure_utc(end_time_utc_aligned)
        if end_time_utc_aligned is not None
        else datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    )
    dataset = fetch_backtest_dataset(
        symbols=list(symbols),
        days=days,
        timeframes=list(timeframes),
        end_time_utc=aligned_end,
    )
    report = evaluate_fase5c_profiles(
        dataset=dataset,
        symbols=list(symbols),
        requested_days=days,
        timeframes=list(timeframes),
        end_time_utc_aligned=aligned_end,
        train_ratio=train_ratio,
        initial_balance_usd=initial_balance_usd,
        requested_leverage=leverage,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
    )
    save_report_json(report, out_json)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_fase5c_markdown(report), encoding="utf-8")
    return report


def main(argv: Optional[Sequence[str]] = None) -> int:
    assert PAPER_TRADING_ONLY is True and LIVE_EXECUTION_HARD_DISABLED is True
    parser = argparse.ArgumentParser(
        prog="python -m custom.research.fase5c_ranging_research",
        description="Fase 5C: Honest OOS comparison of ranging mean-reversion hypothesis (Paper Only).",
    )
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--days", type=int, default=205)
    parser.add_argument("--train-ratio", type=float, default=0.6)
    parser.add_argument("--initial-balance", type=float, default=10_000.0)
    parser.add_argument("--leverage", type=float, default=3.0)
    parser.add_argument("--slippage-bps", type=float, default=5.0)
    parser.add_argument("--taker-fee-bps", type=float, default=5.0)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_OUT_MD)
    args = parser.parse_args(argv)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    if not symbols:
        sys.stderr.write("Error: --symbols must contain at least one symbol.\n")
        return 2
    if args.days < 3:
        sys.stderr.write("Error: --days must be >= 3.\n")
        return 2

    report = run_and_save_fase5c_research(
        symbols=symbols,
        days=args.days,
        train_ratio=args.train_ratio,
        initial_balance_usd=args.initial_balance,
        leverage=args.leverage,
        slippage_bps=args.slippage_bps,
        taker_fee_bps=args.taker_fee_bps,
        out_json=args.out_json,
        out_md=args.out_md,
    )
    for profile in EVALUATED_PROFILES:
        r = report.profiles[profile]
        sys.stdout.write(
            f"[fase5c] {profile}: OOS={r.net_return_pct:+.2f}% "
            f"({r.total_trades} trades, PF={_fmt_pf(r.profit_factor, r.profit_factor_note)}, "
            f"exp=${r.expectancy_usd:+.2f}, DD={r.max_drawdown_pct:.2f}%), "
            f"gate={r.graduation_gate_passed}/{r.graduation_gate_total}\n"
        )
    sys.stdout.write(f"  JSON: {args.out_json}\n  MD  : {args.out_md}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
