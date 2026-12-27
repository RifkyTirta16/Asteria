"""Unit and API tests for Gelombang 2 institutional endpoints:
- Full-universe Hyperliquid perpetuals screener
- Live L2 depth ladder
- Cross-asset correlation, beta & realized volatility analytics matrix
- Live public RSS crypto & macro news wire
"""

from __future__ import annotations

import math
from typing import Any

import pytest
from fastapi.testclient import TestClient

from custom.api.main import app
from custom.api.routers import analytics, markets
from custom.api.services import market_data
from custom.data import hyperliquid
from custom.data.analytics import compute_correlation_and_vol_matrix
from custom.data.hyperliquid import parse_l2_book_levels, parse_universe_screener
from custom.data.news import classify_headline, parse_rss_xml
from custom.data.schemas import Candle


def _sample_meta_and_ctxs() -> list[Any]:
    return [
        {
            "universe": [
                {"name": "BTC", "maxLeverage": 50},
                {"name": "ETH", "maxLeverage": 50},
                {"name": "SOL", "maxLeverage": 20},
                {"name": "OLDCOIN", "isDelisted": True, "maxLeverage": 5},
                {"name": "ZERO", "maxLeverage": 5},
            ]
        },
        [
            {
                "markPx": "50000.0",
                "oraclePx": "49950.0",
                "midPx": "50001.0",
                "prevDayPx": "48000.0",
                "funding": "0.0000125",
                "openInterest": "20000.0",
                "dayNtlVlm": "2500000000.0",
            },
            {
                "markPx": "2500.0",
                "oraclePx": "2502.5",
                "midPx": "2500.0",
                "prevDayPx": "2600.0",
                "funding": "-0.000025",
                "openInterest": "100000.0",
                "dayNtlVlm": "900000000.0",
            },
            {
                "markPx": "100.0",
                "oraclePx": "100.0",
                "midPx": "100.0",
                "prevDayPx": "90.0",
                "funding": "0.00005",
                "openInterest": "1500000.0",
                "dayNtlVlm": "600000000.0",
            },
            {
                "markPx": "1.0",
                "oraclePx": "1.0",
                "funding": "0.0",
                "openInterest": "0.0",
                "dayNtlVlm": "0.0",
            },
            {
                "markPx": "0.0",
                "oraclePx": "0.0",
                "funding": "0.0",
                "openInterest": "0.0",
                "dayNtlVlm": "0.0",
            },
        ],
    ]


def _make_series(base: float, multipliers: list[float]) -> list[Candle]:
    candles: list[Candle] = []
    px = base
    for idx, mult in enumerate(multipliers):
        nxt = px * mult
        candles.append(
            Candle(
                timestamp_ms=1_700_000_000_000 + idx * 3_600_000,
                open=px,
                high=max(px, nxt) * 1.005,
                low=min(px, nxt) * 0.995,
                close=nxt,
                volume=1000.0 + idx * 10.0,
            )
        )
        px = nxt
    return candles


def test_parse_universe_screener_filters_delisted_and_computes_metrics():
    rows = parse_universe_screener(_sample_meta_and_ctxs())
    syms = [r["symbol"] for r in rows]
    assert syms == ["BTC", "ETH", "SOL"]
    btc = rows[0]
    assert btc["mark_price"] == 50000.0
    assert btc["open_interest_usd"] == 1_000_000_000.0
    assert btc["max_leverage"] == 50
    assert pytest.approx(btc["premium_bps"], rel=1e-3) == ((50000.0 - 49950.0) / 49950.0) * 10_000.0
    assert pytest.approx(btc["change_24h_pct"], rel=1e-3) == ((50000.0 - 48000.0) / 48000.0) * 100.0


