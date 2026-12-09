"""Unit tests for Hyperliquid & Etherscan data parsers, indicators, and schemas."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from custom.data.hyperliquid import (
    HyperliquidAPIError,
    compute_ema,
    compute_timeframe_indicators,
    compute_wilder_atr,
    detect_recent_swings,
    parse_candles,
    parse_l2_book,
    parse_meta_and_asset_ctxs,
)
from custom.data.schemas import (
    Candle,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    PerpMarketData,
    WhaleWalletSnapshot,
)
from custom.data.whales import (
    EtherscanAPIError,
    fetch_etherscan_exchange_flows,
    parse_clearinghouse_state,
    parse_etherscan_txlist,
    parse_whale_watchlist_env,
    resolve_whale_watchlist,
)


# ---------------------------------------------------------------------------
# Fixtures (Mocked Hyperliquid & Etherscan JSON payloads — unit tests only)
# ---------------------------------------------------------------------------


@pytest.fixture
def meta_and_asset_ctxs_fixture() -> list:
    return [
        {
            "universe": [
                {"name": "BTC", "szDecimals": 5, "maxLeverage": 50},
                {"name": "ETH", "szDecimals": 4, "maxLeverage": 50},
                {"name": "SOL", "szDecimals": 2, "maxLeverage": 20},
            ]
        },
        [
            {
                "funding": "0.0000125",
                "openInterest": "35000.5",
                "prevDayPx": "80000.0",
                "dayNtlVlm": "2500000000.0",
                "premium": "0.0001",
                "oraclePx": "82010.0",
                "markPx": "82000.0",
                "midPx": "82001.5",
            },
            {
                "funding": "-0.000025",
                "openInterest": "400000.0",
                "prevDayPx": "2500.0",
                "dayNtlVlm": "1200000000.0",
                "oraclePx": "2400.0",
                "markPx": "2400.0",
                "midPx": "2400.1",
            },
            {
                "funding": "0.00005",
                "openInterest": "2000000.0",
                "prevDayPx": "100.0",
                "dayNtlVlm": "500000000.0",
                "oraclePx": "105.0",
                "markPx": "105.0",
                "midPx": None,
            },
        ],
    ]


@pytest.fixture
def l2_book_fixture() -> dict:
    return {
        "coin": "BTC",
        "time": 1730000000000,
        "levels": [
            [
                {"px": "82000.0", "sz": "2.0", "n": 4},
                {"px": "81990.0", "sz": "3.0", "n": 5},
                {"px": "81980.0", "sz": "5.0", "n": 7},
            ],
            [
                {"px": "82010.0", "sz": "1.0", "n": 2},
                {"px": "82020.0", "sz": "1.0", "n": 3},
                {"px": "82030.0", "sz": "2.0", "n": 4},
            ],
        ],
    }


def _make_candles(closes: list[float], spread: float = 2.0, step_ms: int = 3_600_000) -> list[Candle]:
    base_ts = 1_700_000_000_000
    candles: list[Candle] = []
    for idx, close in enumerate(closes):
        open_px = closes[idx - 1] if idx > 0 else close
        high_px = max(open_px, close) + spread
        low_px = min(open_px, close) - spread
        candles.append(
            Candle(
                timestamp_ms=base_ts + idx * step_ms,
                open=open_px,
                high=high_px,
                low=low_px,
                close=close,
                volume=100.0 + idx,
            )
        )
    return candles


# ---------------------------------------------------------------------------
# metaAndAssetCtxs Tests
# ---------------------------------------------------------------------------


def test_parse_meta_and_asset_ctxs_happy_path(meta_and_asset_ctxs_fixture: list) -> None:
    parsed = parse_meta_and_asset_ctxs(meta_and_asset_ctxs_fixture, ["btc", "ETH", "SOL"])
    assert set(parsed.keys()) == {"BTC", "ETH", "SOL"}

    btc = parsed["BTC"]
    assert btc["mark_price"] == pytest.approx(82000.0)
    assert btc["oracle_price"] == pytest.approx(82010.0)
    assert btc["mid_price"] == pytest.approx(82001.5)
    assert btc["funding_rate_hourly"] == pytest.approx(0.0000125)
    assert btc["funding_rate_annualized_pct"] == pytest.approx(0.0000125 * 24 * 365 * 100)
    assert btc["open_interest_coins"] == pytest.approx(35000.5)
    assert btc["open_interest_usd"] == pytest.approx(35000.5 * 82000.0)
    assert btc["volume_24h_usd"] == pytest.approx(2_500_000_000.0)
    assert btc["change_24h_pct"] == pytest.approx(2.5)

    eth = parsed["ETH"]
    assert eth["funding_rate_hourly"] == pytest.approx(-0.000025)
    assert eth["funding_rate_annualized_pct"] == pytest.approx(-0.000025 * 24 * 365 * 100)
    assert eth["change_24h_pct"] == pytest.approx(-4.0)

    sol = parsed["SOL"]
    assert sol["mid_price"] is None
    assert sol["change_24h_pct"] == pytest.approx(5.0)


def test_parse_meta_and_asset_ctxs_errors(meta_and_asset_ctxs_fixture: list) -> None:
    with pytest.raises(HyperliquidAPIError, match="not found"):
        parse_meta_and_asset_ctxs(meta_and_asset_ctxs_fixture, ["DOGE"])

    with pytest.raises(HyperliquidAPIError, match="Malformed"):
        parse_meta_and_asset_ctxs({"bad": "shape"}, ["BTC"])

    mismatch = [{"universe": [{"name": "BTC"}]}, []]
    with pytest.raises(HyperliquidAPIError, match="universe length"):
        parse_meta_and_asset_ctxs(mismatch, ["BTC"])


# ---------------------------------------------------------------------------
# l2Book Tests
# ---------------------------------------------------------------------------


def test_parse_l2_book_computes_spread_and_imbalance(l2_book_fixture: dict) -> None:
    ob = parse_l2_book(l2_book_fixture, top_n=2)
    assert ob.best_bid == pytest.approx(82000.0)
    assert ob.best_ask == pytest.approx(82010.0)
    assert ob.mid_price == pytest.approx(82005.0)
    assert ob.spread_bps == pytest.approx(((82010.0 - 82000.0) / 82005.0) * 10_000.0)

    expected_bid_ntl = 82000.0 * 2.0 + 81990.0 * 3.0
    expected_ask_ntl = 82010.0 * 1.0 + 82020.0 * 1.0
    expected_imbalance = (expected_bid_ntl - expected_ask_ntl) / (expected_bid_ntl + expected_ask_ntl)

    assert ob.bid_notional_top_n == pytest.approx(expected_bid_ntl)
    assert ob.ask_notional_top_n == pytest.approx(expected_ask_ntl)
    assert ob.imbalance_ratio == pytest.approx(expected_imbalance)
    assert -1.0 <= ob.imbalance_ratio <= 1.0
    assert ob.levels == 2


def test_parse_l2_book_empty_side_raises() -> None:
    with pytest.raises(HyperliquidAPIError, match="empty bids or asks"):
        parse_l2_book({"levels": [[], [{"px": "100", "sz": "1"}]]})


# ---------------------------------------------------------------------------
# Candles & Technical Indicator Math Tests
# ---------------------------------------------------------------------------


def test_parse_candles_sorts_and_deduplicates() -> None:
    raw = [
        {"t": 2000, "o": "101", "h": "105", "l": "100", "c": "104", "v": "15"},
        {"t": 1000, "o": "100", "h": "102", "l": "99", "c": "101", "v": "10"},
        {"t": 2000, "o": "101", "h": "106", "l": "100", "c": "105", "v": "20"},
    ]
    candles = parse_candles(raw)
    assert len(candles) == 2
    assert [c.timestamp_ms for c in candles] == [1000, 2000]
    assert candles[1].close == pytest.approx(105.0)
    assert candles[1].volume == pytest.approx(20.0)


def test_compute_wilder_atr_exact_math() -> None:
    # 15 candles -> 14 true ranges, each constant TR = 10.0 -> initial ATR = 10.0
    # 16th candle -> TR = 24.0 -> Wilder smoothed ATR = (10.0 * 13 + 24.0) / 14 = 11.0
    candles: list[Candle] = []
    for i in range(15):
        candles.append(
            Candle(timestamp_ms=i * 60_000, open=100.0, high=105.0, low=95.0, close=100.0, volume=10.0)
        )
    assert compute_wilder_atr(candles[:14], period=14) is None
    assert compute_wilder_atr(candles, period=14) == pytest.approx(10.0)

    # Add gap-up candle: prev_close=100, high=124, low=110 -> TR = max(14, |124-100|, |110-100|) = 24
    candles.append(
        Candle(timestamp_ms=15 * 60_000, open=115.0, high=124.0, low=110.0, close=120.0, volume=12.0)
    )
    assert compute_wilder_atr(candles, period=14) == pytest.approx((10.0 * 13 + 24.0) / 14.0)


def test_compute_ema_exact_math() -> None:
    assert compute_ema([1.0, 2.0], period=3) is None
    # period=3 -> alpha = 2/4 = 0.5; SMA([10, 20, 30]) = 20; next val 40 -> 20 + 0.5*(40-20) = 30
    assert compute_ema([10.0, 20.0, 30.0], period=3) == pytest.approx(20.0)
    assert compute_ema([10.0, 20.0, 30.0, 40.0], period=3) == pytest.approx(30.0)


def test_compute_timeframe_indicators_trends_and_swings() -> None:
    up_closes = [100.0 + i * 2.0 for i in range(60)]
    up_ind = compute_timeframe_indicators("1h", _make_candles(up_closes, spread=3.0), swing_lookback=20)
    assert up_ind.timeframe == "1h"
    assert up_ind.candle_count == 60
    assert up_ind.trend_bias == "bullish"
    assert up_ind.ema_20 is not None and up_ind.ema_50 is not None
    assert up_ind.last_close > up_ind.ema_20 > up_ind.ema_50
    assert up_ind.atr_14 is not None and up_ind.atr_14 > 0
    assert up_ind.atr_pct == pytest.approx(up_ind.atr_14 / up_ind.last_close * 100.0)
    sw_hi, sw_lo = detect_recent_swings(up_ind.candles, lookback=20)
    assert up_ind.recent_swing_high == pytest.approx(sw_hi)
    assert up_ind.recent_swing_low == pytest.approx(sw_lo)

    down_closes = [300.0 - i * 2.0 for i in range(60)]
    down_ind = compute_timeframe_indicators("4h", _make_candles(down_closes, spread=2.0))
    assert down_ind.trend_bias == "bearish"
    assert down_ind.last_close < down_ind.ema_20 < down_ind.ema_50

    flat_closes = [100.0] * 60
    flat_ind = compute_timeframe_indicators("15m", _make_candles(flat_closes, spread=1.0))
    assert flat_ind.trend_bias == "neutral"


# ---------------------------------------------------------------------------
# Hyperliquid Whale clearinghouseState Parser Tests
# ---------------------------------------------------------------------------


def test_parse_clearinghouse_state_long_short_null_liq_and_zero_szi() -> None:
    raw = {
        "marginSummary": {
            "accountValue": "5000000.50",
            "totalNtlPos": "2500000.00",
            "totalRawUsd": "4500000.00",
        },
        "withdrawable": "3200000.25",
        "assetPositions": [
            {
                "type": "oneWay",
                "position": {
                    "coin": "ETH",
                    "szi": "-250.0",
                    "leverage": {"type": "cross", "value": 10},
                    "entryPx": "2500.0",
                    "positionValue": "600000.0",
                    "unrealizedPnl": "25000.0",
                    "liquidationPx": None,
                    "marginUsed": "60000.0",
                },
            },
            {
                "type": "oneWay",
                "position": {
                    "coin": "BTC",
                    "szi": "20.5",
                    "leverage": {"type": "isolated", "value": 5},
                    "entryPx": "80000.0",
                    "positionValue": "1681000.0",
                    "unrealizedPnl": "41000.0",
                    "liquidationPx": "65000.0",
                    "marginUsed": "336200.0",
                },
            },
            {
                "type": "oneWay",
                "position": {
                    "coin": "SOL",
                    "szi": "0.0",
                    "entryPx": "0.0",
                    "positionValue": "0.0",
                    "unrealizedPnl": "0.0",
                    "liquidationPx": None,
                },
            },
        ],
    }

    wallet = "0x010461c14e146ac35fe42271bdc1134ee31c703a"
    snap = parse_clearinghouse_state(wallet, "Test Whale", raw)
    assert snap.fetch_error is None
    assert snap.account_value_usd == pytest.approx(5_000_000.50)
    assert snap.total_notional_usd == pytest.approx(2_500_000.0)
    assert snap.withdrawable_usd == pytest.approx(3_200_000.25)
    # Zero szi SOL position skipped; sorted by notional desc (BTC before ETH)
    assert len(snap.positions) == 2

    btc_pos, eth_pos = snap.positions[0], snap.positions[1]
    assert btc_pos.symbol == "BTC"
    assert btc_pos.side == "LONG"
    assert btc_pos.size_coins == pytest.approx(20.5)
    assert btc_pos.notional_usd == pytest.approx(1_681_000.0)
    assert btc_pos.liquidation_price == pytest.approx(65_000.0)
    assert btc_pos.leverage_type == "isolated"
    assert btc_pos.leverage_value == pytest.approx(5.0)

    assert eth_pos.symbol == "ETH"
    assert eth_pos.side == "SHORT"
    assert eth_pos.size_coins == pytest.approx(250.0)
    assert eth_pos.notional_usd == pytest.approx(600_000.0)
    assert eth_pos.liquidation_price is None
    assert eth_pos.leverage_type == "cross"


def test_parse_clearinghouse_state_empty_positions() -> None:
    raw = {
        "marginSummary": {"accountValue": "1000.0", "totalNtlPos": "0.0"},
        "withdrawable": "1000.0",
        "assetPositions": [],
    }
    snap = parse_clearinghouse_state("0xdfc24b077bc1425ad1dea75bcb6f8158e10df303", "HLP Parent", raw)
    assert snap.positions == []
    assert snap.fetch_error is None


def test_whale_watchlist_env_parsing_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    addr1 = "0x010461c14e146ac35fe42271bdc1134ee31c703a"
    addr2 = "0x1e37a337ed460039d1b15bd3bc489de789768d5e"
    parsed = parse_whale_watchlist_env(f"Alpha:{addr1},{addr2}")
    assert parsed[0] == ("Alpha", addr1)
    assert parsed[1][1] == addr2
    assert parsed[1][0].startswith("Whale 0x0104"[:8])

    monkeypatch.setenv("HYPERLIQUID_WHALE_WALLETS", "Bad:not_an_address")
    wallets, warnings = resolve_whale_watchlist()
    assert len(wallets) >= 1
    assert len(warnings) == 1
    assert "Invalid HYPERLIQUID_WHALE_WALLETS" in warnings[0]


# ---------------------------------------------------------------------------
# Etherscan V2 Graceful Degradation & Flow Parsing Tests
# ---------------------------------------------------------------------------


def test_etherscan_degrades_gracefully_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ETHERSCAN_API_KEY", raising=False)
    summary = fetch_etherscan_exchange_flows()
    assert summary.status == "disabled_no_api_key"
    assert summary.net_inflow_eth is None
    assert summary.events == []
    assert summary.reason is not None and "ETHERSCAN_API_KEY" in summary.reason


def test_parse_etherscan_txlist_inflow_outflow_and_filters() -> None:
    exchange_wallet = "0x28c6c06298d514db089934071355e5743bf21d60"
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    recent_ts = int(now.timestamp()) - 3600
    old_ts = int(now.timestamp()) - 30 * 3600

    raw = {
        "status": "1",
        "message": "OK",
        "result": [
            # Valid INFLOW: 15 ETH into exchange
            {
                "hash": "0xtx_inflow",
                "timeStamp": str(recent_ts),
                "from": "0x1111111111111111111111111111111111111111",
                "to": exchange_wallet.upper(),
                "value": str(15 * 10**18),
                "isError": "0",
                "txreceipt_status": "1",
            },
            # Valid OUTFLOW: 5 ETH out of exchange
            {
                "hash": "0xtx_outflow",
                "timeStamp": str(recent_ts - 60),
                "from": exchange_wallet,
                "to": "0x2222222222222222222222222222222222222222",
                "value": str(5 * 10**18),
                "isError": "0",
                "txreceipt_status": "1",
            },
            # Reverted tx -> skipped
            {
                "hash": "0xtx_reverted",
                "timeStamp": str(recent_ts),
                "from": "0x3333333333333333333333333333333333333333",
                "to": exchange_wallet,
                "value": str(100 * 10**18),
                "isError": "1",
                "txreceipt_status": "0",
            },
            # Older than 24h -> skipped
            {
                "hash": "0xtx_old",
                "timeStamp": str(old_ts),
                "from": "0x4444444444444444444444444444444444444444",
                "to": exchange_wallet,
                "value": str(50 * 10**18),
                "isError": "0",
                "txreceipt_status": "1",
            },
            # Self-transfer -> skipped
            {
                "hash": "0xtx_self",
                "timeStamp": str(recent_ts),
                "from": exchange_wallet,
                "to": exchange_wallet,
                "value": str(10 * 10**18),
                "isError": "0",
                "txreceipt_status": "1",
            },
            # Below min_eth_amount -> skipped
            {
                "hash": "0xtx_dust",
                "timeStamp": str(recent_ts),
                "from": "0x5555555555555555555555555555555555555555",
                "to": exchange_wallet,
                "value": str(int(0.5 * 10**18)),
                "isError": "0",
                "txreceipt_status": "1",
            },
        ],
    }

    events = parse_etherscan_txlist(
        raw,
        exchange_label="Binance 14",
        wallet_address=exchange_wallet,
        lookback_hours=24,
        now_utc=now,
        min_eth_amount=1.0,
    )
    assert len(events) == 2
    assert events[0].tx_hash == "0xtx_inflow"
    assert events[0].direction == "INFLOW"
    assert events[0].amount == pytest.approx(15.0)
    assert events[1].tx_hash == "0xtx_outflow"
    assert events[1].direction == "OUTFLOW"
    assert events[1].amount == pytest.approx(5.0)


def test_parse_etherscan_txlist_no_transactions_and_error() -> None:
    empty = {"status": "0", "message": "No transactions found", "result": []}
    assert (
        parse_etherscan_txlist(
            empty,
            exchange_label="Binance 14",
            wallet_address="0x28c6c06298d514db089934071355e5743bf21d60",
        )
        == []
    )

    bad_key = {"status": "0", "message": "NOTOK", "result": "Invalid API Key"}
    with pytest.raises(EtherscanAPIError, match="Invalid API Key"):
        parse_etherscan_txlist(
            bad_key,
            exchange_label="Binance 14",
            wallet_address="0x28c6c06298d514db089934071355e5743bf21d60",
        )


def test_fetch_etherscan_exchange_flows_with_mock_http_client() -> None:
    exchange_wallet = "0x28c6c06298d514db089934071355e5743bf21d60"
    now_ts = int(datetime.now(timezone.utc).timestamp()) - 120

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "1",
                "message": "OK",
                "result": [
                    {
                        "hash": "0xin1",
                        "timeStamp": str(now_ts),
                        "from": "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                        "to": exchange_wallet,
                        "value": str(25 * 10**18),
                        "isError": "0",
                        "txreceipt_status": "1",
                    },
                    {
                        "hash": "0xout1",
                        "timeStamp": str(now_ts - 10),
                        "from": exchange_wallet,
                        "to": "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                        "value": str(10 * 10**18),
                        "isError": "0",
                        "txreceipt_status": "1",
                    },
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        summary = fetch_etherscan_exchange_flows(
            api_key="test-key",
            wallets=[("Binance 14", exchange_wallet)],
            client=client,
        )
    finally:
        client.close()

    assert summary.status == "ok"
    assert summary.net_inflow_eth == pytest.approx(15.0)
    assert len(summary.events) == 2


# ---------------------------------------------------------------------------
# MarketWhaleSnapshot JSON Round-Trip & Aggregation Tests
# ---------------------------------------------------------------------------


def test_market_whale_snapshot_json_round_trip_and_whale_summary(
    meta_and_asset_ctxs_fixture: list,
    l2_book_fixture: dict,
) -> None:
    meta = parse_meta_and_asset_ctxs(meta_and_asset_ctxs_fixture, ["BTC"])["BTC"]
    ob = parse_l2_book(l2_book_fixture, top_n=3)
    tf_1h = compute_timeframe_indicators("1h", _make_candles([80000.0 + i * 50.0 for i in range(60)]))

    market = PerpMarketData(
        symbol="BTC",
        mark_price=meta["mark_price"],
        oracle_price=meta["oracle_price"],
        mid_price=meta["mid_price"],
        funding_rate_hourly=meta["funding_rate_hourly"],
        funding_rate_annualized_pct=meta["funding_rate_annualized_pct"],
        open_interest_coins=meta["open_interest_coins"],
        open_interest_usd=meta["open_interest_usd"],
        volume_24h_usd=meta["volume_24h_usd"],
        prev_day_price=meta["prev_day_price"],
        change_24h_pct=meta["change_24h_pct"],
        orderbook=ob,
        timeframes={"1h": tf_1h},
    )

    whale_ok = parse_clearinghouse_state(
        "0x010461c14e146ac35fe42271bdc1134ee31c703a",
        "Whale A",
        {
            "marginSummary": {"accountValue": "2000000", "totalNtlPos": "1000000"},
            "withdrawable": "1000000",
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "10.0",
                        "entryPx": "81000.0",
                        "positionValue": "820000.0",
                        "unrealizedPnl": "10000.0",
                        "liquidationPx": "60000.0",
                    }
                }
            ],
        },
    )
    whale_short = parse_clearinghouse_state(
        "0x1e37a337ed460039d1b15bd3bc489de789768d5e",
        "Whale B",
        {
            "marginSummary": {"accountValue": "1000000", "totalNtlPos": "300000"},
            "withdrawable": "700000",
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "-3.0",
                        "entryPx": "83000.0",
                        "positionValue": "246000.0",
                        "unrealizedPnl": "3000.0",
                        "liquidationPx": None,
                    }
                }
            ],
        },
    )
    whale_err = WhaleWalletSnapshot(
        wallet="0x0000000000000000000000000000000000000001",
        label="Errored Whale",
        account_value_usd=0.0,
        total_notional_usd=0.0,
        withdrawable_usd=0.0,
        positions=[],
        fetch_error="HTTP 503",
    )

    snapshot = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0),
        symbols=["BTC"],
        markets={"BTC": market},
        whales=[whale_ok, whale_short, whale_err],
        onchain_flows=OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="ETHERSCAN_API_KEY not configured in .env",
            monitored_wallets=3,
        ),
        warnings=["Whale fetch error for Errored Whale"],
    )

    summary = snapshot.whale_summary_for_symbol("BTC")
    assert summary["long_notional_usd"] == pytest.approx(820_000.0)
    assert summary["short_notional_usd"] == pytest.approx(246_000.0)
    assert summary["net_notional_usd"] == pytest.approx(574_000.0)
    assert summary["position_count"] == 2
    assert summary["wallets_long"] == ["Whale A"]
    assert summary["wallets_short"] == ["Whale B"]

    raw_json = snapshot.model_dump_json(indent=2)
    # Strict JSON check (no NaN/Infinity)
    parsed_dict = json.loads(raw_json)
    assert parsed_dict["schema_version"] == "1.0.0"
    assert parsed_dict["markets"]["BTC"]["mark_price"] == 82000.0
    assert parsed_dict["onchain_flows"]["status"] == "disabled_no_api_key"
    assert parsed_dict["onchain_flows"]["net_inflow_eth"] is None

    restored = MarketWhaleSnapshot.model_validate_json(raw_json)
    assert restored.collected_at_utc.tzinfo == timezone.utc
    assert restored.markets["BTC"].mark_price == pytest.approx(82000.0)
    assert restored.whale_summary_for_symbol("BTC") == summary


# ---------------------------------------------------------------------------
# Whale Conviction Quality: Underwater Bagholders vs In-Profit Whales
# ---------------------------------------------------------------------------


def test_whale_position_helpers_and_bagholder_vs_in_profit_summary(
    meta_and_asset_ctxs_fixture: list,
    l2_book_fixture: dict,
) -> None:
    meta = parse_meta_and_asset_ctxs(meta_and_asset_ctxs_fixture, ["BTC"])["BTC"]
    ob = parse_l2_book(l2_book_fixture, top_n=3)
    tf_1h = compute_timeframe_indicators("1h", _make_candles([80000.0 + i * 50.0 for i in range(60)]))
    # Mark price is 82,000.0
    market = PerpMarketData(
        symbol="BTC",
        mark_price=meta["mark_price"],
        oracle_price=meta["oracle_price"],
        mid_price=meta["mid_price"],
        funding_rate_hourly=meta["funding_rate_hourly"],
        funding_rate_annualized_pct=meta["funding_rate_annualized_pct"],
        open_interest_coins=meta["open_interest_coins"],
        open_interest_usd=meta["open_interest_usd"],
        volume_24h_usd=meta["volume_24h_usd"],
        prev_day_price=meta["prev_day_price"],
        change_24h_pct=meta["change_24h_pct"],
        orderbook=ob,
        timeframes={"1h": tf_1h},
    )

    # Scenario 1: Underwater LONG bagholders ($3M LONG @ $100k -> -$600k uPnL) vs $500k in-profit SHORT (@ $90k -> +$50k uPnL)
    bagholder_long = parse_clearinghouse_state(
        "0x010461c14e146ac35fe42271bdc1134ee31c703a",
        "Stuck Long Vault",
        {
            "marginSummary": {"accountValue": "5000000", "totalNtlPos": "3000000"},
            "withdrawable": "2000000",
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "36.585",
                        "entryPx": "100000.0",
                        "positionValue": "3000000.0",
                        "unrealizedPnl": "-600000.0",
                        "liquidationPx": None,
                    }
                }
            ],
        },
    )
    winning_short = parse_clearinghouse_state(
        "0x1e37a337ed460039d1b15bd3bc489de789768d5e",
        "Winning Short Vault",
        {
            "marginSummary": {"accountValue": "2000000", "totalNtlPos": "500000"},
            "withdrawable": "1500000",
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "-6.097",
                        "entryPx": "90000.0",
                        "positionValue": "500000.0",
                        "unrealizedPnl": "50000.0",
                        "liquidationPx": "130000.0",
                    }
                }
            ],
        },
    )

    # Check WhalePosition helper properties
    lp = bagholder_long.positions[0]
    assert lp.is_underwater is True
    assert lp.is_in_profit is False
    assert lp.is_deeply_underwater is True
    assert lp.pnl_pct_of_notional == pytest.approx(-20.0)
    assert lp.entry_distance_pct(82000.0) == pytest.approx(-18.0)

    sp = winning_short.positions[0]
    assert sp.is_underwater is False
    assert sp.is_in_profit is True
    assert sp.is_deeply_underwater is False
    assert sp.pnl_pct_of_notional == pytest.approx(10.0)
    assert sp.entry_distance_pct(82000.0) == pytest.approx(((90000.0 - 82000.0) / 90000.0) * 100.0)

    snap_bag = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=["BTC"],
        markets={"BTC": market},
        whales=[bagholder_long, winning_short],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key"),
    )
    s_bag = snap_bag.whale_summary_for_symbol("BTC")
    assert s_bag["net_notional_usd"] == pytest.approx(2_500_000.0)
    assert s_bag["in_profit_long_notional_usd"] == pytest.approx(0.0)
    assert s_bag["underwater_long_notional_usd"] == pytest.approx(3_000_000.0)
    assert s_bag["in_profit_short_notional_usd"] == pytest.approx(500_000.0)
    assert s_bag["underwater_short_notional_usd"] == pytest.approx(0.0)
    assert s_bag["healthy_net_notional_usd"] == pytest.approx(-500_000.0)
    assert s_bag["long_total_upnl_usd"] == pytest.approx(-600_000.0)
    assert s_bag["short_total_upnl_usd"] == pytest.approx(50_000.0)
    assert s_bag["net_upnl_usd"] == pytest.approx(-550_000.0)
    assert s_bag["underwater_long_pct"] == pytest.approx(1.0)
    assert s_bag["underwater_short_pct"] == pytest.approx(0.0)
    assert s_bag["long_avg_entry_distance_pct"] == pytest.approx(-18.0)
    assert s_bag["short_avg_entry_distance_pct"] == pytest.approx(8.8889, abs=1e-3)
    assert s_bag["bagholder_warning"] is True
    assert s_bag["signal_quality"] == "underwater_bagholders"

    # Scenario 2: Aligned in-profit LONG whales -> aligned_in_profit
    winning_long = parse_clearinghouse_state(
        "0x010461c14e146ac35fe42271bdc1134ee31c703a",
        "Winning Long Vault",
        {
            "marginSummary": {"accountValue": "5000000", "totalNtlPos": "2000000"},
            "withdrawable": "3000000",
            "assetPositions": [
                {
                    "position": {
                        "coin": "BTC",
                        "szi": "24.39",
                        "entryPx": "75000.0",
                        "positionValue": "2000000.0",
                        "unrealizedPnl": "170000.0",
                        "liquidationPx": None,
                    }
                }
            ],
        },
    )
    snap_ok = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=["BTC"],
        markets={"BTC": market},
        whales=[winning_long],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key"),
    )
    s_ok = snap_ok.whale_summary_for_symbol("BTC")
    assert s_ok["bagholder_warning"] is False
    assert s_ok["signal_quality"] == "aligned_in_profit"
    assert s_ok["healthy_net_notional_usd"] == pytest.approx(2_000_000.0)
    assert s_ok["underwater_long_pct"] == pytest.approx(0.0)

    # Scenario 3: Empty positions -> neutral, avg_entry_distance_pct None
    snap_empty = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=["BTC"],
        markets={"BTC": market},
        whales=[],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key"),
    )
    s_empty = snap_empty.whale_summary_for_symbol("BTC")
    assert s_empty["signal_quality"] == "neutral"
    assert s_empty["bagholder_warning"] is False
    assert s_empty["long_avg_entry_distance_pct"] is None
    assert s_empty["short_avg_entry_distance_pct"] is None
