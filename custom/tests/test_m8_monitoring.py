"""M8. Isolated SQLite and fake Telegram only. No outbound messages."""

import asyncio
import base64
from datetime import datetime, timedelta, timezone
import secrets

import httpx
import pytest
from sqlalchemy import func, select

from custom.api.main import app
from custom.api.security import rate_limiter
from custom.storage.db import create_all, dispose_engine, get_session_factory
from custom.storage.models import AutomationState, PaperAccount, TelegramLink, User
from custom.storage.repositories import MonitoringRepository
from custom.tests.test_m4_ai_memory_and_budget import _register_and_login
from custom.workers.telegram_monitor import TelegramMonitor
from custom.workers.telegram_transport import TelegramTransport, TelegramUnavailable

BASE = "/api/v1/monitoring"
TG = BASE + "/telegram"
BOT = "1234567"
CHAT = 1234567891234


def now():
    return datetime.now(timezone.utc)


@pytest.fixture
async def users(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'm8.db'}")
    monkeypatch.setenv("COOKIE_SECURE", "false")
    monkeypatch.setenv("REDIS_URL", "")
    monkeypatch.setenv("ASTERIA_MASTER_KEY", base64.b64encode(secrets.token_bytes(32)).decode())
    monkeypatch.setenv("ASTERIA_TELEGRAM_BOT_ID", BOT)
    monkeypatch.delenv("ASTERIA_TELEGRAM_BOT_TOKEN", raising=False)
    rate_limiter.reset()
    await dispose_engine()
    await create_all()
    params = {"transport": httpx.ASGITransport(app=app), "base_url": "http://test"}
    try:
        async with httpx.AsyncClient(**params) as a, httpx.AsyncClient(**params) as b:
            for name, client in (("one", a), ("two", b)):
                client.headers.update(
                    await _register_and_login(client, name + "@example.com", secrets.token_urlsafe())
                )
            yield a, b, get_session_factory()
    finally:
        rate_limiter.reset()
        await dispose_engine()


async def status(client):
    response = await client.get(BASE + "/status")
    assert response.status_code == 200
    assert "no-store" in response.headers["cache-control"]
    return response.json()


async def online(factory, when=None):
    async with factory.begin() as session:
        await MonitoringRepository(session).mark_poll(BOT, "AsteriaTestBot", when or now())


async def pair(client):
    response = await client.post(TG + "/pair")
    assert response.status_code == 201
    assert "no-store" in response.headers["cache-control"]
    return response.json()["start_url"].split("?start=")[1]


@pytest.mark.asyncio
async def test_private_status_and_errors_never_cached_and_read_does_not_write(users):
    a, b, factory = users
    first = await status(a)
    assert first["report"]["state"] is None and first["report"]["open_positions"] is None
    assert first["telegram"]["available"] is False
    assert (await a.post(TG + "/pair")).status_code == 503
    async with factory.begin() as session:
        assert await session.scalar(select(func.count()).select_from(PaperAccount)) == 0
        assert await session.scalar(select(func.count()).select_from(AutomationState)) == 0
        account = PaperAccount(user_id=1, kill_switch_active=True)
        session.add(account)
        await session.flush()
        session.add(
            AutomationState(
                user_id=1,
                account_id=account.id,
                state="running",
                mode="paper",
                heartbeat_at=now() - timedelta(minutes=5),
                reason="private diagnostic",
            )
        )
    report = (await status(a))["report"]
    assert report["heartbeat"] == "stale" and report["kill_switch_active"] is True
    assert "private diagnostic" not in str(report) and "allowed_actions" not in report
    assert (await status(b))["report"]["state"] is None
    for method, path, body in [
        ("POST", "/pair", None),
        ("POST", "/confirm", {"code": secrets.token_hex(8)}),
        ("PUT", "/preferences", {"notifications": True}),
        ("DELETE", "", None),
    ]:
        r = await a.request(method, TG + path, json=body, headers={"csrf-token": ""})
        assert r.status_code == 403 and "no-store" in r.headers["cache-control"]
    assert (await a.put(TG + "/preferences", json={"notifications": True, "user_id": 2})).status_code == 422
    a.cookies.clear()
    for path in (BASE + "/status", "/api/v1/portfolio", "/api/v1/automation/status"):
        r = await a.get(path)
        assert r.status_code == 401
        assert r.headers["cache-control"] == "private, no-store" and "Cookie" in r.headers["vary"]
    assert (await a.post(TG + "/pair")).status_code == 401


