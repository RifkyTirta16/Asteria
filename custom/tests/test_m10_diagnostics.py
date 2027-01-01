"""M10.5 · Mechanical attribution, window integrity and deterministic replay."""

from datetime import datetime, timedelta, timezone
import json

import pytest

from custom.engine.models import BacktestTradeEntryMeta, ClosedTrade
from custom.research.m10_benchmark import run_deterministic_baseline
from custom.research.m10_dataset import build_versioned_dataset, save_versioned_dataset
from custom.research.m10_diagnostics import diagnose, explain_trade, main, summarize
from custom.tests.test_m10_foundation import _make_synthetic_dataset


def _example(side="LONG", move=1.0, funding=0.0, bias="bullish", position="opaque"):
    opened = datetime(2026, 1, 1, 1, tzinfo=timezone.utc)
    sign = 1 if side == "LONG" else -1
    exit_price = 100 + sign * move
    # One unit. Slippage of 0.25 and fee of 0.50 per leg. Isolated margin of 20.
    capped = move - 1 < -20
    trade = ClosedTrade(
        position_id=position,
        trade_id="unreported",
        symbol="BTC",
        side=side,
        opened_at_utc=opened,
        closed_at_utc=opened + timedelta(hours=2),
        entry_price=100,
        entry_fill_price=100 + sign * 0.25,
        size_coins=1,
        exit_price=exit_price,
        exit_fill_price=exit_price - sign * 0.25,
        leverage=5,
        stop_loss=100 - sign * 5,
        take_profit=100 + sign * 10,
        liquidation_price=100 - sign * 20,
        entry_notional_usd=100 + sign * 0.25,
        exit_notional_usd=exit_price - sign * 0.25,
        margin_locked_usd=20,
        entry_fee_usd=0.5,
        exit_fee_usd=0.5,
        total_fee_usd=1,
        total_funding_usd=funding,
        gross_pnl_usd=move - 0.5,
        realized_pnl_usd=max(-20.5, move - 1.5) + funding,
        return_on_margin_pct=0,
        bankruptcy_capped=capped,
        close_reason="LIQUIDATION" if capped else "STOP_LOSS",
    )
    meta = BacktestTradeEntryMeta(
        position_id=position,
        symbol="BTC",
        side=side,
        entry_bar_close_utc=opened,
        entry_bar_ts_ms=int(opened.timestamp() * 1000) - 3_600_000,
        entry_in_sample=False,
        entry_trend_bias_4h=bias,
    )
    return trade, meta


@pytest.mark.parametrize(
    "side,bias,alignment",
    [
        ("LONG", "bullish", "aligned"),
        ("SHORT", "bearish", "aligned"),
        ("LONG", "bearish", "opposed"),
        ("SHORT", "bullish", "opposed"),
        ("SHORT", "neutral", "neutral"),
    ],
)
def test_cost_flip_and_entry_alignment_without_id_leaks(side, bias, alignment):
    row = explain_trade(*_example(side, bias=bias))
    assert row["price_usd"] == 1
    assert row["slippage_usd"] == 0.5
    assert row["fees_usd"] == 1
    assert row["net_usd"] == -0.5
    assert row["alignment_4h"] == alignment
    assert row["loss_type"] == "execution_flip"
    assert row["hours"] == 2
    assert row == explain_trade(*_example(side, bias=bias, position="other"))
    assert "unreported" not in json.dumps(row)


def test_signed_funding_trailing_stops_breakeven_and_bankruptcy_floor():
    rows = [
        explain_trade(*_example(move=m, funding=f))
        for m, f in [(-5, 0.5), (2, -1), (3, 0), (1.5, 0), (-30, -1)]
    ]
    assert [r["loss_type"] for r in rows] == ["price_loss", "funding_flip", None, None, "price_loss"]
    assert rows[2]["exit"] == "STOP_LOSS" and rows[2]["net_usd"] > 0
    assert rows[4]["floor_usd"] == 11 and rows[4]["net_usd"] == -21.5
    totals = summarize(rows)
    assert totals["losses"] == 3 and totals["wins"] == 1
    assert totals["net_usd"] == pytest.approx(-26.5)
    assert totals["below_20_trades"]
    assert summarize([])["expectancy_usd"] is None
    assert not summarize(rows * 4)["below_20_trades"]


@pytest.mark.parametrize(
    "field,wrong",
    [
        ("gross_pnl_usd", -1),
        ("total_fee_usd", 5),
        ("realized_pnl_usd", 3),
        ("bankruptcy_capped", True),
        ("position_id", "unknown"),
    ],
)
def test_reject_broken_ledger_or_mismatched_entry(field, wrong):
    trade, meta = _example()
    with pytest.raises(ValueError):
        explain_trade(trade.model_copy(update={field: wrong}), meta)


@pytest.fixture(scope="module")
def frozen():
    dataset = _make_synthetic_dataset()
    manifest, bundle = build_versioned_dataset(dataset, symbols=["BTC"])
    return dataset, manifest, bundle, run_deterministic_baseline(dataset, manifest)


def test_cli_replays_both_windows_and_preserves_inputs(frozen, tmp_path):
    dataset, manifest, bundle, card = frozen
    _, path = save_versioned_dataset(tmp_path, manifest, bundle)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(card))
    result = tmp_path / "report.json"
    md = tmp_path / "report.md"
    args = [
        "--dataset",
        str(path),
        "--baseline",
        str(baseline),
        "--out-md",
        str(md),
        "--out-json",
        str(result),
    ]
    assert main(args) == 0
    report = json.loads(result.read_text())
    assert report == diagnose(dataset, manifest, card)
    assert report["paper_only"] and report["no_auto_promotion"]
    assert not report["worker_activation_allowed"]
    assert "Uji akhir" in md.read_text() and "Validasi" in md.read_text()
    assert len(report["cases"]) == 4
    for case, reference in zip(report["cases"], card["profiles"], strict=True):
        for key, prefix in [("validation", "validation"), ("test", "oos")]:
            part = case[key]
            assert len(part["trades"]) == reference[f"{prefix}_trades"]
            assert round(part["return_pct"], 4) == reference[f"{prefix}_return_pct"]
            for groups in part["by"].values():
                assert sum(g["net_usd"] for g in groups.values()) == pytest.approx(part["summary"]["net_usd"])
    with pytest.raises(SystemExit):
        main(args[:-1] + [str(path)])
    assert json.loads(path.read_text()) == bundle


def test_gate_rejects_stale_or_inconsistent_baseline(frozen):
    dataset, manifest, _, card = frozen
    for override in (
        {"dataset_hash": "0" * 64},
        {"worker_activation_allowed": True},
        {"symbols": ["ETH"]},
        {"evaluation": {**card["evaluation"], "taker_fee_bps": 0}},
        {"schema_version": "m10_baseline_v1"},
        {"profiles": card["profiles"][:1]},
    ):
        with pytest.raises(ValueError, match="matching"):
            diagnose(dataset, manifest, {**card, **override})
    rows = [dict(row) for row in card["profiles"]]
    rows[0]["validation_trades"] += 1
    with pytest.raises(ValueError, match="differs"):
        diagnose(dataset, manifest, {**card, "profiles": rows})

    altered = [dict(row) for row in card["profiles"]]
    altered[0]["oos_fees_usd"] += 1
    with pytest.raises(ValueError, match="differs"):
        diagnose(dataset, manifest, {**card, "profiles": altered})
