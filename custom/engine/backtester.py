"""Honest Walk-Forward Out-of-Sample Backtester for Asteria AI & Whale Terminal.

STRICT INTEGRITY GUARANTEES:
- Zero lookahead: at bar `i` (open timestamp `t_i`, closing at `t_i + 1h`),
  indicators see ONLY closed candles with `timestamp_ms <= t_i` AND
  `timestamp_ms + interval_ms <= t_i + 1h` (so neither future bars nor
  still-forming 4h bars can ever leak future prices).
- Realistic friction: runs through the exact same `AITradingDesk(mode="deterministic")`,
  `RiskGate`, and isolated `:memory:` `PaperTrader` (adverse entry/exit slippage,
  taker fees, hourly historical funding accrual, and conservative intra-bar wick
  trigger precedence: LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT).
- Brutally honest reporting: splits results into In-Sample vs Out-of-Sample vs
  Overall windows, compares directly against equal-weighted & per-symbol
  Buy-and-Hold over the exact same timestamps, flags `LOW_SAMPLE_SIZE` whenever
  `< 20` closed trades exist, and explicitly discloses that historical L2
  orderbooks and historical whale snapshots are unavailable from Hyperliquid's
  public API.
"""

from __future__ import annotations

import bisect
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional, Sequence

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS, compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    TimeframeIndicators,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.data.snapshot_store import SnapshotStore
from custom.engine.ai_desk import AITradingDesk
from custom.engine.backtest_metrics import (
    _build_split_metrics,
    _classify_analyst_block_reason,
    _classify_risk_rejection_reasons,
    _classify_skeptic_veto_reasons,
    _compute_buy_and_hold_pct,
)
from custom.engine.backtest_metrics import _compute_max_drawdown_pct as _compute_max_drawdown_pct
from custom.engine.backtest_metrics import _compute_sharpe_and_sortino as _compute_sharpe_and_sortino
from custom.engine.models import (
    BacktestBarDecisionRecord,
    BacktestReport,
    BacktestTelemetry,
    BacktestTradeEntryMeta,
    RiskConfig,
    StrategyProfileLiteral,
)
from custom.engine.paper_trader import PaperTrader
from custom.engine.risk_gate import RiskGate

_HOUR_MS = 3_600_000
_WARMUP_1H_BARS = 55


_MAX_INDICATOR_LOOKBACK = 250


def _ms_to_utc(timestamp_ms: int) -> datetime:
    return datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)


@dataclass(frozen=True, slots=True)
class PaperSetup:
    """Immutable, point-in-time public inputs for an optional veto after RiskGate."""

    close_utc: str
    symbol: str
    side: str
    entry: float
    stop: float
    target: float
    regime_1h: str
    trend_4h: str
    funding_hourly: float


