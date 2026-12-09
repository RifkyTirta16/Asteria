"""Phase 2 offline unit tests for WebSocket parsers, TickTracker, Whale roles/deltas,
Etherscan ERC-20 stablecoin tokentx parsing, and Historical candles/funding pagination.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from custom.data.historical import (
    fetch_historical_candles,
    fetch_historical_funding,
    parse_funding_history,
)
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import (
    Candle,
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.data.whales import (
    MAINNET_STABLECOIN_CONTRACTS,
    compute_whale_deltas,
    fetch_etherscan_exchange_flows,
    parse_etherscan_tokentx,
    parse_whale_watchlist_env_typed,
)
from custom.data.ws_feed import (
    HyperliquidWebSocketFeed,
    TickTracker,
    parse_ws_all_mids,
    parse_ws_l2_book,
    parse_ws_trades,
)


# ---------------------------------------------------------------------------
# 1. WebSocket Pure Parsers & TickTracker / TickPriceWindow Tests
# ---------------------------------------------------------------------------


def test_ws_parsers_all_mids_l2_book_and_trades() -> None:
    all_mids_msg = {
        "channel": "allMids",
        "data": {
            "mids": {
                "BTC": "60500.5",
                "ETH": "1685.25",
                "SOL": "73.45",
                "DOGE": "0.15",
                "BAD": "not_a_float",
            }
        },
    }
    mids = parse_ws_all_mids(all_mids_msg, ["btc", "SOL"])
    assert mids == {"BTC": pytest.approx(60500.5), "SOL": pytest.approx(73.45)}
    assert parse_ws_all_mids({"channel": "other", "data": {}}, ["BTC"]) == {}

    l2_msg = {
        "channel": "l2Book",
        "data": {
            "coin": "SOL",
            "time": 1730000000000,
            "levels": [
                [{"px": "73.40", "sz": "100.0", "n": 2}, {"px": "73.30", "sz": "200.0", "n": 4}],
                [{"px": "73.50", "sz": "50.0", "n": 1}, {"px": "73.60", "sz": "50.0", "n": 2}],
            ],
        },
    }
    parsed_ob = parse_ws_l2_book(l2_msg, top_n=2)
    assert parsed_ob is not None
    sym, ob = parsed_ob
    assert sym == "SOL"
    assert ob.best_bid == pytest.approx(73.40)
    assert ob.best_ask == pytest.approx(73.50)
    assert ob.mid_price == pytest.approx(73.45)
    assert ob.imbalance_ratio > 0.0
    assert parse_ws_l2_book({"channel": "allMids", "data": {}}) is None

    trades_msg = {
        "channel": "trades",
        "data": [
            {"coin": "BTC", "px": "60510.0", "sz": "0.2", "side": "B"},
            {"coin": "ETH", "px": "1686.0", "sz": "1.0", "side": "A"},
            {"coin": "BTC", "px": "60490.0", "sz": "0.5", "side": "A"},
            {"coin": "SOL", "px": "-5.0", "sz": "1.0"},  # invalid negative skipped
        ],
    }
    trades = parse_ws_trades(trades_msg, ["BTC", "SOL"])
    assert trades == [("BTC", pytest.approx(60510.0)), ("BTC", pytest.approx(60490.0))]


def test_tick_tracker_and_ws_feed_process_raw_message() -> None:
    tracker = TickTracker()
    t0 = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 6, 1, 12, 0, 5, tzinfo=timezone.utc)

    tracker.record_price("SOL", 73.50, ts=t0)
    tracker.record_price("SOL", 72.80, ts=t1)
    tracker.record_price("SOL", 74.10, ts=t1)
    win = tracker.record_price("SOL", 73.20, ts=t1)

    assert win.symbol == "SOL"
    assert win.last_price == pytest.approx(73.20)
    assert win.window_low == pytest.approx(72.80)
    assert win.window_high == pytest.approx(74.10)
    assert win.tick_count == 4

    ranges = tracker.price_ranges_and_reset()
    assert ranges["SOL"] == (pytest.approx(72.80), pytest.approx(74.10))
    # Window cleared after reset, while latest_mids persists
    assert tracker.snapshot_windows() == {}
    assert tracker.latest_mids()["SOL"] == pytest.approx(73.20)

    # Feed message processing + explicit error surfacing
    feed = HyperliquidWebSocketFeed(["BTC", "SOL"], subscribe_trades=True)
    assert feed.process_raw_message({"channel": "allMids", "data": {"mids": {"BTC": "60100", "SOL": "73.0"}}}) == 2
    assert feed.process_raw_message({"channel": "trades", "data": [{"coin": "SOL", "px": "72.5"}]}) == 1
    assert feed.message_count == 2
    assert feed.last_error is None
    assert feed.snapshot_windows()["SOL"].window_low == pytest.approx(72.5)
    assert feed.snapshot_windows()["SOL"].window_high == pytest.approx(73.0)

    # Malformed JSON & WS error channel set last_error rather than swallowing silently
    assert feed.process_raw_message("{bad-json") == 0
    assert feed.last_error is not None and "Invalid WebSocket JSON" in feed.last_error

    assert feed.process_raw_message({"channel": "error", "data": "rate limited"}) == 0
    assert "rate limited" in feed.last_error


# ---------------------------------------------------------------------------
# 2. Whale Wallet Roles & Directional In-Profit Net Calculation Tests
# ---------------------------------------------------------------------------


def test_whale_roles_env_parsing_and_directional_vs_mm_summary() -> None:
    addr1 = "0x010461c14e146ac35fe42271bdc1134ee31c703a"
    addr2 = "0x1e37a337ed460039d1b15bd3bc489de789768d5e"
    addr3 = "0x53f8f390fd4f70941c5d160a964f6893c8dbceff"
    typed = parse_whale_watchlist_env_typed(
        f"MM Vault:{addr1}:market_maker_vault,Dir Whale:{addr2},{addr3}"
    )
    assert typed[0] == ("MM Vault", addr1, "market_maker_vault")
    assert typed[1] == ("Dir Whale", addr2, "directional_whale")
    assert typed[2][1] == addr3 and typed[2][2] == "directional_whale"

    # Build snapshot mixing directional_whale, market_maker_vault, and allocator_vault
    candles = [
        Candle(timestamp_ms=1_700_000_000_000 + i * 3_600_000, open=73.0, high=74.0, low=72.0, close=73.0, volume=100.0)
        for i in range(60)
    ]
    tf_1h = compute_timeframe_indicators("1h", candles)
    mkt = PerpMarketData(
        symbol="SOL",
        mark_price=73.0,
        funding_rate_hourly=0.00001,
        funding_rate_annualized_pct=8.76,
        open_interest_coins=1_000_000.0,
        open_interest_usd=73_000_000.0,
        volume_24h_usd=100_000_000.0,
        orderbook=OrderbookSummary(
            best_bid=72.99, best_ask=73.01, mid_price=73.0, spread_bps=2.74,
            bid_notional_top_n=100_000.0, ask_notional_top_n=100_000.0, imbalance_ratio=0.0, levels=5,
        ),
        timeframes={"1h": tf_1h},
    )

    mm_vault = WhaleWalletSnapshot(
        wallet=addr1,
        label="HLP Strategy A",
        wallet_type="market_maker_vault",
        account_value_usd=5_000_000.0,
        total_notional_usd=900_000.0,
        withdrawable_usd=4_000_000.0,
        positions=[
            WhalePosition(
                wallet=addr1, label="HLP Strategy A", symbol="SOL", side="LONG",
                size_coins=12328.7, notional_usd=900_000.0, entry_price=71.0, unrealized_pnl_usd=25_000.0,
            )
        ],
    )
    dir_whale = WhaleWalletSnapshot(
        wallet=addr2,
        label="Directional Short",
        wallet_type="directional_whale",
        account_value_usd=2_000_000.0,
        total_notional_usd=500_000.0,
        withdrawable_usd=1_500_000.0,
        positions=[
            WhalePosition(
                wallet=addr2, label="Directional Short", symbol="SOL", side="SHORT",
                size_coins=6849.3, notional_usd=500_000.0, entry_price=85.0, unrealized_pnl_usd=80_000.0,
            )
        ],
    )
    alloc_vault = WhaleWalletSnapshot(
        wallet=addr3,
        label="HLP Parent",
        wallet_type="allocator_vault",
        account_value_usd=10_000_000.0,
        total_notional_usd=0.0,
        withdrawable_usd=10_000_000.0,
        positions=[],
    )

    snap = MarketWhaleSnapshot(
        collected_at_utc=datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc),
        symbols=["SOL"],
        markets={"SOL": mkt},
        whales=[mm_vault, dir_whale, alloc_vault],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key"),
    )
    summary = snap.whale_summary_for_symbol("SOL")

    # Overall healthy net includes MM (+$900k - $500k = +$400k),
    # while directional healthy net excludes MM vault (-$500k)!
    assert summary["healthy_net_notional_usd"] == pytest.approx(400_000.0)
    assert summary["directional_long_notional_usd"] == pytest.approx(0.0)
    assert summary["directional_short_notional_usd"] == pytest.approx(500_000.0)
    assert summary["directional_in_profit_long_notional_usd"] == pytest.approx(0.0)
    assert summary["directional_in_profit_short_notional_usd"] == pytest.approx(500_000.0)
    assert summary["directional_healthy_net_notional_usd"] == pytest.approx(-500_000.0)
    assert summary["market_maker_net_notional_usd"] == pytest.approx(900_000.0)


# ---------------------------------------------------------------------------
# 3. compute_whale_deltas (All 5 Event Types + Fetch Error Safety)
# ---------------------------------------------------------------------------


def _pos(wallet: str, label: str, sym: str, side: str, notional: float) -> WhalePosition:
    return WhalePosition(
        wallet=wallet, label=label, symbol=sym, side=side,  # type: ignore[arg-type]
        size_coins=notional / 100.0, notional_usd=notional, entry_price=100.0, unrealized_pnl_usd=0.0,
    )


def test_compute_whale_deltas_all_five_event_types_and_skips_fetch_errors() -> None:
    w1 = "0x010461c14e146ac35fe42271bdc1134ee31c703a"
    w2 = "0x1e37a337ed460039d1b15bd3bc489de789768d5e"
    obs = datetime(2026, 6, 1, 13, 0, 0, tzinfo=timezone.utc)

    prev = [
        WhaleWalletSnapshot(
            wallet=w1, label="Whale 1", wallet_type="directional_whale",
            account_value_usd=5_000_000.0, total_notional_usd=1_000_000.0, withdrawable_usd=4_000_000.0,
            positions=[
                _pos(w1, "Whale 1", "BTC", "LONG", 200_000.0),   # will INCREASE to 350k (+150k)
                _pos(w1, "Whale 1", "ETH", "SHORT", 300_000.0),  # will REDUCE to 180k (-120k)
                _pos(w1, "Whale 1", "SOL", "LONG", 100_000.0),   # will CLOSE (0)
                _pos(w1, "Whale 1", "ARB", "LONG", 150_000.0),   # will FLIP to SHORT 250k (-400k swing)
                _pos(w1, "Whale 1", "AVAX", "LONG", 50_000.0),   # tiny +2k change < min_delta_usd -> ignored
            ],
        ),
        WhaleWalletSnapshot(
            wallet=w2, label="Flaky Whale", wallet_type="directional_whale",
            account_value_usd=1_000_000.0, total_notional_usd=500_000.0, withdrawable_usd=500_000.0,
            positions=[_pos(w2, "Flaky Whale", "BTC", "LONG", 500_000.0)],
        ),
    ]

    curr = [
        WhaleWalletSnapshot(
            wallet=w1, label="Whale 1", wallet_type="directional_whale",
            account_value_usd=5_000_000.0, total_notional_usd=1_000_000.0, withdrawable_usd=4_000_000.0,
            positions=[
                _pos(w1, "Whale 1", "BTC", "LONG", 350_000.0),   # INCREASED (+150k)
                _pos(w1, "Whale 1", "ETH", "SHORT", 180_000.0),  # REDUCED (-120k)
                _pos(w1, "Whale 1", "ARB", "SHORT", 250_000.0),  # FLIPPED (-400k)
                _pos(w1, "Whale 1", "HYPE", "LONG", 80_000.0),   # NEW_OPEN (+80k)
                _pos(w1, "Whale 1", "AVAX", "LONG", 52_000.0),   # noise < 10k
            ],
        ),
        # Flaky Whale failed to fetch this tick -> MUST NOT emit fake CLOSED alert!
        WhaleWalletSnapshot(
            wallet=w2, label="Flaky Whale", wallet_type="directional_whale",
            account_value_usd=0.0, total_notional_usd=0.0, withdrawable_usd=0.0,
            positions=[], fetch_error="HTTP 503",
        ),
    ]

    deltas = compute_whale_deltas(prev, curr, min_delta_usd=10_000.0, observed_at_utc=obs)
    by_sym = {d.symbol: d for d in deltas}

    assert set(by_sym.keys()) == {"ARB", "BTC", "ETH", "SOL", "HYPE"}
    assert "AVAX" not in by_sym
    # Sorted by abs(delta_notional_usd) desc -> ARB (-400k) first
    assert deltas[0].symbol == "ARB" and deltas[0].event_type == "FLIPPED"
    assert deltas[0].side == "SHORT" and deltas[0].delta_notional_usd == pytest.approx(-400_000.0)

    assert by_sym["BTC"].event_type == "INCREASED" and by_sym["BTC"].delta_notional_usd == pytest.approx(150_000.0)
    assert by_sym["ETH"].event_type == "REDUCED" and by_sym["ETH"].delta_notional_usd == pytest.approx(-120_000.0)
    assert by_sym["SOL"].event_type == "CLOSED" and by_sym["SOL"].delta_notional_usd == pytest.approx(-100_000.0)
    assert by_sym["HYPE"].event_type == "NEW_OPEN" and by_sym["HYPE"].delta_notional_usd == pytest.approx(80_000.0)


# ---------------------------------------------------------------------------
# 4. Etherscan ERC-20 Stablecoin (`tokentx`) Parser Tests
# ---------------------------------------------------------------------------


def test_parse_etherscan_tokentx_canonical_usdt_usdc_and_blocks_spoofs() -> None:
    exchange_wallet = "0x28c6c06298d514db089934071355e5743bf21d60"
    now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    recent_ts = int(now.timestamp()) - 1800

    usdt_addr = next(addr for addr, (sym, _) in MAINNET_STABLECOIN_CONTRACTS.items() if sym == "USDT")
    usdc_addr = next(addr for addr, (sym, _) in MAINNET_STABLECOIN_CONTRACTS.items() if sym == "USDC")

    raw = {
        "status": "1",
        "message": "OK",
        "result": [
            # Canonical USDT INFLOW: 250,000 USDT (6 decimals)
            {
                "hash": "0xusdt_in",
                "timeStamp": str(recent_ts),
                "from": "0x1111111111111111111111111111111111111111",
                "to": exchange_wallet,
                "contractAddress": usdt_addr.upper(),
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": str(250_000 * 10**6),
            },
            # Canonical USDC OUTFLOW: 100,000 USDC (6 decimals)
            {
                "hash": "0xusdc_out",
                "timeStamp": str(recent_ts - 60),
                "from": exchange_wallet,
                "to": "0x2222222222222222222222222222222222222222",
                "contractAddress": usdc_addr,
                "tokenSymbol": "USDC",
                "tokenDecimal": "6",
                "value": str(100_000 * 10**6),
            },
            # Spoofed fake USDT contract -> MUST BE IGNORED
            {
                "hash": "0xspoof",
                "timeStamp": str(recent_ts),
                "from": "0x3333333333333333333333333333333333333333",
                "to": exchange_wallet,
                "contractAddress": "0xdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef",
                "tokenSymbol": "USDT",
                "tokenDecimal": "6",
                "value": str(99_000_000 * 10**6),
            },
        ],
    }

    events = parse_etherscan_tokentx(
        raw,
        exchange_label="Binance 14",
        wallet_address=exchange_wallet,
        lookback_hours=24,
        now_utc=now,
        min_usd_amount=10_000.0,
    )
    assert len(events) == 2
    assert events[0].asset == "USDT" and events[0].direction == "INFLOW" and events[0].amount == pytest.approx(250_000.0)
    assert events[1].asset == "USDC" and events[1].direction == "OUTFLOW" and events[1].amount == pytest.approx(100_000.0)

    # Full fetch_etherscan_exchange_flows with include_stablecoins=True
    live_now_ts = int(datetime.now(timezone.utc).timestamp()) - 120

    def handler(request: httpx.Request) -> httpx.Response:
        action = request.url.params.get("action")
        if action == "txlist":
            return httpx.Response(200, json={"status": "0", "message": "No transactions found", "result": []})
        return httpx.Response(
            200,
            json={
                "status": "1",
                "message": "OK",
                "result": [
                    {
                        "hash": "0xusdt1",
                        "timeStamp": str(live_now_ts),
                        "from": "0x1111111111111111111111111111111111111111",
                        "to": exchange_wallet,
                        "contractAddress": usdt_addr,
                        "tokenSymbol": "USDT",
                        "tokenDecimal": "6",
                        "value": str(250_000 * 10**6),
                    },
                    {
                        "hash": "0xusdc1",
                        "timeStamp": str(live_now_ts - 10),
                        "from": exchange_wallet,
                        "to": "0x2222222222222222222222222222222222222222",
                        "contractAddress": usdc_addr,
                        "tokenSymbol": "USDC",
                        "tokenDecimal": "6",
                        "value": str(100_000 * 10**6),
                    },
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        summary = fetch_etherscan_exchange_flows(
            api_key="test-key",
            wallets=[("Binance 14", exchange_wallet)],
            include_stablecoins=True,
            client=client,
        )
    finally:
        client.close()

    assert summary.status == "ok"
    assert summary.net_inflow_eth == pytest.approx(0.0)
    assert summary.net_inflow_usd_stablecoins == pytest.approx(150_000.0)


# ---------------------------------------------------------------------------
# 5. Historical Funding History Parser & Paginated Fetch Tests
# ---------------------------------------------------------------------------


def test_parse_funding_history_and_pagination() -> None:
    raw = [
        {"coin": "BTC", "fundingRate": "0.00002", "premium": "0.0001", "time": 2000},
        {"coin": "BTC", "fundingRate": "0.00001", "premium": "-0.00005", "time": 1000},
        {"coin": "BTC", "fundingRate": "0.00003", "premium": "0.0002", "time": 2000},  # dup overwrites
    ]
    pts = parse_funding_history(raw, "BTC")
    assert len(pts) == 2
    assert [p.timestamp_ms for p in pts] == [1000, 2000]
    assert pts[1].funding_rate_hourly == pytest.approx(0.00003)

    # Paginated funding fetch across two pages
    hour_ms = 3_600_000
    t0 = 1_700_000_000_000
    page_calls = 0

    def funding_handler(request: httpx.Request) -> httpx.Response:
        nonlocal page_calls
        page_calls += 1
        body = request.read()
        import json
        req_json = json.loads(body)
        cursor = req_json["startTime"]
        if cursor <= t0:
            batch = [{"coin": "SOL", "fundingRate": "0.00001", "time": t0 + i * hour_ms} for i in range(500)]
        else:
            batch = [{"coin": "SOL", "fundingRate": "0.00002", "time": t0 + i * hour_ms} for i in range(500, 520)]
        return httpx.Response(200, json=batch)

    client = httpx.Client(transport=httpx.MockTransport(funding_handler))
    try:
        all_pts = fetch_historical_funding(
            "SOL",
            start_time_ms=t0,
            end_time_ms=t0 + 519 * hour_ms,
            client=client,
        )
    finally:
        client.close()

    assert page_calls == 2
    assert len(all_pts) == 520
    assert all_pts[0].timestamp_ms == t0
    assert all_pts[-1].timestamp_ms == t0 + 519 * hour_ms

    # Paginated candle fetch
    candle_calls = 0

    def candle_handler(request: httpx.Request) -> httpx.Response:
        nonlocal candle_calls
        candle_calls += 1
        import json
        req = json.loads(request.read())["req"]
        start_c, end_c = req["startTime"], req["endTime"]
        bars = []
        ts = start_c
        while ts <= end_c:
            bars.append({"t": ts, "o": "100", "h": "101", "l": "99", "c": "100.5", "v": "50"})
            ts += hour_ms
        return httpx.Response(200, json=bars)

    client2 = httpx.Client(transport=httpx.MockTransport(candle_handler))
    try:
        candles = fetch_historical_candles(
            "SOL",
            "1h",
            start_time_ms=t0,
            end_time_ms=t0 + 9 * hour_ms,
            max_candles_per_request=5,
            client=client2,
        )
    finally:
        client2.close()

    assert candle_calls >= 2
    assert len(candles) == 10
    assert [c.timestamp_ms for c in candles] == [t0 + i * hour_ms for i in range(10)]
