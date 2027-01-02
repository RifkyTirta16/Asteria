"""API for one authenticated paper run. No access to any portfolio, exchange or automation controls."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, Response

from custom.api.m11_preview import bad_request, preview_guard
from custom.api.routers.auth import auth_login
from custom.api.services.access import SESSION_ENCRYPTION as SESSION_ENCRYPTION
from custom.api.routers.m12 import router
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


app.include_router(router, prefix="/api/m12")
