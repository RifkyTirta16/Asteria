"""Session-owned, single-use forward study. One small run header and one row per observation."""

from sqlalchemy import select
from custom.storage.models import AuditLog, RefreshSession, User
from custom.storage.repos.users import UserRepository

ACTION = "m12_paper_btc_24h_v1"
EVENT = "m12_paper_btc_tick_v1"


async def for_owner(session, uid, *, lock=False):
    if lock:
        await session.execute(select(User.id).where(User.id == uid).with_for_update())
    stmt = select(AuditLog).where(AuditLog.user_id == uid, AuditLog.action == ACTION)
    return (await session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()


async def locked_run(session, run_id):
    # Only the private queue knows this random reference, never a user ID from the message.
    stmt = select(AuditLog).where(AuditLog.action == ACTION, AuditLog.target == run_id).with_for_update()
    return (await session.execute(stmt.execution_options(populate_existing=True))).scalar_one_or_none()


async def active_owner(session, run, now):
    result = await session.scalar(
        select(RefreshSession.id)
        .join(User, User.id == RefreshSession.user_id)
        .where(
            RefreshSession.id == run.detail_json["session"],
            RefreshSession.user_id == run.user_id,
            RefreshSession.revoked_at.is_(None),
            RefreshSession.expires_at > now,
            User.status == "active",
        )
    )
    return result is not None


async def events(session, run):
    query = (
        select(AuditLog.detail_json)
        .where(AuditLog.user_id == run.user_id, AuditLog.action == EVENT, AuditLog.target == run.target)
        .order_by(AuditLog.id)
    )
    return list(await session.scalars(query))


async def append(session, run, event):
    await UserRepository(session).create_audit_log(run.user_id, EVENT, target=run.target, detail=event)
