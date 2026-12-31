"""M10 experimental versioned dataset manifest, gap detector, and integrity verification.

Strictly paper-only and read-only research tooling. Zero live trading, zero auto-promotion.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Sequence

from custom.data.historical import fetch_backtest_dataset
from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint

M10_EXPERIMENT_ONLY = True
NO_AUTO_PROMOTION = True
PAPER_ONLY = True
DATASET_SCHEMA_VERSION = "m10_dataset_v1"


def compute_dataset_hash(canonical_payload: dict[str, Any]) -> str:
    """Return canonical SHA-256 hex digest of dataset payload."""
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_versioned_dataset(
    dataset: dict[str, dict[str, Any]],
    *,
    symbols: Sequence[str],
    timeframes: Sequence[str] = ("1h", "4h"),
    train_ratio: float = 0.6,
    val_ratio: float = 0.2,
    source: str = "hyperliquid_closed",
    created_at_utc: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a deterministic, hash-locked M10 dataset manifest and bundle."""
    if not (train_ratio > 0.0 and val_ratio > 0.0 and train_ratio + val_ratio < 1.0):
        raise ValueError("train_ratio and val_ratio must be > 0 with sum < 1.0")

    cleaned_symbols = list(dict.fromkeys(s.strip().upper() for s in symbols if s.strip()))
    cleaned_tfs = list(dict.fromkeys(tf.strip() for tf in timeframes if tf.strip()))
    if not cleaned_symbols or not cleaned_tfs:
        raise ValueError("symbols and timeframes must be non-empty")

    canonical_data: dict[str, dict[str, Any]] = {}
    bar_counts: dict[str, dict[str, int]] = {}
    gap_counts: dict[str, dict[str, int]] = {}
    funding_counts: dict[str, int] = {}
    complete = True
    primary_tf = "1h" if "1h" in cleaned_tfs else cleaned_tfs[0]
    timeline_set: set[int] = set()

    for sym in cleaned_symbols:
        entry = dataset.get(sym)
        if not isinstance(entry, dict):
            raise ValueError(f"Missing dataset entry for symbol '{sym}'")
        candles_by_tf = entry.get("candles") or {}
        sym_candles_out: dict[str, list[dict[str, Any]]] = {}
        bar_counts[sym] = {}
        gap_counts[sym] = {}

        for tf in cleaned_tfs:
            if tf not in TIMEFRAME_INTERVAL_MS:
                raise ValueError(f"Unsupported timeframe '{tf}'")
            raw_candles = list(candles_by_tf.get(tf) or [])
            if not raw_candles:
                raise ValueError(f"Empty candles for {sym} {tf}")
            interval_ms = TIMEFRAME_INTERVAL_MS[tf]
            gaps = 0
            prev_ts: int | None = None
            serialized_candles: list[dict[str, Any]] = []
            for raw_c in raw_candles:
                candle = raw_c if isinstance(raw_c, Candle) else Candle.model_validate(raw_c)
                if prev_ts is not None:
                    if candle.timestamp_ms <= prev_ts:
                        raise ValueError(
                            f"Candles for {sym} {tf} must have strictly increasing timestamp_ms"
                        )
                    if candle.timestamp_ms - prev_ts != interval_ms:
                        gaps += 1
                prev_ts = candle.timestamp_ms
                if tf == primary_tf:
                    timeline_set.add(candle.timestamp_ms)
                serialized_candles.append(candle.model_dump(mode="json"))

            sym_candles_out[tf] = serialized_candles
            bar_counts[sym][tf] = len(serialized_candles)
            gap_counts[sym][tf] = gaps
            if gaps > 0:
                complete = False

        raw_funding = list(entry.get("funding") or [])
        serialized_funding: list[dict[str, Any]] = []
        for raw_f in raw_funding:
            pt = (
                raw_f
                if isinstance(raw_f, FundingHistoryPoint)
                else FundingHistoryPoint.model_validate(raw_f)
            )
            serialized_funding.append(pt.model_dump(mode="json"))
        funding_counts[sym] = len(serialized_funding)

        canonical_data[sym] = {
            "candles": sym_candles_out,
            "funding": serialized_funding,
        }

    timeline_ms = sorted(timeline_set)
    n = len(timeline_ms)
    if n < 10:
        raise ValueError(f"Primary timeline '{primary_tf}' requires at least 10 bars (got {n})")

    train_end_idx = max(1, min(n - 2, int(n * train_ratio)))
    val_end_idx = max(train_end_idx + 1, min(n - 1, int(n * (train_ratio + val_ratio))))

    train_start_ms, train_end_ms = timeline_ms[0], timeline_ms[train_end_idx - 1]
    val_start_ms, val_end_ms = timeline_ms[train_end_idx], timeline_ms[val_end_idx - 1]
    test_start_ms, test_end_ms = timeline_ms[val_end_idx], timeline_ms[-1]
    if not (train_end_ms < val_start_ms and val_end_ms < test_start_ms):
        raise ValueError("Chronological splits must be strictly non-overlapping")

    dataset_hash = compute_dataset_hash(canonical_data)
    dataset_id = f"m10ds-{dataset_hash[:12]}"
    created_dt = (
        created_at_utc.astimezone(timezone.utc)
        if created_at_utc is not None and created_at_utc.tzinfo is not None
        else (
            created_at_utc.replace(tzinfo=timezone.utc)
            if created_at_utc is not None
            else datetime.now(timezone.utc)
        )
    )

    manifest: dict[str, Any] = {
        "schema_version": DATASET_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "dataset_hash": dataset_hash,
        "source": source,
        "created_at_utc": created_dt.isoformat(),
        "symbols": cleaned_symbols,
        "timeframes": cleaned_tfs,
        "primary_timeframe": primary_tf,
        "bar_counts": bar_counts,
        "gap_counts": gap_counts,
        "funding_counts": funding_counts,
        "complete": complete,
        "splits": {
            "train": {
                "start_ms": train_start_ms,
                "end_ms": train_end_ms,
                "bars": train_end_idx,
                "ratio": round(train_end_idx / n, 4),
            },
            "val": {
                "start_ms": val_start_ms,
                "end_ms": val_end_ms,
                "bars": val_end_idx - train_end_idx,
                "ratio": round((val_end_idx - train_end_idx) / n, 4),
            },
            "test": {
                "start_ms": test_start_ms,
                "end_ms": test_end_ms,
                "bars": n - val_end_idx,
                "ratio": round((n - val_end_idx) / n, 4),
            },
        },
        "paper_only": PAPER_ONLY,
        "experiment_only": M10_EXPERIMENT_ONLY,
        "no_auto_promotion": NO_AUTO_PROMOTION,
    }
    bundle = {"manifest": manifest, "data": canonical_data}
    return manifest, bundle


