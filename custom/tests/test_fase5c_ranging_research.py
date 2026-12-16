"""Offline tes Fase 5C: hipotesis strategi regime `ranging` (range_mean_reversion)
dibandingkan `baseline_legacy` dan `regime_filtered` pada dataset sintetis yang sama,
tanpa pemanggilan API live. Verifikasi JSON strict (nol NaN/Inf) dan graduation gate.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import pytest

from custom.data.schemas import Candle, FundingHistoryPoint
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.models import RiskConfig
from custom.research.fase5c_ranging_research import (
    DEFAULT_RESEARCH_TIMEFRAMES,
    DEFAULT_SYMBOLS,
    EVALUATED_PROFILES,
    Fase5cRangingReport,
    evaluate_fase5c_profiles,
    render_fase5c_markdown,
    save_report_json,
)

_HOUR_MS = 3_600_000


def _build_synthetic_dataset(
    *,
    symbols: tuple[str, ...] = ("BTC", "ETH", "SOL"),
    n_1h_bars: int = 220,
) -> dict[str, dict[str, Any]]:
    """Dataset 1h+4h multi-regime sintetis (trending -> ranging -> chop -> reversal)."""
    t0 = 1_700_000_000_000 - (1_700_000_000_000 % (4 * _HOUR_MS))
    dataset: dict[str, dict[str, Any]] = {}
    for s_idx, sym in enumerate(symbols):
        base = 100.0 * (s_idx + 1)
        px = base
        closes: list[float] = []
        for i in range(n_1h_bars):
            phase = i % 160
            if phase < 70:
                px += 0.006 * base
            elif phase < 120:
                px += (0.01 * base) if (i % 2 == 0) else (-0.01 * base)
            elif phase < 145:
                px -= 0.008 * base
            else:
                px += (0.005 * base) if (i % 3 != 0) else (-0.009 * base)
            closes.append(max(5.0, px))

        candles_1h: list[Candle] = []
        funding: list[FundingHistoryPoint] = []
        for i, close in enumerate(closes):
            open_px = closes[i - 1] if i > 0 else close
            spread = 0.005 * base
            candles_1h.append(
                Candle(
                    timestamp_ms=t0 + i * _HOUR_MS,
                    open=open_px,
                    high=max(open_px, close) + spread,
                    low=min(open_px, close) - spread,
                    close=close,
                    volume=1000.0 + i,
                )
            )
            funding.append(
                FundingHistoryPoint(
                    symbol=sym,
                    timestamp_ms=t0 + i * _HOUR_MS,
                    funding_rate_hourly=0.00005,
                )
            )

        candles_4h: list[Candle] = []
        for k in range(40, 0, -1):
            w_px = base * 0.85 + (40 - k) * (0.003 * base)
            candles_4h.append(
                Candle(
                    timestamp_ms=t0 - k * 4 * _HOUR_MS,
                    open=w_px,
                    high=w_px + 0.01 * base,
                    low=w_px - 0.01 * base,
                    close=w_px + 0.002 * base,
                    volume=4000.0,
                )
            )
        for idx in range(0, len(closes) - 3, 4):
            sub = closes[idx : idx + 4]
            candles_4h.append(
                Candle(
                    timestamp_ms=t0 + idx * _HOUR_MS,
                    open=sub[0],
                    high=max(sub),
                    low=min(sub),
                    close=sub[-1],
                    volume=sum(1000.0 + j for j in range(idx, idx + 4)),
                )
            )

        dataset[sym] = {
            "candles": {"1h": candles_1h, "4h": sorted(candles_4h, key=lambda c: c.timestamp_ms)},
            "funding": funding,
        }
    return dataset


@pytest.mark.parametrize("profile", EVALUATED_PROFILES)
def test_fase5c_each_profile_produces_valid_oos_result(profile: str) -> None:
    dataset = _build_synthetic_dataset()
    report = evaluate_fase5c_profiles(
        dataset=dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=30,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        train_ratio=0.6,
        initial_balance_usd=10_000.0,
        requested_leverage=3.0,
        slippage_bps=5.0,
        taker_fee_bps=5.0,
        risk_config=RiskConfig(),
    )
    assert isinstance(report, Fase5cRangingReport)
    assert profile in report.profiles
    res = report.profiles[profile]
    assert res.profile == profile
    assert isinstance(res.net_return_pct, float) and math.isfinite(res.net_return_pct)
    assert isinstance(res.expectancy_usd, float) and math.isfinite(res.expectancy_usd)
    assert isinstance(res.max_drawdown_pct, float) and math.isfinite(res.max_drawdown_pct)
    assert res.graduation_gate_total == 6
    assert 0 <= res.graduation_gate_passed <= 6


def test_fase5c_comparison_has_honest_verdict() -> None:
    dataset = _build_synthetic_dataset()
    report = evaluate_fase5c_profiles(
        dataset=dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=30,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        train_ratio=0.6,
        initial_balance_usd=10_000.0,
        requested_leverage=3.0,
    )
    assert isinstance(report.comparison.honest_verdict, str)
    assert len(report.comparison.honest_verdict) > 10
    # Semua profil dievaluasi.
    assert set(report.profiles.keys()) == set(EVALUATED_PROFILES)


def test_fase5c_report_json_serializes_strict(tmp_path) -> None:
    dataset = _build_synthetic_dataset()
    report = evaluate_fase5c_profiles(
        dataset=dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=30,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        train_ratio=0.6,
        initial_balance_usd=10_000.0,
        requested_leverage=3.0,
    )
    out_json = tmp_path / "fase5c_test.json"
    save_report_json(report, out_json)
    text = out_json.read_text(encoding="utf-8")
    assert "NaN" not in text and "Infinity" not in text
    # Re-parse to confirm valid strict JSON.
    import json as _json

    _json.loads(text, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))


def test_fase5c_markdown_render_nonempty() -> None:
    dataset = _build_synthetic_dataset()
    report = evaluate_fase5c_profiles(
        dataset=dataset,
        symbols=("BTC", "ETH", "SOL"),
        requested_days=30,
        timeframes=DEFAULT_RESEARCH_TIMEFRAMES,
        train_ratio=0.6,
        initial_balance_usd=10_000.0,
        requested_leverage=3.0,
    )
    md = render_fase5c_markdown(report)
    assert "Fase 5C" in md
    assert "range_mean_reversion" in md
    assert "baseline_legacy" in md
    assert "regime_filtered" in md
