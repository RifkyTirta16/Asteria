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


async def follow_session_rotation(session, uid, old_id, new_id):
    """Continue an existing consent only across rotation of the session that began it."""
    stmt = select(AuditLog).where(AuditLog.action == ACTION, AuditLog.user_id == uid)
    row = (await session.execute(stmt.with_for_update())).scalar_one_or_none()
    if row and row.detail_json.get("state") == "running" and row.detail_json.get("session") == old_id:
        row.detail_json = {**row.detail_json, "session": new_id}


async def active_schedules(session, deployment):
    """Project only timing and position counts. Never poll event history or credentials."""
    detail = AuditLog.detail_json
    query = select(
        AuditLog.target.label("ref"),
        detail["started"].as_integer().label("started"),
        detail["end"].as_integer().label("end"),
        detail["slot"].as_integer().label("slot"),
        detail["pending"].as_integer().label("pending"),
        detail["probe"]["at"].as_integer().label("probe"),
        detail["summary"]["control"]["open"].as_integer().label("control"),
        detail["summary"]["gemini"]["open"].as_integer().label("gemini"),
    ).where(
        AuditLog.action == ACTION,
        detail["state"].as_string() == "running",
        detail["deployment"].as_string() == deployment,
    )
    return (await session.execute(query)).all()
