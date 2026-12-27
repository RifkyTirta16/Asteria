"""Research reports and per-user in-process backtest jobs."""

from __future__ import annotations

import asyncio
import secrets
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.research_jobs import run_walk_forward
from custom.api.schemas import BacktestCreateRequest
from custom.api.security import rate_limiter
from custom.api.services.access import enforce_csrf
from custom.api.services.reports import load_real_research_report
from custom.logging import get_logger

logger = get_logger(__name__)

router = APIRouter()


_backtest_jobs: dict[str, dict[str, Any]] = {}


@router.get("/api/v1/research/reports")
async def research_reports():
    return load_real_research_report()


async def _run_backtest_job(job_id: str, symbol: str, strategy_profile: str) -> None:
    job = _backtest_jobs.get(job_id)
    if job is None:
        return
    job["status"] = "running"
    try:
        job["result"] = await asyncio.to_thread(run_walk_forward, symbol, strategy_profile, job["days"])
        job["status"] = "completed"
    except Exception as exc:
        logger.warning("Backtest job %s failed: %r", job_id, exc)
        job["status"] = "failed"
        job["error"] = "Simulasi gagal. Periksa simbol dan ketersediaan riwayat candle serta funding."
    finally:
        job["completed_at"] = datetime.now(timezone.utc).isoformat()


@router.post("/api/v1/backtests")
async def create_backtest(
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    session: DBSession,
    req: Optional[BacktestCreateRequest] = None,
):
    enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"backtest:{current_user.id}", limit=5, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    symbol = (req.symbol if req else "BTC").strip().upper()
    profile = req.strategy_profile if req else "regime_filtered"
    active = [job for job in _backtest_jobs.values() if job["status"] in ("queued", "running")]
    if len(active) >= 2 or any(job["user_id"] == current_user.id for job in active):
        raise HTTPException(status_code=429, detail="Simulasi sedang berjalan. Coba lagi setelah selesai.")
    while len(_backtest_jobs) >= 100:
        oldest = next(k for k, v in _backtest_jobs.items() if v["status"] in ("completed", "failed"))
        del _backtest_jobs[oldest]
    job_id = secrets.token_hex(8)
    _backtest_jobs[job_id] = {
        "days": req.days if req else 7,
        "job_id": job_id,
        "user_id": current_user.id,
        "symbol": symbol,
        "strategy_profile": profile,
        "status": "queued",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "result": None,
        "error": None,
    }
    background_tasks.add_task(_run_backtest_job, job_id, symbol, profile)
    return {"job_id": job_id, "status": "queued"}


@router.get("/api/v1/backtests/{job_id}")
async def get_backtest(job_id: str, current_user: CurrentUser):
    job = _backtest_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job["user_id"] != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your job")
    return job
