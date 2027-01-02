"""Mission Control forward study. Start and stop always resolve identity from Asteria."""

import asyncio
import os
import secrets

from fastapi import APIRouter, HTTPException, Request

from custom.api.deps import CurrentUser, DBSession
from custom.api.security import _REFRESH_COOKIE_NAME, hash_token
from custom.api.services.access import enforce_csrf, SESSION_ENCRYPTION
from custom.engine.m12_paper import replay
from custom.storage.repositories import UserRepository, BYOKRepository
from custom.storage.repos import m12 as store
from custom.workers import m12_forward as runner

router = APIRouter()


def available(request):
    # The standalone preview includes a queue. The multi-service app runs its daemon in production.
    return runner.enabled() and (
        os.getenv("VERCEL_ENV") == "production" or request.url.path.startswith("/api/m12/")
    )


def check_owner(request, uid):
    # Never select an account from a client-provided ID. Reject a stale tab after account switching.
    if request.headers.get("x-asteria-account", str(uid)) != str(uid):
        raise HTTPException(409, "Akun berubah. Muat ulang Mission Control.")


def check_write(request, uid):
    check_owner(request, uid)
    enforce_csrf(request)
    if request.headers.get("sec-fetch-site") not in (None, "same-origin"):
        raise HTTPException(403, "Permintaan harus dari Asteria.")


@router.get("/status")
async def status(request: Request, current_user: CurrentUser, session: DBSession):
    check_owner(request, current_user.id)
    run = await store.for_owner(session, current_user.id)
    if run:
        return runner.display(run.detail_json)
    if not available(request):
        return {"state": "unavailable"}
    key = await BYOKRepository(session, SESSION_ENCRYPTION).get_credential(current_user.id, "gemini")
    return {"state": "ready" if key else "no_key"}


@router.post("/start")
async def start(request: Request, current_user: CurrentUser, session: DBSession):
    check_write(request, current_user.id)
    if not available(request):
        raise HTTPException(503, "Penjadwal simulasi belum siap.")
    uid = current_user.id
    users = UserRepository(session)
    active = await users.get_active_refresh_session(
        uid, hash_token(request.cookies.get(_REFRESH_COOKIE_NAME, ""))
    )
    if not active:
        raise HTTPException(401, "Masuk kembali untuk memulai.")
    existing = await store.for_owner(session, uid, lock=True)
    if existing:
        return runner.display(existing.detail_json)
    key = await BYOKRepository(session, SESSION_ENCRYPTION).get_credential(uid, "gemini")
    if not key:
        raise HTTPException(409, "Gemini belum terhubung.")
    run_id = secrets.token_hex(16)
    now = runner.clock()
    data = {
        "state": "running",
        "started": now,
        "end": now + runner.DURATION,
        "slot": now,
        "calls": 0,
        "tokens": 0,
        "summary": replay([]),
        "credential": key.id,
        "session": active.id,
        "deployment": runner.target(),
    }
    # The committed header is the durable production schedule. Only the standalone
    # preview needs to enqueue its fixed slots before committing.
    if data["deployment"] != runner.DAEMON:
        try:
            await asyncio.wait_for(runner.schedule(run_id, [now, *runner.hours(data), data["end"]]), timeout=17)
        except Exception:
            await session.rollback()
            raise HTTPException(503, "Jadwal gagal disimpan. Uji belum dimulai.") from None
    await users.create_audit_log(uid, store.ACTION, target=run_id, detail=data)
    await session.commit()
    return runner.display(data)


@router.post("/stop")
async def stop(request: Request, current_user: CurrentUser, session: DBSession):
    check_write(request, current_user.id)
    run = await store.for_owner(session, current_user.id, lock=True)
    if run is None:
        raise HTTPException(404, "Belum ada uji.")
    if run.detail_json["state"] == "running":
        await runner.persist(session, run, {"state": "stopped", "stopped": runner.clock(), "pending": None})
    return runner.display(run.detail_json)