@pytest.mark.asyncio
async def test_one_time_private_pairing_digest_isolation_and_revocation_offline(users, monkeypatch):
    a, b, factory = users
    await online(factory)
    first, start = await pair(a), await pair(a)
    assert (await status(a))["telegram"]["state"] == "pending"
    async with factory.begin() as s:
        repo = MonitoringRepository(s)
        assert not await repo.accept(BOT, CHAT, first, now())
        assert not await repo.accept("999", CHAT, start, now())
        code = await repo.accept(BOT, CHAT, start, now())
        assert code and not await repo.accept(BOT, CHAT, start, now())
    assert (await status(a))["telegram"]["state"] == "awaiting_confirmation"
    assert (await b.post(TG + "/confirm", json={"code": code})).status_code == 409
    assert (await a.post(TG + "/confirm", json={"code": code})).status_code == 200
    assert (await a.post(TG + "/confirm", json={"code": code})).status_code == 409
    assert (await a.post(TG + "/pair")).status_code == 409
    assert (await a.put(TG + "/preferences", json={"notifications": True})).status_code == 200
    info = await status(a)
    assert info["telegram"]["notifications"] is True
    async with factory() as s:
        link = await s.get(TelegramLink, 1)
        for secret in (code, start, str(CHAT)):
            assert secret not in repr(vars(link)) and secret not in str(info)
        assert link.start_digest is None and link.code_digest is None
    assert (await b.delete(TG)).status_code == 200
    assert (await status(a))["telegram"]["state"] == "linked"
    monkeypatch.delenv("ASTERIA_TELEGRAM_BOT_ID")
    assert (await status(a))["telegram"]["available"] is False
    assert (await a.put(TG + "/preferences", json={"notifications": False})).status_code == 200
    for _ in range(2):
        assert (await a.delete(TG)).status_code == 200
    async with factory() as s:
        assert not await s.get(TelegramLink, 1)


@pytest.mark.asyncio
async def test_expiration_stale_poller_and_pair_rate_limit(users):
    a, _, factory = users
    await online(factory, now() - timedelta(minutes=2))
    assert (await a.post(TG + "/pair")).status_code == 503
    await online(factory)
    start = await pair(a)
    async with factory.begin() as s:
        repo = MonitoringRepository(s)
        later = now() + timedelta(minutes=6)
        assert not await repo.accept(BOT, CHAT, start, later)
        code = await repo.accept(BOT, CHAT, start, now())
        assert not await repo.confirm(1, BOT, code, later)
        await repo.expire(later)
    assert (await status(a))["telegram"]["state"] == "unlinked"
    for _ in range(3):
        await pair(a)
    assert (await a.post(TG + "/pair")).status_code == 429
    assert (await a.delete(TG)).status_code == 200


class FakeTelegram:
    def __init__(self):
        self.sent = []
        self.queue = []
        self.polls = []
        self.fail = False

    async def call(self, method, **payload):
        if method == "getMe":
            return {"id": int(BOT), "username": "AsteriaTestBot", "is_bot": True}
        if method == "getUpdates":
            self.polls.append(payload)
            batch, self.queue = self.queue, []
            return batch
        assert method == "sendMessage" and payload["protect_content"]
        if self.fail:
            raise TelegramUnavailable("offline")
        self.sent.append(payload)
        return {}


