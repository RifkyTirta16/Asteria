"""M10 deterministic baseline benchmark scorecard against a hash-verified dataset.

Any future M10 ML/local model candidate must beat this deterministic OOS baseline under
identical data splits and friction assumptions before any review. Worker auto-promotion
is hard-disabled (`NO_AUTO_PROMOTION = True`) and training budget defaults to `$0`.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Sequence

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.models import BacktestSplitMetrics, StrategyProfileLiteral
from custom.research.m10_dataset import build_versioned_dataset, load_and_verify_versioned_dataset

M10_BASELINE_SCHEMA_VERSION = "m10_baseline_v2"
DEFAULT_M10_BASELINE_PROFILES: tuple[StrategyProfileLiteral, ...] = (
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
    "structural_trend_v2",
)
NO_AUTO_PROMOTION = True
PAPER_ONLY = True
_HOUR_MS = TIMEFRAME_INTERVAL_MS["1h"]
_PROTOCOL = {
    "initial_balance_usd": 10_000,
    "requested_leverage": 3.0,
    "taker_fee_bps": 5,
    "slippage_bps": 5,
    "stress_multiplier": 2,
    "reset_portfolio": True,
    "close_open_at_end": True,
}


def _checked_windows(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    train_ratio: float | None,
) -> tuple[int, int]:
    """Reconstruct boundaries from the actual chronology, including the warmup prefix."""
    symbols = manifest["symbols"]
    frames = manifest["timeframes"]
    if not symbols or "1h" not in frames or "4h" not in frames or set(dataset) != set(symbols):
        raise ValueError("M10 requires the exact symbol set and 1h/4h candles")
    timeline = [c.timestamp_ms for c in dataset[symbols[0]]["candles"]["1h"]]
    n = len(timeline)
    splits = manifest["splits"]
    train = splits["train"]["bars"]
    val = splits["val"]["bars"]
    if type(train) is not int or type(val) is not int or train < 55 or min(val, n - train - val) < 4:
        raise ValueError("Insufficient indicator history or evaluation bars")
    if train_ratio is not None and (not 0 < train_ratio < 1 or int(n * train_ratio) != train):
        raise ValueError("train_ratio does not match the frozen split")
    # Pick an interior point in each integer bin so floating-point truncation
    # cannot move a boundary by one bar on a previously serialized manifest.
    expected, _ = build_versioned_dataset(
        dataset,
        symbols=symbols,
        timeframes=frames,
        train_ratio=(train + 0.25) / n,
        val_ratio=val / n,
    )
    for field in (
        "schema_version",
        "paper_only",
        "experiment_only",
        "no_auto_promotion",
        "dataset_hash",
        "dataset_id",
        "symbols",
        "timeframes",
        "primary_timeframe",
        "splits",
        "bar_counts",
        "funding_counts",
        "complete",
        "gap_counts",
    ):
        if manifest.get(field) != expected[field]:
            raise ValueError(f"Frozen dataset mismatch: {field}")
    if not expected["complete"]:
        raise ValueError("Incomplete dataset")
    hour = _HOUR_MS
    for sym in symbols:
        series = dataset[sym]
        if set(series["candles"]) != set(frames):
            raise ValueError("Unexpected candle series")
        if [c.timestamp_ms for c in series["candles"]["1h"]] != timeline:
            raise ValueError("Misaligned hourly timeline")
        for tf, candles in series["candles"].items():
            if any(
                c.timestamp_ms % TIMEFRAME_INTERVAL_MS[tf]
                or not (0 < c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high)
                for c in candles
            ):
                raise ValueError("Invalid candle alignment or prices")
        funding = series["funding"]
        if (
            any(f.symbol != sym or not math.isfinite(f.funding_rate_hourly) for f in funding)
            or [f.timestamp_ms // hour * hour for f in funding] != timeline
        ):
            raise ValueError("Missing or misaligned hourly funding")
        four = series["candles"]["4h"]
        if (
            four[0].timestamp_ms > timeline[train] - 4 * hour
            or four[-1].timestamp_ms + 4 * hour < (timeline[-1] + hour) // (4 * hour) * 4 * hour
        ):
            raise ValueError("Incomplete 4h coverage")
    return train, train + val


def prepare_window(
    dataset: dict[str, dict[str, Any]],
    symbols: list[str],
    profile: StrategyProfileLiteral,
    first: int,
    end: int,
    multiplier: int = 1,
) -> tuple[WalkForwardBacktester, dict[str, dict[str, Any]]]:
    """Build the same reset portfolio and time-bounded data for metrics and trade replay."""
    # No positions, PnL or drawdown carried across the split. Earlier bars are
    # available for closed-candle indicators only. Never pass future bars.
    stop_ms = end + _HOUR_MS
    window = {}
    for sym in symbols:
        series = dataset[sym]
        window[sym] = {
            "candles": {
                tf: [c for c in bars if c.timestamp_ms + TIMEFRAME_INTERVAL_MS[tf] <= stop_ms]
                for tf, bars in series["candles"].items()
            },
            "funding": [f for f in series["funding"] if f.timestamp_ms < stop_ms],
        }
    engine = WalkForwardBacktester(
        strategy_profile=profile,
        warmup_bars=first,
        taker_fee_bps=_PROTOCOL["taker_fee_bps"] * multiplier,
        slippage_bps=_PROTOCOL["slippage_bps"] * multiplier,
        requested_leverage=_PROTOCOL["requested_leverage"],
        initial_balance_usd=_PROTOCOL["initial_balance_usd"],
        close_open_at_end=_PROTOCOL["close_open_at_end"],
    )
    return engine, window


def _measure(
    dataset: dict[str, dict[str, Any]],
    symbols: list[str],
    profile: StrategyProfileLiteral,
    first: int,
    end: int,
    multiplier: int = 1,
) -> BacktestSplitMetrics:
    engine, window = prepare_window(dataset, symbols, profile, first, end, multiplier)
    return engine.run(window, symbols=symbols).overall


def check_window(metrics: BacktestSplitMetrics, split: dict[str, Any]) -> None:
    if (
        metrics.bars_evaluated != split["bars"]
        or round(metrics.start_utc.timestamp() * 1000) != split["start_ms"]
        or round(metrics.end_utc.timestamp() * 1000) != split["end_ms"] + _HOUR_MS
    ):
        raise ValueError("Backtest window differs from manifest")


def evaluation_protocol(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "validation": dict(manifest["splits"]["val"]),
        "test": dict(manifest["splits"]["test"]),
        **_PROTOCOL,
    }


def run_deterministic_baseline(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    *,
    profiles: Sequence[StrategyProfileLiteral] = DEFAULT_M10_BASELINE_PROFILES,
    train_ratio: float | None = None,
) -> dict[str, Any]:
    """Compare validation, final test, and higher costs on identical dates."""
    val_start, test_start = _checked_windows(dataset, manifest, train_ratio)
    symbols = list(manifest["symbols"])
    val = manifest["splits"]["val"]
    test = manifest["splits"]["test"]
    results: list[dict[str, Any]] = []
    for profile in profiles:
        validation = _measure(dataset, symbols, profile, val_start, val["end_ms"])
        oos = _measure(dataset, symbols, profile, test_start, test["end_ms"])
        stress = _measure(
            dataset, symbols, profile, test_start, test["end_ms"], _PROTOCOL["stress_multiplier"]
        )
        for metrics, split in ((validation, val), (oos, test), (stress, test)):
            check_window(metrics, split)
        results.append(
            {
                "profile": profile,
                "validation_return_pct": round(validation.net_return_pct, 4),
                "validation_trades": validation.total_trades,
                "oos_return_pct": round(oos.net_return_pct, 4),
                "oos_buy_and_hold_pct": round(oos.buy_and_hold_return_pct, 4),
                "oos_max_drawdown_pct": round(oos.max_drawdown_pct, 4),
                "oos_trades": oos.total_trades,
                "oos_win_rate_pct": round(oos.win_rate_pct, 2),
                "oos_profit_factor": round(oos.profit_factor, 4) if oos.profit_factor is not None else None,
                "oos_fees_usd": round(oos.total_fees_usd, 4),
                "oos_funding_usd": round(oos.total_funding_usd, 4),
                "oos_expectancy_usd": round(oos.expectancy_usd, 4),
                "stress_return_pct": round(stress.net_return_pct, 4),
                "stress_trades": stress.total_trades,
            }
        )

    best = max(results, key=lambda row: row["oos_return_pct"]) if results else None
    return {
        "schema_version": M10_BASELINE_SCHEMA_VERSION,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "dataset_complete": bool(manifest.get("complete", False)),
        "symbols": symbols,
        "train_ratio": manifest["splits"]["train"]["ratio"],
        "evaluation": evaluation_protocol(manifest),
        "profiles": results,
        "best_oos_profile": best["profile"] if best else None,
        "best_oos_return_pct": best["oos_return_pct"] if best else None,
        "paper_only": PAPER_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
        "budget_approved_usd": 0.0,
        "worker_activation_allowed": False,
    }


def render_baseline_markdown(scorecard: dict[str, Any]) -> str:
    """Render a Bahasa Indonesia Markdown scorecard for the deterministic M10 bar."""
    evaluation = scorecard["evaluation"]

    def utc(ms: int) -> str:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M")

    lines = [
        "# Scorecard Baseline Deterministik · M10",
        "",
        f"Dataset `{scorecard['dataset_id']}` ({', '.join(scorecard['symbols'])}) · `{scorecard['schema_version']}`",
        f"SHA-256 `{scorecard['dataset_hash']}`",
        "",
        "## Periode pengukuran",
        "",
    ]
    for key, label in (("validation", "Validasi"), ("test", "Uji akhir")):
        split = evaluation[key]
        lines.append(
            f"- {label} dari {utc(split['start_ms'])} sampai {utc(split['end_ms'] + _HOUR_MS)} UTC "
            f"({split['bars']} candle 1 jam, batas akhir eksklusif)."
        )
    lines.extend(
        [
            "",
            f"Tiap periode dimulai tanpa posisi dengan saldo simulasi USD {evaluation['initial_balance_usd']} "
            f"dan permintaan leverage {evaluation['requested_leverage']:g}×. Riwayat sebelumnya hanya untuk indikator. "
            "Posisi terbuka ditutup di akhir periode.",
            f"Biaya taker {evaluation['taker_fee_bps']} bps dan slippage {evaluation['slippage_bps']} bps per eksekusi. "
            "Uji biaya ganda menjalankan ulang periode akhir dengan kedua nilai tersebut dikalikan dua. "
            "Funding mengikuti riwayat pasar.",
            "",
            "| Profil | Validasi | Transaksi | Uji akhir | Transaksi | Biaya ganda | Transaksi |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in scorecard["profiles"]:
        lines.append(
            f"| `{row['profile']}` | {row['validation_return_pct']:+.2f}% | {row['validation_trades']} | "
            f"{row['oos_return_pct']:+.2f}% | {row['oos_trades']} | "
            f"{row['stress_return_pct']:+.2f}% | {row['stress_trades']} |"
        )
    lines.extend(
        [
            "",
            "## Rincian uji akhir dengan biaya standar",
            "",
            "| Profil | Beli dan tahan | Penurunan maks. | Menang | Profit factor | Biaya (USD) | Funding (USD) | Rata-rata per transaksi (USD) |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for row in scorecard["profiles"]:
        pf = f"{row['oos_profit_factor']:.2f}" if row["oos_profit_factor"] is not None else "—"
        avg = f"{row['oos_expectancy_usd']:+.2f}" if row["oos_trades"] else "—"
        lines.append(
            f"| `{row['profile']}` | {row['oos_buy_and_hold_pct']:+.2f}% | {row['oos_max_drawdown_pct']:.2f}% | "
            f"{row['oos_win_rate_pct']:.1f}% | {pf} | {row['oos_fees_usd']:.2f} | "
            f"{row['oos_funding_usd']:+.2f} | {avg} |"
        )
    lines.extend(
        [
            "",
            "Beli dan tahan memakai rata-rata perubahan harga tiap aset. Risiko dan biaya dapat berbeda dari strategi.",
            "Hasil tertinggi hanya pembanding historis. Setelah hasil dibaca, gunakan periode baru untuk menguji perubahan strategi.",
            "Simulasi saja. Anggaran pelatihan $0 (belum disetujui). `NO_AUTO_PROMOTION` aktif.",
        ]
    )
    return "\n".join(lines) + "\n"


def _finite(value: Any) -> bool:
    return type(value) in (int, float) and abs(value) <= sys.float_info.max


def _valid_protocol(evaluation: Any) -> bool:
    if not isinstance(evaluation, dict) or any(evaluation.get(k) != v for k, v in _PROTOCOL.items()):
        return False
    for name in ("validation", "test"):
        split = evaluation.get(name)
        if not isinstance(split, dict) or any(
            type(split.get(k)) is not int for k in ("start_ms", "end_ms", "bars")
        ):
            return False
        if split["bars"] < 4 or split["end_ms"] - split["start_ms"] != (split["bars"] - 1) * _HOUR_MS:
            return False
    return evaluation["validation"]["end_ms"] + _HOUR_MS == evaluation["test"]["start_ms"]


def _has_full_baseline(scorecard: dict[str, Any]) -> bool:
    rows = scorecard.get("profiles")
    if not isinstance(rows, list) or len(rows) != len(DEFAULT_M10_BASELINE_PROFILES):
        return False
    if any(not isinstance(row, dict) or not _finite(row.get("oos_return_pct")) for row in rows):
        return False
    if any(not any(row.get("profile") == name for row in rows) for name in DEFAULT_M10_BASELINE_PROFILES):
        return False
    best = max(rows, key=lambda row: row["oos_return_pct"])
    return best["profile"] == scorecard.get("best_oos_profile") and best["oos_return_pct"] == scorecard.get(
        "best_oos_return_pct"
    )


def evaluate_candidate_vs_baseline(
    candidate: dict[str, Any],
    baseline_scorecard: dict[str, Any],
    *,
    min_oos_trades: int = 20,
    max_oos_drawdown_cap_pct: float = 15.0,
) -> dict[str, Any]:
    """Evaluate a future M10 candidate strictly against the frozen deterministic baseline."""
    base_hash = baseline_scorecard.get("dataset_hash")
    cand_oos_ret = candidate.get("oos_return_pct")
    base_best_ret = baseline_scorecard.get("best_oos_return_pct")
    cand_trades = candidate.get("oos_trades")
    cand_dd = candidate.get("oos_max_drawdown_pct")
    protocol = baseline_scorecard.get("evaluation")
    checks = {
        "same_dataset_hash": isinstance(base_hash, str)
        and bool(re.fullmatch(r"[0-9a-f]{64}", base_hash))
        and candidate.get("dataset_hash") == base_hash,
        "dataset_complete": baseline_scorecard.get("dataset_complete") is True,
        "full_baseline": _has_full_baseline(baseline_scorecard),
        "same_evaluation": baseline_scorecard.get("schema_version") == M10_BASELINE_SCHEMA_VERSION
        and _valid_protocol(protocol)
        and candidate.get("evaluation") == protocol,
        "sufficient_sample": type(cand_trades) is int
        and type(min_oos_trades) is int
        and cand_trades >= min_oos_trades >= 20,
        "beats_best_deterministic_oos": _finite(cand_oos_ret)
        and _finite(base_best_ret)
        and cand_oos_ret > base_best_ret,
        "positive_oos_return": _finite(cand_oos_ret) and cand_oos_ret > 0.0,
        "drawdown_within_limit": _finite(cand_dd)
        and _finite(max_oos_drawdown_cap_pct)
        and 0 <= cand_dd <= max_oos_drawdown_cap_pct <= 15.0,
    }
    failed_checks = [name for name, ok in checks.items() if not ok]
    return {
        "passed": len(failed_checks) == 0,
        "checks": checks,
        "failed_checks": failed_checks,
        "dataset_id": baseline_scorecard.get("dataset_id"),
        "dataset_hash": base_hash,
        "baseline_best_oos_profile": baseline_scorecard.get("best_oos_profile"),
        "baseline_best_oos_return_pct": base_best_ret if _finite(base_best_ret) else None,
        "candidate_oos_return_pct": cand_oos_ret if _finite(cand_oos_ret) else None,
        "paper_only": PAPER_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
        "worker_activation_allowed": False,
        "requires_owner_review": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True, help="Path ke bundle JSON M10")
    parser.add_argument("--out-json", type=Path, required=True, help="Path output scorecard JSON")
    parser.add_argument("--out-md", type=Path, required=True, help="Path output scorecard Markdown")
    parser.add_argument("--train-ratio", type=float, help="Assert the frozen training fraction")
    args = parser.parse_args(argv)

    manifest, dataset = load_and_verify_versioned_dataset(args.dataset)
    scorecard = run_deterministic_baseline(dataset, manifest, train_ratio=args.train_ratio)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(scorecard, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    args.out_md.write_text(render_baseline_markdown(scorecard), encoding="utf-8")
    print(
        f"M10_BASELINE_OK: dataset={scorecard['dataset_id']} "
        f"best_oos={scorecard['best_oos_profile']} ({scorecard['best_oos_return_pct']}%)"
    )
    return 0


__all__ = [
    "DEFAULT_M10_BASELINE_PROFILES",
    "M10_BASELINE_SCHEMA_VERSION",
    "NO_AUTO_PROMOTION",
    "PAPER_ONLY",
    "evaluation_protocol",
    "check_window",
    "prepare_window",
    "evaluate_candidate_vs_baseline",
    "main",
    "render_baseline_markdown",
    "run_deterministic_baseline",
]


if __name__ == "__main__":
    raise SystemExit(main())
