"""No market connection, no real user and no queue credentials."""

import json
import secrets
import time

import httpx
import pytest

from custom.api import m12_preview as api
from custom.api.security import hash_password, rate_limiter
from custom.data.schemas import Candle
from custom.engine.m12_paper import replay
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.repositories import BYOKRepository, UserRepository
from custom.workers import m12_forward as runner


def tick(slot, kind="hour", previous=None):
    if kind != "hour":
        return {"kind": kind, "slot": slot, "at": slot, "price": 100.0, "range": [99.9, 100.1]}
    return {
        "at": slot + 23,
        "slot": slot,
        "kind": "hour",
        "price": 100,
        "funding": 0.00001,
        "regime": "trending",
        "trend1": "bullish",
        "trend4": "bullish",
        "features": {"direction": "LONG"},
        "proposal": {
            "symbol": "BTC",
            "side": "LONG",
            "entry_price": 100.0,
            "stop_loss": 98,
            "take_profit": 106,
            "atr_value": 1,
            "requested_leverage": 3,
        },
        "review": "CHECK",
    }


@pytest.mark.parametrize("vote,entered", [("ALLOW", 1), ("VETO", 0), ("ERROR", 0)])
def test_book_uses_same_stops_and_costs(vote, entered):
    bar = {**tick(3600), "review": vote}
    result = replay([bar])
    assert result["control"]["open"] == 1
    assert result["gemini"]["open"] == entered
    assert result["gemini"]["win_rate"] is None
    monitor = {**tick(3900, "monitor"), "range": [95, 110]}
    closed = replay([bar, monitor])
    assert closed["control"]["exits"][0]["reason"] == "STOP_LOSS"
    assert closed["control"]["win_rate"] == 0
    assert closed["gemini"]["closed"] == entered
    if entered:
        assert closed["control"] == closed["gemini"]
    else:
        assert closed["gemini"]["equity"] == 10000


def test_gate_ineligible_and_replay():
    entry = tick(3600)
    entry["review"] = "ALLOW"
    assert replay([entry, tick(7200)])["journal"][-1]["eligible"] is False
    with pytest.raises(ValueError):
        replay([entry, entry])
    entry["proposal"]["stop_loss"] = 101
    assert replay([entry])["control"]["open"] == 0
    assert replay([entry])["journal"][0]["eligible"] is False


def test_no_future_wick_or_pre_entry_range(monkeypatch):
    bars = [
        Candle(
            timestamp_ms=i * 60000,
            open=100,
            high=110 if i == 2 else 150,
            low=90 if i == 2 else 50,
            close=100,
            volume=1,
        )
        for i in (1, 2, 3)
    ]
    monkeypatch.setattr(runner.market, "fetch_candles", lambda *a, **kw: bars)
    assert runner.market.interval(None, 85, 180, True) == (90, 110, 100)
    bars.pop(1)
    with pytest.raises(ValueError):
        runner.market.interval(None, 85, 180, True)