def test_parse_l2_book_levels_builds_cumulative_ladder():
    raw = {
        "levels": [
            [{"px": "100.0", "sz": "10.0"}, {"px": "99.5", "sz": "20.0"}],
            [{"px": "100.5", "sz": "5.0"}, {"px": "101.0", "sz": "15.0"}],
        ]
    }
    parsed = parse_l2_book_levels(raw, top_n=2)
    assert parsed["best_bid"] == 100.0
    assert parsed["best_ask"] == 100.5
    assert len(parsed["bids"]) == 2
    assert len(parsed["asks"]) == 2
    assert parsed["bids"][0]["notional_usd"] == 1000.0
    assert parsed["bids"][1]["cum_notional_usd"] == 2990.0
    assert parsed["asks"][0]["notional_usd"] == 502.5
    assert parsed["asks"][1]["cum_notional_usd"] == 2017.5


def test_compute_correlation_and_vol_matrix_math():
    steps = [1.01, 0.99, 1.02, 0.985, 1.015, 0.995, 1.03, 0.98, 1.01, 1.005] * 4
    inv_steps = [1.0 / s for s in steps]
    candles_map = {
        "BTC": _make_series(50000.0, steps),
        "ETH": _make_series(2500.0, steps),
        "INV": _make_series(100.0, inv_steps),
    }
    result = compute_correlation_and_vol_matrix(candles_map, {}, interval="1h")
    assert result["symbols"] == ["BTC", "ETH", "INV"]
    assert result["aligned_return_bars"] == len(steps) - 1
    assert result["correlation_matrix"]["BTC"]["ETH"] == pytest.approx(1.0, abs=1e-3)
    assert result["correlation_matrix"]["BTC"]["INV"] == pytest.approx(-1.0, abs=1e-3)
    by_sym = {a["symbol"]: a for a in result["assets"]}
    assert by_sym["BTC"]["beta_vs_btc"] == 1.0
    assert by_sym["ETH"]["beta_vs_btc"] == pytest.approx(1.0, abs=1e-2)
    assert by_sym["INV"]["beta_vs_btc"] == pytest.approx(-1.0, abs=1e-2)
    assert by_sym["BTC"]["realized_vol_ann_pct"] > 0.0
    assert math.isfinite(by_sym["BTC"]["window_max_drawdown_pct"])


