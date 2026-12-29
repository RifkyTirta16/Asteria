"""Opt-in read-only paper monitoring. Run one poller per dedicated Telegram bot."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import hmac
import os
import re
import signal

from sqlalchemy.exc import IntegrityError

from custom.logging import configure_logging, get_logger
from custom.storage.db import dispose_engine, get_session_factory
from custom.storage.encryption import EnvelopeEncryption, require_master_key
from custom.storage.models import TelegramLink
from custom.storage.repositories import MonitoringRepository
from custom.storage.repos.monitoring import digest, utc
from custom.workers.telegram_transport import TelegramTransport, TelegramUnavailable

logger = get_logger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _private_command(update: dict, now: datetime) -> tuple[int, str] | None:
    message = update.get("message")
    if not isinstance(message, dict) or any(
        key in message
        for key in ("forward_origin", "forward_date", "via_bot", "sender_chat", "business_connection_id")
    ):
        return None
    chat, sender = message.get("chat"), message.get("from")
    if not isinstance(chat, dict) or not isinstance(sender, dict):
        return None
    chat_id = chat.get("id")
    text, timestamp = message.get("text"), message.get("date")
    if (
        chat.get("type") != "private"
        or type(chat_id) is not int
        or chat_id <= 0
        or sender.get("is_bot") is not False
        or sender.get("id") != chat_id
        or not isinstance(text, str)
        or type(timestamp) is not int
        or not -30 <= now.timestamp() - timestamp <= 300
    ):
        return None
    return chat_id, text.strip()


def format_report(report: dict) -> str:
    """Only explicitly allowlisted operational facts, never free-form user or model text."""

    def flag(value):
        return "—" if value is None else ("aktif" if value else "nonaktif")

    health = {"fresh": "terkini", "stale": "kedaluwarsa", "waiting": "menunggu", "inactive": "tidak aktif"}
    count = report["open_positions"]
    return (
        f"Asteria · PAPER ONLY\n{report['as_of'][:19]} UTC\n"
        f"Bot {report['state'] or 'belum diatur'} · {report['mode'] or '—'}\n"
        f"Heartbeat {health[report['heartbeat']]}\n"
        f"Kill switch {flag(report['kill_switch_active'])} · Emergency stop {flag(report['emergency_stop'])}\n"
        f"Posisi terbuka {count if count is not None else '—'}"
    )


class TelegramMonitor:
    def __init__(self, factory, transport, bot_id: str):
        self.factory = factory
        self.transport = transport
        self.bot_id = bot_id
        self.username = ""
        self.last_stage = "init"

    async def _send(self, chat_id: int, text: str) -> bool:
        try:
            await self.transport.call("sendMessage", chat_id=chat_id, text=text, protect_content=True)
            return True
        except TelegramUnavailable:
            logger.warning("Telegram delivery failed. No automatic resend.")
            return False

    async def handle(self, update: dict) -> None:
        update_id = update.get("update_id")
        if type(update_id) is not int or not 0 <= update_id < 2**63 - 1:
            return
        now = _now()
        # Persist the cursor first. A crash may lose a reply but cannot re-run a command.
        async with self.factory.begin() as session:
            if not await MonitoringRepository(session).claim_update(self.bot_id, update_id):
                return
        command = _private_command(update, now)
        if not command:
            return
        chat_id, text = command
        match = re.fullmatch(r"/start ([A-Za-z0-9_-]{32})", text)
        if match:
            try:
                async with self.factory.begin() as session:
                    code = await MonitoringRepository(session).accept(self.bot_id, chat_id, match[1], now)
            except IntegrityError:  # Private chat is already pending or verified elsewhere.
                return
            if code:
                await self._send(
                    chat_id,
                    f"Asteria · Kode sekali pakai {code}\n"
                    "Masukkan hanya di Asteria jika kamu meminta tautan ini. Jangan bagikan kode.",
                )
            return
        if text not in {"/status", "/unlink"}:
            return
        async with self.factory.begin() as session:
            repo = MonitoringRepository(session)
            link = await repo.by_chat(self.bot_id, chat_id)
            if link is None:
                return
            if link.linked_at and update["message"]["date"] < int(utc(link.linked_at).timestamp()):
                return
            if text == "/unlink":
                await repo.unlink_chat(link)
                return
            if link.linked_at is None:
                return
        await self.deliver(link.user_id, notice=False, requester=chat_id)

    async def deliver(self, user_id: int, *, notice: bool, requester: int | None = None) -> None:
        now = _now()
        async with self.factory.begin() as session:
            repo = MonitoringRepository(session)
            link = await repo.link(user_id)
            if not link or link.bot_id != self.bot_id or not link.linked_at:
                return
            if not notice and (requester is None or link.chat_digest != digest("chat", str(requester))):
                return
            report = await repo.report(user_id, now)
            if not report or not await repo.claim_report(link, report, now, notice=notice):
                return

        await self._send_claimed(link, notice=notice)

    async def _send_claimed(self, link: TelegramLink, *, notice: bool) -> None:
        user_id = link.user_id
        # Revalidate in a fresh session after the claim, including revocation, account
        # suspension and opt-out. Never hold a SQLite writer lock during a network call.
        async with self.factory() as session:
            repo = MonitoringRepository(session)
            current = await repo.link(user_id)
            if (
                not current
                or current.linked_at != link.linked_at
                or current.chat_digest != link.chat_digest
                or current.bot_id != self.bot_id
                or (notice and not current.notifications)
            ):
                return
            report = await repo.report(user_id, _now())
            if not report:
                return
            chat = EnvelopeEncryption.from_env().decrypt_secret(
                current.chat_ciphertext, current.encrypted_dek
            )
            if not hmac.compare_digest(digest("chat", chat), current.chat_digest):
                return
        ok = await self._send(int(chat), format_report(report))
        if link.delivery_failed != (not ok):
            async with self.factory.begin() as session:
                await MonitoringRepository(session).mark_delivery(link, not ok)

    async def poll(self, *, timeout: int = 20) -> None:
        if not self.username:
            self.last_stage = "getMe"
            me = await self.transport.call("getMe")
            if (
                not isinstance(me, dict)
                or me.get("is_bot") is not True
                or str(me.get("id")) != self.bot_id
                or not re.fullmatch(r"[a-zA-Z0-9_]{5,32}", str(me.get("username") or ""))
            ):
                raise TelegramUnavailable("Telegram bot identity mismatch")
            self.username = me["username"]
            logger.info("Telegram monitor connected as @%s", self.username)
        self.last_stage = "db_offset"
        async with self.factory() as session:
            offset = await MonitoringRepository(session).offset(self.bot_id)
        self.last_stage = "getUpdates"
        updates = await self.transport.call(
            "getUpdates", offset=offset, timeout=timeout, limit=50, allowed_updates=["message"]
        )
        if not isinstance(updates, list):
            raise TelegramUnavailable("Invalid Telegram response")
        self.last_stage = "db_mark_poll"
        async with self.factory.begin() as session:
            repo = MonitoringRepository(session)
            now = _now()
            await repo.mark_poll(self.bot_id, self.username, now)
            await repo.expire(now)
        self.last_stage = "handle"
        for update in updates:
            if isinstance(update, dict):
                await self.handle(update)
        self.last_stage = "db_subscribers"
        async with self.factory() as session:
            subscribers = await MonitoringRepository(session).subscribers(self.bot_id)
        for user_id in subscribers:
            try:
                await self.deliver(user_id, notice=True)
            except Exception:
                logger.error("Telegram status unavailable for one subscription.")


async def run(once: bool) -> None:
    bot_id = os.getenv("ASTERIA_TELEGRAM_BOT_ID", "").strip()
    token = os.getenv("ASTERIA_TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_id or token.partition(":")[0] != bot_id or not token:
        raise SystemExit("Set matching ASTERIA_TELEGRAM_BOT_ID and worker-only ASTERIA_TELEGRAM_BOT_TOKEN.")
    require_master_key()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop_event.set)
    monitor = TelegramMonitor(get_session_factory(), TelegramTransport(token), bot_id)
    try:
        while not stop_event.is_set():
            try:
                await monitor.poll(timeout=0 if once else 20)
                if once:
                    return
            except Exception as exc:
                # Never log provider exceptions, request paths, SQL parameters or message text.
                if once:
                    raise SystemExit(
                        "Telegram poll failed. Check bot, database and webhook configuration."
                    ) from None
                logger.warning(
                    "Telegram poll failed at stage=%s (%s). Retrying in 15 seconds.",
                    monitor.last_stage,
                    type(exc).__name__,
                )
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(stop_event.wait(), timeout=15)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process a single poll and exit")
    args = parser.parse_args()
    from dotenv import load_dotenv

    configure_logging()
    # Use the same environment precedence as the local launcher.
    load_dotenv(".env")
    load_dotenv("data/local.env")
    asyncio.run(run(args.once))