@pytest.mark.parametrize(
    "case",
    [
        "finish",
        "veto",
        "stop",
        "revoked",
        "timeout",
        "hold",
        "revoke_session",
        "late",
        "failed_publish",
        "busy",
        "cap",
    ],
)
async def test_authenticated_one_run(tmp_path, monkeypatch, case):
    await dispose_engine()
    rate_limiter.reset()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/lab.db")
    monkeypatch.setenv("API_JWT_SECRET", secrets.token_hex())
    monkeypatch.setenv("ASTERIA_MASTER_KEY", "configured")
    monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("VERCEL_DEPLOYMENT_ID", "test")
    await create_all()
    factory = get_session_factory()
    secret = secrets.token_urlsafe()
    password = secrets.token_urlsafe()
    async with factory.begin() as session:
        users = UserRepository(session)
        owner = await users.create_user("owner@example.invalid", hash_password(password))
        await users.create_user("other@example.invalid", hash_password(password))
        await BYOKRepository(session, api.SESSION_ENCRYPTION).store_credential(owner.id, "gemini", secret)
    queued = []
    calls = []
    now = int(time.time()) // 3600 * 3600 + 360
    monkeypatch.setattr(runner, "clock", lambda: now)

    def observe(slot, kind, prior):
        result = tick(slot, kind, prior)
        if case == "cap" and prior and kind == "monitor":
            result["range"] = [99.9, 107.0]
        if case == "hold":
            result["proposal"]["side"] = "PASS"
        return result

    async def schedule(ref, slots):
        if case == "failed_publish":
            raise RuntimeError("test")
        queued.extend((ref, s) for s in slots)

    async def vote(key, features):
        assert key == secret and features == {"direction": "LONG"}
        calls.append(features)
        if case == "timeout":
            raise TimeoutError
        if case == "busy":
            async with factory() as second:
                await runner.handle(second, *queued[1])
        return {
            "answer": {"analyst": "support", "skeptic": "weak" if case == "veto" else "clear"},
            "input_tokens": 25,
            "output_tokens": 15,
        }

    monkeypatch.setattr(runner, "schedule", schedule)
    monkeypatch.setattr(runner.market, "observation", observe)
    monkeypatch.setattr(runner.market, "latest_mark", lambda: 100.0)
    monkeypatch.setattr(runner.lab, "vote", vote)
    origin = "https://trial"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=api.app), base_url=origin, headers={"origin": origin}
    ) as client:
        assert (await client.get("/healthz")).status_code == 503
        monkeypatch.setenv("VERCEL_ENV", "preview")
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/api/m12/status")).status_code == 401
        assert (await client.get("/api/v1/automation/status")).status_code == 404

        async def login(who):
            resp = await client.post(
                "/api/v1/auth/login", json={"email": who + "@example.invalid", "password": password}
            )
            assert resp.status_code == 200
            return {"csrf-token": client.cookies["asteria_csrf_token"]}

        async def status():
            r = await client.get("/api/m12/status")
            assert r.status_code == 200 and secret not in r.text and "credential" not in r.text
            return r.json()

        headers = await login("owner")
        assert (await client.post("/api/m12/start")).status_code == 403
        assert (
            await client.post("/api/m12/start", headers={**headers, "origin": "https://other"})
        ).status_code == 403
        res = await client.post("/api/m12/start", headers=headers)
        if case == "failed_publish":
            assert res.status_code == 503 and (await status())["state"] == "ready"
        else:
            assert res.status_code == 200 and res.json()["state"] == "running"
            assert (await client.post("/api/m12/start", headers=headers)).json() == res.json()
            assert len(queued) == 26
            assert queued[-1][1] == now + 86400

            async def deliver(i):
                async with factory() as session:
                    await runner.handle(session, *queued[i])

            await deliver(0)
            assert (await status())["probe"]["price"] == 100
            await deliver(1)
            assert not calls
            if case == "stop":
                stopped = await client.post("/api/m12/stop", headers=headers)
                assert stopped.json()["state"] == "stopped"
            if case == "revoked":
                async with factory.begin() as session:
                    await BYOKRepository(session, api.SESSION_ENCRYPTION).revoke_credential(
                        owner.id, "gemini"
                    )
            if case == "revoke_session":
                async with factory.begin() as session:
                    await UserRepository(session).revoke_all_refresh_sessions(owner.id)
            now = queued[1][1] + (200 if case == "late" else 25)
            await deliver(1)
            await deliver(1)
            state = await status()
            if case in ("stop", "revoked", "revoke_session", "hold", "late"):
                assert not calls and not state["calls"]
                if case == "late":
                    assert len(state["missed"]) == 1
                elif case == "hold":
                    assert state["summary"]["journal"][0]["control"] == "HOLD"
                else:
                    assert state["state"] == "stopped"
            else:
                assert len(calls) == state["calls"] == 1 and not state["pending"]
                assert state["summary"]["control"]["open"] == 1
                assert state["summary"]["gemini"]["open"] == int(case not in ("timeout", "veto"))
                assert len(queued) == 37
                if case == "cap":
                    for i in range(1, 25):
                        now = queued[i][1] + 25
                        await deliver(i)
                        await deliver(i)
                        now = queued[i][1] + 321
                        async with factory() as session:
                            await runner.handle(session, queued[i][0], queued[i][1] + 300)
                    now = queued[25][1] + 21
                    await deliver(25)
                    done = await status()
                    assert len(calls) == done["calls"] == 24
                    assert done["summary"]["control"]["wins"] == 24
                    assert done["summary"]["gemini"]["win_rate"] == 100
                if case == "finish":
                    now = queued[26][1] + 20
                    await deliver(26)
                    for i in range(2, 26):
                        now = queued[i][1] + 25
                        await deliver(i)
                    done = await status()
                    assert done["state"] == "finished" and done["missed"] == []
                    assert done["summary"]["control"]["closed"] == 1
                    assert done["summary"]["control"] == done["summary"]["gemini"]
                    assert len(done["summary"]["journal"]) == 24 and len(calls) == 1
                    assert secret not in json.dumps(done)
            other = await login("other")
            assert (await status()) == {"state": "no_key"}
            assert (await client.post("/api/m12/stop", headers=other)).status_code == 404
    await dispose_engine()
    rate_limiter.reset()


