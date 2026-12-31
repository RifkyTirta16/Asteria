"""M10 deterministic baseline benchmark scorecard against a hash-verified dataset.

Any future M10 ML/local model candidate must beat this deterministic OOS baseline under
identical data splits and friction assumptions before any review. Worker auto-promotion
is hard-disabled (`NO_AUTO_PROMOTION = True`) and training budget defaults to `$0`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

from custom.engine.backtester import WalkForwardBacktester
from custom.engine.models import StrategyProfileLiteral
from custom.research.m10_dataset import load_and_verify_versioned_dataset

M10_BASELINE_SCHEMA_VERSION = "m10_baseline_v1"
DEFAULT_M10_BASELINE_PROFILES: tuple[StrategyProfileLiteral, ...] = (
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
    "structural_trend_v2",
)
NO_AUTO_PROMOTION = True
PAPER_ONLY = True


def run_deterministic_baseline(
    dataset: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    *,
    profiles: Sequence[StrategyProfileLiteral] = DEFAULT_M10_BASELINE_PROFILES,
    train_ratio: float = 0.6,
) -> dict[str, Any]:
    """Evaluate deterministic baseline profiles on the exact same verified dataset."""
    symbols = list(manifest["symbols"])
    results: list[dict[str, Any]] = []

    for profile in profiles:
        report = WalkForwardBacktester(
            strategy_profile=profile,
            train_ratio=train_ratio,
        ).run(dataset, symbols=symbols)
        oos = report.out_of_sample
        results.append(
            {
                "profile": profile,
                "overall_return_pct": round(float(report.overall.net_return_pct), 4),
                "oos_return_pct": round(float(oos.net_return_pct), 4),
                "oos_buy_and_hold_pct": round(float(oos.buy_and_hold_return_pct), 4),
                "oos_max_drawdown_pct": round(float(oos.max_drawdown_pct), 4),
                "oos_trades": int(oos.total_trades),
                "oos_win_rate_pct": round(float(oos.win_rate_pct), 2),
                "oos_profit_factor": (
                    round(float(oos.profit_factor), 4)
                    if oos.profit_factor is not None
                    else None
                ),
            }
        )

    best = max(results, key=lambda row: row["oos_return_pct"]) if results else None
    return {
        "schema_version": M10_BASELINE_SCHEMA_VERSION,
        "dataset_id": manifest["dataset_id"],
        "dataset_hash": manifest["dataset_hash"],
        "dataset_complete": bool(manifest.get("complete", False)),
        "symbols": symbols,
        "train_ratio": train_ratio,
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
    complete_label = "LENGKAP (0 celah)" if scorecard.get("dataset_complete") else "TIDAK LENGKAP (ada celah)"
    lines = [
        "# Scorecard Baseline Deterministik · M10",
        "",
        f"- **Dataset ID**: `{scorecard.get('dataset_id')}`",
        f"- **SHA-256 Hash**: `{scorecard.get('dataset_hash')}`",
        f"- **Integritas dataset**: **{complete_label}**",
        "- **Anggaran model/pelatihan**: **$0 (belum disetujui)**",
        "- **NO_AUTO_PROMOTION**: **YA** (aktivasi ke worker dilarang)",
        f"- **Tolok ukur OOS terbaik**: `{scorecard.get('best_oos_profile') or '—'}` ({scorecard.get('best_oos_return_pct')}%)",
        "",
        "## Hasil Out-of-Sample (OOS)",
        "",
        "| Profil | Return OOS | B&H OOS | Max DD OOS | Transaksi | Win Rate | Profit Factor |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in scorecard.get("profiles", []):
        pf = f"{row['oos_profit_factor']:.2f}" if row["oos_profit_factor"] is not None else "—"
        lines.append(
            f"| `{row['profile']}` | {row['oos_return_pct']:+.2f}% | "
            f"{row['oos_buy_and_hold_pct']:+.2f}% | {row['oos_max_drawdown_pct']:.2f}% | "
            f"{row['oos_trades']} | {row['oos_win_rate_pct']:.1f}% | {pf} |"
        )
    lines.extend(
        [
            "",
            "## Catatan",
            "",
            "- Mode 100% paper-only. Kandidat model lokal di masa depan wajib mengalahkan baris terbaik di atas secara OOS pada `dataset_hash` identik.",
        ]
    )
    return "\n".join(lines) + "\n"


def evaluate_candidate_vs_baseline(
    candidate: dict[str, Any],
    baseline_scorecard: dict[str, Any],
    *,
    min_oos_trades: int = 20,
    max_oos_drawdown_cap_pct: float = 15.0,
) -> dict[str, Any]:
    """Evaluate a future M10 candidate strictly against the frozen deterministic baseline."""
    cand_hash = str(candidate.get("dataset_hash") or "")
    base_hash = str(baseline_scorecard.get("dataset_hash") or "")
    cand_oos_ret = float(candidate.get("oos_return_pct", -1e9))
    base_best_ret = float(baseline_scorecard.get("best_oos_return_pct", 0.0))
    cand_trades = int(candidate.get("oos_trades") or 0)
    cand_dd = float(candidate.get("oos_max_drawdown_pct", 1e9))

    checks = {
        "same_dataset_hash": bool(cand_hash) and cand_hash == base_hash,
        "dataset_complete": bool(baseline_scorecard.get("dataset_complete")),
        "sufficient_sample": cand_trades >= int(min_oos_trades),
        "beats_best_deterministic_oos": cand_oos_ret > base_best_ret,
        "positive_oos_return": cand_oos_ret > 0.0,
        "drawdown_within_limit": cand_dd <= float(max_oos_drawdown_cap_pct),
    }
    failed_checks = [name for name, ok in checks.items() if not ok]
    return {
        "passed": len(failed_checks) == 0,
        "checks": checks,
        "failed_checks": failed_checks,
        "dataset_id": baseline_scorecard.get("dataset_id"),
        "dataset_hash": base_hash,
        "baseline_best_oos_profile": baseline_scorecard.get("best_oos_profile"),
        "baseline_best_oos_return_pct": base_best_ret,
        "candidate_oos_return_pct": cand_oos_ret,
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
    parser.add_argument("--train-ratio", type=float, default=0.6)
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
    "evaluate_candidate_vs_baseline",
    "main",
    "render_baseline_markdown",
    "run_deterministic_baseline",
]


if __name__ == "__main__":
    raise SystemExit(main())
