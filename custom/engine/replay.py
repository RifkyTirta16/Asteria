"""M7 Interactive Replay Engine — Strict Zero-Lookahead Frame Builder.

Reconstructs exact point-in-time replay frames from a frozen M5 Strategy Arena
run (`ArenaRunResult`) and its stored closed-candle + funding dataset:
- Strictly enforces zero-lookahead: every candle, equity point, decision,
  trade, marker, and mark price is bounded by `cursor_close_utc`.
- `ReplayOpenPosition` intentionally omits any future exit fields
  (`exit_time_utc`, `exit_price`, `close_reason`, realized `net_pnl_usd`).
- `final_matches_frozen_run` stays `None` for all intermediate bars and is
  evaluated only at the final bar (`cursor == total_bars - 1`).
- Pure, deterministic, read-only, and strictly paper-only (`PAPER_REPLAY_ONLY = True`).
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from typing import Any, Final, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from custom.data.schemas import Candle
from custom.engine.arena import (
    NO_AUTO_PROMOTION,
    PAPER_ARENA_ONLY,
    ArenaDecisionRecord,
    ArenaEquityPoint,
    ArenaRunResult,
    ArenaTradeRecord,
    compute_dataset_hash,
)
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.models import StrategyProfileLiteral
from custom.engine.paper_trader import PAPER_TRADING_ONLY

PAPER_REPLAY_ONLY: Final[bool] = True
_HOUR_MS: Final[int] = 3_600_000
_RECENT_DECISIONS_LIMIT: Final[int] = 15


class _ReplayStrictBaseModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)


class ReplayCandlePoint(_ReplayStrictBaseModel):
    time: int
    close_time_utc: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    is_warmup: bool


class ReplayChartMarker(_ReplayStrictBaseModel):
    time: int
    kind: Literal["entry", "exit"]
    order_key: str
    symbol: str
    side: str
    label: str
    price: float
    close_reason: Optional[str] = None
    net_pnl_usd: Optional[float] = None


class ReplayOpenPosition(_ReplayStrictBaseModel):
    """Point-in-time open position with zero future exit metadata."""

    order_key: str
    symbol: str
    side: str
    entry_time_utc: str
    entry_price: float
    mark_price: float
    unrealized_return_pct: float
    entry_regime_1h: str
    in_sample: bool


class ReplayRunningMetrics(_ReplayStrictBaseModel):
    bars_elapsed: int
    current_equity_usd: float
    current_drawdown_pct: float
    running_net_return_pct: float
    running_max_drawdown_pct: float
    running_exposure_pct: float
    closed_trades_count: int
    wins: int
    losses: int
    win_rate_pct: Optional[float] = None
    realized_pnl_usd: float
    cumulative_fees_usd: float
    cumulative_funding_usd: float


class ReplayParticipantSnapshot(_ReplayStrictBaseModel):
    profile: StrategyProfileLiteral
    is_baseline: bool
    current_regime_1h: str
    open_exposure: bool
    running_metrics: ReplayRunningMetrics
    equity_curve: list[ArenaEquityPoint] = Field(default_factory=list)
    open_positions: list[ReplayOpenPosition] = Field(default_factory=list)
    closed_trades: list[ArenaTradeRecord] = Field(default_factory=list)
    current_bar_decisions: list[ArenaDecisionRecord] = Field(default_factory=list)
    recent_decisions: list[ArenaDecisionRecord] = Field(default_factory=list)
    decisions_evaluated_count: int
    markers: list[ReplayChartMarker] = Field(default_factory=list)


class ReplaySnapshotResponse(_ReplayStrictBaseModel):
    run_id: str
    dataset_hash: str
    assumptions_fingerprint: str
    incomplete: bool
    symbols: list[str]
    active_symbol: str
    interval: str
    initial_balance_usd: float
    cursor: int
    total_bars: int
    split_index: Optional[int] = None
    split_utc: str
    bar_close_utc: str
    in_sample: bool
    is_final_bar: bool
    final_matches_frozen_run: Optional[bool] = None
    replay_state_hash: str
    candles: list[ReplayCandlePoint] = Field(default_factory=list)
    participants: list[ReplayParticipantSnapshot] = Field(default_factory=list)
    paper_only: bool = True
    no_auto_promotion: bool = True


def _parse_iso_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _ms_to_iso_utc(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).isoformat()


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _directional_return_pct(side: str, entry_price: float, mark_price: float) -> float:
    if entry_price <= 0.0 or not math.isfinite(entry_price) or not math.isfinite(mark_price):
        return 0.0
    raw = (mark_price - entry_price) / entry_price * 100.0
    signed = -raw if side.upper() == "SHORT" else raw
    return round(float(signed), 4)


def _matches_overall_metrics(
    *,
    running: ReplayRunningMetrics,
    open_positions_count: int,
    overall: Any,
) -> bool:
    return (
        open_positions_count == 0
        and abs(running.current_equity_usd - float(overall.end_equity_usd)) <= 1e-3
        and abs(running.running_net_return_pct - float(overall.net_return_pct)) <= 0.01
        and abs(running.running_max_drawdown_pct - float(overall.max_drawdown_pct)) <= 0.01
        and running.closed_trades_count == int(overall.total_trades)
        and running.wins == int(overall.winning_trades)
        and running.losses == int(overall.losing_trades)
        and abs(running.cumulative_fees_usd - float(overall.total_fees_usd)) <= 0.01
        and abs(running.cumulative_funding_usd - float(overall.total_funding_usd)) <= 0.01
    )


def build_replay_frame(
    result: ArenaRunResult,
    dataset: dict[str, dict[str, Any]],
    *,
    cursor: int = 0,
    symbol: Optional[str] = None,
) -> ReplaySnapshotResponse:
    """Build a single point-in-time replay frame strictly bounded at `cursor`."""
    if not (
        PAPER_REPLAY_ONLY
        and PAPER_ARENA_ONLY
        and NO_AUTO_PROMOTION
        and PAPER_TRADING_ONLY
        and PAPER_COPILOT_ONLY
        and LIVE_EXECUTION_HARD_DISABLED
    ):
        raise RuntimeError("PAPER_REPLAY_ONLY safety invariant violated.")

    manifest = result.manifest
    normalized_dataset = {k.strip().upper(): v for k, v in dataset.items()}
    actual_hash = compute_dataset_hash(normalized_dataset, manifest.symbols)
    if actual_hash != manifest.dataset_hash:
        raise ValueError(
            f"Dataset hash mismatch for replay run {manifest.run_id}: "
            f"expected {manifest.dataset_hash}, got {actual_hash}."
        )

    if not result.participants:
        raise ValueError(f"Arena run {manifest.run_id} contains no participants.")

    base_curve = result.participants[0].equity_curve
    total_bars = len(base_curve)
    if total_bars == 0:
        raise ValueError(f"Arena run {manifest.run_id} contains no evaluation bars.")
    if cursor < 0 or cursor >= total_bars:
        raise ValueError(f"Replay cursor {cursor} out of range [0, {total_bars - 1}].")

    allowed_symbols = [s.strip().upper() for s in manifest.symbols]
    if symbol is None or not symbol.strip():
        active_symbol = allowed_symbols[0]
    else:
        requested = symbol.strip().upper()
        if requested not in allowed_symbols:
            raise ValueError(
                f"Symbol '{requested}' is not part of Arena run {manifest.run_id} "
                f"(allowed: {', '.join(allowed_symbols)})."
            )
        active_symbol = requested

    cursor_point = base_curve[cursor]
    cursor_close_dt = _parse_iso_utc(cursor_point.timestamp_utc)
    cursor_close_ms = int(round(cursor_close_dt.timestamp() * 1000))
    first_eval_close_ms = int(round(_parse_iso_utc(base_curve[0].timestamp_utc).timestamp() * 1000))

    raw_split_idx = next((idx for idx, pt in enumerate(base_curve) if not pt.in_sample), None)
    split_index = raw_split_idx if raw_split_idx is not None else None

    mark_prices: dict[str, float] = {}
    visible_candles_active: list[ReplayCandlePoint] = []
    for sym in allowed_symbols:
        entry = normalized_dataset.get(sym, {})
        raw_1h: list[Candle] = sorted(
            list((entry.get("candles") or {}).get("1h") or []),
            key=lambda c: c.timestamp_ms,
        )
        closed_1h = [c for c in raw_1h if int(c.timestamp_ms) + _HOUR_MS <= cursor_close_ms]
        if closed_1h:
            mark_prices[sym] = float(closed_1h[-1].close)
        if sym == active_symbol:
            visible_candles_active = [
                ReplayCandlePoint(
                    time=int(c.timestamp_ms // 1000),
                    close_time_utc=_ms_to_iso_utc(int(c.timestamp_ms) + _HOUR_MS),
                    open=round(float(c.open), 8),
                    high=round(float(c.high), 8),
                    low=round(float(c.low), 8),
                    close=round(float(c.close), 8),
                    volume=round(float(c.volume), 8),
                    is_warmup=(int(c.timestamp_ms) + _HOUR_MS) < first_eval_close_ms,
                )
                for c in closed_1h
            ]

    is_final_bar = cursor == total_bars - 1
    initial_balance = float(manifest.initial_balance_usd)
    all_final_match = True
    participant_snapshots: list[ReplayParticipantSnapshot] = []

    for p in result.participants:
        sliced_curve = list(p.equity_curve[: cursor + 1])
        latest_pt = sliced_curve[-1]
        current_equity = float(latest_pt.equity_usd)
        current_dd = float(latest_pt.drawdown_pct)
        running_net_return_pct = (
            ((current_equity - initial_balance) / initial_balance * 100.0) if initial_balance > 0.0 else 0.0
        )
        running_max_dd = max((float(pt.drawdown_pct) for pt in sliced_curve), default=0.0)
        exposed_bars = sum(1 for pt in sliced_curve if pt.open_exposure)
        running_exposure_pct = (exposed_bars / len(sliced_curve) * 100.0) if sliced_curve else 0.0

        closed_trades: list[ArenaTradeRecord] = []
        open_positions: list[ReplayOpenPosition] = []
        markers: list[ReplayChartMarker] = []

        for tr in p.trades:
            entry_dt = _parse_iso_utc(tr.entry_time_utc)
            exit_dt = _parse_iso_utc(tr.exit_time_utc)
            if entry_dt > cursor_close_dt:
                continue

            if exit_dt <= cursor_close_dt:
                closed_trades.append(tr)
                if tr.symbol.upper() == active_symbol:
                    markers.append(
                        ReplayChartMarker(
                            time=int(entry_dt.timestamp()) - 3600,
                            kind="entry",
                            order_key=tr.order_key,
                            symbol=tr.symbol,
                            side=tr.side,
                            label=f"IN {tr.side.upper()}",
                            price=round(float(tr.entry_price), 6),
                        )
                    )
                    markers.append(
                        ReplayChartMarker(
                            time=int(exit_dt.timestamp()) - 3600,
                            kind="exit",
                            order_key=tr.order_key,
                            symbol=tr.symbol,
                            side=tr.side,
                            label=f"OUT {tr.close_reason}",
                            price=round(float(tr.exit_price), 6),
                            close_reason=tr.close_reason,
                            net_pnl_usd=round(float(tr.net_pnl_usd), 4),
                        )
                    )
            else:
                sym_upper = tr.symbol.upper()
                mark_px = mark_prices.get(sym_upper, float(tr.entry_price))
                open_positions.append(
                    ReplayOpenPosition(
                        order_key=tr.order_key,
                        symbol=tr.symbol,
                        side=tr.side,
                        entry_time_utc=tr.entry_time_utc,
                        entry_price=round(float(tr.entry_price), 6),
                        mark_price=round(float(mark_px), 6),
                        unrealized_return_pct=_directional_return_pct(
                            tr.side, float(tr.entry_price), mark_px
                        ),
                        entry_regime_1h=tr.entry_regime_1h,
                        in_sample=bool(tr.in_sample),
                    )
                )
                if sym_upper == active_symbol:
                    markers.append(
                        ReplayChartMarker(
                            time=int(entry_dt.timestamp()) - 3600,
                            kind="entry",
                            order_key=tr.order_key,
                            symbol=tr.symbol,
                            side=tr.side,
                            label=f"IN {tr.side.upper()}",
                            price=round(float(tr.entry_price), 6),
                        )
                    )

        # lightweight-charts requires markers sorted strictly ascending by timestamp.
        markers.sort(key=lambda m: (m.time, 0 if m.kind == "entry" else 1, m.order_key))

        wins = sum(1 for tr in closed_trades if float(tr.net_pnl_usd) > 0.0)
        losses = sum(1 for tr in closed_trades if float(tr.net_pnl_usd) <= 0.0)
        closed_count = len(closed_trades)
        win_rate_pct = round((wins / closed_count) * 100.0, 2) if closed_count > 0 else None
        realized_pnl = round(sum(float(tr.net_pnl_usd) for tr in closed_trades), 4)
        cumulative_fees = round(sum(float(tr.fees_usd) for tr in closed_trades), 4)
        cumulative_funding = round(sum(float(tr.funding_usd) for tr in closed_trades), 4)

        running = ReplayRunningMetrics(
            bars_elapsed=len(sliced_curve),
            current_equity_usd=round(current_equity, 4),
            current_drawdown_pct=round(current_dd, 4),
            running_net_return_pct=round(running_net_return_pct, 4),
            running_max_drawdown_pct=round(running_max_dd, 4),
            running_exposure_pct=round(running_exposure_pct, 2),
            closed_trades_count=closed_count,
            wins=wins,
            losses=losses,
            win_rate_pct=win_rate_pct,
            realized_pnl_usd=realized_pnl,
            cumulative_fees_usd=cumulative_fees,
            cumulative_funding_usd=cumulative_funding,
        )

        if is_final_bar and not _matches_overall_metrics(
            running=running,
            open_positions_count=len(open_positions),
            overall=p.overall,
        ):
            all_final_match = False

        evaluated_decisions = [
            d for d in p.decisions if _parse_iso_utc(d.bar_close_utc) <= cursor_close_dt
        ]
        current_bar_decisions = [
            d for d in evaluated_decisions if _parse_iso_utc(d.bar_close_utc) == cursor_close_dt
        ]
        recent_decisions = list(reversed(evaluated_decisions[-_RECENT_DECISIONS_LIMIT:]))

        participant_snapshots.append(
            ReplayParticipantSnapshot(
                profile=p.profile,
                is_baseline=(p.profile == result.baseline_profile),
                current_regime_1h=latest_pt.regime_1h,
                open_exposure=bool(latest_pt.open_exposure),
                running_metrics=running,
                equity_curve=sliced_curve,
                open_positions=open_positions,
                closed_trades=closed_trades,
                current_bar_decisions=current_bar_decisions,
                recent_decisions=recent_decisions,
                decisions_evaluated_count=len(evaluated_decisions),
                markers=markers,
            )
        )

    final_matches: Optional[bool] = all_final_match if is_final_bar else None

    frame_payload: dict[str, Any] = {
        "run_id": manifest.run_id,
        "dataset_hash": manifest.dataset_hash,
        "assumptions_fingerprint": manifest.assumptions_fingerprint,
        "incomplete": bool(manifest.incomplete),
        "symbols": allowed_symbols,
        "active_symbol": active_symbol,
        "interval": manifest.interval,
        "initial_balance_usd": round(initial_balance, 4),
        "cursor": int(cursor),
        "total_bars": total_bars,
        "split_index": split_index,
        "split_utc": manifest.split_utc,
        "bar_close_utc": cursor_point.timestamp_utc,
        "in_sample": bool(cursor_point.in_sample),
        "is_final_bar": is_final_bar,
        "final_matches_frozen_run": final_matches,
        "candles": [c.model_dump(mode="json") for c in visible_candles_active],
        "participants": [ps.model_dump(mode="json") for ps in participant_snapshots],
        "paper_only": True,
        "no_auto_promotion": True,
    }
    state_hash = _canonical_sha256(frame_payload)

    return ReplaySnapshotResponse(
        replay_state_hash=state_hash,
        **frame_payload,
    )


__all__ = [
    "PAPER_REPLAY_ONLY",
    "ReplayCandlePoint",
    "ReplayChartMarker",
    "ReplayOpenPosition",
    "ReplayParticipantSnapshot",
    "ReplayRunningMetrics",
    "ReplaySnapshotResponse",
    "build_replay_frame",
]
