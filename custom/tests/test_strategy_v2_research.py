"""Deterministic offline unit tests for `structural_trend_v2` and Strategy Lab v2."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone

from custom.data.schemas import (
    Candle,
    FundingHistoryPoint,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    TimeframeIndicators,
)
from custom.engine.ai_desk import AITradingDesk, SUPPORTED_STRATEGY_PROFILES
from custom.engine.models import RiskConfig
from custom.research.strategy_lab_v2 import (
    ALL_RESEARCH_PROFILES,
    evaluate_strategy_lab_v2,
    render_strategy_lab_markdown,
)


def _make_tf(
    timeframe: str,
    *,
    last_close: float = 100.0,
    atr_14: float = 1.0,
    atr_pct: float = 1.0,
    ema_20: float = 99.2,
    ema_50: float = 97.5,
    trend_bias: str = "bullish",
    adx_14: float = 28.0,
    plus_di_14: float = 30.0,
    minus_di_14: float = 15.0,
    efficiency_ratio_20: float = 0.35,
    atr_expansion_ratio: float = 1.1,
    regime: str = "trending",
    recent_swing_high: float = 112.0,
    recent_swing_low: float = 97.8,
) -> TimeframeIndicators:
    return TimeframeIndicators(
        timeframe=timeframe,  # type: ignore[arg-type]
        candle_count=100,
        last_close=last_close,
        atr_14=atr_14,
        atr_pct=atr_pct,
        ema_20=ema_20,
        ema_50=ema_50,
        trend_bias=trend_bias,  # type: ignore[arg-type]
        adx_14=adx_14,
        plus_di_14=plus_di_14,
        minus_di_14=minus_di_14,
        efficiency_ratio_20=efficiency_ratio_20,
        atr_expansion_ratio=atr_expansion_ratio,
        regime=regime,  # type: ignore[arg-type]
        recent_swing_high=recent_swing_high,
        recent_swing_low=recent_swing_low,
        candles=[],
    )


def _make_snapshot(
    *,
    mark_price: float = 100.0,
    funding_hr: float = 0.00001,
    tf_1h: TimeframeIndicators | None = None,
    tf_4h: TimeframeIndicators | None = None,
) -> MarketWhaleSnapshot:
    ob = OrderbookSummary(
        best_bid=mark_price - 0.01,
        best_ask=mark_price + 0.01,
        mid_price=mark_price,
        spread_bps=2.0,
        bid_notional_top_n=500_000.0,
        ask_notional_top_n=500_000.0,
        imbalance_ratio=0.0,
        levels=10,
    )
    market = PerpMarketData(
        symbol="BTC",
        mark_price=mark_price,
        oracle_price=mark_price,
        mid_price=mark_price,
        funding_rate_hourly=funding_hr,
        funding_rate_annualized_pct=funding_hr * 24.0 * 365.0 * 100.0,
        open_interest_coins=1000.0,
        open_interest_usd=100_000.0,
        volume_24h_usd=50_000_000.0,
        orderbook=ob,
        timeframes={
            "1h": tf_1h or _make_tf("1h", last_close=mark_price),
            "4h": tf_4h or _make_tf("4h", last_close=mark_price, recent_swing_high=115.0),
        },
    )
    return MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc),
        source="unit_test",
        symbols=["BTC"],
        markets={"BTC": market},
        whales=[],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key", reason="test"),
        warnings=[],
    )


def test_structural_trend_v2_registered():
    assert "structural_trend_v2" in SUPPORTED_STRATEGY_PROFILES
    assert "structural_trend_v2" in ALL_RESEARCH_PROFILES


def test_structural_trend_v2_closes_volatile_chop_loophole():
    # Exact chop loophole: 4h ADX>=25, 1h ADX=20.5, 1h ER=0.25 -> regime_1h="volatile_chop"
    tf_1h_chop = _make_tf(
        "1h",
        adx_14=20.5,
        efficiency_ratio_20=0.25,
        regime="volatile_chop",
    )
    tf_4h_strong = _make_tf("4h", adx_14=28.0, efficiency_ratio_20=0.35, regime="trending")
    snap = _make_snapshot(tf_1h=tf_1h_chop, tf_4h=tf_4h_strong)

    legacy_filtered = AITradingDesk(mode="deterministic", strategy_profile="regime_filtered")
    stv2 = AITradingDesk(mode="deterministic", strategy_profile="structural_trend_v2")

    res_rf = legacy_filtered.analyze_symbol(snap, "BTC")
    res_v2 = stv2.analyze_symbol(snap, "BTC")

    # regime_filtered lets volatile_chop leak through via the ADX_4h >= 25 loophole
    assert res_rf.proposal.side == "LONG"
    # structural_trend_v2 strictly blocks volatile_chop
    assert res_v2.proposal.side == "PASS"
    assert any("strict trending only" in f for f in res_v2.analyst_opinion.risk_flags)


def test_structural_trend_v2_blocks_blowoff_climax_and_crowded_funding():
    desk = AITradingDesk(mode="deterministic", strategy_profile="structural_trend_v2")

    # 1) Healthy setup -> LONG with >= 2.5x ATR stop & >= 4.0R TP
    healthy = _make_snapshot(
        mark_price=100.0,
        tf_1h=_make_tf("1h", last_close=100.0, ema_20=99.2, atr_14=1.0, atr_pct=1.0),
        tf_4h=_make_tf("4h", last_close=100.0, adx_14=26.0, efficiency_ratio_20=0.30, recent_swing_high=112.0),
    )
    res_ok = desk.analyze_symbol(healthy, "BTC")
    assert res_ok.proposal.side == "LONG"
    assert res_ok.proposal.stop_loss is not None and res_ok.proposal.take_profit is not None
    stop_dist = res_ok.proposal.entry_price - res_ok.proposal.stop_loss  # type: ignore[operator]
    rr = (res_ok.proposal.take_profit - res_ok.proposal.entry_price) / stop_dist  # type: ignore[operator]
    assert stop_dist >= 2.49  # >= 2.5x ATR (1.0)
    assert rr >= 3.99  # >= 4.0R

    # 2) Blowoff chasing (2.2x ATR above EMA-20 > 1.5x limit) -> PASS
    blowoff = _make_snapshot(
        mark_price=100.0,
        tf_1h=_make_tf("1h", last_close=100.0, ema_20=97.8, atr_14=1.0, atr_pct=1.0),
    )
    res_bo = desk.analyze_symbol(blowoff, "BTC")
    assert res_bo.proposal.side == "PASS"
    assert any("Blowoff extension blocked" in f for f in res_bo.analyst_opinion.risk_flags)

    # 3) Climax volatility shock (ATR expansion 1.8x > 1.45x limit) -> PASS
    climax = _make_snapshot(
        mark_price=100.0,
        tf_1h=_make_tf("1h", last_close=100.0, ema_20=99.2, atr_14=1.0, atr_pct=1.0, atr_expansion_ratio=1.8),
    )
    res_cx = desk.analyze_symbol(climax, "BTC")
    assert res_cx.proposal.side == "PASS"
    assert any("Climax volatility shock blocked" in f for f in res_cx.analyst_opinion.risk_flags)

    # 4) Adverse crowded funding (+0.025%/hr >= 0.02%/hr) -> PASS
    crowded = _make_snapshot(mark_price=100.0, funding_hr=0.00025)
    res_cf = desk.analyze_symbol(crowded, "BTC")
    assert res_cf.proposal.side == "PASS"
    assert any("Adverse funding crowding blocked" in f for f in res_cf.analyst_opinion.risk_flags)


def _synthetic_dataset(n_1h: int = 240) -> dict[str, dict]:
    base_ts = int(datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
    hour_ms = 3_600_000
    candles_1h: list[Candle] = []
    funding: list[FundingHistoryPoint] = []
    price = 100.0
    for i in range(n_1h):
        # Deterministic mixed trend + oscillation wave
        drift = 0.0035 if i < n_1h // 2 else -0.0025
        wave = 0.004 * math.sin(i / 6.0)
        nxt = max(10.0, price * (1.0 + drift + wave))
        hi = max(price, nxt) * 1.006
        lo = min(price, nxt) * 0.994
        ts = base_ts + i * hour_ms
        candles_1h.append(
            Candle(timestamp_ms=ts, open=price, high=hi, low=lo, close=nxt, volume=1500.0)
        )
        funding.append(
            FundingHistoryPoint(symbol="BTC", timestamp_ms=ts, funding_rate_hourly=0.00001)
        )
        price = nxt

    candles_4h: list[Candle] = []
    for j in range(0, len(candles_1h) - 3, 4):
        grp = candles_1h[j : j + 4]
        candles_4h.append(
            Candle(
                timestamp_ms=grp[0].timestamp_ms,
                open=grp[0].open,
                high=max(c.high for c in grp),
                low=min(c.low for c in grp),
                close=grp[-1].close,
                volume=sum(c.volume for c in grp),
            )
        )

    return {
        "BTC": {
            "candles": {"1h": candles_1h, "4h": candles_4h},
            "funding": funding,
        }
    }


def test_evaluate_strategy_lab_v2_offline_pipeline():
    ds = _synthetic_dataset(n_1h=240)
    report = evaluate_strategy_lab_v2(
        ds,
        symbols=("BTC",),
        requested_days=10,
        end_time_utc_aligned=datetime(2026, 6, 11, 0, 0, tzinfo=timezone.utc),
        risk_config=RiskConfig(),
        n_folds=2,
        oos_fold_bars=32,
    )

    assert report.metadata.paper_trading_only is True
    assert report.metadata.live_execution_hard_disabled is True
    assert report.metadata.oos_parameter_tuning_performed is False
    assert set(report.profiles.keys()) == set(ALL_RESEARCH_PROFILES)
    for prof, card in report.profiles.items():
        assert card.graduation_gate.live_execution_unlocked is False
        assert card.graduation_total_checks == 6
        if prof == "structural_trend_v2":
            chop_trades = card.trade_regime_breakdown["overall"]["volatile_chop"].total_trades
            assert chop_trades == 0

    # Strict allow_nan=False JSON serialization + Markdown rendering
    raw_json = json.dumps(report.model_dump(mode="json"), allow_nan=False)
    assert "structural_trend_v2" in raw_json
    md = render_strategy_lab_markdown(report)
    assert "Asteria Quantitative Strategy Research Lab v2" in md
    assert "structural_trend_v2" in md