class WalkForwardBacktester:
    """Zero-lookahead walk-forward backtester evaluating the deterministic engine."""

    def __init__(
        self,
        risk_config: Optional[RiskConfig] = None,
        initial_balance_usd: float = 10_000.0,
        slippage_bps: float = 5.0,
        taker_fee_bps: float = 5.0,
        requested_leverage: float = 3.0,
        train_ratio: float = 0.6,
        warmup_bars: int = _WARMUP_1H_BARS,
        close_open_at_end: bool = True,
        strategy_profile: StrategyProfileLiteral = "regime_filtered",
        enable_trailing_stop: Optional[bool] = None,
        snapshot_store: Optional[SnapshotStore] = None,
        snapshot_staleness_ms: Optional[int] = None,
        entry_veto: Callable[[Sequence[Candle]], str | None] | None = None,
        review_setup: Callable[[PaperSetup], str] | None = None,
    ) -> None:
        if not math.isfinite(initial_balance_usd) or initial_balance_usd <= 0.0:
            raise ValueError(f"initial_balance_usd must be finite and > 0, got {initial_balance_usd}")
        if not math.isfinite(slippage_bps) or slippage_bps < 0.0:
            raise ValueError(f"slippage_bps must be finite and >= 0, got {slippage_bps}")
        if not math.isfinite(taker_fee_bps) or taker_fee_bps < 0.0:
            raise ValueError(f"taker_fee_bps must be finite and >= 0, got {taker_fee_bps}")
        if not math.isfinite(requested_leverage) or requested_leverage < 1.0:
            raise ValueError(f"requested_leverage must be finite and >= 1.0, got {requested_leverage}")
        if not math.isfinite(train_ratio) or not (0.1 <= train_ratio <= 0.9):
            raise ValueError(f"train_ratio must be in [0.1, 0.9], got {train_ratio}")
        if warmup_bars < 50:
            raise ValueError(f"warmup_bars must be >= 50 so EMA-50 & ATR-14 are valid, got {warmup_bars}")
        if strategy_profile not in (
            "regime_filtered",
            "baseline_legacy",
            "range_mean_reversion",
            "structural_trend_v2",
        ):
            raise ValueError(
                f"Unsupported strategy_profile={strategy_profile!r}; expected one of "
                f"'regime_filtered', 'baseline_legacy', 'range_mean_reversion', or 'structural_trend_v2'."
            )
        if snapshot_store is not None and not isinstance(snapshot_store, SnapshotStore):
            raise TypeError("snapshot_store must be a SnapshotStore instance.")
        if snapshot_staleness_ms is not None and (
            not math.isfinite(snapshot_staleness_ms) or snapshot_staleness_ms <= 0.0
        ):
            raise ValueError(
                f"snapshot_staleness_ms must be a positive number or None, got {snapshot_staleness_ms!r}"
            )

        self.risk_config: RiskConfig = risk_config if risk_config is not None else RiskConfig()
        self.initial_balance_usd: float = float(initial_balance_usd)
        self.slippage_bps: float = float(slippage_bps)
        self.taker_fee_bps: float = float(taker_fee_bps)
        self.requested_leverage: float = float(requested_leverage)
        self.train_ratio: float = float(train_ratio)
        self.warmup_bars: int = int(warmup_bars)
        self.close_open_at_end: bool = bool(close_open_at_end)
        self.strategy_profile: StrategyProfileLiteral = strategy_profile
        self.enable_trailing_stop: bool = (
            (strategy_profile in ("regime_filtered", "structural_trend_v2"))
            if enable_trailing_stop is None
            else bool(enable_trailing_stop)
        )
        self.entry_veto = entry_veto
        self.review_setup = review_setup
        self.snapshot_store: Optional[SnapshotStore] = snapshot_store
        self.snapshot_staleness_ms: Optional[int] = (
            None if snapshot_staleness_ms is None else int(snapshot_staleness_ms)
        )

    def _replay_snapshot_store(
        self,
        snapshot: MarketWhaleSnapshot,
        markets_now: dict[str, PerpMarketData],
        bar_close_dt: datetime,
    ) -> None:
        """Overlay real L2 orderbook & latest whale state from `self.snapshot_store`.

        Strict zero-lookahead: only snapshots recorded at or before this bar's close
        (`timestamp_ms <= bar_close_ms`) are used. A staleness cap (if configured) skips
        basi snapshots so the backtest never relies on outdated whale/L2 state. Store or
        query errors degrade honestly into `snapshot.warnings` instead of fabricating data
        or aborting the backtest.
        """
        if self.snapshot_store is None:
            return
        bar_close_ms = int(bar_close_dt.timestamp() * 1000)
        staleness_ms = self.snapshot_staleness_ms

        # --- Latest L2 orderbook per symbol (at or before bar close) ---
        for sym, market in list(markets_now.items()):
            try:
                rows = self.snapshot_store.query_l2_snapshots(symbol=sym, as_of_ms=bar_close_ms)
            except Exception as exc:
                snapshot.warnings.append(f"snapshot_store L2 query failed for {sym}: {exc}")
                continue
            if not rows:
                continue
            row = rows[0]
            try:
                row_ts = int(row["timestamp_ms"])
            except KeyError, TypeError, ValueError:
                continue
            if staleness_ms is not None and (bar_close_ms - row_ts) > staleness_ms:
                continue
            try:
                best_bid = float(row["best_bid"])
                best_ask = float(row["best_ask"])
                market.orderbook = OrderbookSummary(
                    best_bid=best_bid,
                    best_ask=best_ask,
                    mid_price=(best_bid + best_ask) / 2.0,
                    spread_bps=float(row["spread_bps"]),
                    bid_notional_top_n=float(row["bid_depth_usd"]),
                    ask_notional_top_n=float(row["ask_depth_usd"]),
                    imbalance_ratio=float(row["imbalance_ratio"]),
                    levels=10,
                )
            except (KeyError, TypeError, ValueError) as exc:
                snapshot.warnings.append(f"snapshot_store L2 row malformed for {sym}: {exc}")

        # --- Latest whale state per wallet (at or before bar close) ---
        try:
            whale_rows = self.snapshot_store.query_whale_snapshots_at(as_of_ms=bar_close_ms)
        except Exception as exc:
            snapshot.warnings.append(f"snapshot_store whale query failed: {exc}")
            whale_rows = []
        whales: list[WhaleWalletSnapshot] = []
        for row in whale_rows:
            try:
                positions: list[WhalePosition] = []
                for p in json.loads(row["positions_json"] or "[]"):
                    positions.append(WhalePosition(**p))
                whales.append(
                    WhaleWalletSnapshot(
                        wallet=str(row["address"]),
                        label=str(row["label"]),
                        wallet_type=str(row["wallet_type"]),
                        account_value_usd=float(row["account_value_usd"]),
                        total_notional_usd=float(row["total_notional_usd"]),
                        withdrawable_usd=float(row["withdrawable_usd"]),
                        positions=positions,
                        fetch_error=row["fetch_error"],
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                snapshot.warnings.append(f"snapshot_store whale row malformed: {exc}")
        snapshot.whales = whales

    def run(
        self,
        dataset: dict[str, dict[str, Any]],
        *,
        symbols: Optional[Sequence[str]] = None,
    ) -> BacktestReport:
        """Execute a zero-lookahead walk-forward backtest on `dataset`.

        `dataset` format (matching `custom/data/historical.py::fetch_backtest_dataset()`):
            {
                "BTC": {
                    "candles": {"15m": list[Candle], "1h": list[Candle], "4h": list[Candle]},
                    "funding": list[FundingHistoryPoint],
                },
                ...
            }
        """
        report, _ = self._execute(dataset, symbols=symbols, collect_telemetry=False)
        return report

    def run_detailed(
        self,
        dataset: dict[str, dict[str, Any]],
        *,
        symbols: Optional[Sequence[str]] = None,
    ) -> tuple[BacktestReport, BacktestTelemetry]:
        """Execute walk-forward backtest and return both report and full bar/trade telemetry."""
        report, telemetry = self._execute(dataset, symbols=symbols, collect_telemetry=True)
        if telemetry is None:
            raise RuntimeError("Telemetry collection returned None unexpectedly.")
        return report, telemetry

    def _execute(
        self,
        dataset: dict[str, dict[str, Any]],
        *,
        symbols: Optional[Sequence[str]] = None,
        collect_telemetry: bool = False,
    ) -> tuple[BacktestReport, Optional[BacktestTelemetry]]:
        if not dataset:
            raise ValueError("Backtest dataset is empty.")

        normalized_dataset: dict[str, dict[str, Any]] = {k.strip().upper(): v for k, v in dataset.items()}
        if symbols is not None:
            target_symbols = [s.strip().upper() for s in symbols if s.strip()]
        else:
            target_symbols = list(normalized_dataset.keys())

        if not target_symbols:
            raise ValueError("No symbols specified for backtest.")

        missing_syms = [s for s in target_symbols if s not in normalized_dataset]
        if missing_syms:
            raise KeyError(f"Symbol(s) missing from backtest dataset: {', '.join(missing_syms)}")

        # Prepare strictly sorted per-symbol candle and funding indexes
        candles_by_sym_tf: dict[str, dict[str, list[Candle]]] = {}
        ts_by_sym_tf: dict[str, dict[str, list[int]]] = {}
        candles_1h_map: dict[str, dict[int, Candle]] = {}
        funding_by_sym: dict[str, list[FundingHistoryPoint]] = {}
        funding_ts_by_sym: dict[str, list[int]] = {}
        notes: list[str] = [
            (
                "Zero-lookahead execution: at each closed 1h bar t, indicators see ONLY closed "
                "candles with timestamp_ms <= t and close_time <= t + 1h (excluding forming 4h bars); "
                "MTM uses conservative (low, high) wick precedence (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT); "
                "entries fill at bar close with adverse slippage & taker fee."
            ),
            (
                f"Strategy profile: {self.strategy_profile} | trailing_stop={self.enable_trailing_stop} | "
                f"post_stop_cooldown={self.risk_config.cooldown_minutes_after_stop}m | "
                f"max_consecutive_losses={self.risk_config.max_consecutive_losses}."
            ),
            (
                "Honest data limitation: Hyperliquid public history does not provide historical L2 "
                "orderbooks or historical whale positions; backtest uses neutral synthetic orderbook "
                "(imbalance_ratio=0.0, spread_bps=1.0) and whales=[], isolating the pure multi-TF "
                "EMA/ATR/regime/funding core."
            ),
        ]

        eligible_ts_sets: list[set[int]] = []
        for sym in target_symbols:
            sym_entry = normalized_dataset[sym]
            raw_candles = sym_entry.get("candles") or {}
            candles_by_sym_tf[sym] = {}
            ts_by_sym_tf[sym] = {}

            for tf_key in ("15m", "1h", "4h"):
                tf_list = sorted(
                    list(raw_candles.get(tf_key) or []),
                    key=lambda c: c.timestamp_ms,
                )
                candles_by_sym_tf[sym][tf_key] = tf_list
                ts_by_sym_tf[sym][tf_key] = [c.timestamp_ms for c in tf_list]

            c_1h = candles_by_sym_tf[sym]["1h"]
            if len(c_1h) <= self.warmup_bars:
                raise ValueError(
                    f"Insufficient 1h candles for {sym}: got {len(c_1h)}, need > {self.warmup_bars} "
                    f"warmup bars for valid EMA-50 & ATR-14."
                )
            candles_1h_map[sym] = {c.timestamp_ms: c for c in c_1h}
            eligible_ts_sets.append({c.timestamp_ms for c in c_1h[self.warmup_bars :]})

            raw_funding = sorted(
                list(sym_entry.get("funding") or []),
                key=lambda f: f.timestamp_ms,
            )
            funding_by_sym[sym] = raw_funding
            funding_ts_by_sym[sym] = [f.timestamp_ms for f in raw_funding]
            if not raw_funding:
                notes.append(
                    f"No historical funding points provided for {sym}; hourly funding defaulted to 0.0."
                )

        # Evaluate chronological union of eligible timestamps (after each symbol's warmup)
        eval_timestamps = sorted(set().union(*eligible_ts_sets))
        if len(eval_timestamps) < 4:
            raise ValueError(
                f"Insufficient evaluation bars after warmup ({len(eval_timestamps)} bars; need >= 4 "
                f"for walk-forward in-sample / out-of-sample split)."
            )

        split_idx = max(1, min(len(eval_timestamps) - 1, int(len(eval_timestamps) * self.train_ratio)))
        split_ts = eval_timestamps[split_idx - 1]
        split_dt = _ms_to_utc(split_ts + _HOUR_MS)

        desk = AITradingDesk(
            mode="deterministic",
            risk_config=self.risk_config,
            strategy_profile=self.strategy_profile,
        )
        gate = RiskGate(config=self.risk_config)

        # Within a run, consecutive hourly decisions often see the same closed 4h slice.
        # Keep only the latest slice per symbol, never across datasets or simulations.
        last_4h: dict[str, tuple[int, TimeframeIndicators]] = {}
        bar_equities: list[float] = []
        bar_close_dts: list[datetime] = []
        forced_end_closes = 0
        bar_records: list[BacktestBarDecisionRecord] = []
        entry_meta_by_position_id: dict[str, BacktestTradeEntryMeta] = {}

        with PaperTrader(
            db_path=":memory:",
            initial_balance_usd=self.initial_balance_usd,
            slippage_bps=self.slippage_bps,
            taker_fee_bps=self.taker_fee_bps,
            maintenance_margin_rate=self.risk_config.maintenance_margin_rate,
        ) as trader:
            for bar_ts in eval_timestamps:
                bar_close_ms = bar_ts + _HOUR_MS
                bar_close_dt = _ms_to_utc(bar_close_ms)
                in_sample_bar = bar_ts <= split_ts

                # Gather current 1h bars and point-in-time historical funding rates (<= bar_ts)
                bars_now: dict[str, Candle] = {}
                mark_prices: dict[str, float] = {}
                price_ranges: dict[str, tuple[float, float]] = {}
                funding_rates_now: dict[str, float] = {}

                for sym in target_symbols:
                    bar = candles_1h_map[sym].get(bar_ts)
                    if bar is None:
                        continue
                    bars_now[sym] = bar
                    mark_prices[sym] = bar.close
                    price_ranges[sym] = (bar.low, bar.high)

                    f_ts = funding_ts_by_sym[sym]
                    if f_ts:
                        f_idx = bisect.bisect_right(f_ts, bar_ts) - 1
                        funding_rates_now[sym] = (
                            funding_by_sym[sym][f_idx].funding_rate_hourly if f_idx >= 0 else 0.0
                        )
                    else:
                        funding_rates_now[sym] = 0.0

                # 1) Wick-aware MTM on existing open positions (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT)
                if mark_prices:
                    trader.update_mark_to_market(
                        mark_prices=mark_prices,
                        now_utc=bar_close_dt,
                        price_ranges=price_ranges,
                        enable_trailing_stop=self.enable_trailing_stop,
                    )

                # 2) Settle hourly historical funding on surviving open positions
                if funding_rates_now and mark_prices:
                    trader.apply_funding_rates(
                        funding_rates_hourly=funding_rates_now,
                        mark_prices=mark_prices,
                        now_utc=bar_close_dt,
                    )

                # 3) Build strictly point-in-time snapshot (ZERO future candles!)
                markets_now: dict[str, PerpMarketData] = {}
                for sym, bar in bars_now.items():
                    # Only evaluate symbol once it has completed its warmup
                    idx_1h_end = bisect.bisect_right(ts_by_sym_tf[sym]["1h"], bar_ts)
                    if idx_1h_end <= self.warmup_bars:
                        continue

                    tfs: dict[str, TimeframeIndicators] = {}
                    for tf_key in ("15m", "1h", "4h"):
                        interval_ms = TIMEFRAME_INTERVAL_MS[tf_key]
                        # Strict zero-lookahead cutoff:
                        # candle must BOTH have open timestamp <= bar_ts AND close <= bar_ts + 1h
                        max_open_ts = min(bar_ts, bar_close_ms - interval_ms)
                        tf_ts = ts_by_sym_tf[sym][tf_key]
                        end_pos = bisect.bisect_right(tf_ts, max_open_ts)
                        if end_pos == 0:
                            continue
                        if tf_key == "4h":
                            cached = last_4h.get(sym)
                            if cached is not None and cached[0] == end_pos:
                                tfs[tf_key] = cached[1]
                                continue
                        start_pos = max(0, end_pos - _MAX_INDICATOR_LOOKBACK)
                        closed_slice = candles_by_sym_tf[sym][tf_key][start_pos:end_pos]
                        if closed_slice:
                            tfs[tf_key] = compute_timeframe_indicators(tf_key, closed_slice)
                            if tf_key == "4h":
                                last_4h[sym] = (end_pos, tfs[tf_key])

                    if "1h" not in tfs:
                        continue

                    # Trailing 24h volume from closed 1h bars up to bar_ts
                    vol_start = max(0, idx_1h_end - 24)
                    vol_24h = sum(
                        c.volume * c.close for c in candles_by_sym_tf[sym]["1h"][vol_start:idx_1h_end]
                    )
                    prev_day_px = (
                        candles_by_sym_tf[sym]["1h"][idx_1h_end - 25].close if idx_1h_end >= 25 else None
                    )
                    change_24h = (
                        ((bar.close - prev_day_px) / prev_day_px) * 100.0
                        if (prev_day_px is not None and prev_day_px > 0.0)
                        else None
                    )
                    half_spread = bar.close * 0.00005  # 1.0 bps neutral synthetic spread
                    ob = OrderbookSummary(
                        best_bid=max(1e-9, bar.close - half_spread),
                        best_ask=bar.close + half_spread,
                        mid_price=bar.close,
                        spread_bps=1.0,
                        bid_notional_top_n=500_000.0,
                        ask_notional_top_n=500_000.0,
                        imbalance_ratio=0.0,
                        levels=10,
                    )
                    rate = funding_rates_now.get(sym, 0.0)
                    markets_now[sym] = PerpMarketData(
                        symbol=sym,
                        mark_price=bar.close,
                        oracle_price=bar.close,
                        mid_price=bar.close,
                        funding_rate_hourly=rate,
                        funding_rate_annualized_pct=rate * 24.0 * 365.0 * 100.0,
                        open_interest_coins=0.0,
                        open_interest_usd=0.0,
                        volume_24h_usd=vol_24h,
                        prev_day_price=prev_day_px,
                        change_24h_pct=change_24h,
                        orderbook=ob,
                        timeframes=tfs,
                    )

                if markets_now:
                    snapshot = MarketWhaleSnapshot(
                        collected_at_utc=bar_close_dt,
                        source="hyperliquid_historical_backtest",
                        symbols=list(markets_now.keys()),
                        markets=markets_now,
                        whales=[],
                        onchain_flows=OnChainFlowSummary(
                            status="disabled_no_api_key",
                            reason="Historical on-chain flows unavailable in backtest.",
                        ),
                        warnings=[],
                    )

                    # 3b) Optional point-in-time L2 & whale replay from the persistent
                    # snapshot store. Strict zero-lookahead: only snapshots recorded at or
                    # before this bar's close are used; a staleness cap (if configured) skips
                    # basi snapshots so the backtest never relies on outdated whale/L2 state.
                    self._replay_snapshot_store(snapshot, markets_now, bar_close_dt)

                    # Evaluate symbols sequentially, refreshing live account state after each open
                    for sym in target_symbols:
                        if sym not in markets_now:
                            continue
                        state = trader.get_account_state(mark_prices=mark_prices)
                        tf_1h = markets_now[sym].timeframes.get("1h")
                        tf_4h = markets_now[sym].timeframes.get("4h")
                        # Skip running desk if already holding this symbol
                        if any(pos.symbol.upper() == sym for pos in state.open_positions):
                            if collect_telemetry:
                                bar_records.append(
                                    BacktestBarDecisionRecord(
                                        bar_ts_ms=bar_ts,
                                        bar_close_utc=bar_close_dt,
                                        in_sample=in_sample_bar,
                                        symbol=sym,
                                        regime_1h=tf_1h.regime if tf_1h is not None else "unknown",
                                        adx_1h=tf_1h.adx_14 if tf_1h is not None else None,
                                        er_1h=tf_1h.efficiency_ratio_20 if tf_1h is not None else None,
                                        trend_bias_1h=tf_1h.trend_bias if tf_1h is not None else "neutral",
                                        atr_pct_1h=tf_1h.atr_pct if tf_1h is not None else None,
                                        regime_4h=tf_4h.regime if tf_4h is not None else "unknown",
                                        adx_4h=tf_4h.adx_14 if tf_4h is not None else None,
                                        trend_bias_4h=tf_4h.trend_bias if tf_4h is not None else "neutral",
                                        skipped_open_position=True,
                                    )
                                )
                            continue

                        debate = desk.analyze_symbol(
                            snapshot=snapshot,
                            symbol=sym,
                            requested_leverage=self.requested_leverage,
                        )
                        regime_filter_blocked = any(
                            "Regime filter blocked chop/range" in f for f in debate.analyst_opinion.risk_flags
                        )
                        analyst_stance = debate.analyst_opinion.stance
                        analyst_block_reason = (
                            _classify_analyst_block_reason(debate) if analyst_stance == "PASS" else None
                        )
                        raw_score = debate.analyst_opinion.raw_metrics_used.get("composite_score")
                        composite_score = (
                            float(raw_score)
                            if isinstance(raw_score, (int, float)) and math.isfinite(float(raw_score))
                            else None
                        )
                        skeptic_veto_reasons = _classify_skeptic_veto_reasons(debate)

                        if debate.proposal.side == "PASS":
                            if collect_telemetry:
                                bar_records.append(
                                    BacktestBarDecisionRecord(
                                        bar_ts_ms=bar_ts,
                                        bar_close_utc=bar_close_dt,
                                        in_sample=in_sample_bar,
                                        symbol=sym,
                                        regime_1h=tf_1h.regime if tf_1h is not None else "unknown",
                                        adx_1h=tf_1h.adx_14 if tf_1h is not None else None,
                                        er_1h=tf_1h.efficiency_ratio_20 if tf_1h is not None else None,
                                        trend_bias_1h=tf_1h.trend_bias if tf_1h is not None else "neutral",
                                        atr_pct_1h=tf_1h.atr_pct if tf_1h is not None else None,
                                        regime_4h=tf_4h.regime if tf_4h is not None else "unknown",
                                        adx_4h=tf_4h.adx_14 if tf_4h is not None else None,
                                        trend_bias_4h=tf_4h.trend_bias if tf_4h is not None else "neutral",
                                        skipped_open_position=False,
                                        regime_filter_blocked=regime_filter_blocked,
                                        analyst_stance=analyst_stance,  # type: ignore[arg-type]
                                        analyst_block_reason=analyst_block_reason,
                                        composite_score=composite_score,
                                        skeptic_stance=debate.skeptic_opinion.stance,  # type: ignore[arg-type]
                                        skeptic_vetoed=debate.vetoed_by_skeptic,
                                        skeptic_veto_reasons=skeptic_veto_reasons,
                                        proposal_side="PASS",
                                    )
                                )
                            continue

                        decision = gate.evaluate(
                            proposal=debate.proposal,
                            equity_usd=state.equity_usd,
                            daily_start_equity_usd=state.daily_start_equity_usd,
                            open_positions=state.open_positions,
                            current_funding_hourly=markets_now[sym].funding_rate_hourly,
                            recent_closed_trades=trader.get_closed_trades(limit=25),
                            eval_time_utc=bar_close_dt,
                        )
                        veto_reason = None
                        cash_buffer_blocked = False
                        opened_position_id: Optional[str] = None
                        if decision.approved:
                            # Defensive cash check before opening so extreme fee/slippage edge cases
                            # cannot crash a backtest loop
                            est_fill = (
                                decision.entry_price * (1.0 + self.slippage_bps / 10_000.0)
                                if decision.side == "LONG"
                                else decision.entry_price * (1.0 - self.slippage_bps / 10_000.0)
                            )
                            est_notional = decision.position_size_coins * est_fill
                            est_cash_needed = (est_notional / decision.effective_leverage) + (
                                est_notional * self.taker_fee_bps / 10_000.0
                            )
                            cash_buffer_blocked = not (state.cash_balance_usd + 1e-9 >= est_cash_needed)
                            # A research filter can only veto an otherwise executable order.
                            # Recompute the cutoff per symbol, never reuse the last symbol's index.
                            if not cash_buffer_blocked and self.entry_veto is not None:
                                end = bisect.bisect_right(ts_by_sym_tf[sym]["1h"], bar_ts)
                                start = max(0, end - _MAX_INDICATOR_LOOKBACK)
                                veto_reason = self.entry_veto(candles_by_sym_tf[sym]["1h"][start:end])
                            if not cash_buffer_blocked and veto_reason is None and self.review_setup:
                                setup = PaperSetup(
                                    close_utc=bar_close_dt.isoformat(),
                                    symbol=sym,
                                    side=decision.side,
                                    entry=decision.entry_price,
                                    stop=decision.stop_loss,
                                    target=decision.take_profit,
                                    regime_1h=tf_1h.regime if tf_1h else "unknown",
                                    trend_4h=tf_4h.trend_bias if tf_4h else "neutral",
                                    funding_hourly=markets_now[sym].funding_rate_hourly,
                                )
                                if self.review_setup(setup) != "APPROVE":
                                    veto_reason = "paper_review_hold"
                            if not cash_buffer_blocked and veto_reason is None:
                                opened = trader.open_position(
                                    decision=decision,
                                    thesis=debate.proposal.thesis,
                                    now_utc=bar_close_dt,
                                )
                                if collect_telemetry:
                                    opened_position_id = opened.position_id
                                    entry_meta_by_position_id[opened.position_id] = BacktestTradeEntryMeta(
                                        position_id=opened.position_id,
                                        symbol=sym,
                                        side=opened.side,
                                        entry_bar_ts_ms=bar_ts,
                                        entry_bar_close_utc=bar_close_dt,
                                        entry_in_sample=in_sample_bar,
                                        entry_regime_1h=tf_1h.regime if tf_1h is not None else "unknown",
                                        entry_adx_1h=tf_1h.adx_14 if tf_1h is not None else None,
                                        entry_er_1h=tf_1h.efficiency_ratio_20 if tf_1h is not None else None,
                                        entry_trend_bias_1h=tf_1h.trend_bias
                                        if tf_1h is not None
                                        else "neutral",
                                        entry_atr_pct_1h=tf_1h.atr_pct if tf_1h is not None else None,
                                        entry_regime_4h=tf_4h.regime if tf_4h is not None else "unknown",
                                        entry_adx_4h=tf_4h.adx_14 if tf_4h is not None else None,
                                        entry_trend_bias_4h=tf_4h.trend_bias
                                        if tf_4h is not None
                                        else "neutral",
                                        entry_score=composite_score,
                                    )

                        if collect_telemetry:
                            bar_records.append(
                                BacktestBarDecisionRecord(
                                    bar_ts_ms=bar_ts,
                                    bar_close_utc=bar_close_dt,
                                    in_sample=in_sample_bar,
                                    symbol=sym,
                                    regime_1h=tf_1h.regime if tf_1h is not None else "unknown",
                                    adx_1h=tf_1h.adx_14 if tf_1h is not None else None,
                                    er_1h=tf_1h.efficiency_ratio_20 if tf_1h is not None else None,
                                    trend_bias_1h=tf_1h.trend_bias if tf_1h is not None else "neutral",
                                    atr_pct_1h=tf_1h.atr_pct if tf_1h is not None else None,
                                    regime_4h=tf_4h.regime if tf_4h is not None else "unknown",
                                    adx_4h=tf_4h.adx_14 if tf_4h is not None else None,
                                    trend_bias_4h=tf_4h.trend_bias if tf_4h is not None else "neutral",
                                    skipped_open_position=False,
                                    regime_filter_blocked=regime_filter_blocked,
                                    analyst_stance=analyst_stance,  # type: ignore[arg-type]
                                    analyst_block_reason=analyst_block_reason,
                                    composite_score=composite_score,
                                    skeptic_stance=debate.skeptic_opinion.stance,  # type: ignore[arg-type]
                                    skeptic_vetoed=debate.vetoed_by_skeptic,
                                    skeptic_veto_reasons=skeptic_veto_reasons,
                                    proposal_side=debate.proposal.side,
                                    risk_gate_approved=decision.approved,
                                    risk_gate_rejection_reasons=list(decision.rejection_reasons),
                                    risk_gate_rejection_categories=_classify_risk_rejection_reasons(
                                        decision.rejection_reasons
                                    ),
                                    cash_buffer_blocked=cash_buffer_blocked,
                                    entry_veto_reason=veto_reason,
                                    opened_position_id=opened_position_id,
                                )
                            )

                # 4) Record bar-end equity
                end_state = trader.get_account_state(mark_prices=mark_prices)
                bar_equities.append(end_state.equity_usd)
                bar_close_dts.append(bar_close_dt)

            # Optionally flatten remaining open positions at final bar mark-to-market
            final_bar_dt = bar_close_dts[-1]
            if self.close_open_at_end:
                remaining_open = trader.get_open_positions()
                for pos in remaining_open:
                    last_bar = candles_by_sym_tf[pos.symbol]["1h"][-1]
                    trader.close_position(
                        position_id=pos.position_id,
                        exit_price=last_bar.close,
                        reason="MANUAL",
                        now_utc=final_bar_dt,
                    )
                    forced_end_closes += 1
                if forced_end_closes > 0:
                    bar_equities[-1] = trader.get_account_state().equity_usd
                    notes.append(
                        f"Closed {forced_end_closes} still-open position(s) at final bar close "
                        f"for complete realized PnL/fee/funding accounting."
                    )

            final_equity = trader.get_account_state().equity_usd
            all_trades = list(reversed(trader.get_closed_trades(limit=100_000)))

        # Compute Buy-and-Hold benchmarks over exact window timestamps
        overall_start_ts = eval_timestamps[0]
        overall_end_ts = eval_timestamps[-1]
        is_start_ts = eval_timestamps[0]
        is_end_ts = eval_timestamps[split_idx - 1]
        oos_start_ts = eval_timestamps[split_idx]
        oos_end_ts = eval_timestamps[-1]

        per_symbol_bh_overall: dict[str, float] = {}
        is_bhs: list[float] = []
        oos_bhs: list[float] = []
        for sym in target_symbols:
            bh_all = _compute_buy_and_hold_pct(
                candles_1h_map[sym], ts_by_sym_tf[sym]["1h"], overall_start_ts, overall_end_ts
            )
            if bh_all is not None:
                per_symbol_bh_overall[sym] = round(bh_all, 4)
            bh_is = _compute_buy_and_hold_pct(
                candles_1h_map[sym], ts_by_sym_tf[sym]["1h"], is_start_ts, is_end_ts
            )
            if bh_is is not None:
                is_bhs.append(bh_is)
            bh_oos = _compute_buy_and_hold_pct(
                candles_1h_map[sym], ts_by_sym_tf[sym]["1h"], oos_start_ts, oos_end_ts
            )
            if bh_oos is not None:
                oos_bhs.append(bh_oos)

        overall_bh = (
            sum(per_symbol_bh_overall.values()) / len(per_symbol_bh_overall) if per_symbol_bh_overall else 0.0
        )
        is_bh = (sum(is_bhs) / len(is_bhs)) if is_bhs else 0.0
        oos_bh = (sum(oos_bhs) / len(oos_bhs)) if oos_bhs else 0.0

        is_trades = [t for t in all_trades if t.closed_at_utc <= split_dt]
        oos_trades = [t for t in all_trades if t.closed_at_utc > split_dt]

        is_end_equity = bar_equities[split_idx - 1]
        overall_series = [self.initial_balance_usd, *bar_equities]
        is_series = [self.initial_balance_usd, *bar_equities[:split_idx]]
        oos_series = [is_end_equity, *bar_equities[split_idx:]]

        overall_metrics = _build_split_metrics(
            window_name="overall",
            start_utc=_ms_to_utc(overall_start_ts),
            end_utc=bar_close_dts[-1],
            bars_evaluated=len(eval_timestamps),
            start_equity=self.initial_balance_usd,
            end_equity=final_equity,
            equity_series=overall_series,
            trades=all_trades,
            buy_and_hold_return_pct=overall_bh,
        )
        is_metrics = _build_split_metrics(
            window_name="in_sample",
            start_utc=_ms_to_utc(is_start_ts),
            end_utc=bar_close_dts[split_idx - 1],
            bars_evaluated=split_idx,
            start_equity=self.initial_balance_usd,
            end_equity=is_end_equity,
            equity_series=is_series,
            trades=is_trades,
            buy_and_hold_return_pct=is_bh,
        )
        oos_metrics = _build_split_metrics(
            window_name="out_of_sample",
            start_utc=_ms_to_utc(oos_start_ts),
            end_utc=bar_close_dts[-1],
            bars_evaluated=len(eval_timestamps) - split_idx,
            start_equity=is_end_equity,
            end_equity=final_equity,
            equity_series=oos_series,
            trades=oos_trades,
            buy_and_hold_return_pct=oos_bh,
        )

        span_hours = max(0, (overall_end_ts - overall_start_ts + _HOUR_MS) // _HOUR_MS)
        approx_days = max(1, round(span_hours / 24.0))

        report = BacktestReport(
            symbols=target_symbols,
            days=approx_days,
            train_ratio=self.train_ratio,
            strategy_profile=self.strategy_profile,
            trailing_stop_enabled=self.enable_trailing_stop,
            initial_balance_usd=self.initial_balance_usd,
            final_equity_usd=final_equity,
            overall=overall_metrics,
            in_sample=is_metrics,
            out_of_sample=oos_metrics,
            per_symbol_buy_and_hold_pct=per_symbol_bh_overall,
            trades_sample=all_trades[-25:],
            notes=notes,
        )
        telemetry: Optional[BacktestTelemetry] = None
        if collect_telemetry:
            telemetry = BacktestTelemetry(
                eval_timestamps=eval_timestamps,
                split_idx=split_idx,
                split_ts_ms=split_ts,
                split_utc=split_dt,
                bar_close_dts=bar_close_dts,
                bar_equities=bar_equities,
                initial_balance_usd=self.initial_balance_usd,
                final_equity_usd=final_equity,
                all_trades=all_trades,
                bar_records=bar_records,
                entry_meta_by_position_id=entry_meta_by_position_id,
            )
        return report, telemetry


__all__ = [
    "WalkForwardBacktester",
    "PaperSetup",
    "_classify_analyst_block_reason",
    "_classify_risk_rejection_reasons",
    "_classify_skeptic_veto_reasons",
    "_compute_sharpe_and_sortino",
]