def save_versioned_dataset(
    out_dir: Path,
    manifest: dict[str, Any],
    bundle: dict[str, Any],
) -> tuple[Path, Path]:
    """Write deterministic manifest JSON and full dataset bundle JSON to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dataset_id = str(manifest["dataset_id"])
    manifest_path = out_dir / f"{dataset_id}.manifest.json"
    bundle_path = out_dir / f"{dataset_id}.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    bundle_path.write_text(
        json.dumps(bundle, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return manifest_path, bundle_path


def load_and_verify_versioned_dataset(
    bundle_path: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Load an M10 dataset bundle, verify its SHA-256 hash, and rebuild typed models."""
    raw = json.loads(bundle_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "manifest" not in raw or "data" not in raw:
        raise ValueError("Invalid M10 dataset bundle structure")

    manifest = raw["manifest"]
    data = raw["data"]
    expected_hash = str(manifest.get("dataset_hash") or "")
    actual_hash = compute_dataset_hash(data)
    if actual_hash != expected_hash:
        raise ValueError(
            f"Dataset hash mismatch: expected {expected_hash}, got {actual_hash}"
        )

    rebuilt: dict[str, dict[str, Any]] = {}
    for sym, entry in data.items():
        candles_out: dict[str, list[Candle]] = {}
        for tf, rows in (entry.get("candles") or {}).items():
            candles_out[tf] = [Candle.model_validate(c) for c in rows]
        funding_out = [
            FundingHistoryPoint.model_validate(f) for f in (entry.get("funding") or [])
        ]
        rebuilt[sym] = {"candles": candles_out, "funding": funding_out}
    return manifest, rebuilt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", default="BTC,ETH,SOL", help="Daftar simbol dipisahkan koma")
    parser.add_argument("--days", type=int, default=90, help="Rentang hari historis")
    parser.add_argument("--timeframes", default="1h,4h", help="Daftar timeframe dipisahkan koma")
    parser.add_argument("--train-ratio", type=float, default=0.6)
    parser.add_argument("--val-ratio", type=float, default=0.2)
    parser.add_argument(
        "--end-utc",
        default=None,
        help="Batas akhir ISO-8601 UTC opsional (default: jam UTC penuh terbaru)",
    )
    parser.add_argument("--out-dir", type=Path, default=Path("runtime/m10_datasets"))
    parser.add_argument("--manifest-copy", type=Path, default=None)
    args = parser.parse_args(argv)

    symbols = tuple(s.strip().upper() for s in args.symbols.split(",") if s.strip())
    timeframes = tuple(tf.strip() for tf in args.timeframes.split(",") if tf.strip())
    if args.end_utc:
        parsed_end = datetime.fromisoformat(args.end_utc.strip().replace("Z", "+00:00"))
        end_dt = (
            parsed_end.replace(tzinfo=timezone.utc)
            if parsed_end.tzinfo is None
            else parsed_end.astimezone(timezone.utc)
        )
    else:
        end_dt = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    raw_dataset = fetch_backtest_dataset(
        symbols=symbols,
        days=args.days,
        timeframes=timeframes,
        end_time_utc=end_dt,
    )
    manifest, bundle = build_versioned_dataset(
        raw_dataset,
        symbols=symbols,
        timeframes=timeframes,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        created_at_utc=end_dt,
    )
    manifest_path, bundle_path = save_versioned_dataset(args.out_dir, manifest, bundle)
    if args.manifest_copy is not None:
        args.manifest_copy.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_copy.write_text(manifest_path.read_text(encoding="utf-8"), encoding="utf-8")

    print(
        f"M10_DATASET_OK: id={manifest['dataset_id']} "
        f"hash={manifest['dataset_hash']} "
        f"complete={manifest['complete']} "
        f"bundle={bundle_path}"
    )
    return 0


__all__ = [
    "DATASET_SCHEMA_VERSION",
    "M10_EXPERIMENT_ONLY",
    "NO_AUTO_PROMOTION",
    "PAPER_ONLY",
    "build_versioned_dataset",
    "compute_dataset_hash",
    "load_and_verify_versioned_dataset",
    "main",
    "save_versioned_dataset",
]


if __name__ == "__main__":
    raise SystemExit(main())
