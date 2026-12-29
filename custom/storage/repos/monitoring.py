"""Read-only monitoring projection and atomic, owner-bound Telegram links."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, func, or_, select, update

from custom.storage.encryption import EnvelopeEncryption, require_master_key
from custom.storage.models import (
    AutomationState,
    PaperAccount,
    PaperPosition,
    TelegramLink,
    TelegramPoller,
    User,
)
from custom.storage.repos.base import RepositoryBase

PAIR_TTL = timedelta(minutes=5)
POLL_TTL = timedelta(seconds=90)


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return utc(value).isoformat() if value else None


def digest(kind: str, value: str) -> str:
    return hmac.new(require_master_key(), f"asteria:m8:{kind}:{value}".encode(), hashlib.sha256).hexdigest()


def signature(report: dict) -> str:
    # Never notify on a timestamp alone.
    return "|".join(
        str(report[k])
        for k in ("state", "mode", "heartbeat", "kill_switch_active", "emergency_stop", "open_positions")
    )


class MonitoringRepository(RepositoryBase):
    async def report(self, user_id: int, now: datetime) -> dict | None:
        """One statement. Never create a default account, state or ledger entry."""
        positions = (
            select(func.count(PaperPosition.id))
            .where(PaperPosition.account_id == PaperAccount.id)
            .correlate(PaperAccount)
            .scalar_subquery()
        )
        result = await self.session.execute(
            select(
                PaperAccount.id,
                PaperAccount.kill_switch_active,
                positions,
                AutomationState.state,
                AutomationState.mode,
                AutomationState.heartbeat_at,
                AutomationState.stale_after_seconds,
                AutomationState.emergency_stop_ack_required,
            )
            .select_from(User)
            .outerjoin(PaperAccount, PaperAccount.user_id == User.id)
            .outerjoin(
                AutomationState,
                and_(
                    AutomationState.account_id == PaperAccount.id,
                    AutomationState.user_id == User.id,
                ),
            )
            .where(User.id == user_id, User.status == "active")
            .order_by(PaperAccount.id)
            .limit(1)
        )
        row = result.first()
        if row is None:
            return None
        account, kill, count, state, mode, beat, threshold, emergency = row
        if state not in {"running", "degraded"}:
            health = "inactive"
        elif beat is None:
            health = "waiting"
        else:
            age = (now - utc(beat)).total_seconds()
            health = "fresh" if -30 <= age <= threshold else "stale"
        return {
            "paper_only": True,
            "as_of": iso(now),
            "state": state if state in {"running", "paused", "degraded", "stopped"} else None,
            "mode": mode if mode in {"observe", "paper"} else None,
            "heartbeat": health,
            "heartbeat_at": iso(beat),
            "stale_after_seconds": threshold,
            "kill_switch_active": kill,
            "emergency_stop": emergency,
            "open_positions": count if account is not None else None,
        }

    async def poller(self, bot_id: str, now: datetime) -> TelegramPoller | None:
        row = await self.session.get(TelegramPoller, bot_id) if bot_id else None
        if row and now - POLL_TTL <= utc(row.heartbeat_at) <= now + timedelta(seconds=10):
            return row
        return None

    async def offset(self, bot_id: str) -> int:
        row = await self.session.get(TelegramPoller, bot_id)
        return row.next_update if row else 0

    async def mark_poll(self, bot_id: str, username: str, now: datetime) -> None:
        row = await self.session.get(TelegramPoller, bot_id)
        if row is None:
            self.session.add(TelegramPoller(bot_id=bot_id, username=username, heartbeat_at=now))
        else:
            row.heartbeat_at = now
            row.username = username
        await self.session.flush()

    async def claim_update(self, bot_id: str, update_id: int) -> bool:
        result = await self.session.execute(
            update(TelegramPoller)
            .where(TelegramPoller.bot_id == bot_id, TelegramPoller.next_update <= update_id)
            .values(next_update=update_id + 1)
        )
        return result.rowcount == 1

    async def link(self, user_id: int) -> TelegramLink | None:
        return await self.session.get(TelegramLink, user_id)

    async def expire(self, now: datetime) -> None:
        await self.session.execute(
            delete(TelegramLink)
            .where(TelegramLink.linked_at.is_(None), TelegramLink.expires_at <= now)
            .execution_options(synchronize_session=False)
        )

    async def begin(self, user_id: int, bot_id: str, now: datetime) -> str | None:
        # A new link invalidates the previous challenge, never a verified owner.
        if await self.session.scalar(select(TelegramLink.linked_at).where(TelegramLink.user_id == user_id)):
            return None
        await self.session.execute(
            delete(TelegramLink).where(TelegramLink.user_id == user_id, TelegramLink.linked_at.is_(None))
        )
        start = secrets.token_urlsafe(24)
        self.session.add(
            TelegramLink(
                user_id=user_id, bot_id=bot_id, start_digest=digest("start", start), expires_at=now + PAIR_TTL
            )
        )
        await self.session.flush()
        return start

    async def accept(self, bot_id: str, chat_id: int, start: str, now: datetime) -> str | None:
        code = secrets.token_hex(8)
        sealed = EnvelopeEncryption.from_env().encrypt_secret(str(chat_id))
        result = await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.bot_id == bot_id,
                TelegramLink.start_digest == digest("start", start),
                TelegramLink.expires_at > now,
                TelegramLink.linked_at.is_(None),
                TelegramLink.user_id.in_(select(User.id).where(User.status == "active")),
            )
            .values(
                start_digest=None,
                code_digest=digest("verify", code),
                chat_digest=digest("chat", str(chat_id)),
                chat_ciphertext=sealed.encrypted_key_ciphertext,
                encrypted_dek=sealed.encrypted_dek,
            )
        )
        return code if result.rowcount == 1 else None

    async def confirm(self, user_id: int, bot_id: str, code: str, now: datetime) -> bool:
        result = await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.user_id == user_id,
                TelegramLink.bot_id == bot_id,
                TelegramLink.linked_at.is_(None),
                TelegramLink.expires_at > now,
                TelegramLink.code_digest == digest("verify", code),
                TelegramLink.chat_digest.is_not(None),
            )
            .values(linked_at=now, expires_at=None, code_digest=None)
        )
        return result.rowcount == 1

    async def preferences(self, user_id: int, enabled: bool, now: datetime) -> bool:
        report = await self.report(user_id, now)
        if report is None:
            return False
        result = await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.user_id == user_id,
                TelegramLink.linked_at.is_not(None),
                TelegramLink.notifications != enabled,
            )
            .values(notifications=enabled, last_signature=signature(report), delivery_failed=False)
        )
        if result.rowcount:
            return True
        return bool(
            await self.session.scalar(
                select(TelegramLink.linked_at).where(
                    TelegramLink.user_id == user_id, TelegramLink.notifications == enabled
                )
            )
        )

    async def revoke(self, user_id: int) -> None:
        await self.session.execute(delete(TelegramLink).where(TelegramLink.user_id == user_id))

    async def unlink_chat(self, link: TelegramLink) -> None:
        # A delayed /unlink must not delete a new pairing for the same account.
        await self.session.execute(
            delete(TelegramLink)
            .where(
                TelegramLink.user_id == link.user_id,
                TelegramLink.bot_id == link.bot_id,
                TelegramLink.chat_digest == link.chat_digest,
                TelegramLink.linked_at == link.linked_at,
                TelegramLink.expires_at == link.expires_at,
            )
            .execution_options(synchronize_session=False)
        )

    async def by_chat(self, bot_id: str, chat_id: int) -> TelegramLink | None:
        return await self.session.scalar(
            select(TelegramLink).where(
                TelegramLink.bot_id == bot_id, TelegramLink.chat_digest == digest("chat", str(chat_id))
            )
        )

    async def subscribers(self, bot_id: str) -> list[int]:
        return list(
            await self.session.scalars(
                select(TelegramLink.user_id)
                .join(User)
                .where(
                    User.status == "active",
                    TelegramLink.bot_id == bot_id,
                    TelegramLink.linked_at.is_not(None),
                    TelegramLink.notifications.is_(True),
                )
            )
        )

    async def claim_report(self, link: TelegramLink, report: dict, now: datetime, *, notice: bool) -> bool:
        # Atomically reserve before any network I/O. Uncertain delivery is never replayed.
        conditions = [
            TelegramLink.user_id == link.user_id,
            TelegramLink.linked_at == link.linked_at,
            TelegramLink.chat_digest == link.chat_digest,
            TelegramLink.bot_id == link.bot_id,
            TelegramLink.linked_at.is_not(None),
        ]
        if notice:
            key = signature(report)
            if not link.notifications or link.last_signature == key:
                return False
            conditions.extend(
                [
                    TelegramLink.notifications.is_(True),
                    or_(TelegramLink.last_signature.is_(None), TelegramLink.last_signature != key),
                    or_(
                        TelegramLink.last_notice_at.is_(None),
                        TelegramLink.last_notice_at <= now - timedelta(minutes=1),
                    ),
                ]
            )
            fields = {"last_signature": key, "last_notice_at": now}
        else:
            conditions.append(
                or_(
                    TelegramLink.last_status_at.is_(None),
                    TelegramLink.last_status_at <= now - timedelta(seconds=5),
                )
            )
            fields = {"last_status_at": now}
        result = await self.session.execute(
            update(TelegramLink)
            .where(*conditions)
            .values(**fields)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1

    async def mark_delivery(self, link: TelegramLink, failed: bool) -> None:
        await self.session.execute(
            update(TelegramLink)
            .where(
                TelegramLink.user_id == link.user_id,
                TelegramLink.chat_digest == link.chat_digest,
                TelegramLink.linked_at == link.linked_at,
            )
            .values(delivery_failed=failed)
        )
