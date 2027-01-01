"""M10 experimental foundation tests: versioned dataset hash, split integrity, and deterministic baseline."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json

import pytest

from custom.data.hyperliquid import TIMEFRAME_INTERVAL_MS
from custom.data.schemas import Candle, FundingHistoryPoint
from custom.research.m10_benchmark import (
    DEFAULT_M10_BASELINE_PROFILES,
    evaluate_candidate_vs_baseline,
    main as benchmark_main,
    render_baseline_markdown,
    run_deterministic_baseline,
)
from custom.research import m10_dataset
from custom.research.m10_dataset import (
    build_versioned_dataset,
    load_and_verify_versioned_dataset,
    main as dataset_main,
    save_versioned_dataset,
)


def _make_synthetic_dataset(*, inject_gap: bool = False) -> dict[str, dict[str, object]]:
    base_ms = int(datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)

    def _candles(tf: str, count: int, skip_idx: int | None = None) -> list[Candle]:
        step = TIMEFRAME_INTERVAL_MS[tf]
        out: list[Candle] = []
        for idx in range(count):
            if skip_idx is not None and idx == skip_idx:
                continue
            price = 90_000.0 + idx * 25.0 + ((idx % 5) - 2) * 40.0
            out.append(
                Candle(
                    timestamp_ms=base_ms + idx * step,
                    open=price - 10.0,
                    high=price + 50.0,
                    low=price - 45.0,
                    close=price + 10.0,
                    volume=120.0 + idx,
                )
            )
        return out

    c_1h = _candles("1h", 260, skip_idx=50 if inject_gap else None)
    c_4h = _candles("4h", 260)
    funding = [
        FundingHistoryPoint(
            symbol="BTC",
            timestamp_ms=base_ms + idx * TIMEFRAME_INTERVAL_MS["1h"],
            funding_rate_hourly=0.00001,
        )
        for idx in range(260)
    ]
    return {"BTC": {"candles": {"1h": c_1h, "4h": c_4h}, "funding": funding}}


def test_m10_versioned_dataset_hash_splits_gap_and_tamper_detection(tmp_path):
    ds = _make_synthetic_dataset(inject_gap=False)
    manifest_1, bundle_1 = build_versioned_dataset(ds, symbols=["BTC"], timeframes=("1h", "4h"))
    manifest_2, _ = build_versioned_dataset(ds, symbols=["BTC"], timeframes=("1h", "4h"))

    assert manifest_1["dataset_hash"] == manifest_2["dataset_hash"]
    assert manifest_1["dataset_id"] == manifest_2["dataset_id"]
    assert manifest_1["complete"] is True
    assert manifest_1["gap_counts"]["BTC"]["1h"] == 0
    assert manifest_1["paper_only"] is True
    assert manifest_1["no_auto_promotion"] is True

    splits = manifest_1["splits"]
    assert splits["train"]["end_ms"] < splits["val"]["start_ms"]
    assert splits["val"]["end_ms"] < splits["test"]["start_ms"]

    _, bundle_path = save_versioned_dataset(tmp_path, manifest_1, bundle_1)
    loaded_manifest, loaded_ds = load_and_verify_versioned_dataset(bundle_path)
    assert loaded_manifest["dataset_hash"] == manifest_1["dataset_hash"]
    assert len(loaded_ds["BTC"]["candles"]["1h"]) == 260

    # Tampering a single candle close must trigger SHA-256 verification failure.
    tampered = json.loads(bundle_path.read_text(encoding="utf-8"))
    tampered["data"]["BTC"]["candles"]["1h"][10]["close"] += 1.0
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ValueError, match="Dataset hash mismatch"):
        load_and_verify_versioned_dataset(tampered_path)

    # Gap detection marks dataset incomplete honestly.
    gap_manifest, _ = build_versioned_dataset(
        _make_synthetic_dataset(inject_gap=True),
        symbols=["BTC"],
        timeframes=("1h", "4h"),
    )
    assert gap_manifest["complete"] is False
    assert gap_manifest["gap_counts"]["BTC"]["1h"] == 1


def test_m10_deterministic_baseline_scorecard_and_cli(tmp_path):
    ds = _make_synthetic_dataset(inject_gap=False)
    manifest, bundle = build_versioned_dataset(ds, symbols=["BTC"], timeframes=("1h", "4h"))
    _, bundle_path = save_versioned_dataset(tmp_path, manifest, bundle)

    scorecard = run_deterministic_baseline(ds, manifest, train_ratio=0.6)
    assert scorecard["paper_only"] is True
    assert scorecard["no_auto_promotion"] is True
    assert scorecard["budget_approved_usd"] == 0.0
    assert scorecard["worker_activation_allowed"] is False
    assert scorecard["dataset_hash"] == manifest["dataset_hash"]
    assert scorecard["schema_version"] == "m10_baseline_v2"
    assert scorecard["evaluation"]["test"] == manifest["splits"]["test"]
    assert scorecard["evaluation"]["validation"] == manifest["splits"]["val"]
    assert all("stress_return_pct" in p and "oos_fees_usd" in p for p in scorecard["profiles"])
    assert [p["profile"] for p in scorecard["profiles"]] == list(DEFAULT_M10_BASELINE_PROFILES)

    md = render_baseline_markdown(scorecard)
    assert "Scorecard Baseline Deterministik · M10" in md
    assert "$0 (belum disetujui)" in md
    assert "NO_AUTO_PROMOTION" in md

    out_json = tmp_path / "scorecard.json"
    out_md = tmp_path / "scorecard.md"
    rc = benchmark_main(
        [
            "--dataset",
            str(bundle_path),
            "--out-json",
            str(out_json),
            "--out-md",
            str(out_md),
        ]
    )
    assert rc == 0
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["dataset_hash"] == manifest["dataset_hash"]
    assert out_md.is_file()


def test_m10_dataset_cli_and_candidate_gate(tmp_path, monkeypatch):
    fake_ds = _make_synthetic_dataset(inject_gap=False)
    monkeypatch.setattr(m10_dataset, "fetch_backtest_dataset", lambda **_kwargs: fake_ds)

    ds_dir = tmp_path / "ds"
    manifest_copy = tmp_path / "manifest.json"
    rc = dataset_main(
        [
            "--symbols",
            "BTC",
            "--days",
            "11",
            "--out-dir",
            str(ds_dir),
            "--manifest-copy",
            str(manifest_copy),
            "--end-utc",
            "2026-06-12T00:00:00Z",
        ]
    )
    assert rc == 0
    assert manifest_copy.is_file()
    copied = json.loads(manifest_copy.read_text(encoding="utf-8"))
    bundle_path = ds_dir / f"{copied['dataset_id']}.json"
    manifest, loaded_ds = load_and_verify_versioned_dataset(bundle_path)
    scorecard = run_deterministic_baseline(loaded_ds, manifest, train_ratio=0.6)
    best_ret = float(scorecard["best_oos_return_pct"])

    # Mismatched dataset hash fails
    bad_hash = evaluate_candidate_vs_baseline(
        {
            "dataset_hash": "0" * 64,
            "evaluation": scorecard["evaluation"],
            "oos_return_pct": max(1.0, best_ret + 5.0),
            "oos_trades": 30,
            "oos_max_drawdown_pct": 8.0,
        },
        scorecard,
    )
    assert bad_hash["passed"] is False
    assert "same_dataset_hash" in bad_hash["failed_checks"]

    # Low sample size fails
    low_sample = evaluate_candidate_vs_baseline(
        {
            "dataset_hash": manifest["dataset_hash"],
            "evaluation": scorecard["evaluation"],
            "oos_return_pct": max(1.0, best_ret + 5.0),
            "oos_trades": 5,
            "oos_max_drawdown_pct": 8.0,
        },
        scorecard,
    )
    assert low_sample["passed"] is False
    assert "sufficient_sample" in low_sample["failed_checks"]

    # Excessive drawdown fails
    high_dd = evaluate_candidate_vs_baseline(
        {
            "dataset_hash": manifest["dataset_hash"],
            "evaluation": scorecard["evaluation"],
            "oos_return_pct": max(1.0, best_ret + 5.0),
            "oos_trades": 30,
            "oos_max_drawdown_pct": 25.0,
        },
        scorecard,
    )
    assert high_dd["passed"] is False
    assert "drawdown_within_limit" in high_dd["failed_checks"]

    # Strong candidate passes gate, yet auto-promotion remains hard-disabled
    strong = evaluate_candidate_vs_baseline(
        {
            "dataset_hash": manifest["dataset_hash"],
            "evaluation": scorecard["evaluation"],
            "oos_return_pct": max(1.0, best_ret + 5.0),
            "oos_trades": 30,
            "oos_max_drawdown_pct": 8.0,
        },
        scorecard,
    )
    assert strong["passed"] is True
    assert strong["failed_checks"] == []
    assert strong["paper_only"] is True
    assert strong["no_auto_promotion"] is True
    assert strong["worker_activation_allowed"] is False
    assert strong["requires_owner_review"] is True


def test_windows_reset_portfolio_and_exclude_future_data(monkeypatch):
    from custom.engine.backtester import WalkForwardBacktester

    dataset = _make_synthetic_dataset()
    manifest, _ = build_versioned_dataset(dataset, symbols=["BTC"], train_ratio=0.5, val_ratio=0.3)
    real_run = WalkForwardBacktester.run
    calls = []

    def trace(engine, window, **kwargs):
        series = window["BTC"]
        result = real_run(engine, window, **kwargs)
        stop = round(result.overall.end_utc.timestamp() * 1000)
        for tf, candles in series["candles"].items():
            assert candles[-1].timestamp_ms + TIMEFRAME_INTERVAL_MS[tf] <= stop
        assert series["funding"][-1].timestamp_ms < stop
        calls.append(
            (
                engine,
                engine.warmup_bars,
                result.overall.bars_evaluated,
                engine.taker_fee_bps,
                engine.slippage_bps,
            )
        )
        return result

    monkeypatch.setattr(WalkForwardBacktester, "run", trace)
    run_deterministic_baseline(dataset, manifest, profiles=("baseline_legacy",))
    assert len({id(c[0]) for c in calls}) == 3
    assert [c[1:] for c in calls] == [(130, 78, 5, 5), (208, 52, 5, 5), (208, 52, 10, 10)]


@pytest.mark.parametrize("issue", ["gap", "funding", "4h", "timestamp", "split", "hash", "ratio"])
def test_reject_unreliable_scorecard_data(issue):
    dataset = _make_synthetic_dataset(inject_gap=issue == "gap")
    if issue == "funding":
        dataset["BTC"]["funding"].pop(59)
    if issue == "4h":
        dataset["BTC"]["candles"]["4h"] = dataset["BTC"]["candles"]["4h"][:50]
    if issue == "timestamp":
        bars = dataset["BTC"]["candles"]["4h"]
        dataset["BTC"]["candles"]["4h"] = [
            c.model_copy(update={"timestamp_ms": c.timestamp_ms + 1}) for c in bars
        ]
    manifest, _ = build_versioned_dataset(dataset, symbols=["BTC"])
    if issue == "split":
        manifest["splits"]["test"]["start_ms"] -= TIMEFRAME_INTERVAL_MS["1h"]
    if issue == "hash":
        manifest["dataset_hash"] = "f" * 64
    with pytest.raises(ValueError):
        run_deterministic_baseline(dataset, manifest, train_ratio=0.5 if issue == "ratio" else None)


@pytest.fixture(scope="module")
def complete_comparison():
    dataset = _make_synthetic_dataset()
    manifest, _ = build_versioned_dataset(dataset, symbols=["BTC"])
    card = run_deterministic_baseline(dataset, manifest)
    candidate = {
        "dataset_hash": card["dataset_hash"],
        "evaluation": deepcopy(card["evaluation"]),
        "oos_return_pct": max(1.0, card["best_oos_return_pct"] + 1),
        "oos_trades": 20,
        "oos_max_drawdown_pct": 15.0,
    }
    assert evaluate_candidate_vs_baseline(candidate, card)["passed"]
    return card, candidate


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("oos_trades", True),
        ("oos_trades", 20.5),
        ("oos_trades", "30"),
        ("oos_return_pct", float("inf")),
        ("oos_return_pct", float("nan")),
        ("oos_return_pct", 0.0),
        ("oos_return_pct", None),
        ("oos_max_drawdown_pct", -1.0),
        ("oos_max_drawdown_pct", float("nan")),
        ("evaluation", None),
        ("evaluation", {}),
    ],
)
def test_gate_rejects_unusable_metrics(complete_comparison, key, value):
    card, candidate = complete_comparison
    result = evaluate_candidate_vs_baseline({**candidate, key: value}, card)
    assert not result["passed"]
    assert not result["worker_activation_allowed"]
    json.dumps(result, allow_nan=False)


def test_gate_requires_identical_period_and_costs_and_all_baselines(complete_comparison):
    card, candidate = complete_comparison
    for key in ("taker_fee_bps", "slippage_bps", "requested_leverage", "reset_portfolio"):
        changed = deepcopy(candidate)
        changed["evaluation"][key] = 0
        assert not evaluate_candidate_vs_baseline(changed, card)["passed"]
    changed = deepcopy(candidate)
    changed["evaluation"]["test"]["start_ms"] += TIMEFRAME_INTERVAL_MS["1h"]
    assert "same_evaluation" in evaluate_candidate_vs_baseline(changed, card)["failed_checks"]
    for overrides in ({"min_oos_trades": 0}, {"max_oos_drawdown_cap_pct": 25}):
        assert not evaluate_candidate_vs_baseline(candidate, card, **overrides)["passed"]
    for bad in (
        {"schema_version": "m10_baseline_v1"},
        {"best_oos_return_pct": -500},
        {"profiles": card["profiles"][:-1]},
        {"dataset_complete": False},
    ):
        assert not evaluate_candidate_vs_baseline(candidate, {**card, **bad})["passed"]