def message(number, text, chat=CHAT, **extra):
    return {
        "update_id": number,
        "message": {
            "chat": {"type": "private", "id": chat},
            "from": {"id": chat, "is_bot": False},
            "text": text,
            "date": int(now().timestamp()),
            **extra,
        },
    }


async def connected(users):
    a, _, factory = users
    transport = FakeTelegram()
    worker = TelegramMonitor(factory, transport, BOT)
    await worker.poll()
    start = await pair(a)
    transport.queue = [message(100, "/start " + start)]
    await worker.poll()
    code = transport.sent.pop()["text"].splitlines()[0].split()[-1]
    assert (await a.post(TG + "/confirm", json={"code": code})).status_code == 200
    return worker, transport


@pytest.mark.asyncio
async def test_chat_must_be_private_verified_and_read_only_across_restart(users):
    a, b, factory = users
    transport = FakeTelegram()
    worker = TelegramMonitor(factory, transport, BOT)
    await worker.poll()
    start = await pair(a)
    cmd = "/start " + start
    transport.queue = [
        message(1, cmd, **{"from": {"id": CHAT + 1, "is_bot": False}}),
        message(2, cmd, forward_origin={"type": "user"}),
        message(3, cmd, date=0),
        message(4, cmd, **{"from": {"id": CHAT, "is_bot": True}}),
        message(5, cmd, business_connection_id="private"),
        {"update_id": 6, "message": {**message(6, cmd)["message"], "chat": {"id": CHAT, "type": "group"}}},
        message(7, "/status"),
    ]
    await worker.poll()
    assert transport.sent == []
    transport.queue = [message(8, cmd), message(9, cmd), message(10, "/status")]
    await worker.poll()
    assert len(transport.sent) == 1
    code = transport.sent.pop()["text"].splitlines()[0].split()[-1]
    assert (await a.post(TG + "/confirm", json={"code": code})).status_code == 200
    assert not (await status(a))["telegram"]["notifications"]
    other = await pair(b)
    restarted = TelegramMonitor(factory, transport, BOT)
    transport.queue = [
        message(8, "/status"),
        message(11, "/start " + other),
        message(12, "/status", CHAT + 1),
        message(13, "/emergency_stop"),
        message(14, "/start"),
        message(15, "/buy BTC"),
        message(16, "/status"),
        message(17, "/status"),
    ]
    await restarted.poll()
    assert transport.polls[-1]["offset"] == 11
    assert len(transport.sent) == 1 and transport.sent[0]["chat_id"] == CHAT
    assert "PAPER ONLY" in transport.sent[0]["text"] and "@" not in transport.sent[0]["text"]
    assert (await status(b))["telegram"]["state"] == "pending"
    async with factory() as s:
        assert not await s.scalar(select(AutomationState.id))
        assert not await s.scalar(select(PaperAccount.id))
    transport.queue = [message(18, "/unlink"), message(19, "/status")]
    await restarted.poll()
    assert (await status(a))["telegram"]["state"] == "unlinked"
    assert len(transport.sent) == 1


@pytest.mark.asyncio
async def test_opt_in_notifications_are_scoped_deduplicated_and_revocable(users):
    a, b, factory = users
    worker, transport = await connected(users)
    assert (await b.put(TG + "/preferences", json={"notifications": True})).status_code == 409
    await a.get("/api/v1/automation/status")
    await worker.poll()
    assert not transport.sent
    assert (await a.put(TG + "/preferences", json={"notifications": True})).is_success
    await worker.poll()
    assert not transport.sent
    async with factory.begin() as s:
        state = await s.scalar(select(AutomationState).where(AutomationState.user_id == 1))
        state.state = "running"
        state.heartbeat_at = now()
        state.reason = "private data never sent"
    await asyncio.gather(worker.deliver(1, notice=True), worker.deliver(1, notice=True))
    await worker.poll()
    assert len(transport.sent) == 1
    text = transport.sent[0]["text"]
    assert "terkini" in text and "private data" not in text and "PAPER ONLY" in text
    async with factory.begin() as s:
        state = await s.scalar(select(AutomationState))
        state.heartbeat_at = now() - timedelta(minutes=5)
    await worker.poll()
    assert len(transport.sent) == 1
    async with factory.begin() as s:
        (await s.get(TelegramLink, 1)).last_notice_at = now() - timedelta(minutes=2)
    await worker.poll()
    assert len(transport.sent) == 2 and "kedaluwarsa" in transport.sent[-1]["text"]
    assert (await a.delete(TG)).is_success
    await worker.handle(message(105, "/status"))
    await worker.deliver(1, notice=True)
    assert len(transport.sent) == 2


