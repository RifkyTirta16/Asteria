"""Suite tes API FastAPI (Fase 7): auth, refresh rotation, anti-IDOR, rate-limit,
zero fake prices, real Copilot/Position lifecycle, redaction, blokir non-paper.

Setiap tes memakai SQLite dan sesi HTTP tersendiri.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from custom.api.main import app
from custom.api.security import rate_limiter
from custom.data.hyperliquid import compute_timeframe_indicators
from custom.data.schemas import Candle, OrderbookSummary, PerpMarketData
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.models import RefreshSession
from custom.storage.repositories import SnapshotRepository


async def _seed_market_data() -> None:
    """Seed realistic market, orderbook, and whale rows into the test DB."""
    await create_all()
    factory = get_session_factory()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    def _build_perp(sym: str, base_price: float, step: float) -> PerpMarketData:
        c_1h = [
            Candle(
                timestamp_ms=now_ms - (59 - i) * 3_600_000,
                open=base_price + i * step,
                high=base_price + i * step + step * 1.5,
                low=base_price + i * step - step * 1.2,
                close=base_price + i * step + step * 0.4,
                volume=1_200.0,
            )
            for i in range(60)
        ]
        c_4h = [
            Candle(
                timestamp_ms=now_ms - (59 - i) * 4 * 3_600_000,
                open=base_price + i * step * 2.0,
                high=base_price + i * step * 2.0 + step * 3.0,
                low=base_price + i * step * 2.0 - step * 2.0,
                close=base_price + i * step * 2.0 + step,
                volume=4_800.0,
            )
            for i in range(60)
        ]
        tfs = {
            "1h": compute_timeframe_indicators("1h", c_1h),
            "4h": compute_timeframe_indicators("4h", c_4h),
        }
        mark = tfs["1h"].last_close
        ob = OrderbookSummary(
            best_bid=mark * 0.9999,
            best_ask=mark * 1.0001,
            mid_price=mark,
            spread_bps=2.0,
            bid_notional_top_n=1_500_000.0,
            ask_notional_top_n=1_100_000.0,
            imbalance_ratio=0.15,
            levels=10,
        )
        return PerpMarketData(
            symbol=sym,
            mark_price=mark,
            oracle_price=mark,
            mid_price=mark,
            funding_rate_hourly=0.0000125,
            funding_rate_annualized_pct=10.95,
            open_interest_coins=5000.0,
            open_interest_usd=5000.0 * mark,
            volume_24h_usd=50_000_000.0,
            orderbook=ob,
            timeframes=tfs,
        )

    async with factory() as session:
        repo = SnapshotRepository(session)
        for sym, base_p, step in (("BTC", 90_000.0, 350.0), ("SOL", 140.0, 0.75)):
            perp = _build_perp(sym, base_p, step)
            # Write two snapshots so /history has chronological points
            for factor in (0.999, 1.0):
                await repo.add_market_snapshot(
                    symbol=sym,
                    source="test_ingestor",
                    mark_price=perp.mark_price * factor,
                    funding_rate_hourly=perp.funding_rate_hourly,
                    open_interest_usd=perp.open_interest_usd,
                    volume_24h_usd=perp.volume_24h_usd,
                    spread_bps=perp.orderbook.spread_bps,
                    imbalance_ratio=perp.orderbook.imbalance_ratio,
                    regime_1h=perp.timeframes["1h"].regime,
                    raw_json=perp.model_dump(mode="json"),
                )
            await repo.add_orderbook_l2(
                symbol=sym,
                best_bid=perp.orderbook.best_bid,
                best_ask=perp.orderbook.best_ask,
                spread_bps=perp.orderbook.spread_bps,
                imbalance_ratio=perp.orderbook.imbalance_ratio,
                bid_depth_usd=perp.orderbook.bid_notional_top_n,
                ask_depth_usd=perp.orderbook.ask_notional_top_n,
                raw_json=perp.orderbook.model_dump(mode="json"),
            )
        await repo.add_whale_position(
            address="0x1111111111111111111111111111111111111111",
            label="Test Directional Whale",
            wallet_type="directional_whale",
            account_value_usd=5_000_000.0,
            total_notional_usd=2_000_000.0,
            positions_json=[
                {
                    "symbol": "BTC",
                    "side": "LONG",
                    "size_coins": 20.0,
                    "entry_price": 95_000.0,
                    "notional_usd": 2_000_000.0,
                    "unrealized_pnl_usd": -120_000.0,
                    "is_underwater": True,
                }
            ],
        )
        await repo.add_whale_delta(
            address="0x1111111111111111111111111111111111111111",
            label="Test Directional Whale",
            wallet_type="directional_whale",
            symbol="BTC",
            event_type="INCREASED",
            side="LONG",
            delta_notional_usd=500_000.0,
            new_notional_usd=2_000_000.0,
        )
        await session.commit()


A = {"email": "alice@example.com", "password": "Secret1234!"}
B = {"email": "bob@example.com", "password": "Secret1234!"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'api.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    rate_limiter.reset()
    with TestClient(app) as http:
        try:
            http.portal.call(_seed_market_data)
            for account in (A, B):
                assert http.post("/api/v1/auth/register", json=account).is_success
            yield http
        finally:
            rate_limiter.reset()
            http.portal.call(dispose_engine)


def _login(client, creds):
    r = client.post("/api/v1/auth/login", json=creds)
    assert r.status_code == 200, r.text
    return {"csrf-token": client.cookies.get("asteria_csrf_token", "")}


def _csrf(client) -> dict:
    return {"csrf-token": client.cookies.get("asteria_csrf_token", "")}


def test_healthz_and_readyz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["paper_trading_only"] is True
    assert r.json()["live_execution_hard_disabled"] is True
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["paper_trading_only"] is True


def test_invalid_email_rejected_on_register(client):
    r = client.post("/api/v1/auth/register", json={"email": "not-an-email", "password": "Secret1234!"})
    assert r.status_code == 422, r.text


def test_register_login_me_refresh_rotation_and_logout_revocation(client):
    headers = _login(client, A)
    raw_refresh = client.cookies.get("asteria_refresh_token", "")
    assert raw_refresh

    # Verify DB stores SHA-256 hash, NEVER raw JWT refresh token
    async def _check_hashed():
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(select(RefreshSession))).scalars().all()
            assert rows
            assert all(row.token_hash != raw_refresh for row in rows), "Raw refresh JWT leaked to DB!"

    client.portal.call(_check_hashed)

    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["email"] == A["email"]
    assert me["paper_trading_only"] is True
    assert me["live_execution_hard_disabled"] is True

    # Refresh rotates single-use refresh token
    r_ref = client.post("/api/v1/auth/refresh")
    assert r_ref.status_code == 200, r_ref.text
    rotated_refresh = client.cookies.get("asteria_refresh_token", "")
    assert rotated_refresh and rotated_refresh != raw_refresh

    # Replaying old refresh token must fail (401)
    # Replace the scoped cookie. A second domain-less cookie can leave the current token first.
    client.cookies.delete("asteria_refresh_token")
    client.cookies.set("asteria_refresh_token", raw_refresh)
    r_replay = client.post("/api/v1/auth/refresh")
    assert r_replay.status_code == 401, r_replay.text

    # Restore valid rotated refresh, logout, and prove refresh is revoked
    client.cookies.delete("asteria_refresh_token")
    client.cookies.set("asteria_refresh_token", rotated_refresh)
    r_logout = client.post("/api/v1/auth/logout", headers=_csrf(client))
    assert r_logout.status_code == 200, r_logout.text
    client.cookies.delete("asteria_refresh_token")
    client.cookies.set("asteria_refresh_token", rotated_refresh)
    r_after_logout = client.post("/api/v1/auth/refresh")
    assert r_after_logout.status_code == 401, r_after_logout.text


def test_csrf_protection_on_state_changing_post(client):
    _login(client, A)
    r = client.post("/api/v1/copilot/prepare", json={"symbol": "BTC", "side": "LONG"})
    assert r.status_code == 403, r.text


def test_byok_secret_redaction_and_list_hints(client):
    _login(client, A)
    secret = "fixture only: BYOK redaction 7Q2Z"
    r = client.post(
        "/api/v1/settings/byok",
        json={"provider": "gemini", "secret_key": secret},
        headers=_csrf(client),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert secret not in r.text, "Plaintext secret must not be echoed back"
    assert body["key_hint_last4"] == secret[-4:]

    r_list = client.get("/api/v1/settings/byok", headers=_csrf(client))
    assert r_list.status_code == 200, r_list.text
    creds = r_list.json()["credentials"]
    assert any(c["provider"] == "gemini" and c["key_hint_last4"] == secret[-4:] for c in creds)
    assert secret not in r_list.text

    r = client.delete("/api/v1/settings/byok/gemini", headers=_csrf(client))
    assert r.status_code == 200, r.text
    r_list_after = client.get("/api/v1/settings/byok", headers=_csrf(client))
    assert all(c["provider"] != "gemini" for c in r_list_after.json()["credentials"])


def test_portfolio_is_per_user(client):
    _login(client, A)
    r = client.get("/api/v1/portfolio", headers=_csrf(client))
    assert r.status_code == 200, r.text
    port_a = r.json()

    _login(client, B)
    r = client.get("/api/v1/portfolio", headers=_csrf(client))
    assert r.status_code == 200, r.text
    port_b = r.json()
    assert port_b["user_id"] != port_a["user_id"], "User B must not see User A's portfolio"


def test_markets_history_orderbook_whales_and_deltas_return_real_db_rows(client):
    r = client.get("/api/v1/markets/latest")
    assert r.status_code == 200, r.text
    mkts = r.json()["markets"]
    assert "BTC" in mkts and mkts["BTC"]["mark_price"] > 0

    r_hist = client.get("/api/v1/markets/BTC/history?limit=10")
    assert r_hist.status_code == 200, r_hist.text
    assert len(r_hist.json()["history"]) >= 2

    r_ob = client.get("/api/v1/markets/BTC/orderbook")
    assert r_ob.status_code == 200, r_ob.text
    ob_body = r_ob.json()
    assert ob_body["available"] is True
    assert ob_body["orderbook"]["best_bid"] > 0

    r_whales = client.get("/api/v1/whales/latest")
    assert r_whales.status_code == 200, r_whales.text
    whales = r_whales.json()["whales"]
    assert len(whales) >= 1
    assert whales[0]["underwater_long_pct"] == 100.0
    assert whales[0]["signal_quality"] == "underwater_bagholders"

    r_deltas = client.get("/api/v1/whales/deltas")
    assert r_deltas.status_code == 200, r_deltas.text
    assert len(r_deltas.json()["deltas"]) >= 1


def test_copilot_prepare_drift_confirm_opens_position_and_close_anti_idor(client):
    _login(client, A)
    headers = _csrf(client)
    # Ensure clean account state
    client.post("/api/v1/portfolio/reset", headers=headers)

    r = client.post(
        "/api/v1/copilot/prepare",
        json={"symbol": "SOL", "side": "LONG", "leverage": 3.0},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    ticket = r.json()
    assert ticket["paper_only"] is True
    assert ticket["live_execution_blocked"] is True
    assert ticket["ticket_id"].startswith("TKT-")
    assert ticket["prepared_mark_price"] > 0

    # Price drift > 30 bps must be blocked (409)
    r_drift = client.post(
        "/api/v1/copilot/confirm",
        json={
            "ticket_id": ticket["ticket_id"],
            "confirm_token": ticket["confirm_token"],
            "current_mark_price": ticket["prepared_mark_price"] * 1.02,
        },
        headers=headers,
    )
    assert r_drift.status_code == 409, r_drift.text
    assert "PRICE_DRIFT_EXCEEDED" in r_drift.text

    # Confirm within drift opens a REAL paper position in DB
    r_conf = client.post(
        "/api/v1/copilot/confirm",
        json={"ticket_id": ticket["ticket_id"], "confirm_token": ticket["confirm_token"]},
        headers=headers,
    )
    assert r_conf.status_code == 200, r_conf.text
    conf_body = r_conf.json()
    assert conf_body["status"] == "confirmed_paper"
    pos_id = conf_body["position_id"]
    assert isinstance(pos_id, int)

    port_after_open = client.get("/api/v1/portfolio", headers=headers).json()
    assert len(port_after_open["positions"]) == 1
    assert port_after_open["cash_balance"] < port_after_open["initial_equity"]

    # User B must NOT be able to close User A's position (anti-IDOR)
    _login(client, B)
    r_idor = client.post(f"/api/v1/portfolio/positions/{pos_id}/close", headers=_csrf(client))
    assert r_idor.status_code == 404, r_idor.text

    # User A closes position -> ClosedTrade recorded & position removed
    _login(client, A)
    headers = _csrf(client)
    r_close = client.post(f"/api/v1/portfolio/positions/{pos_id}/close", headers=headers)
    assert r_close.status_code == 200, r_close.text
    assert r_close.json()["status"] == "closed_paper"

    port_after_close = client.get("/api/v1/portfolio", headers=headers).json()
    assert len(port_after_close["positions"]) == 0
    assert len(port_after_close["recent_trades"]) >= 1

    # Wrong token on pending ticket -> 404; cancel -> 200
    r3 = client.post(
        "/api/v1/copilot/prepare",
        json={"symbol": "BTC", "side": "SHORT"},
        headers=headers,
    )
    assert r3.status_code == 200, r3.text
    t2 = r3.json()
    r2b = client.post(
        "/api/v1/copilot/confirm",
        json={"ticket_id": t2["ticket_id"], "confirm_token": "wrongtoken"},
        headers=headers,
    )
    assert r2b.status_code == 404, r2b.text
    r4 = client.post(
        "/api/v1/copilot/cancel",
        json={"ticket_id": t2["ticket_id"], "confirm_token": t2["confirm_token"]},
        headers=headers,
    )
    assert r4.status_code == 200, r4.text


def test_kill_switch_persists_and_blocks_copilot_prepare(client):
    _login(client, A)
    headers = _csrf(client)
    r_ks = client.post("/api/v1/portfolio/kill-switch", json={"active": True}, headers=headers)
    assert r_ks.status_code == 200, r_ks.text
    assert r_ks.json()["kill_switch_active"] is True

    r_prep = client.post(
        "/api/v1/copilot/prepare",
        json={"symbol": "BTC", "side": "LONG"},
        headers=headers,
    )
    assert r_prep.status_code == 400, r_prep.text

    # Reset clears kill-switch
    client.post("/api/v1/portfolio/reset", headers=headers)


def test_desk_debate_requires_real_snapshot_and_returns_verdict(client):
    _login(client, A)
    headers = _csrf(client)
    # Unseeded symbol MUST return 503 (zero fabricated prices!)
    r_missing = client.post(
        "/api/v1/desk/debate",
        json={"symbol": "DOGE", "mode": "deterministic", "leverage": 3.0},
        headers=headers,
    )
    assert r_missing.status_code == 503, r_missing.text

    # BYOK mode with no stored key MUST return 400
    r_byok_missing = client.post(
        "/api/v1/desk/debate",
        json={"symbol": "BTC", "mode": "byok", "provider": "openai"},
        headers=headers,
    )
    assert r_byok_missing.status_code == 400, r_byok_missing.text

    # Seeded symbol succeeds cleanly with structured Analyst + Skeptic + RiskGate
    r = client.post(
        "/api/v1/desk/debate",
        json={"symbol": "BTC", "mode": "deterministic", "leverage": 3.0},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["paper_only"] is True
    assert body["live_execution_blocked"] is True
    assert body["analysis_mode"] == "deterministic_fallback"
    assert body["provider_used"] == "deterministic"
    assert body["mark_price"] > 0
    assert "verdict" in body
    assert "analyst" in body and "skeptic" in body
    assert "decision" in body


def test_ws_live_connect_ping_pong_disconnect(client):
    with client.websocket_connect("/api/v1/ws/live") as ws:
        ws.send_text("ping")
        reply = ws.receive_json()
        assert reply["type"] == "pong"
        assert reply["paper_trading_only"] is True


def test_research_reports_honest_negative_oos_and_real_checks(client):
    _login(client, A)
    r = client.get("/api/v1/research/reports", headers=_csrf(client))
    assert r.status_code == 200, r.text
    body = r.json()
    gate = body["graduation_gate"]
    assert gate["live_execution_unlocked"] is False
    assert gate["passed"] < gate["total"]
    checks_by_name = {c["name"]: c for c in gate["checks"]}
    assert checks_by_name["oos_positive_expectancy"]["passed"] is False
    assert checks_by_name["oos_profit_factor"]["passed"] is False
    assert checks_by_name["oos_sample_size"]["passed"] is True


def test_research_reports_includes_m10_suite_and_diagnostics(client):
    _login(client, A)
    r = client.get("/api/v1/research/reports", headers=_csrf(client))
    assert r.status_code == 200, r.text
    suite = r.json()["m10_suite"]
    assert suite["schema_version"] == "m10_research_suite_v1"
    assert suite["paper_only"] is True
    assert suite["no_auto_promotion"] is True
    assert suite["worker_activation_allowed"] is False
    assert suite["budget_approved_usd"] == 0.0
    assert suite["min_sample_trades"] == 20

    windows = {w["window_id"]: w for w in suite["windows"]}
    assert set(windows) == {"recent_90d", "prior_90d"}

    recent = windows["recent_90d"]
    assert recent["dataset_id"] == "m10ds-db5d1102dc11"
    recent_profiles = {p["profile"]: p for p in recent["profiles"]}
    assert recent_profiles["structural_trend_v2"]["oos_return_pct"] == -1.8827
    assert sum(1 for h in recent["hypotheses"]["hypotheses"] if h["gate_passed"]) == 0
    recent_btc_diag = next(
        c for c in recent["diagnostics"]["cases"] if c["portfolio"] == "BTC" and c["profile"] == "regime_filtered"
    )
    assert recent_btc_diag["losses"] == 7
    assert recent_btc_diag["negative_price_losses"] == 6
    assert recent_btc_diag["execution_flips"] == 1
    assert recent_btc_diag["funding_flips"] == 0
    assert len(recent_btc_diag["trades"]) == 9

    prior = windows["prior_90d"]
    assert prior["dataset_id"] == "m10ds-cb6a44205ebe"
    prior_profiles = {p["profile"]: p for p in prior["profiles"]}
    assert prior_profiles["structural_trend_v2"]["oos_return_pct"] == 2.6507
    assert sum(1 for h in prior["hypotheses"]["hypotheses"] if h["gate_passed"]) == 0
    prior_btc_diag = next(
        c for c in prior["diagnostics"]["cases"] if c["portfolio"] == "BTC" and c["profile"] == "regime_filtered"
    )
    assert prior_btc_diag["losses"] == 3
    assert prior_btc_diag["negative_price_losses"] == 3
    assert prior_btc_diag["execution_flips"] == 0
    assert len(prior_btc_diag["trades"]) == 4


def test_m10_suite_graceful_fallback_when_reports_missing(monkeypatch, tmp_path):
    from custom.api.services import reports as reports_service

    monkeypatch.setattr(reports_service, "_REPORTS_DIR", tmp_path)
    assert reports_service._load_m10_suite_summary() is None


def test_desk_signals_radar_returns_deterministic_actions_without_auth(client):
    r1 = client.get("/api/v1/desk/signals?symbols=BTC&strategy_profile=regime_filtered")
    assert r1.status_code == 200, r1.text
    body = r1.json()
    assert body["paper_only"] is True
    assert body["live_execution_blocked"] is True
    assert body["no_auto_promotion"] is True
    assert body["cached"] is False
    assert body["strategy_profile"] == "regime_filtered"
    assert len(body["signals"]) == 1
    assert body["active_count"] + body["hold_count"] == 1

    sig = body["signals"][0]
    assert sig["symbol"] == "BTC"
    assert sig["action"] in {"LONG", "SHORT", "HOLD"}
    assert sig["reason_id"]
    if sig["action"] == "HOLD":
        assert sig["entry_price"] is None
        assert sig["stop_loss"] is None
        assert sig["take_profit"] is None
    else:
        assert sig["entry_price"] > 0
        assert sig["stop_loss"] > 0
        assert sig["take_profit"] > 0

    r2 = client.get("/api/v1/desk/signals?symbols=BTC&strategy_profile=regime_filtered")
    assert r2.status_code == 200, r2.text
    assert r2.json()["cached"] is True


def test_desk_signals_rejects_invalid_strategy_profile(client):
    r = client.get("/api/v1/desk/signals?strategy_profile=unknown_profile")
    assert r.status_code == 400, r.text


def test_backtest_job_user_isolation(client, monkeypatch):
    monkeypatch.setattr(
        "custom.api.routers.research.run_walk_forward",
        lambda symbol, profile, days: {"symbol": symbol, "strategy_profile": profile, "days": days},
    )
    _login(client, A)
    headers_a = _csrf(client)
    r = client.post("/api/v1/backtests", headers=headers_a)
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    r = client.get(f"/api/v1/backtests/{job_id}", headers=headers_a)
    assert r.status_code == 200
    assert r.json()["result"] == {"symbol": "BTC", "strategy_profile": "regime_filtered", "days": 7}
    r_list_a = client.get("/api/v1/backtests?limit=5", headers=headers_a)
    assert r_list_a.status_code == 200
    assert any(item["job_id"] == job_id for item in r_list_a.json()["jobs"])
    _login(client, B)
    r_list_b = client.get("/api/v1/backtests?limit=5", headers=_csrf(client))
    assert r_list_b.status_code == 200
    assert r_list_b.json()["jobs"] == []
    r = client.get(f"/api/v1/backtests/{job_id}", headers=_csrf(client))
    assert r.status_code == 403, r.text


def test_markets_overview_and_candles_with_cache(client, monkeypatch):
    r_ov = client.get("/api/v1/markets/overview")
    assert r_ov.status_code == 200, r_ov.text
    ov = r_ov.json()
    assert "BTC" in ov["markets"]
    assert ov["markets"]["BTC"]["orderbook"]["best_bid"] > 0
    assert ov["whale_totals"]["tracked_wallets"] >= 1
    assert 0 <= ov["pulse"]["trend_score"] <= 100

    # Invalid interval returns 400
    r_bad = client.get("/api/v1/markets/BTC/candles?interval=3m")
    assert r_bad.status_code == 400

    # Mock Hyperliquid fetch_candles offline to test EMA-20/50 & TTL caching
    from custom.api.routers import markets
    from custom.data import hyperliquid
    markets._candle_cache.clear()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    calls = {"n": 0}

    def _fake_fetch(symbol, timeframe, lookback_candles=100, **kwargs):
        calls["n"] += 1
        return [
            Candle(
                timestamp_ms=now_ms - (59 - i) * 3_600_000,
                open=90_000.0 + i * 50.0,
                high=90_000.0 + i * 50.0 + 120.0,
                low=90_000.0 + i * 50.0 - 90.0,
                close=90_000.0 + i * 50.0 + 30.0,
                volume=500.0,
            )
            for i in range(60)
        ]

    monkeypatch.setattr(hyperliquid, "fetch_candles", _fake_fetch)
    r1 = client.get("/api/v1/markets/BTC/candles?interval=1h&limit=60")
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["cached"] is False
    assert len(b1["candles"]) == 60
    assert b1["candles"][-1]["ema_20"] is not None
    assert b1["candles"][-1]["ema_50"] is not None
    assert b1["indicators"]["regime"] in ("trending", "ranging", "volatile_chop", "unknown")

    r2 = client.get("/api/v1/markets/BTC/candles?interval=1h&limit=60")
    assert r2.status_code == 200
    assert r2.json()["cached"] is True
    assert calls["n"] == 1


def test_candle_history_pages_are_exclusive_and_cached_separately(client, monkeypatch):
    from custom.api.routers import markets
    from custom.data import hyperliquid

    monkeypatch.setattr(markets, "_candle_cache", {})
    monkeypatch.setattr(markets, "_CANDLE_CACHE_MAX_PAGES", 2)
    first = (int(datetime.now(timezone.utc).timestamp()) // 60 - 44) * 60
    rows = [
        {"t": (first + n * 60) * 1000, "o": 101, "h": 102, "l": 98, "c": 100, "v": 50}
        for n in range(45)
    ]
    ends = []

    def snapshot(body, **kwargs):
        req = body["req"]
        ends.append(req["endTime"])
        # The provider can include the boundary or return only fully
        # closed bars. Subtracting 1 ms upstream would skip the previous bar.
        end = req["endTime"]
        if len(ends) == 3:
            end = (end // 60_000 - 1) * 60_000
        page = [row for row in rows if req["startTime"] <= row["t"] <= end]
        return list(reversed(page + page[-1:]))

    monkeypatch.setattr(hyperliquid, "post_info", snapshot)
    url = "/api/v1/markets/BTC/candles?interval=1m&limit=20"
    result = []
    cursor = None
    for count, more in [(20, True), (20, True), (5, False)]:
        query = url if cursor is None else f"{url}&before={cursor}"
        response = client.get(query)
        assert response.status_code == 200, response.text
        body = response.json()
        if cursor is not None:
            assert ends[-1] == cursor * 1000
        assert body["has_more"] is more
        assert len(body["candles"]) == count
        result = body["candles"] + result
        cursor = result[0]["time"]
        assert client.get(query).json()["cached"] is True
    assert len(ends) == 3
    assert len(markets._candle_cache) == 2
    assert [c["time"] for c in result] == [row["t"] // 1000 for row in rows]
    assert client.get(f"{url}&before={first}").json()["candles"] == []
    assert client.get(f"{url}&before=0").status_code == 422
    assert client.get(f"{url}&before={first * 1000}").status_code == 422


def test_candle_history_does_not_cache_provider_errors_as_exhaustion(client, monkeypatch):
    from custom.api.routers import markets
    from custom.data import hyperliquid

    monkeypatch.setattr(markets, "_candle_cache", {})
    url = "/api/v1/markets/BTC/candles?interval=1d"
    older = f"{url}&before=1700000000"
    monkeypatch.setattr(hyperliquid, "post_info", lambda *a, **kw: {"error": "unavailable"})
    assert client.get(older).status_code == 503
    monkeypatch.setattr(hyperliquid, "post_info", lambda *a, **kw: [])
    r = client.get(older)
    assert r.status_code == 200
    assert r.json()["candles"] == []
    assert r.json()["has_more"] is False
    assert client.get(url).status_code == 503


def test_rate_limiting_on_login(client):
    hit_429 = False
    for _ in range(25):
        r = client.post("/api/v1/auth/login", json={"email": A["email"], "password": "WrongPassword!"})
        if r.status_code == 429:
            hit_429 = True
            break
    assert hit_429, "Expected rate limit (429) on repeated login attempts"


__all__ = ["client"]


def test_serverless_backtests_recover_expired_slots_without_touching_other_accounts(client, monkeypatch):
    from datetime import timedelta
    from custom.api.routers import research
    from custom.storage.repos.backtests import BacktestJobRepository

    monkeypatch.setattr(research, "IS_VERCEL", True)
    old = datetime.now(timezone.utc) - timedelta(minutes=36)

    async def interrupted(*args):
        return None

    with monkeypatch.context() as patch:
        patch.setattr(research, "_run_backtest_job", interrupted)
        patch.setattr("custom.storage.repos.backtests._utc_now", lambda: old)
        other = client.post("/api/v1/backtests", headers=_login(client, B)).json()["job_id"]
        headers = _login(client, A)
        own = client.post("/api/v1/backtests", headers=headers).json()["job_id"]

    assert client.get(f"/api/v1/backtests/{own}").json()["status"] == "failed"
    assert client.get("/api/v1/backtests").json()["jobs"][0]["error"]
    assert client.get(f"/api/v1/backtests/{other}").status_code == 403
    monkeypatch.setattr(research, "run_walk_forward", lambda *args: {"ok": True})
    new = client.post("/api/v1/backtests", headers=headers).json()["job_id"]
    assert client.get(f"/api/v1/backtests/{new}").json()["status"] == "completed"

    async def verify():
        async with get_session_factory()() as session:
            repo = BacktestJobRepository(session)
            assert not await repo.mark_running(own)
            await repo.mark_completed(own, {"late": True})
            assert (await repo.get_job(own)).status == "failed"
            assert (await repo.get_job(other)).status == "queued"

    client.portal.call(verify)
    monkeypatch.setattr(research, "_run_backtest_job", interrupted)
    assert client.post("/api/v1/backtests", headers=headers).status_code == 200
    assert client.post("/api/v1/backtests", headers=headers).status_code == 429
