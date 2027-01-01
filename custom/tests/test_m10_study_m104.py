"""M10-4 · Synthetic tests for pre-registered directional and 4h multi-regime study."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import math

from custom.data.schemas import Candle, FundingHistoryPoint
from custom.research.m10_dataset import build_versioned_dataset, save_versioned_dataset
from custom.research.m10_study_m104 import (
    STUDY2_HYPOTHESES,
    _simulate_4h_native,
    evaluate_m104_gate,
    main,
    run_study1_directional,
    run_study2_4h,
)
from custom.tests.test_m10_foundation import _make_synthetic_dataset


def _make_synthetic_4h_dataset(bars: int = 360) -> dict[str, dict[str, list]]:
    base = datetime(2025, 1, 1, 0, 0, tzinfo=timezone.utc)
    base_ms = int(base.timestamp() * 1000)
    four_h_ms = 4 * 3_600_000
    hour_ms = 3_600_000
    dataset: dict[str, dict[str, list]] = {}
    for sym, start_p, phase in (("BTC", 50_000.0, 0.0), ("ETH", 2_500.0, 0.8), ("SOL", 120.0, 1.6)):
        candles_4h: list[Candle] = []
        funding: list[FundingHistoryPoint] = []
        price = start_p
        for idx in range(bars):
            ts_ms = base_ms + idx * four_h_ms
            drift = 0.004 * math.sin((idx / 14.0) + phase) + 0.0012 * math.cos((idx / 31.0) + phase)
            open_p = price
            close_p = max(1.0, open_p * (1.0 + drift))
            high_p = max(open_p, close_p) * 1.008
            low_p = min(open_p, close_p) * 0.992
            candles_4h.append(
                Candle(
                    timestamp_ms=ts_ms,
                    open=open_p,
                    high=high_p,
                    low=low_p,
                    close=close_p,
                    volume=1000.0 + idx,
                )
            )
            for h in range(4):
                funding.append(
                    FundingHistoryPoint(
                        symbol=sym,
                        timestamp_ms=ts_ms + h * hour_ms,
                        funding_rate_hourly=0.00004 * math.sin((idx / 20.0) + phase),
                    )
                )
            price = close_p
        dataset[sym] = {"candles": {"4h": candles_4h}, "funding": funding}
    return dataset


def test_study2_zero_lookahead_and_side_reconciliation():
    dataset = _make_synthetic_4h_dataset(300)
    manifest, _ = build_versioned_dataset(
        dataset,
        symbols=["BTC", "ETH", "SOL"],
        timeframes=("4h",),
        train_ratio=0.4,
        val_ratio=0.3,
    )
    val_split = manifest["splits"]["val"]
    test_split = manifest["splits"]["test"]
    val_start = int(manifest["splits"]["train"]["bars"])
    test_start = val_start + int(val_split["bars"])

    base_report = run_study2_4h(dataset, manifest)
    assert base_report["paper_only"] is True
    assert base_report["no_auto_promotion"] is True
    assert base_report["worker_activation_allowed"] is False
    assert base_report["total_hypotheses"] == len(STUDY2_HYPOTHESES)
    assert base_report["budget_approved_usd"] == 0.0

    for hyp in base_report["hypotheses"]:
        assert hyp["oos_long_trades"] + hyp["oos_short_trades"] == hyp["oos_trades"]
        assert hyp["validation_long_trades"] + hyp["validation_short_trades"] == hyp["validation_trades"]

    # Mutate every candle and funding point strictly after val.end_ms
    mutated: dict[str, dict[str, list]] = {}
    for sym, entry in dataset.items():
        c4 = [
            c.model_copy(update={"open": c.open * 3.0, "high": c.high * 3.5, "low": c.low * 2.5, "close": c.close * 3.2})
            if c.timestamp_ms > int(val_split["end_ms"])
            else c
            for c in entry["candles"]["4h"]
        ]
        fp = [
            f.model_copy(update={"funding_rate_hourly": 0.01})
            if f.timestamp_ms >= int(val_split["end_ms"]) + 4 * 3_600_000
            else f
            for f in entry["funding"]
        ]
        mutated[sym] = {"candles": {"4h": c4}, "funding": fp}

    for hyp in STUDY2_HYPOTHESES:
        orig_val = _simulate_4h_native(dataset, ["BTC", "ETH", "SOL"], hyp, val_start, int(val_split["end_ms"]))
        mut_val = _simulate_4h_native(mutated, ["BTC", "ETH", "SOL"], hyp, val_start, int(val_split["end_ms"]))
        assert orig_val == mut_val

        orig_test = _simulate_4h_native(dataset, ["BTC", "ETH", "SOL"], hyp, test_start, int(test_split["end_ms"]))
        assert orig_test["bars_evaluated"] == int(test_split["bars"])


def test_m104_gate_requires_all_six_checks():
    passing = {
        "validation_trades": 25,
        "oos_trades": 22,
        "validation_return_pct": 4.2,
        "oos_return_pct": 6.5,
        "stress_return_pct": 3.1,
        "validation_max_drawdown_pct": 11.0,
        "oos_max_drawdown_pct": 12.5,
    }
    passed, failed = evaluate_m104_gate(passing)
    assert passed is True and failed == []

    for key, bad_val, expected_check in (
        ("validation_trades", 19, "sufficient_sample_val"),
        ("oos_trades", 19, "sufficient_sample_test"),
        ("validation_return_pct", 0.0, "positive_validation"),
        ("oos_return_pct", -0.1, "positive_oos"),
        ("stress_return_pct", 0.0, "positive_stress_2x"),
        ("oos_max_drawdown_pct", 15.1, "max_drawdown_within_limit"),
    ):
        ok, errs = evaluate_m104_gate({**passing, key: bad_val})
        assert ok is False and expected_check in errs


def test_study1_reports_both_sides_and_insufficient_sample_verdict():
    dataset = _make_synthetic_dataset()
    manifest, _ = build_versioned_dataset(dataset, symbols=["BTC"])
    timeline = [c.timestamp_ms for c in dataset["BTC"]["candles"]["1h"]]
    start_ms = timeline[60]
    end_ms = timeline[-1]

    report = run_study1_directional([("U1", manifest, dataset, start_ms, end_ms)])
    assert report["paper_only"] is True
    assert report["no_auto_promotion"] is True
    assert report["worker_activation_allowed"] is False
    assert report["delete_short_allowed"] is False
    trending = report["pooled"]["by_regime_side"]["trending"]
    assert set(trending) == {"LONG", "SHORT"}
    verdict = report["pooled"]["trending_verdict"]
    if trending["LONG"]["trades"] < 20 or trending["SHORT"]["trades"] < 20:
        assert verdict["verdict"] == "INSUFFICIENT_SAMPLE"
    assert verdict["delete_short_allowed"] is False


def test_cli_study1_and_study2_deterministic(tmp_path):
    # Study 2 CLI
    ds4 = _make_synthetic_4h_dataset(240)
    m4, b4 = build_versioned_dataset(ds4, symbols=["BTC", "ETH", "SOL"], timeframes=("4h",), train_ratio=0.4, val_ratio=0.3)
    _, p4 = save_versioned_dataset(tmp_path, m4, b4)
    s2_json = tmp_path / "s2.json"
    s2_md = tmp_path / "s2.md"
    assert main(["run-study2", "--dataset", str(p4), "--out-json", str(s2_json), "--out-md", str(s2_md)]) == 0
    s2_payload = json.loads(s2_json.read_text(encoding="utf-8"))
    assert s2_payload == run_study2_4h(ds4, m4)
    assert "M10-4 · Study 2" in s2_md.read_text(encoding="utf-8")

    # Study 1 CLI
    ds1 = _make_synthetic_dataset()
    m1, b1 = build_versioned_dataset(ds1, symbols=["BTC"])
    _, p1 = save_versioned_dataset(tmp_path, m1, b1)
    start_iso = datetime.fromtimestamp(ds1["BTC"]["candles"]["1h"][60].timestamp_ms / 1000, timezone.utc).isoformat()
    s1_json = tmp_path / "s1.json"
    s1_md = tmp_path / "s1.md"
    assert (
        main(
            [
                "run-study1",
                "--dataset-u1",
                str(p1),
                "--u1-eval-start-utc",
                start_iso,
                "--dataset-u2",
                str(p1),
                "--u2-eval-start-utc",
                start_iso,
                "--out-json",
                str(s1_json),
                "--out-md",
                str(s1_md),
            ]
        )
        == 0
    )
    s1_payload = json.loads(s1_json.read_text(encoding="utf-8"))
    assert s1_payload["pooled"]["trades"] == s1_payload["windows"][0]["summary"]["trades"] * 2
    assert "M10-4 · Study 1" in s1_md.read_text(encoding="utf-8")
    assert (datetime.now(timezone.utc) + timedelta(seconds=1)) > datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert json.loads(p4.read_text(encoding="utf-8")) == b4
    assert json.loads(p1.read_text(encoding="utf-8")) == b1