@pytest.mark.asyncio
async def test_delivery_failure_and_inactive_account_do_not_expose_reports(users):
    a, _, factory = users
    worker, transport = await connected(users)
    transport.fail = True
    await worker.handle(message(101, "/status"))
    assert (await status(a))["telegram"]["delivery_failed"]
    transport.fail = False
    async with factory.begin() as s:
        (await s.get(TelegramLink, 1)).last_status_at = None
        (await s.get(User, 1)).status = "inactive"
    await worker.handle(message(102, "/status"))
    assert not transport.sent
    assert (await a.get(BASE + "/status")).status_code == 401
    wrong_bot = TelegramMonitor(factory, transport, "1111111")
    with pytest.raises(TelegramUnavailable):
        await wrong_bot.poll()


@pytest.mark.asyncio
async def test_transport_never_logs_token_or_follows_redirects(monkeypatch, caplog):
    token = BOT + ":" + secrets.token_urlsafe(25)
    calls = []

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.telegram.org" and timeout == 30

        def request(self, method, path, body, headers):
            assert method == "POST" and path == "/bot" + token + "/getMe"
            calls.append(method)

        def getresponse(self):
            return type("Redirect", (), {"status": 302})()

        def close(self):
            calls.append("close")

    monkeypatch.setattr("custom.workers.telegram_transport.HTTPSConnection", Connection)
    with pytest.raises(TelegramUnavailable) as err:
        await TelegramTransport(token).call("getMe")
    assert calls == ["POST", "close"]
    assert token not in str(err.value) and token not in caplog.text


@pytest.mark.asyncio
async def test_revocation_after_claim_blocks_in_flight_delivery_and_old_unlink(users):
    a, _, factory = users
    worker, transport = await connected(users)
    async with factory.begin() as s:
        repo = MonitoringRepository(s)
        link = await repo.link(1)
        assert await repo.claim_report(link, await repo.report(1, now()), now(), notice=False)
    assert (await a.delete(TG)).is_success
    await worker._send_claimed(link, notice=False)
    assert not transport.sent
    await pair(a)
    async with factory.begin() as s:
        await MonitoringRepository(s).unlink_chat(link)
    assert (await status(a))["telegram"]["state"] == "pending"


@pytest.mark.asyncio
async def test_failed_poll_does_not_enable_pairing_and_unsubscribe_stops_notices(users):
    a, _, factory = users

    class Broken(FakeTelegram):
        async def call(self, method, **payload):
            if method == "getUpdates":
                raise TelegramUnavailable("offline")
            return await super().call(method, **payload)

    with pytest.raises(TelegramUnavailable):
        await TelegramMonitor(factory, Broken(), BOT).poll()
    assert not (await status(a))["telegram"]["available"]
    worker, transport = await connected(users)
    assert (await a.put(TG + "/preferences", json={"notifications": True})).is_success
    await a.get("/api/v1/automation/status")
    async with factory.begin() as s:
        repo = MonitoringRepository(s)
        link = await repo.link(1)
        assert await repo.claim_report(link, await repo.report(1, now()), now(), notice=True)
    assert (await a.put(TG + "/preferences", json={"notifications": False})).is_success
    await worker._send_claimed(link, notice=True)
    await worker.poll()
    assert not transport.sent
    await worker.handle(message(110, "/status"))
    assert len(transport.sent) == 1
