"""M5 Strategy Arena — Frozen-Manifest Multi-Profile Comparison & Deterministic Replay Engine.

Implements `docs/STRATEGY_ARENA.md`:
- Runs 2–4 strategy profiles (`baseline_legacy`, `regime_filtered`, `range_mean_reversion`,
  `structural_trend_v2`) on the EXACT same closed-candle + funding sequence with identical
  warmup bars, train/test split, risk corridor, slippage, and taker fees.
- Strictly isolated `:memory:` simulation per participant — zero mutation to any user's
  paper portfolio or autonomous worker.
- Freezes a complete experiment manifest (`ArenaManifest`) with SHA-256 `dataset_hash`,
  `assumptions_fingerprint`, commit SHA, and explicit `data_gaps` / `incomplete` flags.
- Maps ephemeral position IDs deterministically (`order_key`) so `replay_from_manifest()`
  matches timestamps, decision reasons, orders, equity curves, and metrics bit-for-bit.
- Never promotes winning strategies automatically (`NO_AUTO_PROMOTION = True`,
  `PAPER_ARENA_ONLY = True`).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
from datetime import datetime, timezone
from typing import Any, Final, Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.models import RiskConfig, StrategyProfileLiteral
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.logging import get_logger

logger = get_logger(__name__)

PAPER_ARENA_ONLY: Final[bool] = True
NO_AUTO_PROMOTION: Final[bool] = True
LOW_SAMPLE_TRADE_THRESHOLD: Final[int] = 20
SUPPORTED_ARENA_PROFILES: Final[tuple[StrategyProfileLiteral, ...]] = (
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
    "structural_trend_v2",
)


class _ArenaStrictBaseModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class ArenaDataGap(_ArenaStrictBaseModel):
    symbol: str
    timeframe: str
    prev_close_utc: Optional[str] = None
    next_open_utc: Optional[str] = None
    missing_bars: int = 0
    reason: str


class ArenaManifest(_ArenaStrictBaseModel):
    run_id: str
    git_commit: str
    dataset_hash: str
    dataset_source: str
    incomplete: bool
    data_gaps: list[ArenaDataGap] = Field(default_factory=list)
    symbols: list[str]
    interval: str = "1h"
    aux_timeframes: list[str] = Field(default_factory=lambda: ["4h"])
    start_utc: str
    split_utc: str
    end_utc: str
    train_ratio: float
    warmup_bars: int
    initial_balance_usd: float
    risk_config: dict[str, Any]
    profiles: list[StrategyProfileLiteral]
    parameters: dict[str, dict[str, Any]] = Field(default_factory=dict)
    slippage_bps: float
    taker_fee_bps: float
    requested_leverage: float
    funding_mode: str = "historical_hourly"
    seed: Optional[int] = None
    assumptions_fingerprint: str
    paper_only: bool = True
    no_auto_promotion: bool = True

    def matches_frozen_assumptions(self) -> bool:
        """Check that replay can recover the exact assumptions used by the original run."""
        return self.assumptions_fingerprint == _build_assumptions_fingerprint(
            dataset_hash=self.dataset_hash,
            symbols=self.symbols,
            interval=self.interval,
            aux_timeframes=self.aux_timeframes,
            start_utc=self.start_utc,
            split_utc=self.split_utc,
            end_utc=self.end_utc,
            train_ratio=self.train_ratio,
            warmup_bars=self.warmup_bars,
            initial_balance_usd=self.initial_balance_usd,
            risk_config=self.risk_config,
            slippage_bps=self.slippage_bps,
            taker_fee_bps=self.taker_fee_bps,
            requested_leverage=self.requested_leverage,
            funding_mode=self.funding_mode,
            seed=self.seed,
        )


class ArenaWindowMetrics(_ArenaStrictBaseModel):
    window_name: str
    start_utc: str
    end_utc: str
    bars_evaluated: int
    start_equity_usd: float
    end_equity_usd: float
    net_return_pct: float
    max_drawdown_pct: float
    total_fees_usd: float
    total_funding_usd: float
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: float
    profit_factor: Optional[float] = None
    sharpe_ratio: Optional[float] = None
    buy_and_hold_return_pct: float
    exposure_pct: float
    low_sample_size: bool


class ArenaRegimeMetrics(_ArenaStrictBaseModel):
    regime: str
    bars: int
    entries: int
    trades: int
    wins: int
    losses: int
    win_rate_pct: Optional[float] = None
    net_pnl_usd: float
    total_fees_usd: float
    total_funding_usd: float
    low_sample_size: bool


class ArenaEquityPoint(_ArenaStrictBaseModel):
    timestamp_utc: str
    equity_usd: float
    drawdown_pct: float
    in_sample: bool
    regime_1h: str
    open_exposure: bool


class ArenaDecisionRecord(_ArenaStrictBaseModel):
    decision_key: str
    bar_ts_ms: int
    bar_close_utc: str
    in_sample: bool
    symbol: str
    regime_1h: str
    regime_4h: str
    proposal_side: str
    risk_gate_approved: bool
    regime_filter_blocked: bool
    skeptic_vetoed: bool
    reason: str
    opened_order_key: Optional[str] = None
    ai_cost_usd: float = 0.0


class ArenaTradeRecord(_ArenaStrictBaseModel):
    order_key: str
    symbol: str
    side: str
    entry_time_utc: str
    exit_time_utc: str
    entry_price: float
    exit_price: float
    net_pnl_usd: float
    fees_usd: float
    funding_usd: float
    close_reason: str
    entry_regime_1h: str
    in_sample: bool


class ArenaParticipantResult(_ArenaStrictBaseModel):
    profile: StrategyProfileLiteral
    trailing_stop_enabled: bool
    overall: ArenaWindowMetrics
    in_sample: ArenaWindowMetrics
    out_of_sample: ArenaWindowMetrics
    by_regime: list[ArenaRegimeMetrics]
    equity_curve: list[ArenaEquityPoint]
    decisions: list[ArenaDecisionRecord]
    trades: list[ArenaTradeRecord]
    ai_total_cost_usd: float = 0.0
    result_fingerprint: str


class ArenaProfileDelta(_ArenaStrictBaseModel):
    profile: StrategyProfileLiteral
    baseline_profile: StrategyProfileLiteral
    delta_oos_net_return_pct: float
    delta_oos_max_drawdown_pct: float
    delta_oos_total_fees_usd: float
    delta_oos_trades: int
    delta_overall_net_return_pct: float
    low_sample_warning: bool


class ArenaRunResult(_ArenaStrictBaseModel):
    manifest: ArenaManifest
    participants: list[ArenaParticipantResult]
    baseline_profile: StrategyProfileLiteral
    deltas_vs_baseline: list[ArenaProfileDelta]
    warnings: list[str] = Field(default_factory=list)
    paper_only: bool = True
    no_auto_promotion: bool = True


class ArenaReplayVerification(_ArenaStrictBaseModel):
    equivalent: bool
    verified_profiles: list[str]
    mismatches: list[str] = Field(default_factory=list)
    original_dataset_hash: str
    replayed_dataset_hash: str


class ArenaComparabilityReport(_ArenaStrictBaseModel):
    comparable: bool
    single_ranking_allowed: bool
    run_id_a: str
    run_id_b: str
    differences: list[str] = Field(default_factory=list)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _sha256_obj(obj: Any) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _ms_to_iso_utc(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()


def _dt_to_iso_utc(dt: datetime) -> str:
    utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc.isoformat()


def _resolve_git_commit() -> str:
    env_sha = (os.getenv("ASTERIA_GIT_COMMIT") or os.getenv("RAILWAY_GIT_COMMIT_SHA") or "").strip()
    if env_sha:
        return env_sha[:12]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        ).strip()
        return out or "unknown"
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("Unable to resolve git commit for arena manifest: %s", exc)
        return "unknown"


def compute_dataset_hash(
    dataset: dict[str, dict[str, Any]],
    symbols: Sequence[str],
) -> str:
    """Compute a canonical SHA-256 fingerprint over every candle and funding point."""
    normalized = {k.strip().upper(): v for k, v in dataset.items()}
    canonical: dict[str, Any] = {}
    for sym in sorted({s.strip().upper() for s in symbols if s.strip()}):
        entry = normalized.get(sym, {})
        candles_raw = entry.get("candles") or {}
        tf_block: dict[str, list[list[Any]]] = {}
        for tf in ("15m", "1h", "4h"):
            rows = sorted(list(candles_raw.get(tf) or []), key=lambda c: c.timestamp_ms)
            tf_block[tf] = [
                [
                    int(c.timestamp_ms),
                    round(float(c.open), 8),
                    round(float(c.high), 8),
                    round(float(c.low), 8),
                    round(float(c.close), 8),
                    round(float(c.volume), 8),
                ]
                for c in rows
            ]
        funding_rows = sorted(list(entry.get("funding") or []), key=lambda f: f.timestamp_ms)
        funding_block = [
            [
                int(f.timestamp_ms),
                round(float(f.funding_rate_hourly), 10),
                round(float(f.premium), 10) if f.premium is not None else None,
            ]
            for f in funding_rows
        ]
        canonical[sym] = {"candles": tf_block, "funding": funding_block}
    return _sha256_obj(canonical)


def detect_dataset_gaps(
    dataset: dict[str, dict[str, Any]],
    symbols: Sequence[str],
    *,
    required_timeframes: Sequence[str] = ("1h", "4h"),
) -> list[ArenaDataGap]:
    """Inspect closed-candle sequences for missing required data or timestamp gaps."""
    normalized = {k.strip().upper(): v for k, v in dataset.items()}
    gaps: list[ArenaDataGap] = []
    for sym in sorted({s.strip().upper() for s in symbols if s.strip()}):
        entry = normalized.get(sym)
        if not entry:
            gaps.append(
                ArenaDataGap(
                    symbol=sym,
                    timeframe="1h",
                    missing_bars=0,
                    reason=f"Symbol '{sym}' missing from dataset.",
                )
            )
            continue
        candles_raw = entry.get("candles") or {}
        for tf in required_timeframes:
            interval_ms = TIMEFRAME_INTERVAL_MS.get(tf)
            rows: list[Candle] = sorted(list(candles_raw.get(tf) or []), key=lambda c: c.timestamp_ms)
            if not rows:
                gaps.append(
                    ArenaDataGap(
                        symbol=sym,
                        timeframe=tf,
                        missing_bars=0,
                        reason=f"Required timeframe '{tf}' candle data missing for {sym}.",
                    )
                )
                continue
            if interval_ms is None:
                continue
            for idx in range(1, len(rows)):
                delta = int(rows[idx].timestamp_ms) - int(rows[idx - 1].timestamp_ms)
                if delta > interval_ms:
                    missing = max(1, (delta // interval_ms) - 1)
                    gaps.append(
                        ArenaDataGap(
                            symbol=sym,
                            timeframe=tf,
                            prev_close_utc=_ms_to_iso_utc(int(rows[idx - 1].timestamp_ms) + interval_ms),
                            next_open_utc=_ms_to_iso_utc(int(rows[idx].timestamp_ms)),
                            missing_bars=missing,
                            reason=(
                                f"Detected {missing} missing {tf} candle(s) on {sym} "
                                f"({delta // 60_000}m gap)."
                            ),
                        )
                    )
    return gaps


def _build_assumptions_fingerprint(
    *,
    dataset_hash: str,
    symbols: list[str],
    interval: str,
    aux_timeframes: list[str],
    start_utc: str,
    split_utc: str,
    end_utc: str,
    train_ratio: float,
    warmup_bars: int,
    initial_balance_usd: float,
    risk_config: dict[str, Any],
    slippage_bps: float,
    taker_fee_bps: float,
    requested_leverage: float,
    funding_mode: str,
    seed: Optional[int],
) -> str:
    return _sha256_obj(
        {
            "dataset_hash": dataset_hash,
            "symbols": symbols,
            "interval": interval,
            "aux_timeframes": aux_timeframes,
            "start_utc": start_utc,
            "split_utc": split_utc,
            "end_utc": end_utc,
            "train_ratio": round(float(train_ratio), 6),
            "warmup_bars": int(warmup_bars),
            "initial_balance_usd": round(float(initial_balance_usd), 6),
            "risk_config": risk_config,
            "slippage_bps": round(float(slippage_bps), 6),
            "taker_fee_bps": round(float(taker_fee_bps), 6),
            "requested_leverage": round(float(requested_leverage), 6),
            "funding_mode": funding_mode,
            "seed": seed,
        }
    )


def _format_decision_reason(rec: Any, opened_order_key: Optional[str]) -> str:
    if rec.skipped_open_position:
        return f"Position already open on {rec.symbol} ({rec.regime_1h}); entry evaluation skipped."
    if opened_order_key is not None:
        return f"Approved {rec.proposal_side} {rec.symbol} ({rec.regime_1h}) -> {opened_order_key}."
    if rec.regime_filter_blocked:
        return f"Blocked by regime filter ({rec.regime_1h}): {rec.analyst_block_reason or 'regime_gate'}."
    if rec.skeptic_vetoed:
        reasons = ", ".join(rec.skeptic_veto_reasons) if rec.skeptic_veto_reasons else "skeptic_veto"
        return f"Vetoed by Bear Skeptic ({rec.regime_1h}): {reasons}."
    if not rec.proposal_side or rec.proposal_side == "PASS":
        return f"HOLD {rec.symbol} ({rec.regime_1h}): {rec.analyst_block_reason or 'no_setup'}."
    if not rec.risk_gate_approved:
        rej = "; ".join(rec.risk_gate_rejection_reasons) or "risk_rejected"
        return f"RiskGate rejected {rec.proposal_side} {rec.symbol}: {rej}."
    if rec.cash_buffer_blocked:
        return f"Cash buffer blocked {rec.proposal_side} {rec.symbol}."
    return f"{rec.proposal_side} {rec.symbol} ({rec.regime_1h})."


def _compute_exposure_flags(
    bar_close_dts: Sequence[datetime],
    trades: Sequence[Any],
) -> list[bool]:
    flags: list[bool] = []
    for dt in bar_close_dts:
        is_open = any(t.opened_at_utc <= dt <= t.closed_at_utc for t in trades)
        flags.append(is_open)
    return flags


def _window_exposure_pct(flags: Sequence[bool]) -> float:
    if not flags:
        return 0.0
    return round((sum(1 for f in flags if f) / len(flags)) * 100.0, 2)


def _sanitize_optional_finite(val: Optional[float], digits: int = 4) -> Optional[float]:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), digits)


def _serialize_window_metrics(
    split_metrics: Any,
    *,
    start_equity_usd: float,
    end_equity_usd: float,
    exposure_pct: float,
) -> ArenaWindowMetrics:
    total_trades = int(split_metrics.total_trades)
    return ArenaWindowMetrics(
        window_name=str(split_metrics.window_name),
        start_utc=_dt_to_iso_utc(split_metrics.start_utc),
        end_utc=_dt_to_iso_utc(split_metrics.end_utc),
        bars_evaluated=int(split_metrics.bars_evaluated),
        start_equity_usd=round(float(start_equity_usd), 4),
        end_equity_usd=round(float(end_equity_usd), 4),
        net_return_pct=round(float(split_metrics.net_return_pct), 4),
        max_drawdown_pct=round(float(split_metrics.max_drawdown_pct), 4),
        total_fees_usd=round(float(split_metrics.total_fees_usd), 4),
        total_funding_usd=round(float(split_metrics.total_funding_usd), 4),
        total_trades=total_trades,
        winning_trades=int(split_metrics.wins),
        losing_trades=int(split_metrics.losses),
        win_rate_pct=round(float(split_metrics.win_rate_pct), 2),
        profit_factor=_sanitize_optional_finite(split_metrics.profit_factor, 4),
        sharpe_ratio=_sanitize_optional_finite(split_metrics.sharpe_ratio, 4),
        buy_and_hold_return_pct=round(float(split_metrics.buy_and_hold_return_pct), 4),
        exposure_pct=round(float(exposure_pct), 2),
        low_sample_size=total_trades < LOW_SAMPLE_TRADE_THRESHOLD,
    )


def run_strategy_arena(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Optional[Sequence[str]] = None,
    profiles: Sequence[StrategyProfileLiteral] = ("baseline_legacy", "regime_filtered"),
    dataset_source: str = "hyperliquid_public",
    risk_config: Optional[RiskConfig] = None,
    initial_balance_usd: float = 10_000.0,
    slippage_bps: float = 5.0,
    taker_fee_bps: float = 5.0,
    requested_leverage: float = 3.0,
    train_ratio: float = 0.6,
    warmup_bars: int = 55,
    seed: Optional[int] = None,
    run_id: Optional[str] = None,
    git_commit: Optional[str] = None,
) -> ArenaRunResult:
    """Execute a frozen-manifest multi-profile comparison on identical closed candles."""
    if not (PAPER_ARENA_ONLY and PAPER_TRADING_ONLY and PAPER_COPILOT_ONLY and LIVE_EXECUTION_HARD_DISABLED):
        raise RuntimeError("PAPER_ARENA_ONLY safety invariant violated.")

    dedup_profiles: list[StrategyProfileLiteral] = []
    for p in profiles:
        if p not in SUPPORTED_ARENA_PROFILES:
            raise ValueError(f"Unsupported Arena strategy profile: {p!r}")
        if p not in dedup_profiles:
            dedup_profiles.append(p)
    if len(dedup_profiles) < 2:
        raise ValueError("Strategy Arena requires at least 2 distinct strategy profiles to compare.")

    normalized_dataset = {k.strip().upper(): v for k, v in dataset.items()}
    target_symbols = (
        sorted({s.strip().upper() for s in symbols if s.strip()})
        if symbols is not None
        else sorted(normalized_dataset.keys())
    )
    if not target_symbols:
        raise ValueError("Strategy Arena requires at least 1 symbol.")

    frozen_risk = risk_config if risk_config is not None else RiskConfig()
    frozen_risk_dict = frozen_risk.model_dump(mode="json")

    dataset_hash = compute_dataset_hash(normalized_dataset, target_symbols)
    data_gaps = detect_dataset_gaps(normalized_dataset, target_symbols)
    incomplete = len(data_gaps) > 0

    participants: list[ArenaParticipantResult] = []
    parameters_map: dict[str, dict[str, Any]] = {}
    shared_start_utc = ""
    shared_split_utc = ""
    shared_end_utc = ""

    for profile in dedup_profiles:
        bt = WalkForwardBacktester(
            risk_config=frozen_risk,
            initial_balance_usd=initial_balance_usd,
            slippage_bps=slippage_bps,
            taker_fee_bps=taker_fee_bps,
            requested_leverage=requested_leverage,
            train_ratio=train_ratio,
            warmup_bars=warmup_bars,
            close_open_at_end=True,
            strategy_profile=profile,
        )
        report, telemetry = bt.run_detailed(normalized_dataset, symbols=target_symbols)
        parameters_map[profile] = {
            "strategy_profile": profile,
            "trailing_stop_enabled": bt.enable_trailing_stop,
            "close_open_at_end": True,
        }

        if not shared_start_utc:
            shared_start_utc = _dt_to_iso_utc(report.overall.start_utc)
            shared_split_utc = _dt_to_iso_utc(telemetry.split_utc)
            shared_end_utc = _dt_to_iso_utc(report.overall.end_utc)

        # Deterministic position_id -> order_key mapping (eliminates random ID drift on replay).
        sorted_trades = sorted(
            telemetry.all_trades,
            key=lambda t: (t.opened_at_utc, t.closed_at_utc, t.symbol, t.side),
        )
        pos_id_to_order_key: dict[str, str] = {}
        mapped_trades: list[ArenaTradeRecord] = []
        for idx, tr in enumerate(sorted_trades, start=1):
            order_key = f"{profile}-ord-{idx:04d}"
            pos_id_to_order_key[tr.position_id] = order_key
            meta = telemetry.entry_meta_by_position_id.get(tr.position_id)
            entry_regime = meta.entry_regime_1h if meta is not None else "unknown"
            in_sample = meta.entry_in_sample if meta is not None else (tr.closed_at_utc <= telemetry.split_utc)
            mapped_trades.append(
                ArenaTradeRecord(
                    order_key=order_key,
                    symbol=tr.symbol,
                    side=tr.side,
                    entry_time_utc=_dt_to_iso_utc(tr.opened_at_utc),
                    exit_time_utc=_dt_to_iso_utc(tr.closed_at_utc),
                    entry_price=round(float(tr.entry_fill_price), 6),
                    exit_price=round(float(tr.exit_fill_price), 6),
                    net_pnl_usd=round(float(tr.realized_pnl_usd), 4),
                    fees_usd=round(float(tr.total_fee_usd), 4),
                    funding_usd=round(float(tr.total_funding_usd), 4),
                    close_reason=str(tr.close_reason),
                    entry_regime_1h=entry_regime,
                    in_sample=bool(in_sample),
                )
            )

        # Map bar-by-bar decisions deterministically.
        regime_by_bar_ts: dict[int, str] = {}
        mapped_decisions: list[ArenaDecisionRecord] = []
        regime_bars_count: dict[str, int] = {}
        regime_entries_count: dict[str, int] = {}
        for rec in telemetry.bar_records:
            regime_key = str(rec.regime_1h or "unknown").lower()
            regime_by_bar_ts.setdefault(int(rec.bar_ts_ms), regime_key)
            regime_bars_count[regime_key] = regime_bars_count.get(regime_key, 0) + 1
            order_key = (
                pos_id_to_order_key.get(rec.opened_position_id)
                if rec.opened_position_id is not None
                else None
            )
            if order_key is not None:
                regime_entries_count[regime_key] = regime_entries_count.get(regime_key, 0) + 1
            mapped_decisions.append(
                ArenaDecisionRecord(
                    decision_key=f"{profile}-{rec.symbol}-{int(rec.bar_ts_ms)}",
                    bar_ts_ms=int(rec.bar_ts_ms),
                    bar_close_utc=_dt_to_iso_utc(rec.bar_close_utc),
                    in_sample=bool(rec.in_sample),
                    symbol=rec.symbol,
                    regime_1h=regime_key,
                    regime_4h=str(rec.regime_4h or "unknown").lower(),
                    proposal_side=str(rec.proposal_side or ("OPEN_HOLD" if rec.skipped_open_position else "PASS")),
                    risk_gate_approved=bool(rec.risk_gate_approved),
                    regime_filter_blocked=bool(rec.regime_filter_blocked),
                    skeptic_vetoed=bool(rec.skeptic_vetoed),
                    reason=_format_decision_reason(rec, order_key),
                    opened_order_key=order_key,
                    ai_cost_usd=0.0,
                )
            )

        # Synchronized equity curve & exposure calculation.
        exposure_flags = _compute_exposure_flags(telemetry.bar_close_dts, sorted_trades)
        equity_curve: list[ArenaEquityPoint] = []
        peak_eq = float(initial_balance_usd)
        for idx, (bar_ts, bar_dt, eq_val) in enumerate(
            zip(telemetry.eval_timestamps, telemetry.bar_close_dts, telemetry.bar_equities)
        ):
            eq_f = float(eq_val)
            if eq_f > peak_eq:
                peak_eq = eq_f
            dd_pct = ((peak_eq - eq_f) / peak_eq * 100.0) if peak_eq > 0.0 else 0.0
            equity_curve.append(
                ArenaEquityPoint(
                    timestamp_utc=_dt_to_iso_utc(bar_dt),
                    equity_usd=round(eq_f, 4),
                    drawdown_pct=round(max(0.0, dd_pct), 4),
                    in_sample=idx < telemetry.split_idx,
                    regime_1h=regime_by_bar_ts.get(int(bar_ts), "unknown"),
                    open_exposure=exposure_flags[idx],
                )
            )

        is_end_eq = float(telemetry.bar_equities[telemetry.split_idx - 1])
        overall_metrics = _serialize_window_metrics(
            report.overall,
            start_equity_usd=initial_balance_usd,
            end_equity_usd=telemetry.final_equity_usd,
            exposure_pct=_window_exposure_pct(exposure_flags),
        )
        is_metrics = _serialize_window_metrics(
            report.in_sample,
            start_equity_usd=initial_balance_usd,
            end_equity_usd=is_end_eq,
            exposure_pct=_window_exposure_pct(exposure_flags[: telemetry.split_idx]),
        )
        oos_metrics = _serialize_window_metrics(
            report.out_of_sample,
            start_equity_usd=is_end_eq,
            end_equity_usd=telemetry.final_equity_usd,
            exposure_pct=_window_exposure_pct(exposure_flags[telemetry.split_idx :]),
        )

        # Per-regime breakdown.
        all_regimes = sorted(set(regime_bars_count.keys()) | {t.entry_regime_1h for t in mapped_trades})
        by_regime: list[ArenaRegimeMetrics] = []
        for reg in all_regimes:
            reg_trades = [t for t in mapped_trades if t.entry_regime_1h == reg]
            wins = sum(1 for t in reg_trades if t.net_pnl_usd > 0.0)
            losses = sum(1 for t in reg_trades if t.net_pnl_usd <= 0.0)
            t_count = len(reg_trades)
            by_regime.append(
                ArenaRegimeMetrics(
                    regime=reg,
                    bars=regime_bars_count.get(reg, 0),
                    entries=regime_entries_count.get(reg, 0),
                    trades=t_count,
                    wins=wins,
                    losses=losses,
                    win_rate_pct=round((wins / t_count) * 100.0, 2) if t_count > 0 else None,
                    net_pnl_usd=round(sum(t.net_pnl_usd for t in reg_trades), 4),
                    total_fees_usd=round(sum(t.fees_usd for t in reg_trades), 4),
                    total_funding_usd=round(sum(t.funding_usd for t in reg_trades), 4),
                    low_sample_size=t_count < LOW_SAMPLE_TRADE_THRESHOLD,
                )
            )

        result_fingerprint = _sha256_obj(
            {
                "profile": profile,
                "overall": overall_metrics.model_dump(mode="json"),
                "in_sample": is_metrics.model_dump(mode="json"),
                "out_of_sample": oos_metrics.model_dump(mode="json"),
                "by_regime": [r.model_dump(mode="json") for r in by_regime],
                "equity_curve": [p.model_dump(mode="json") for p in equity_curve],
                "decisions": [d.model_dump(mode="json") for d in mapped_decisions],
                "trades": [t.model_dump(mode="json") for t in mapped_trades],
            }
        )

        participants.append(
            ArenaParticipantResult(
                profile=profile,
                trailing_stop_enabled=bt.enable_trailing_stop,
                overall=overall_metrics,
                in_sample=is_metrics,
                out_of_sample=oos_metrics,
                by_regime=by_regime,
                equity_curve=equity_curve,
                decisions=mapped_decisions,
                trades=mapped_trades,
                ai_total_cost_usd=0.0,
                result_fingerprint=result_fingerprint,
            )
        )

    assumptions_fp = _build_assumptions_fingerprint(
        dataset_hash=dataset_hash,
        symbols=target_symbols,
        interval="1h",
        aux_timeframes=["4h"],
        start_utc=shared_start_utc,
        split_utc=shared_split_utc,
        end_utc=shared_end_utc,
        train_ratio=train_ratio,
        warmup_bars=warmup_bars,
        initial_balance_usd=initial_balance_usd,
        risk_config=frozen_risk_dict,
        slippage_bps=slippage_bps,
        taker_fee_bps=taker_fee_bps,
        requested_leverage=requested_leverage,
        funding_mode="historical_hourly",
        seed=seed,
    )

    resolved_run_id = (
        run_id.strip()[:64]
        if run_id and run_id.strip()
        else f"arena-{_sha256_obj({'fp': assumptions_fp, 'profiles': dedup_profiles})[:12]}"
    )

    manifest = ArenaManifest(
        run_id=resolved_run_id,
        git_commit=git_commit or _resolve_git_commit(),
        dataset_hash=dataset_hash,
        dataset_source=dataset_source,
        incomplete=incomplete,
        data_gaps=data_gaps,
        symbols=target_symbols,
        interval="1h",
        aux_timeframes=["4h"],
        start_utc=shared_start_utc,
        split_utc=shared_split_utc,
        end_utc=shared_end_utc,
        train_ratio=round(float(train_ratio), 6),
        warmup_bars=int(warmup_bars),
        initial_balance_usd=round(float(initial_balance_usd), 4),
        risk_config=frozen_risk_dict,
        profiles=dedup_profiles,
        parameters=parameters_map,
        slippage_bps=round(float(slippage_bps), 4),
        taker_fee_bps=round(float(taker_fee_bps), 4),
        requested_leverage=round(float(requested_leverage), 4),
        funding_mode="historical_hourly",
        seed=seed,
        assumptions_fingerprint=assumptions_fp,
        paper_only=True,
        no_auto_promotion=True,
    )

    baseline = participants[0]
    deltas: list[ArenaProfileDelta] = []
    for p in participants[1:]:
        deltas.append(
            ArenaProfileDelta(
                profile=p.profile,
                baseline_profile=baseline.profile,
                delta_oos_net_return_pct=round(
                    p.out_of_sample.net_return_pct - baseline.out_of_sample.net_return_pct, 4
                ),
                delta_oos_max_drawdown_pct=round(
                    p.out_of_sample.max_drawdown_pct - baseline.out_of_sample.max_drawdown_pct, 4
                ),
                delta_oos_total_fees_usd=round(
                    p.out_of_sample.total_fees_usd - baseline.out_of_sample.total_fees_usd, 4
                ),
                delta_oos_trades=p.out_of_sample.total_trades - baseline.out_of_sample.total_trades,
                delta_overall_net_return_pct=round(
                    p.overall.net_return_pct - baseline.overall.net_return_pct, 4
                ),
                low_sample_warning=(
                    baseline.out_of_sample.low_sample_size or p.out_of_sample.low_sample_size
                ),
            )
        )

    warnings: list[str] = []
    if incomplete:
        warnings.append(
            f"Run ditandai TIDAK LENGKAP: ditemukan {len(data_gaps)} celah/kekurangan data candle wajib."
        )
    if any(p.out_of_sample.low_sample_size for p in participants):
        warnings.append(
            f"Sampel transaksi Out-of-Sample kecil (< {LOW_SAMPLE_TRADE_THRESHOLD} transaksi); "
            "jangan menarik kesimpulan promosi strategi dari sampel kecil."
        )
    warnings.append(
        "Mode simulasi terisolasi (PAPER ONLY): hasil Strategy Arena tidak pernah mempromosikan strategi ke worker secara otomatis."
    )

    return ArenaRunResult(
        manifest=manifest,
        participants=participants,
        baseline_profile=baseline.profile,
        deltas_vs_baseline=deltas,
        warnings=warnings,
        paper_only=True,
        no_auto_promotion=True,
    )


def replay_from_manifest(
    manifest: ArenaManifest,
    dataset: dict[str, dict[str, Any]],
) -> ArenaRunResult:
    """Re-execute an Arena run strictly from a frozen manifest and verify dataset integrity."""
    actual_hash = compute_dataset_hash(dataset, manifest.symbols)
    if actual_hash != manifest.dataset_hash:
        raise ValueError(
            f"Dataset hash mismatch for manifest {manifest.run_id}: "
            f"expected {manifest.dataset_hash}, got {actual_hash}."
        )
    frozen_risk = RiskConfig.model_validate(manifest.risk_config)
    return run_strategy_arena(
        dataset,
        symbols=manifest.symbols,
        profiles=manifest.profiles,
        dataset_source=manifest.dataset_source,
        risk_config=frozen_risk,
        initial_balance_usd=manifest.initial_balance_usd,
        slippage_bps=manifest.slippage_bps,
        taker_fee_bps=manifest.taker_fee_bps,
        requested_leverage=manifest.requested_leverage,
        train_ratio=manifest.train_ratio,
        warmup_bars=manifest.warmup_bars,
        seed=manifest.seed,
        run_id=manifest.run_id,
        git_commit=manifest.git_commit,
    )


def verify_arena_replay_equivalence(
    original: ArenaRunResult,
    replayed: ArenaRunResult,
) -> ArenaReplayVerification:
    """Verify bit-for-bit replay equivalence of manifest, decisions, orders, equity, and metrics."""
    mismatches: list[str] = []
    if original.manifest.dataset_hash != replayed.manifest.dataset_hash:
        mismatches.append("dataset_hash mismatch")
    if original.manifest.assumptions_fingerprint != replayed.manifest.assumptions_fingerprint:
        mismatches.append("assumptions_fingerprint mismatch")

    orig_by_profile = {p.profile: p for p in original.participants}
    rep_by_profile = {p.profile: p for p in replayed.participants}

    if list(orig_by_profile.keys()) != list(rep_by_profile.keys()):
        mismatches.append("participant profile list mismatch")

    verified_profiles: list[str] = []
    for prof, orig_p in orig_by_profile.items():
        rep_p = rep_by_profile.get(prof)
        if rep_p is None:
            mismatches.append(f"missing replayed profile {prof}")
            continue
        if orig_p.result_fingerprint != rep_p.result_fingerprint:
            mismatches.append(f"{prof}: result_fingerprint diverged")
            continue
        if len(orig_p.decisions) != len(rep_p.decisions):
            mismatches.append(f"{prof}: decision count diverged")
            continue
        if len(orig_p.trades) != len(rep_p.trades):
            mismatches.append(f"{prof}: trade count diverged")
            continue
        verified_profiles.append(prof)

    return ArenaReplayVerification(
        equivalent=len(mismatches) == 0,
        verified_profiles=verified_profiles,
        mismatches=mismatches,
        original_dataset_hash=original.manifest.dataset_hash,
        replayed_dataset_hash=replayed.manifest.dataset_hash,
    )


def validate_run_comparability(
    manifest_a: ArenaManifest,
    manifest_b: ArenaManifest,
) -> ArenaComparabilityReport:
    """Validate whether two Arena runs share identical dataset & cost assumptions for ranking."""
    diffs: list[str] = []
    checks: list[tuple[str, Any, Any]] = [
        ("dataset_hash", manifest_a.dataset_hash, manifest_b.dataset_hash),
        ("symbols", manifest_a.symbols, manifest_b.symbols),
        ("interval", manifest_a.interval, manifest_b.interval),
        ("start_utc", manifest_a.start_utc, manifest_b.start_utc),
        ("split_utc", manifest_a.split_utc, manifest_b.split_utc),
        ("end_utc", manifest_a.end_utc, manifest_b.end_utc),
        ("train_ratio", manifest_a.train_ratio, manifest_b.train_ratio),
        ("warmup_bars", manifest_a.warmup_bars, manifest_b.warmup_bars),
        ("initial_balance_usd", manifest_a.initial_balance_usd, manifest_b.initial_balance_usd),
        ("slippage_bps", manifest_a.slippage_bps, manifest_b.slippage_bps),
        ("taker_fee_bps", manifest_a.taker_fee_bps, manifest_b.taker_fee_bps),
        ("requested_leverage", manifest_a.requested_leverage, manifest_b.requested_leverage),
        ("funding_mode", manifest_a.funding_mode, manifest_b.funding_mode),
        ("risk_config", manifest_a.risk_config, manifest_b.risk_config),
        ("seed", manifest_a.seed, manifest_b.seed),
    ]
    for label, va, vb in checks:
        if va != vb:
            diffs.append(f"{label} berbeda ({va!r} vs {vb!r})")

    comparable = len(diffs) == 0 and manifest_a.assumptions_fingerprint == manifest_b.assumptions_fingerprint
    return ArenaComparabilityReport(
        comparable=comparable,
        single_ranking_allowed=comparable,
        run_id_a=manifest_a.run_id,
        run_id_b=manifest_b.run_id,
        differences=diffs,
    )


def serialize_dataset_payload(
    dataset: dict[str, dict[str, Any]],
    symbols: Sequence[str],
) -> dict[str, Any]:
    """Serialize a dataset cleanly for optional replay persistence."""
    normalized = {k.strip().upper(): v for k, v in dataset.items()}
    out: dict[str, Any] = {}
    for sym in sorted({s.strip().upper() for s in symbols if s.strip()}):
        entry = normalized.get(sym, {})
        candles_raw = entry.get("candles") or {}
        out[sym] = {
            "candles": {
                tf: [c.model_dump(mode="json") for c in (candles_raw.get(tf) or [])]
                for tf in ("15m", "1h", "4h")
                if candles_raw.get(tf)
            },
            "funding": [f.model_dump(mode="json") for f in (entry.get("funding") or [])],
        }
    return out


def deserialize_dataset_payload(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Reconstruct typed `Candle` and `FundingHistoryPoint` objects from stored JSON."""
    out: dict[str, dict[str, Any]] = {}
    for sym, entry in payload.items():
        candles_raw = entry.get("candles") or {}
        out[sym.upper()] = {
            "candles": {
                tf: [Candle.model_validate(row) for row in rows]
                for tf, rows in candles_raw.items()
            },
            "funding": [FundingHistoryPoint.model_validate(row) for row in (entry.get("funding") or [])],
        }
    return out


__all__ = [
    "LOW_SAMPLE_TRADE_THRESHOLD",
    "NO_AUTO_PROMOTION",
    "PAPER_ARENA_ONLY",
    "SUPPORTED_ARENA_PROFILES",
    "ArenaComparabilityReport",
    "ArenaDataGap",
    "ArenaDecisionRecord",
    "ArenaEquityPoint",
    "ArenaManifest",
    "ArenaParticipantResult",
    "ArenaProfileDelta",
    "ArenaRegimeMetrics",
    "ArenaReplayVerification",
    "ArenaRunResult",
    "ArenaTradeRecord",
    "ArenaWindowMetrics",
    "compute_dataset_hash",
    "deserialize_dataset_payload",
    "detect_dataset_gaps",
    "replay_from_manifest",
    "run_strategy_arena",
    "serialize_dataset_payload",
    "validate_run_comparability",
    "verify_arena_replay_equivalence",
]