def test_parse_rss_xml_and_xxe_guard():
    rss = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Test Feed</title>
      <item>
        <title>Bitcoin surges past resistance as ETF inflows accelerate</title>
        <link>https://example.com/btc-etf</link>
        <description>&lt;p&gt;Institutional spot Bitcoin ETF inflows hit record high.&lt;/p&gt;</description>
        <pubDate>Thu, 17 Dec 2026 08:00:00 GMT</pubDate>
      </item>
    </channel></rss>
    """
    items = parse_rss_xml(rss, source_name="TestFeed")
    assert len(items) == 1
    assert "BTC" in items[0]["tags"]
    assert "REGULATION" in items[0]["tags"]
    assert items[0]["sentiment_heuristic"] == "BULLISH"
    assert "<p>" not in items[0]["summary"]

    # Reject DOCTYPE / ENTITY payloads
    malicious = '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><rss><channel/></rss>'
    with pytest.raises(ValueError, match="unsafe XML"):
        parse_rss_xml(malicious, source_name="BadFeed")

    tags, sent = classify_headline("SEC lawsuit triggers crypto futures liquidation plunge")
    assert "REGULATION" in tags and "DERIVATIVES" in tags
    assert sent == "BEARISH"


def test_gelombang2_api_endpoints_with_caching(monkeypatch, tmp_path):
    db_file = tmp_path / "g2_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("REDIS_URL", "")
    market_data._screener_cache = None
    markets._l2_cache.clear()
    analytics._analytics_cache.clear()
    analytics._news_cache = None

    screener_calls = {"n": 0}
    l2_calls = {"n": 0}
    candle_calls = {"n": 0}
    news_calls = {"n": 0}

    def fake_fetch_screener():
        screener_calls["n"] += 1
        return parse_universe_screener(_sample_meta_and_ctxs())

    def fake_fetch_l2(symbol: str, *, top_n: int = 10):
        l2_calls["n"] += 1
        return parse_l2_book_levels(
            {
                "levels": [
                    [{"px": "50000.0", "sz": "2.0"}, {"px": "49990.0", "sz": "3.0"}],
                    [{"px": "50010.0", "sz": "1.5"}, {"px": "50020.0", "sz": "2.5"}],
                ]
            },
            top_n=top_n,
        )

    steps = [1.01, 0.99, 1.015, 0.992, 1.02, 0.985] * 8

    def fake_fetch_candles(symbol: str, interval: str, *, lookback_candles: int = 100):
        candle_calls["n"] += 1
        base = 50000.0 if symbol == "BTC" else 2500.0
        return _make_series(base, steps[:40])

    async def fake_fetch_news():
        news_calls["n"] += 1
        return {
            "fetched_at_utc": "2026-12-17T08:00:00+00:00",
            "sources_status": [{"source": "CoinDesk", "status": "ok", "count": 2, "error": None}],
            "sentiment_note": "heuristic",
            "items": [
                {
                    "source": "CoinDesk",
                    "title": "Bitcoin perp funding climbs",
                    "link": "https://example.com/1",
                    "summary": "BTC perpetuals update",
                    "published_at_utc": "2026-12-17T08:00:00+00:00",
                    "published_ts": 1_800_000_000,
                    "tags": ["BTC", "DERIVATIVES"],
                    "sentiment_heuristic": "BULLISH",
                },
                {
                    "source": "Decrypt",
                    "title": "Federal Reserve holds rate steady",
                    "link": "https://example.com/2",
                    "summary": "Macro CPI update",
                    "published_at_utc": "2026-12-17T07:00:00+00:00",
                    "published_ts": 1_799_996_400,
                    "tags": ["MACRO"],
                    "sentiment_heuristic": "NEUTRAL",
                },
            ],
        }

    monkeypatch.setattr(hyperliquid, "fetch_universe_screener", fake_fetch_screener)
    monkeypatch.setattr(hyperliquid, "fetch_l2_book_levels", fake_fetch_l2)
    monkeypatch.setattr(hyperliquid, "fetch_candles", fake_fetch_candles)
    monkeypatch.setattr(analytics, "fetch_live_crypto_news", fake_fetch_news)

    with TestClient(app) as client:
        # 1. Screener + cache
        r1 = client.get("/api/v1/markets/screener?sort=oi&order=desc")
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["universe_count"] == 3
        assert body1["cached"] is False
        assert body1["items"][0]["symbol"] == "BTC"

        r2 = client.get("/api/v1/markets/screener?q=sol")
        assert r2.status_code == 200
        assert r2.json()["cached"] is True
        assert [i["symbol"] for i in r2.json()["items"]] == ["SOL"]
        assert screener_calls["n"] == 1

        # 2. Live L2 orderbook ladder + cache
        ob1 = client.get("/api/v1/markets/BTC/orderbook?live=true&depth=2")
        assert ob1.status_code == 200
        assert ob1.json()["source"] == "hyperliquid_live"
        assert len(ob1.json()["orderbook"]["bids"]) == 2
        ob2 = client.get("/api/v1/markets/BTC/orderbook?live=true&depth=2")
        assert ob2.json()["cached"] is True
        assert l2_calls["n"] == 1

        # 3. Analytics matrix + cache
        an1 = client.get("/api/v1/analytics/matrix?symbols=BTC,ETH&interval=1h&limit=40")
        assert an1.status_code == 200
        an_body = an1.json()
        assert an_body["cached"] is False
        assert an_body["correlation_matrix"]["BTC"]["ETH"] == pytest.approx(1.0, abs=1e-3)
        an2 = client.get("/api/v1/analytics/matrix?symbols=BTC,ETH&interval=1h&limit=40")
        assert an2.json()["cached"] is True
        assert candle_calls["n"] == 2

        # 4. Live News wire + tag filter + cache
        nw1 = client.get("/api/v1/news/latest")
        assert nw1.status_code == 200
        assert nw1.json()["total_items"] == 2
        nw2 = client.get("/api/v1/news/latest?tag=MACRO")
        assert nw2.status_code == 200
        assert nw2.json()["cached"] is True
        assert nw2.json()["total_items"] == 1
        assert nw2.json()["items"][0]["source"] == "Decrypt"
        assert news_calls["n"] == 1
