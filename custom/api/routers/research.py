"""Research reports and persistent per-user backtest jobs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import secrets
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.research_jobs import run_walk_forward
from custom.api.schemas import BacktestCreateRequest
from custom.api.security import rate_limiter
from custom.api.services.access import enforce_csrf
from custom.api.services.reports import load_real_research_report
from custom.api.services.serverless import IS_VERCEL
from custom.logging import get_logger
from custom.storage.db import get_session_factory
from custom.storage.repos.backtests import BacktestJobRepository, serialize_backtest_job

logger = get_logger(__name__)

router = APIRouter()


def _expired_before() -> datetime | None:
    # Serverless invocations do not reconcile jobs at startup. Allow the longest
    # function duration (30 minutes) plus five minutes before releasing the slot.
    return datetime.now(timezone.utc) - timedelta(minutes=35) if IS_VERCEL else None


@router.get("/api/v1/research/reports")
async def research_reports():
    return load_real_research_report()


async def _run_backtest_job(job_id: str, symbol: str, strategy_profile: str, days: int) -> None:
    factory = get_session_factory()
    try:
        async with factory() as session:
            if not await BacktestJobRepository(session).mark_running(job_id):
                return
            await session.commit()
    except Exception as exc:
        logger.warning("Failed to mark backtest job running: %s", type(exc).__name__)
        return

    try:
        result = await asyncio.to_thread(run_walk_forward, symbol, strategy_profile, days)
    except Exception as exc:
        logger.warning("Backtest job failed: %s", type(exc).__name__)
        async with factory() as session:
            await BacktestJobRepository(session).mark_failed(
                job_id,
                "Simulasi gagal. Periksa simbol dan ketersediaan riwayat candle serta funding.",
            )
            await session.commit()
        return

    async with factory() as session:
        await BacktestJobRepository(session).mark_completed(job_id, result)
        await session.commit()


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
    days = int(req.days if req else 7)
    repo = BacktestJobRepository(session)
    cutoff = _expired_before()
    total_active, user_active = await repo.active_counts(current_user.id, expired_before=cutoff)
    if total_active >= 2 or user_active >= 1:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Simulasi sedang berjalan. Coba lagi setelah selesai.",
        )
    if cutoff is not None:
        await repo.expire_for_user(current_user.id, expired_before=cutoff)
    job_id = secrets.token_hex(8)
    await repo.create_job(
        job_id=job_id,
        user_id=current_user.id,
        symbol=symbol,
        strategy_profile=profile,
        days=days,
    )
    await repo.prune_user_history(current_user.id, keep=50)
    await session.commit()
    background_tasks.add_task(_run_backtest_job, job_id, symbol, profile, days)
    return {"job_id": job_id, "status": "queued"}


@router.get("/api/v1/backtests")
async def list_backtests(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = 10,
):
    safe_limit = max(1, min(int(limit), 50))
    rows = await BacktestJobRepository(session).list_for_user(current_user.id, limit=safe_limit)
    cutoff = _expired_before()
    return {"jobs": [serialize_backtest_job(row, expired_before=cutoff) for row in rows]}


@router.get("/api/v1/backtests/{job_id}")
async def get_backtest(job_id: str, current_user: CurrentUser, session: DBSession):
    job = await BacktestJobRepository(session).get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your job")
    return serialize_backtest_job(job, expired_before=_expired_before())
