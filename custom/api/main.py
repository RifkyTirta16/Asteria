"""Asteria FastAPI entry point. Public routes are registered by domain."""

import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from custom.api import runtime
from custom.api.routers import (
    alerts,
    analytics,
    arena,
    auth,
    automation,
    copilot,
    desk,
    m12,
    markets,
    monitoring,
    portfolio,
    research,
    settings,
    watchlist,
)
from custom.api.services.serverless import IS_VERCEL, ensure_serverless_db_ready
from custom.logging import configure_logging

configure_logging()
app = FastAPI(
    title="Asteria Crypto Futures AI & Whale Terminal (Paper Only)",
    lifespan=runtime.lifespan,
)

# ---------------------------------------------------------------------------
# CORS & security headers
# ---------------------------------------------------------------------------

CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",") if o.strip()]
for _vercel_host_var in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL"):
    _vh = os.getenv(_vercel_host_var, "").strip()
    if _vh:
        _origin = _vh if _vh.startswith("http") else f"https://{_vh}"
        if _origin not in CORS_ORIGINS:
            CORS_ORIGINS.append(_origin)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["content-type", "csrf-token", "authorization"],
    max_age=600,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if IS_VERCEL:
        await ensure_serverless_db_ready()
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Paper-Trading"] = "true"
    if request.url.path.startswith("/api/") or request.url.path in {"/healthz", "/readyz"}:
        # Private responses and errors must never be reused across PWA sessions.
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = ", ".join(filter(None, [response.headers.get("Vary"), "Cookie"]))
    return response


for module in (
    auth,
    automation,
    arena,
    markets,
    monitoring,
    analytics,
    desk,
    portfolio,
    copilot,
    research,
    settings,
    watchlist,
    alerts,
    runtime,
):
    app.include_router(module.router)

app.include_router(m12.router, prefix="/api/v1/m12")

__all__ = ["app"]
