"""API for one authenticated paper run. No access to any portfolio, exchange or automation controls."""

import asyncio
import os
from pathlib import Path
import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, Response

from custom.api.deps import CurrentUser, DBSession
from custom.api.m11_preview import bad_request, preview_guard
from custom.api.routers.auth import auth_login
from custom.api.security import _REFRESH_COOKIE_NAME, hash_token
from custom.api.services.access import enforce_csrf, SESSION_ENCRYPTION
from custom.engine.m12_paper import replay
from custom.storage.repositories import UserRepository, BYOKRepository
from custom.storage.repos import m12 as store
from custom.workers import m12_forward as runner

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
app.middleware("http")(preview_guard)
app.add_exception_handler(RequestValidationError, bad_request)
app.post("/api/v1/auth/login")(auth_login)
ASSETS = Path(__file__).resolve().parents[1] / "research" / "m12_assets"


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    return (ASSETS / "index.html").read_text(encoding="utf-8")


@app.get("/study.js")
async def script():
    return Response((ASSETS / "study.js").read_bytes(), media_type="application/javascript")


@app.get("/healthz")
async def health():
    if not runner.enabled():
        raise HTTPException(503, "Preview unavailable")
    return {"paper_only": True, "hours": 24, "limit": runner.lab.LIMIT, "model": runner.lab.MODEL}


@app.get("/api/m12/status")
async def status(current_user: CurrentUser, session: DBSession):
    run = await store.for_owner(session, current_user.id)
    if run:
        return runner.display(run.detail_json)
    key = await BYOKRepository(session, SESSION_ENCRYPTION).get_credential(current_user.id, "gemini")
    return {"state": "ready" if key else "no_key"}


@app.post("/api/m12/start")
async def start(request: Request, current_user: CurrentUser, session: DBSession):
    enforce_csrf(request)
    if not runner.enabled():
        raise HTTPException(503, "Preview belum siap.")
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
        "deployment": os.environ["VERCEL_DEPLOYMENT_ID"],
    }
    # Hold the start transaction until the fixed schedule is accepted. Uncommitted or
    # orphaned references cannot authorize a run. Only opaque references go to Queues.
    try:
        await asyncio.wait_for(runner.schedule(run_id, [now, *runner.hours(data), data["end"]]), timeout=17)
    except Exception:
        await session.rollback()
        raise HTTPException(503, "Jadwal gagal disimpan. Uji belum dimulai.") from None
    await users.create_audit_log(uid, store.ACTION, target=run_id, detail=data)
    await session.commit()
    return runner.display(data)


@app.post("/api/m12/stop")
async def stop(request: Request, current_user: CurrentUser, session: DBSession):
    enforce_csrf(request)
    run = await store.for_owner(session, current_user.id, lock=True)
    if run is None:
        raise HTTPException(404, "Belum ada uji.")
    if run.detail_json["state"] == "running":
        await runner.persist(session, run, {"state": "stopped", "stopped": runner.clock(), "pending": None})
    return runner.display(run.detail_json)
