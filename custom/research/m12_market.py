"""Fetch public BTC prices only. Never synthesize a price or enter on a missed hourly candle."""

from types import SimpleNamespace
from time import time
import httpx

from custom.data.collector import collect_market_whale_snapshot
from custom.data.hyperliquid import fetch_candles, fetch_meta_and_asset_ctxs
from custom.engine.ai_desk import AITradingDesk
from custom.engine.backtester import PaperSetup
from custom.engine.m12_paper import SYMBOL, RISK, utc
from custom.engine.models import BacktestTradeEntryMeta
from custom.research.m11_lab import features
from custom.workers.automation_runner import closed_snapshot


def hourly(slot, client):
    snap = collect_market_whale_snapshot(
        symbols=[SYMBOL],
        whale_watchlist=[],
        include_etherscan=False,
        client=client,
        timeout=6,
    )
    row = SimpleNamespace(
        source="hyperliquid",
        recorded_at_utc=snap.collected_at_utc,
        raw_json=snap.markets[SYMBOL].model_dump(mode="json"),
    )
    view = closed_snapshot(row, SYMBOL, utc(time()))
    market = view.markets[SYMBOL]
    one, four = market.timeframes["1h"], market.timeframes["4h"]
    if (
        one.candles[-1].timestamp_ms + 3_600_000 != slot * 1000
        or four.candles[-1].timestamp_ms + 14_400_000 > slot * 1000
        or min(len(one.candles), len(four.candles)) < 50
    ):
        raise ValueError("Unaligned closed bars")
    desk = AITradingDesk(mode="deterministic", risk_config=RISK, strategy_profile="regime_filtered")
    proposal = desk.analyze_symbol(snapshot=view, symbol=SYMBOL, requested_leverage=3).proposal
    event = {
        "kind": "hour",
        "slot": slot,
        "at": int(snap.collected_at_utc.timestamp()),
        "price": market.mark_price,
        "funding": market.funding_rate_hourly,
        "proposal": proposal.model_dump(mode="json"),
        "regime": one.regime,
        "trend1": one.trend_bias,
        "trend4": four.trend_bias,
        "review": "CHECK",
    }
    if proposal.side != "PASS" and proposal.stop_loss and proposal.take_profit and proposal.entry_price:
        setup = PaperSetup(
            utc(slot).isoformat(),
            SYMBOL,
            proposal.side,
            proposal.entry_price,
            proposal.stop_loss,
            proposal.take_profit,
            one.regime,
            four.trend_bias,
            market.funding_rate_hourly,
        )
        meta = BacktestTradeEntryMeta(
            position_id="candidate",
            symbol=SYMBOL,
            side=proposal.side,
            entry_bar_ts_ms=one.candles[-1].timestamp_ms,
            entry_bar_close_utc=utc(slot),
            entry_in_sample=False,
            entry_adx_1h=one.adx_14,
            entry_er_1h=one.efficiency_ratio_20,
            entry_trend_bias_1h=one.trend_bias,
            entry_atr_pct_1h=one.atr_pct,
            entry_adx_4h=four.adx_14,
        )
        event["features"] = features(setup, meta)
    return event


def latest_mark():
    with httpx.Client(trust_env=False, timeout=6) as client:
        return fetch_meta_and_asset_ctxs([SYMBOL], client=client, timeout=6)[SYMBOL]["mark_price"]


def interval(client, previous, cutoff, entry):
    # Exclude wicks from before an entry. The first partial minute contributes only its close.
    start = previous // 60 * 60
    end = cutoff // 60 * 60
    count = (end - start) // 60
    if not 0 < count <= 1441:
        raise ValueError("Invalid observation interval")
    rows = fetch_candles(
        SYMBOL, "1m", lookback_candles=count + 1, end_time_ms=end * 1000 - 1, client=client, timeout=6
    )
    bars = [c for c in rows if start * 1000 <= c.timestamp_ms < end * 1000]
    if len(bars) != count or any(
        c.timestamp_ms != (start + 60 * i) * 1000
        or not 0 < c.low <= min(c.open, c.close) <= max(c.open, c.close) <= c.high
        for i, c in enumerate(bars)
    ):
        raise ValueError("Missing minute data")
    low = min(c.close if entry and c.timestamp_ms < previous * 1000 else c.low for c in bars)
    high = max(c.close if entry and c.timestamp_ms < previous * 1000 else c.high for c in bars)
    return low, high, bars[-1].close


def observation(slot, kind, previous):
    with httpx.Client(trust_env=False, timeout=6) as client:
        event = hourly(slot, client) if kind == "hour" else {"slot": slot, "at": slot, "kind": kind}
        if previous:
            low, high, close = interval(client, previous["at"], event["at"], previous.get("entered", False))
            price = event.setdefault("price", close)
            event["range"] = [min(low, price), max(high, price)]
        return event
