"""M6 regression tests. Market fixtures never leave this test process."""

from __future__ import annotations

from copy import deepcopy

import pytest

from custom.data.schemas import Candle
from custom.engine.arena import ArenaManifest, run_strategy_arena
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.regime_guard import entry_veto
from custom.research.regime_study import run_regime_study
from custom.tests.test_m5_strategy_arena import _build_fixture_dataset


def _history() -> list[Candle]:
    return [
        Candle(timestamp_ms=i * 3_600_000, open=100, high=101, low=99, close=100, volume=100)
        for i in range(26)
    ]


def test_guard_boundaries_and_joint_stress() -> None:
    rows = _history()
    rows[-1].volume = 25
    assert entry_veto(rows) is None
    rows[-1].volume = 24.99
    assert entry_veto(rows) == "thin_volume"
    rows[-1].high = 105  # true range of 6 vs 2 in each reference bar
    assert entry_veto(rows) == "thin_and_spike"
    rows[-1].volume = 100
    assert entry_veto(rows) == "volatility_spike"
    # A price gap is captured even when the candle itself is narrow.
    rows[-1] = rows[-1].model_copy(update=dict(open=110, high=111, low=109, close=110))
    assert entry_veto(rows) == "volatility_spike"


def test_guard_does_not_infer_liquidity_from_missing_or_flat_history() -> None:
    rows = _history()
    assert entry_veto(rows[1:]) == "insufficient_history"
    rows[2].timestamp_ms += 1
    assert entry_veto(rows) == "insufficient_history"
    rows = _history()
    rows[1].low = -1
    assert entry_veto(rows) == "invalid_prices"
    rows = _history()
    for row in rows[:-1]:
        row.volume = 0
    assert entry_veto(rows) == "insufficient_history"


def test_study_reproduces_reference_and_reports_real_vetoes_per_window() -> None:
    data = _build_fixture_dataset()
    for i in (55, 132, 150):
        data["BTC"]["candles"]["1h"][i].volume = 0
    arena = run_strategy_arena(data, dataset_source="test_fixture", slippage_bps=7, taker_fee_bps=9)
    reference = arena.participants[1]
    study = run_regime_study(arena.manifest, data)
    assert study == run_regime_study(
        ArenaManifest.model_validate_json(arena.manifest.model_dump_json()), data
    )
    assert study.paper_only and study.no_auto_promotion
    assert study.baseline_profile == reference.profile == "regime_filtered"
    assert study.policy.version == "volume_range_v1"

    for window, original in (
        (study.in_sample, reference.in_sample),
        (study.out_of_sample, reference.out_of_sample),
    ):
        assert window.baseline.net_return_pct == pytest.approx(original.net_return_pct, abs=0.000051)
        assert window.baseline.total_fees_usd == pytest.approx(original.total_fees_usd, abs=0.000051)
        assert window.baseline.bars_evaluated == window.candidate.bars_evaluated
        assert sum(window.market_counts.values()) == window.candidate.bars_evaluated
        assert window.market_counts["thin_volume"] >= 1
        assert window.veto_counts == {"thin_volume": 1}
        assert window.low_sample_size
        assert window.delta_return_pp == round(
            window.candidate.net_return_pct - window.baseline.net_return_pct, 6
        )
        (event,) = window.blocked_entries
        assert window.baseline.start_utc < event.bar_close_utc <= window.baseline.end_utc
        assert event.symbol == "BTC" and event.side == "LONG"
    assert study.out_of_sample.market_counts["thin_volume"] == 2
    assert study.in_sample.candidate.end_utc == study.out_of_sample.candidate.start_utc


def test_future_observations_cannot_change_previous_entries_or_exits() -> None:
    data = _build_fixture_dataset()
    future = deepcopy(data)
    hours = future["BTC"]["candles"]["1h"]
    for row in hours[132:]:
        row.volume = 0
    bt = WalkForwardBacktester(entry_veto=entry_veto)
    _, before = bt.run_detailed(data)
    _, after = bt.run_detailed(future)
    assert before.bar_equities[: 132 - 55] == after.bar_equities[: 132 - 55]
    for original, guarded in zip(before.bar_records, after.bar_records, strict=True):
        if guarded.bar_ts_ms < hours[132].timestamp_ms:
            assert original.model_dump(exclude={"opened_position_id"}) == guarded.model_dump(
                exclude={"opened_position_id"}
            )
            assert bool(original.opened_position_id) == bool(guarded.opened_position_id)
        elif guarded.bar_ts_ms == hours[132].timestamp_ms:
            assert original.opened_position_id is not None
            assert guarded.risk_gate_approved and not guarded.cash_buffer_blocked
            assert guarded.entry_veto_reason == "thin_volume"
            assert guarded.opened_position_id is None
    assert all(not r.opened_position_id for r in after.bar_records if r.bar_ts_ms >= hours[132].timestamp_ms)


def test_guard_does_not_reject_positions_already_open_or_override_risk_gate() -> None:
    data = _build_fixture_dataset()
    baseline, telemetry = WalkForwardBacktester().run_detailed(data)
    assert telemetry.bar_records[0].opened_position_id
    assert telemetry.bar_records[1].skipped_open_position
    data["BTC"]["candles"]["1h"][56].volume = 0
    report, candidate = WalkForwardBacktester(entry_veto=entry_veto).run_detailed(data)
    assert report.overall == baseline.overall
    assert candidate.bar_records[1].entry_veto_reason is None
    assert all(not r.opened_position_id or r.risk_gate_approved for r in candidate.bar_records)


def test_refuse_changed_assumptions_or_missing_observations() -> None:
    data = _build_fixture_dataset()
    manifest = run_strategy_arena(data, dataset_source="test_fixture").manifest
    with pytest.raises(ValueError, match="assumptions mismatch"):
        run_regime_study(manifest.model_copy(update={"taker_fee_bps": 0.0}), data)
    data["BTC"]["funding"].pop(80)
    with pytest.raises(ValueError, match="Dataset hash mismatch"):
        run_regime_study(manifest, data)
    missing_rate = run_strategy_arena(data, dataset_source="test_fixture").manifest
    with pytest.raises(ValueError, match="hourly funding"):
        run_regime_study(missing_rate, data)
    gapped = _build_fixture_dataset(drop_1h_indices=(80,))
    with pytest.raises(ValueError, match="Incomplete Arena run"):
        run_regime_study(run_strategy_arena(gapped, dataset_source="test_fixture").manifest, gapped)


def test_reuse_only_identical_closed_4h_windows_per_symbol_and_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from collections import Counter

    from custom.engine import backtester

    compute = backtester.compute_timeframe_indicators
    calls = Counter()

    def count_calls(tf, closed):
        if tf == "4h":
            calls[closed[-1].timestamp_ms] += 1
        return compute(tf, closed)

    monkeypatch.setattr(backtester, "compute_timeframe_indicators", count_calls)
    data = _build_fixture_dataset()
    data["ETH"] = deepcopy(data["BTC"])
    for rate in data["ETH"]["funding"]:
        rate.symbol = "ETH"
    for row in data["ETH"]["candles"]["4h"]:
        row.open = row.high = row.low = row.close = 5000
    bt = WalkForwardBacktester()
    for n in (1, 2):
        _, telemetry = bt.run_detailed(data)
        expected = {
            (t + 3_600_000) // 14_400_000 * 14_400_000 - 14_400_000 for t in telemetry.eval_timestamps
        }
        assert calls == {ts: 2 * n for ts in expected}
        btc, eth = telemetry.bar_records[:2]
        assert btc.trend_bias_4h == "bullish" and eth.trend_bias_4h == "neutral"
