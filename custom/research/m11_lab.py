"""M11 · compare local vetoes on one fixed, chronological BTC cohort. Offline except for loopback."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from math import fsum, isclose
from pathlib import Path
from typing import ClassVar

from custom.engine.backtester import PaperSetup
from custom.engine.models import BacktestTradeEntryMeta
from custom.research import m10_benchmark as benchmark
from custom.research import m11_local as local
from custom.research.m10_dataset import load_and_verify_versioned_dataset
from custom.research.m10_diagnostics import explain_trade
from custom.research.m11_report import report


def features(setup: PaperSetup, meta: BacktestTradeEntryMeta):
    """Explicit allowlist. No label, account, exact price, calendar time or future bar."""

    def rounded(value):
        return None if value is None else round(value, 3)

    return {
        "direction": setup.side,
        "regime_1h": setup.regime_1h,
        "trend_1h": meta.entry_trend_bias_1h,
        "trend_4h": setup.trend_4h,
        "adx_1h": rounded(meta.entry_adx_1h),
        "adx_4h": rounded(meta.entry_adx_4h),
        "efficiency_1h": rounded(meta.entry_er_1h),
        "atr_pct_1h": rounded(meta.entry_atr_pct_1h),
        "stop_bps": rounded(abs(setup.stop / setup.entry - 1) * 10000),
        "target_bps": rounded(abs(setup.target / setup.entry - 1) * 10000),
        "funding_bps": rounded(setup.funding_hourly * 10000),
        "round_trip_cost_bps": 2
        * (benchmark._PROTOCOL["taker_fee_bps"] + benchmark._PROTOCOL["slippage_bps"]),
    }


@dataclass
class Window:
    profile: ClassVar[str] = "regime_filtered"
    manifest: dict
    dataset: dict
    start: int
    setups: list[PaperSetup] = field(default_factory=list)
    signals: list[dict] = field(default_factory=list)
    control: dict = field(default_factory=dict)
    outcomes: list[dict] = field(default_factory=list)

    @property
    def split(self):
        return self.manifest["splits"]["test"]

    def run(self, reviewer=None, multiplier=1):
        engine, frames = benchmark.prepare_window(
            self.dataset, ["BTC"], self.profile, self.start, self.split["end_ms"], multiplier
        )
        engine.review_setup = reviewer
        report, trace = engine.run_detailed(frames, symbols=["BTC"])
        metrics = report.overall
        benchmark.check_window(metrics, self.split)
        pnl = fsum(t.realized_pnl_usd for t in trace.all_trades)
        if not isclose(pnl, trace.final_equity_usd - trace.initial_balance_usd, abs_tol=1e-6):
            raise ValueError("Unreconciled simulated portfolio")
        return {
            "trades": metrics.total_trades,
            "wins": metrics.wins,
            "losses": metrics.losses,
            "net_usd": pnl,
            "return_pct": metrics.net_return_pct,
            "max_drawdown_pct": metrics.max_drawdown_pct,
        }, trace


def baseline(manifest, dataset):
    _, start = benchmark._checked_windows(dataset, manifest, None)
    if "BTC" not in manifest["symbols"]:
        raise ValueError("Missing BTC")
    window = Window(manifest, dataset, start)

    def capture(setup):
        window.setups.append(setup)
        return "APPROVE"

    window.control, trace = window.run(capture)
    for setup, trade in zip(window.setups, trace.all_trades, strict=True):
        meta = trace.entry_meta_by_position_id[trade.position_id]
        if (setup.symbol, setup.close_utc, setup.side) != (
            trade.symbol,
            trade.opened_at_utc.isoformat(),
            trade.side,
        ):
            raise ValueError("Unexpected entry order")
        window.signals.append(
            {
                "id": manifest["dataset_id"] + "/" + setup.close_utc,
                "features": features(setup, meta),
            }
        )
        window.outcomes.append(explain_trade(trade, meta))
    return window


def cohort(paths):
    windows = [baseline(*load_and_verify_versioned_dataset(p)) for p in paths]
    windows.sort(key=lambda w: w.split["start_ms"])
    if any(a.split["end_ms"] >= b.split["start_ms"] for a, b in zip(windows, windows[1:])):
        raise ValueError("Overlapping test windows")
    signals = [row for w in windows for row in w.signals]
    if not 1 <= len(signals) <= 48 or len({s["id"] for s in signals}) != len(signals):
        raise ValueError("Expected 1 to 48 unique BTC signals")
    return windows, signals


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("collect", "report"):
        sub = commands.add_parser(command)
        sub.add_argument("--datasets", nargs="+", type=Path, required=True)
        sub.add_argument("--reviews", type=Path, required=True)
        if command == "collect":
            sub.add_argument("--model", choices=local.MODELS, required=True)
            sub.add_argument("--text-gguf", action="store_true", help="Use the matching local text weights only")
            sub.add_argument("--preload", action="store_true", help="Load weights before timing votes")
            sub.add_argument(
                "--mmap", action="store_true", help="Request memory-mapped weights and smaller batches"
            )
        else:
            sub.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    windows, signals = cohort(args.datasets)
    if args.command == "collect":
        if args.text_gguf:
            if args.mmap or args.preload:
                parser.error("The GGUF runner already uses mmap and a separate load step.")
            from custom.research.m11_gguf import collect
            return 0 if collect(args.model, signals, args.reviews) else 2
        return 0 if local.collect(args.model, signals, args.reviews, warm=args.preload, mmap=args.mmap) else 2
    return report(windows, signals, args.reviews, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
