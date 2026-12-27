"""Offline checks for automatic alerts and real web strategy execution."""

import asyncio

from fastapi.testclient import TestClient

from custom.api import main, research_jobs
from custom.api.security import rate_limiter
from custom.api.services import market_data
from custom.data import hyperliquid
from custom.storage.db import get_session_factory
from custom.tests.test_gelombang3 import _register_and_login
from custom.tests.test_walk_forward_ranging import _build_multi_regime_dataset
from custom.workers import market_alerts


def test_background_alerts_respect_owner_and_manual_cooldown(tmp_path, monkeypatch):
    rate_limiter.reset()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'alerts.db'}")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    quotes = [{"symbol": "HYPE", "change_24h_pct": 6.0}]
    monkeypatch.setattr(market_alerts, "fetch_universe_screener", lambda: quotes)
    monkeypatch.setattr(hyperliquid, "fetch_universe_screener", lambda: quotes)
    monkeypatch.setattr(market_data, "_screener_cache", None)
    with TestClient(main.app) as client:
        headers = _register_and_login(client, "worker-test@example.com")
        for symbol, cond in (("BTC", "PRICE_ABOVE"), ("HYPE", "CHANGE_24H_ABOVE")):
            res = client.post("/api/v1/alerts/rules", headers=headers, json={
                "symbol": symbol, "condition": cond, "threshold": 5, "cooldown_seconds": 60,
            })
            assert res.status_code == 200, res.text
        marks = {"BTC": {"symbol": "BTC", "mark_price": 10, "funding_rate_hourly": 0.0}}
        for expected in [2, 0]:
            assert asyncio.run(market_alerts.evaluate_active_alerts(get_session_factory(), marks)) == expected
        assert client.post("/api/v1/alerts/evaluate", headers=headers).json()["triggered_count"] == 0
        assert client.get("/api/v1/alerts/events").json()["unread_count"] == 2
        _register_and_login(client, "worker-other@example.com")
        assert client.get("/api/v1/alerts/events").json()["unread_count"] == 0


def test_web_backtest_executes_strategy_and_returns_holdout(monkeypatch):
    def history(**kwargs):
        assert kwargs["timeframes"] == ("1h", "4h")
        assert kwargs["days"] == 7
        return _build_multi_regime_dataset(symbols=("BTC",), n_1h_bars=168)

    monkeypatch.setattr(research_jobs, "fetch_backtest_dataset", history)
    result = research_jobs.run_walk_forward("BTC", "baseline_legacy", 7)
    assert result["strategy_profile"] == "baseline_legacy"
    assert 0 < result["out_of_sample"]["bars_evaluated"] < result["overall"]["bars_evaluated"]
    assert "net_return_pct" in result["out_of_sample"]
    assert result["paper_trading_only"]
