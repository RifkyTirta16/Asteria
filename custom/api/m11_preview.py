"""Isolated Asteria Preview only. No bot actions, registration, workers, migrations or live data."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from custom.api.deps import CurrentUser, DBSession
from custom.api.routers.auth import auth_login, auth_logout
from custom.api.services.access import SESSION_ENCRYPTION, enforce_csrf
from custom.research import m11_gemini as lab
from custom.storage.models import AuditLog, User, UserLLMCredential
from custom.storage.repositories import BYOKRepository, UserRepository

app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
DATA = Path(__file__).resolve().parents[2] / "bench"
ACTION = "m11_gemini_35_v1"
RESERVED = "m11_gemini_35_reserved_v1"


@app.middleware("http")
async def preview_guard(request: Request, call_next):
    if os.getenv("VERCEL_ENV") != "preview" or not all(
        os.getenv(k) for k in ("ASTERIA_MASTER_KEY", "API_JWT_SECRET", "DATABASE_URL")
    ):
        return JSONResponse({"detail": "Preview unavailable"}, status_code=503)
    if request.method == "POST" and request.headers.get("origin") != "https://" + request.headers.get(
        "host", ""
    ):
        return JSONResponse({"detail": "Wrong origin"}, status_code=403)
    try:
        response = await call_next(request)
    except SQLAlchemyError, RuntimeError, ValueError, OSError:
        return JSONResponse({"detail": "Preview unavailable"}, status_code=503)
    response.headers.update(
        {
            "Cache-Control": "private, no-store",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        }
    )
    return response


@app.exception_handler(RequestValidationError)
async def bad_request(request, exc):
    return JSONResponse({"detail": "Invalid request"}, status_code=422)


app.post("/api/v1/auth/login")(auth_login)
app.post("/api/v1/auth/logout")(auth_logout)


@app.get("/", response_class=HTMLResponse)
async def home():
    return (DATA / "lab.html").read_text(encoding="utf-8")


@app.get("/lab.js")
async def script():
    from fastapi.responses import Response

    return Response((DATA / "lab.js").read_text(encoding="utf-8"), media_type="application/javascript")


@app.get("/healthz")
async def health(session: DBSession):
    lab.fixed_signals(DATA)
    # Verify the preview can read the existing schema. No secret or identity is selected.
    await session.execute(select(UserLLMCredential.provider).limit(0))
    if not all((DATA / f"m10ds-{n}.json").is_file() for n in lab.BUNDLES):
        raise HTTPException(503, "Missing bundles")
    return {"status": "ready", "paper_only": True, "model": lab.MODEL, "signals": lab.LIMIT}


async def history(session, uid):
    rows = list(
        await session.scalars(
            select(AuditLog)
            .where(AuditLog.action.in_((RESERVED, ACTION)), AuditLog.user_id == uid)
            .order_by(AuditLog.id)
        )
    )
    if any(row.target != str(i) for i, row in enumerate(rows)):
        raise HTTPException(409, "Inconsistent run")
    return rows


def progress(rows):
    pending = bool(rows and rows[-1].action == RESERVED)
    votes = [row.detail_json for row in rows if row.action == ACTION]
    return {
        "used": len(rows),
        "pending": pending,
        "error": next((v["error"] for v in votes if "error" in v), None),
        "valid": sum("answer" in v for v in votes),
        "tokens": sum(v.get("input_tokens", 0) + v.get("output_tokens", 0) for v in votes),
    }


@app.get("/api/m11/status")
async def status(current_user: CurrentUser, session: DBSession):
    repo = BYOKRepository(session, SESSION_ENCRYPTION)
    if not await repo.get_credential(current_user.id, "gemini"):
        raise HTTPException(409, "BYOK Gemini tidak tersedia untuk akun ini.")
    return progress(await history(session, current_user.id))


@app.post("/api/m11/step/{index}")
async def step(index: int, request: Request, current_user: CurrentUser, session: DBSession):
    enforce_csrf(request)
    signals = lab.fixed_signals(DATA)
    uid = current_user.id
    # Serialize just the claim. Release the database before waiting on Google.
    await session.execute(select(User.id).where(User.id == uid).with_for_update())
    rows = await history(session, uid)
    state = progress(rows)
    if not 0 <= index < lab.LIMIT or index != len(rows) or state["error"] or state["pending"]:
        raise HTTPException(409, "Sinyal sudah diproses atau uji dihentikan.")
    if rows:
        ts = rows[-1].created_at
        elapsed = (datetime.now(timezone.utc) - ts.replace(tzinfo=timezone.utc)).total_seconds()
        if elapsed < 12:
            raise HTTPException(429, "Tunggu 13 detik.")
    try:
        key = await BYOKRepository(session, SESSION_ENCRYPTION).decrypt_secret(uid, "gemini")
    except Exception:
        raise HTTPException(409, "BYOK tidak dapat dibuka di Preview.") from None
    if not key:
        raise HTTPException(409, "BYOK Gemini tidak tersedia.")
    row = await UserRepository(session).create_audit_log(uid, RESERVED, target=str(index))
    await session.commit()
    try:
        result = await lab.vote(key, signals[index]["features"])
    finally:
        del key
    row.detail_json = result
    row.action = ACTION
    await session.commit()
    return progress(rows + [row])


@app.get("/api/m11/results")
async def results(current_user: CurrentUser, session: DBSession):
    rows = await history(session, current_user.id)
    state = progress(rows)
    if state["pending"] or (not state["error"] and state["valid"] < lab.LIMIT):
        raise HTTPException(409, "Uji belum selesai.")
    answers = [r.detail_json["answer"] for r in rows if "answer" in r.detail_json]
    await session.commit()
    summary = await asyncio.to_thread(lab.replay, DATA, answers)
    return {**state, "summary": summary}
