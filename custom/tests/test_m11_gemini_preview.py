"""Exercise Preview with a temporary database, dummy credentials and no Google access."""

import json
import secrets
from datetime import datetime, timezone, timedelta
import httpx
import pytest
from sqlalchemy import update

from custom.api import m11_preview as preview
from custom.api.security import hash_password
from custom.research import m11_gemini as lab
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.models import AuditLog
from custom.storage.repositories import UserRepository, BYOKRepository


@pytest.mark.parametrize("bad", ["tool", "empty", "mixed", "truncated", "quota", "wrongmodel", "ok"])
async def test_public_api_mock(bad):
    key = secrets.token_urlsafe()

    def handler(req):
        assert str(req.url) == lab.URL
        assert req.headers["x-goog-api-key"] == key
        assert key not in req.content.decode()
        assert json.loads(req.content)["contents"][0]["parts"][0]["text"] == '{"direction":"LONG"}'
        if bad == "quota":
            return httpx.Response(429, json={"error": key})
        item = {"text": '{"analyst":"support","skeptic":"clear"}'}
        if bad == "tool":
            item["functionCall"] = {}
        if bad == "empty":
            item["text"] = ""
        if bad == "mixed":
            item["text"] = '{"skeptic":"clear","analyst":"support","analyst":"mixed"}'
        return httpx.Response(
            200,
            json={
                "usageMetadata": {"promptTokenCount": 350, "totalTokenCount": 385},
                "modelVersion": "other" if bad == "wrongmodel" else lab.MODEL,
                "candidates": [
                    {
                        "finishReason": "STOP" if bad != "truncated" else "MAX_TOKENS",
                        "content": {"parts": [{"thought": True, "text": "ignored"}, item]},
                    }
                ],
            },
        )

    result = await lab.vote(key, {"direction": "LONG"}, transport=httpx.MockTransport(handler))
    assert key not in str(result)
    if bad == "ok":
        assert result["output_tokens"] == 35
        assert lab.protocol.action(result["answer"]) == "APPROVE"
    else:
        assert result == {"error": "google_429" if bad == "quota" else "invalid_response"}


def test_rate_only_for_closed_trades():
    row = dict(
        trades=0,
        wins=0,
        losses=0,
        net_usd=0,
        stress_net_usd=0,
        worst_window_dd_pct=0,
        learning={"avoided_losses": 2, "missed_winners": 1},
    )
    assert lab.score(row)["win_rate"] is None
    assert lab.score({**row, "trades": 24, "wins": 11, "losses": 13})["win_rate"] == 45.83


async def test_preview_isolated_accounts_and_durable_cap(tmp_path, monkeypatch):
    await dispose_engine()
    monkeypatch.setenv("DATABASE_URL", "sqlite+aiosqlite:///" + str(tmp_path / "mock.db"))
    monkeypatch.setenv("API_JWT_SECRET", secrets.token_hex())
    monkeypatch.setenv("ASTERIA_MASTER_KEY", "present")
    monkeypatch.setenv("VERCEL_ENV", "production")
    await create_all()
    password = secrets.token_urlsafe()
    key = secrets.token_urlsafe()
    async with get_session_factory()() as db:
        users = UserRepository(db)
        owner = await users.create_user("test@example.invalid", hash_password(password))
        await users.create_user("other@example.invalid", hash_password(password))
        await BYOKRepository(db, preview.SESSION_ENCRYPTION).store_credential(owner.id, "gemini", key)
        await db.commit()
    calls = []

    async def mock_vote(value, features):
        assert value == key
        calls.append(features)
        return {"answer": {"analyst": "mixed", "skeptic": "weak"}, "input_tokens": 10, "output_tokens": 5}

    monkeypatch.setattr(lab, "vote", mock_vote)
    monkeypatch.setattr(lab, "fixed_signals", lambda path: [{"features": {"n": i}} for i in range(24)])
    monkeypatch.setattr(lab, "replay", lambda path, answers: {"count": len(answers)})
    transport = httpx.ASGITransport(app=preview.app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://test", headers={"origin": "https://test"}
    ) as client:
        assert (await client.get("/api/m11/status")).status_code == 503
        monkeypatch.setenv("VERCEL_ENV", "preview")
        assert (await client.post("/api/m11/step/0")).status_code == 401
        for name in ("other", "test"):
            resp = await client.post(
                "/api/v1/auth/login", json={"email": name + "@example.invalid", "password": password}
            )
            assert resp.status_code == 200
            if name == "other":
                assert (await client.get("/api/m11/status")).status_code == 409
        assert (await client.post("/api/m11/step/0")).status_code == 403
        client.headers["csrf-token"] = client.cookies["asteria_csrf_token"]
        assert (await client.post("/api/m11/step/0", headers={"origin": "https://other"})).status_code == 403
        assert (await client.get("/api/m11/results")).status_code == 409
        for i in range(24):
            if i:
                async with get_session_factory()() as db:
                    await db.execute(
                        update(AuditLog)
                        .where(AuditLog.action == preview.ACTION)
                        .values(created_at=datetime.now(timezone.utc) - timedelta(seconds=60))
                    )
                    await db.commit()
            resp = await client.post(f"/api/m11/step/{i}")
            assert resp.status_code == 200 and resp.json()["valid"] == i + 1 and key not in resp.text
            assert (await client.post(f"/api/m11/step/{i}")).status_code == 409
            if i == 0:
                assert (await client.post("/api/m11/step/1")).status_code == 429
        assert (await client.post("/api/m11/step/24")).status_code == 409
        assert (await client.get("/api/m11/results")).json()["summary"] == {"count": 24}
        assert calls == [{"n": i} for i in range(24)]
    await dispose_engine()
