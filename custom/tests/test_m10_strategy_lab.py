"""Offline tests for M10 pre-registered 4h structural hypothesis lab."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.research.m10_benchmark import run_deterministic_baseline
from custom.research.m10_dataset import build_versioned_dataset, save_versioned_dataset
from custom.research.m10_strategy_lab import (
    DEFAULT_HYPOTHESES,
    main as lab_main,
    render_hypothesis_markdown,
    run_hypothesis_suite,
)


def _make_multi_symbol_dataset() -> dict[str, dict[str, object]]:
    hour_ms = TIMEFRAME_INTERVAL_MS["1h"]
    four_ms = TIMEFRAME_INTERVAL_MS["4h"]
    start_ms = int(datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    n_1h = 360
    n_4h = 160
    start_4h = start_ms - (n_4h - n_1h // 4) * four_ms
    # Align start_4h to 4h boundary
    start_4h = (start_4h // four_ms) * four_ms

    ds: dict[str, dict[str, object]] = {}
    slopes = {"BTC": 45.0, "ETH": 1.2, "SOL": -0.35}
    bases = {"BTC": 90_000.0, "ETH": 3_000.0, "SOL": 150.0}
    for sym in ("BTC", "ETH", "SOL"):
        base = bases[sym]
        slope = slopes[sym]
        c1: list[Candle] = []
        for idx in range(n_1h):
            wave = ((idx % 7) - 3) * (abs(slope) * 0.6)
            p = max(10.0, base + idx * slope + wave)
            c1.append(
                Candle(
                    timestamp_ms=start_ms + idx * hour_ms,
                    open=p * 0.999,
                    high=p * 1.004,
                    low=p * 0.996,
                    close=p * 1.001,
                    volume=500.0 + idx,
                )
            )
        c4: list[Candle] = []
        for idx in range(n_4h):
            wave = ((idx % 5) - 2) * (abs(slope) * 1.4)
            p = max(10.0, base + (idx - 60) * slope * 3.8 + wave)
            c4.append(
                Candle(
                    timestamp_ms=start_4h + idx * four_ms,
                    open=p * 0.998,
                    high=p * 1.007,
                    low=p * 0.993,
                    close=p * 1.002,
                    volume=2000.0 + idx,
                )
            )
        funding = [
            FundingHistoryPoint(
                symbol=sym,
                timestamp_ms=start_ms + idx * hour_ms,
                funding_rate_hourly=0.00001 if sym != "SOL" else 0.00008,
            )
            for idx in range(n_1h)
        ]
        ds[sym] = {"candles": {"1h": c1, "4h": c4}, "funding": funding}
    return ds


def test_m10_strategy_lab_runs_all_hypotheses_and_zero_lookahead(tmp_path):
    ds = _make_multi_symbol_dataset()
    manifest, bundle = build_versioned_dataset(ds, symbols=["BTC", "ETH", "SOL"], timeframes=("1h", "4h"))
    baseline = run_deterministic_baseline(ds, manifest)
    report = run_hypothesis_suite(ds, manifest, baseline)

    assert report["paper_only"] is True
    assert report["no_auto_promotion"] is True
    assert report["worker_activation_allowed"] is False
    assert report["budget_approved_usd"] == 0.0
    assert [r["hypothesis"] for r in report["hypotheses"]] == list(DEFAULT_HYPOTHESES)
    json.dumps(report, allow_nan=False)

    # Zero-lookahead: mutating candles strictly after val["end_ms"] must not alter validation metrics
    val_end_ms = manifest["splits"]["val"]["end_ms"]
    mutated = deepcopy(ds)
    for sym in ("BTC", "ETH", "SOL"):
        mutated[sym]["candles"]["1h"] = [
            c.model_copy(
                update={
                    "open": c.open * 2.5,
                    "high": c.high * 2.5,
                    "low": c.low * 2.5,
                    "close": c.close * 2.5,
                }
            )
            if c.timestamp_ms > val_end_ms
            else c
            for c in mutated[sym]["candles"]["1h"]
        ]
        mutated[sym]["candles"]["4h"] = [
            c.model_copy(
                update={
                    "open": c.open * 2.5,
                    "high": c.high * 2.5,
                    "low": c.low * 2.5,
                    "close": c.close * 2.5,
                }
            )
            if c.timestamp_ms >= val_end_ms + TIMEFRAME_INTERVAL_MS["1h"]
            else c
            for c in mutated[sym]["candles"]["4h"]
        ]
    mut_manifest, _ = build_versioned_dataset(mutated, symbols=["BTC", "ETH", "SOL"], timeframes=("1h", "4h"))
    mut_baseline = run_deterministic_baseline(mutated, mut_manifest)
    mut_report = run_hypothesis_suite(mutated, mut_manifest, mut_baseline)
    for orig, mod in zip(report["hypotheses"], mut_report["hypotheses"], strict=True):
        assert orig["validation_return_pct"] == mod["validation_return_pct"]
        assert orig["validation_trades"] == mod["validation_trades"]

    md = render_hypothesis_markdown(report)
    assert "Hasil Eksperimen Hipotesis Struktural 4H · M10" in md
    assert "NO_AUTO_PROMOTION = True" in md

    _, bundle_path = save_versioned_dataset(tmp_path, manifest, bundle)
    base_json = tmp_path / "baseline.json"
    out_json = tmp_path / "hyp.json"
    out_md = tmp_path / "hyp.md"
    base_json.write_text(json.dumps(baseline), encoding="utf-8")
    assert (
        lab_main(
            [
                "--dataset",
                str(bundle_path),
                "--baseline-json",
                str(base_json),
                "--out-json",
                str(out_json),
                "--out-md",
                str(out_md),
            ]
        )
        == 0
    )
    assert out_json.is_file() and out_md.is_file()
