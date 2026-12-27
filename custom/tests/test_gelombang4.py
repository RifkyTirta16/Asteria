"""Tests for Gelombang 4:
- Deterministic SL / TP / Liquidation auto-execution (`POST /api/v1/portfolio/mark-to-market`)
- Realized performance metrics & cumulative equity curve (`GET /api/v1/portfolio`)
- Per-user Trade Journal CRUD & strict anti-IDOR isolation
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from custom.api.main import app
from custom.api.services import market_data
from custom.data import hyperliquid
from custom.data.hyperliquid import parse_l2_book_levels, parse_universe_screener
from custom.data.schemas import Candle


def _meta_with_price(btc_px: float):
    return [
        {"universe": [{"name": "BTC", "maxLeverage": 50}]},
        [
            {
                "markPx": str(btc_px),
                "oraclePx": str(btc_px),
                "midPx": str(btc_px),
                "prevDayPx": str(btc_px),
                "funding": "0.00001",
                "openInterest": "20000.0",
                "dayNtlVlm": "2000000000.0",
            }
        ],
    ]


def _make_candles(base: float, n: int = 80) -> list[Candle]:
    candles: list[Candle] = []
    px = base
    for i in range(n):
        nxt = px * (1.002 if i % 2 == 0 else 0.999)
        candles.append(
            Candle(
                timestamp_ms=1_700_000_000_000 + i * 3_600_000,
                open=px,
                high=max(px, nxt) * 1.005,
                low=min(px, nxt) * 0.995,
                close=nxt,
                volume=1000.0,
            )
        )
        px = nxt
    return candles


def _auth(client: TestClient, email: str) -> dict[str, str]:
    client.post("/api/v1/auth/register", json={"email": email, "password": "AsteriaG4Test123!"})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "AsteriaG4Test123!"})
    assert r.status_code == 200, r.text
    return {"csrf-token": client.cookies.get("asteria_csrf_token", "")}


def test_mark_to_market_auto_tp_sl_equity_curve_and_journal_anti_idor(monkeypatch, tmp_path):
    db_file = tmp_path / "g4_test.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")

    current_price = {"BTC": 50000.0}

    def fake_screener():
        return parse_universe_screener(_meta_with_price(current_price["BTC"]))

    def fake_l2(sym: str, top_n: int = 10):
        px = current_price["BTC"]
        return parse_l2_book_levels(
            {
                "levels": [
                    [{"px": str(px - 1.0), "sz": "5.0"}],
                    [{"px": str(px + 1.0), "sz": "5.0"}],
                ]
            },
            top_n=top_n,
        )

    monkeypatch.setattr(hyperliquid, "fetch_universe_screener", fake_screener)
    monkeypatch.setattr(hyperliquid, "fetch_l2_book_levels", fake_l2)
    monkeypatch.setattr(
        hyperliquid,
        "fetch_candles",
        lambda sym, tf, lookback_candles=100: _make_candles(current_price["BTC"], n=80),
    )

    with TestClient(app) as client_a, TestClient(app) as client_b:
        hdr_a = _auth(client_a, "g4_trader_a@example.com")
        hdr_b = _auth(client_b, "g4_trader_b@example.com")

        # 1. Open LONG BTC @ 50,000 -> SL ~48k, TP ~55k
        market_data._screener_cache = None
        market_data._ondemand_market_cache.clear()
        r_prep = client_a.post(
            "/api/v1/copilot/prepare",
            json={"symbol": "BTC", "side": "LONG", "leverage": 3.0, "allow_live_fetch": True},
            headers=hdr_a,
        )
        assert r_prep.status_code == 200, r_prep.text
        tkt = r_prep.json()
        tp_px = tkt["take_profit"]

        r_conf = client_a.post(
            "/api/v1/copilot/confirm",
            json={"ticket_id": tkt["ticket_id"], "confirm_token": tkt["confirm_token"]},
            headers=hdr_a,
        )
        assert r_conf.status_code == 200, r_conf.text

        # Move price above TP -> mark-to-market auto-closes with TAKE_PROFIT!
        current_price["BTC"] = tp_px + 500.0
        market_data._screener_cache = None
        r_mtm = client_a.post("/api/v1/portfolio/mark-to-market", headers=hdr_a)
        assert r_mtm.status_code == 200, r_mtm.text
        mtm = r_mtm.json()
        assert mtm["auto_closed_count"] == 1
        assert mtm["closed_trades"][0]["close_reason"] == "TAKE_PROFIT"
        assert mtm["closed_trades"][0]["realized_pnl_usd"] > 0.0
        trade_id_1 = mtm["closed_trades"][0]["id"]

        # 2. Open second LONG BTC @ new price -> move below SL -> auto-closes with STOP_LOSS!
        market_data._screener_cache = None
        market_data._ondemand_market_cache.clear()
        r_prep2 = client_a.post(
            "/api/v1/copilot/prepare",
            json={"symbol": "BTC", "side": "LONG", "leverage": 3.0, "allow_live_fetch": True},
            headers=hdr_a,
        )
        assert r_prep2.status_code == 200, r_prep2.text
        tkt2 = r_prep2.json()
        sl_px = tkt2["stop_loss"]

        r_conf2 = client_a.post(
            "/api/v1/copilot/confirm",
            json={
                "ticket_id": tkt2["ticket_id"],
                "confirm_token": tkt2["confirm_token"],
                "current_mark_price": current_price["BTC"],
            },
            headers=hdr_a,
        )
        assert r_conf2.status_code == 200, r_conf2.text

        current_price["BTC"] = sl_px - 200.0
        market_data._screener_cache = None
        r_mtm2 = client_a.post("/api/v1/portfolio/mark-to-market", headers=hdr_a)
        assert r_mtm2.status_code == 200
        assert r_mtm2.json()["auto_closed_count"] == 1
        assert r_mtm2.json()["closed_trades"][0]["close_reason"] == "STOP_LOSS"
        assert r_mtm2.json()["closed_trades"][0]["realized_pnl_usd"] < 0.0

        # 3. Trade Journal upsert by owner A + anti-IDOR check for B
        r_j_b = client_b.put(
            f"/api/v1/portfolio/trades/{trade_id_1}/journal",
            json={"strategy_tag": "hijack", "emotion_tag": "fomo", "notes": "unauthorized"},
            headers=hdr_b,
        )
        assert r_j_b.status_code == 404

        r_j_a = client_a.put(
            f"/api/v1/portfolio/trades/{trade_id_1}/journal",
            json={
                "strategy_tag": "regime_filtered",
                "emotion_tag": "disciplined",
                "notes": "Clean TP hit on trend expansion",
            },
            headers=hdr_a,
        )
        assert r_j_a.status_code == 200, r_j_a.text
        assert r_j_a.json()["strategy_tag"] == "regime_filtered"

        # 4. Verify Portfolio returns performance metrics, equity_curve & embedded journal
        r_port = client_a.get("/api/v1/portfolio")
        assert r_port.status_code == 200, r_port.text
        port = r_port.json()
        perf = port["performance"]
        assert perf["total_trades"] == 2
        assert perf["wins"] == 1
        assert perf["losses"] == 1
        assert perf["win_rate_pct"] == 50.0
        assert perf["profit_factor"] > 1.0
        assert perf["close_reason_counts"]["TAKE_PROFIT"] == 1
        assert perf["close_reason_counts"]["STOP_LOSS"] == 1
        assert len(port["equity_curve"]) >= 4
        t1 = next(t for t in port["recent_trades"] if t["id"] == trade_id_1)
        assert t1["journal"]["notes"] == "Clean TP hit on trend expansion"
        assert client_b.get("/api/v1/portfolio/journals").json()["journals"] == []
