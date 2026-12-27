"""Multi-tenant tests for Gelombang 3:
- Per-user Watchlist CRUD & anti-IDOR isolation
- Deterministic Alert Rules, cooldown anti-spam evaluation, event ack & anti-IDOR
- Universal symbol AI Desk & 1-Click Paper Copilot via `allow_live_fetch=True`
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from custom.api.main import app
from custom.api.services import market_data
from custom.data import hyperliquid
from custom.data.hyperliquid import parse_l2_book_levels, parse_universe_screener
from custom.data.schemas import Candle


def _sample_meta_hype():
    return [
        {
            "universe": [
                {"name": "BTC", "maxLeverage": 50},
                {"name": "HYPE", "maxLeverage": 10},
            ]
        },
        [
            {
                "markPx": "45000.0",
                "oraclePx": "44990.0",
                "midPx": "45000.0",
                "prevDayPx": "44000.0",
                "funding": "0.0000125",
                "openInterest": "20000.0",
                "dayNtlVlm": "2000000000.0",
            },
            {
                "markPx": "65.0",
                "oraclePx": "64.95",
                "midPx": "65.0",
                "prevDayPx": "60.0",
                "funding": "0.00004",
                "openInterest": "5000000.0",
                "dayNtlVlm": "400000000.0",
            },
        ],
    ]


def _make_candles(base: float, n: int = 80) -> list[Candle]:
    candles: list[Candle] = []
    px = base
    for i in range(n):
        nxt = px * (1.003 if i % 2 == 0 else 0.9985)
        candles.append(
            Candle(
                timestamp_ms=1_700_000_000_000 + i * 3_600_000,
                open=px,
                high=max(px, nxt) * 1.006,
                low=min(px, nxt) * 0.994,
                close=nxt,
                volume=5000.0 + i * 25.0,
            )
        )
        px = nxt
    return candles


def _register_and_login(client: TestClient, email: str, password: str = "AsteriaG3Test123!") -> dict[str, str]:
    r_reg = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    assert r_reg.status_code in (200, 409), r_reg.text
    r_log = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert r_log.status_code == 200, r_log.text
    csrf = client.cookies.get("asteria_csrf_token", "")
    assert csrf
    return {"csrf-token": csrf}


def test_watchlist_alerts_anti_idor_and_cooldown(monkeypatch, tmp_path):
    db_file = tmp_path / "g3_alerts.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    market_data._screener_cache = None

    monkeypatch.setattr(
        hyperliquid,
        "fetch_universe_screener",
        lambda: parse_universe_screener(_sample_meta_hype()),
    )

    with TestClient(app) as client_a, TestClient(app) as client_b:
        hdr_a = _register_and_login(client_a, "g3_user_a@example.com")
        hdr_b = _register_and_login(client_b, "g3_user_b@example.com")

        # User A adds HYPE to watchlist
        r_add = client_a.post(
            "/api/v1/watchlist",
            json={"symbol": "hype", "note": "Breakout watch"},
            headers=hdr_a,
        )
        assert r_add.status_code == 200, r_add.text
        assert r_add.json()["symbol"] == "HYPE"

        # User A sees live quote enriched on watchlist
        r_list_a = client_a.get("/api/v1/watchlist")
        assert r_list_a.status_code == 200
        assert r_list_a.json()["count"] == 1
        assert r_list_a.json()["items"][0]["mark_price"] == 65.0

        # User B does NOT see User A's watchlist and cannot delete it
        r_list_b = client_b.get("/api/v1/watchlist")
        assert r_list_b.json()["count"] == 0
        r_del_b = client_b.delete("/api/v1/watchlist/HYPE", headers=hdr_b)
        assert r_del_b.status_code == 404

        # User A creates alert rule (HYPE PRICE_ABOVE 60 -> matches mark 65.0!)
        r_rule = client_a.post(
            "/api/v1/alerts/rules",
            json={
                "symbol": "HYPE",
                "condition": "PRICE_ABOVE",
                "threshold": 60.0,
                "cooldown_seconds": 300,
                "note": "Above 60",
            },
            headers=hdr_a,
        )
        assert r_rule.status_code == 200, r_rule.text
        rule_id = r_rule.json()["id"]

        # Anti-IDOR: User B cannot toggle or delete User A's rule
        assert (
            client_b.patch(
                f"/api/v1/alerts/rules/{rule_id}",
                json={"is_active": False},
                headers=hdr_b,
            ).status_code
            == 404
        )
        assert client_b.delete(f"/api/v1/alerts/rules/{rule_id}", headers=hdr_b).status_code == 404

        # Evaluate triggers once
        r_ev1 = client_a.post("/api/v1/alerts/evaluate", headers=hdr_a)
        assert r_ev1.status_code == 200, r_ev1.text
        body_ev1 = r_ev1.json()
        assert body_ev1["triggered_count"] == 1
        assert body_ev1["unread_count"] == 1
        assert body_ev1["new_events"][0]["symbol"] == "HYPE"

        # Second evaluate within cooldown produces 0 duplicate events
        r_ev2 = client_a.post("/api/v1/alerts/evaluate", headers=hdr_a)
        assert r_ev2.status_code == 200
        assert r_ev2.json()["triggered_count"] == 0
        assert r_ev2.json()["unread_count"] == 1

        # Ack resets unread_count to 0
        r_ack = client_a.post("/api/v1/alerts/events/ack", headers=hdr_a)
        assert r_ack.status_code == 200
        assert r_ack.json()["unread_count"] == 0
        assert client_a.get("/api/v1/alerts/events").json()["unread_count"] == 0

        # Toggle & delete by owner A succeeds
        assert (
            client_a.patch(
                f"/api/v1/alerts/rules/{rule_id}",
                json={"is_active": False},
                headers=hdr_a,
            ).json()["is_active"]
            is False
        )
        assert client_a.delete(f"/api/v1/alerts/rules/{rule_id}", headers=hdr_a).status_code == 200
        assert client_a.delete("/api/v1/watchlist/HYPE", headers=hdr_a).status_code == 200


def test_universal_symbol_ai_desk_and_paper_copilot_on_demand(monkeypatch, tmp_path):
    db_file = tmp_path / "g3_universal.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    market_data._screener_cache = None
    market_data._ondemand_market_cache.clear()

    monkeypatch.setattr(
        hyperliquid,
        "fetch_universe_screener",
        lambda: parse_universe_screener(_sample_meta_hype()),
    )
    monkeypatch.setattr(
        hyperliquid,
        "fetch_l2_book_levels",
        lambda sym, top_n=10: parse_l2_book_levels(
            {
                "levels": [
                    [{"px": "64.98", "sz": "500.0"}, {"px": "64.95", "sz": "800.0"}],
                    [{"px": "65.02", "sz": "450.0"}, {"px": "65.05", "sz": "700.0"}],
                ]
            },
            top_n=top_n,
        ),
    )
    monkeypatch.setattr(
        hyperliquid,
        "fetch_candles",
        lambda sym, tf, lookback_candles=100: _make_candles(65.0, n=80),
    )

    with TestClient(app) as client:
        hdr = _register_and_login(client, "g3_hype_trader@example.com")

        # Without allow_live_fetch -> still strictly 503 for unseeded HYPE
        r_strict = client.post(
            "/api/v1/desk/debate",
            json={"symbol": "HYPE", "mode": "deterministic"},
            headers=hdr,
        )
        assert r_strict.status_code == 503

        # With allow_live_fetch=True -> builds real live HYPE snapshot and runs AI Desk debate!
        r_debate = client.post(
            "/api/v1/desk/debate",
            json={"symbol": "HYPE", "mode": "deterministic", "allow_live_fetch": True},
            headers=hdr,
        )
        assert r_debate.status_code == 200, r_debate.text
        d_body = r_debate.json()
        assert d_body["symbol"] == "HYPE"
        assert d_body["mark_price"] == 65.0
        assert d_body["paper_only"] is True
        assert d_body["live_execution_blocked"] is True

        # Prepare -> Confirm -> Close Paper Copilot ticket on HYPE
        r_prep = client.post(
            "/api/v1/copilot/prepare",
            json={"symbol": "HYPE", "side": "LONG", "leverage": 3.0, "allow_live_fetch": True},
            headers=hdr,
        )
        assert r_prep.status_code == 200, r_prep.text
        tkt = r_prep.json()
        assert tkt["symbol"] == "HYPE"
        assert tkt["prepared_mark_price"] == 65.0
        assert tkt["paper_only"] is True

        r_conf = client.post(
            "/api/v1/copilot/confirm",
            json={"ticket_id": tkt["ticket_id"], "confirm_token": tkt["confirm_token"]},
            headers=hdr,
        )
        assert r_conf.status_code == 200, r_conf.text
        pos_id = r_conf.json()["position_id"]

        r_close = client.post(f"/api/v1/portfolio/positions/{pos_id}/close", headers=hdr)
        assert r_close.status_code == 200, r_close.text
        assert r_close.json()["symbol"] == "HYPE"
        assert r_close.json()["status"] == "closed_paper"