@pytest.mark.parametrize("outcome", ["logout", "finish"])
async def test_mission_control_refresh_follows_only_authorizing_session(tmp_path, monkeypatch, outcome):
    """Main API, cookies and durable daemon schedule with a stubbed market and provider."""
    from custom.workers.m12_dispatch import dispatch
    from custom.api.main import app
    from custom.storage.repos import m12 as store

    await dispose_engine()
    rate_limiter.reset()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/mission.db")
    for name in ("VERCEL_DEPLOYMENT_ID", "ASTERIA_MASTER_KEY", "API_JWT_SECRET"):
        monkeypatch.setenv(name, "configured")
    monkeypatch.setenv("VERCEL_ENV", "production")
    await create_all()
    factory = get_session_factory()
    password = secrets.token_urlsafe()
    async with factory.begin() as session:
        owner = await UserRepository(session).create_user("lab@example.invalid", hash_password(password))
        await BYOKRepository(session, api.SESSION_ENCRYPTION).store_credential(
            owner.id, "gemini", secrets.token_urlsafe()
        )
    now = int(time.time()) // 3600 * 3600 + 360
    monkeypatch.setattr(runner, "clock", lambda: now)
    calls = []
    schedule = []

    async def vote(key, features):
        calls.append(features)
        return {
            "answer": {"analyst": "support", "skeptic": "clear"},
            "input_tokens": 25,
            "output_tokens": 15,
        }

    monkeypatch.setattr(runner.market, "observation", tick)
    monkeypatch.setattr(runner.market, "latest_mark", lambda: 100.0)
    monkeypatch.setattr(runner.lab, "vote", vote)

    async def enqueue(run_id, slots):
        schedule.extend((run_id, s) for s in slots)

    monkeypatch.setattr(runner, "schedule", enqueue)
    transport = httpx.ASGITransport(app=app)
    path = "/api/v1/m12"
    async with httpx.AsyncClient(transport=transport, base_url="https://demo") as client:
        assert (await client.get(path + "/status")).status_code == 401
        assert (await client.get("/api/m12/status")).status_code == 404
        login = await client.post("/api/v1/auth/login", json={"email": owner.email, "password": password})
        assert login.status_code == 200
        headers = {"csrf-token": client.cookies["asteria_csrf_token"], "x-asteria-account": str(owner.id)}
        assert (await client.get(path + "/status")).json() == {"state": "ready"}
        assert (
            await client.post(path + "/start", headers={**headers, "x-asteria-account": "23456"})
        ).status_code == 409
        assert (
            await client.post(path + "/start", headers={**headers, "sec-fetch-site": "cross-site"})
        ).status_code == 403
        assert not schedule
        assert (await client.post(path + "/start", headers=headers)).json()["state"] == "running"
        async with factory() as session:
            run = await store.for_owner(session, owner.id)
            original = run.detail_json["session"]
        assert (await client.post("/api/v1/auth/refresh")).status_code == 200
        async with factory() as session:
            run = await store.for_owner(session, owner.id)
            assert run.detail_json["session"] != original
            assert await store.active_owner(session, run, runner.utc(runner.clock()))
        assert not schedule
        # A new process only has the persisted header. Production does not use the preview queue.
        monkeypatch.setenv("ASTERIA_M12_DAEMON", "1")
        monkeypatch.delenv("VERCEL_DEPLOYMENT_ID")
        monkeypatch.delenv("VERCEL_ENV")
        await dispatch(factory)
        result = (await client.get(path + "/status")).json()
        assert result["probe"]["price"] == 100 and not calls
        if outcome == "logout":
            assert (
                await client.post(
                    "/api/v1/auth/logout", headers={"csrf-token": client.cookies["asteria_csrf_token"]}
                )
            ).status_code == 200
            now = result["next"] + 30
            await dispatch(factory)
            async with factory() as session:
                stopped = await store.for_owner(session, owner.id)
                assert stopped.detail_json["state"] == "stopped"
                assert stopped.detail_json["calls"] == 0
        else:
            now = result["next"] + 19
            await dispatch(factory)
            assert not calls
            for hour in range(24):
                now = result["next"] + hour * 3600 + 30
                await dispatch(factory)
                await dispatch(factory)
                now += 300
                await dispatch(factory)
            assert len(calls) == 1 and not schedule
            now = result["end"] + 30
            await dispatch(factory)
            await dispatch(factory)
            done = (await client.get(path + "/status")).json()
            assert done["state"] == "finished" and done["missed"] == []
            assert len(done["summary"]["journal"]) == 24
            assert done["summary"]["gemini"]["closed"] == 1
            assert done["summary"]["control"] == done["summary"]["gemini"]
            assert done["calls"] == 1
    await dispose_engine()
    rate_limiter.reset()
