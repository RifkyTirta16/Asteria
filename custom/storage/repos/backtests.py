"""Persistent per-user backtest job repository (SQLite & PostgreSQL)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import delete, func, select, update

from custom.storage.models import BacktestJob
from custom.storage.repos.base import RepositoryBase, _utc_now

_INTERRUPTED_ERROR = "Simulasi terhenti saat layanan dimulai ulang. Jalankan ulang simulasi."
_TIMEOUT_ERROR = "Batas waktu simulasi terlewati. Jalankan ulang simulasi."
_ACTIVE = ("queued", "running")


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def serialize_backtest_job(job: BacktestJob, *, expired_before: datetime | None = None) -> dict[str, Any]:
    # Reads never modify a job. The next submission persists the timeout.
    expired = (expired_before is not None and job.status in _ACTIVE
               and _ensure_utc(job.created_at_utc) <= expired_before)
    return {
        "job_id": job.job_id,
        "user_id": int(job.user_id),
        "symbol": job.symbol,
        "strategy_profile": job.strategy_profile,
        "days": int(job.days),
        "status": "failed" if expired else job.status,
        "created_at": _ensure_utc(job.created_at_utc).isoformat(),
        "completed_at": _ensure_utc(job.completed_at_utc).isoformat() if job.completed_at_utc else None,
        "result": job.result_json,
        "error": _TIMEOUT_ERROR if expired else job.error,
    }


class BacktestJobRepository(RepositoryBase):
    async def create_job(
        self,
        *,
        job_id: str,
        user_id: int,
        symbol: str,
        strategy_profile: str,
        days: int,
        now_utc: datetime | None = None,
    ) -> BacktestJob:
        row = BacktestJob(
            job_id=job_id,
            user_id=user_id,
            symbol=symbol.strip().upper(),
            strategy_profile=strategy_profile.strip(),
            days=int(days),
            status="queued",
            result_json=None,
            error=None,
            created_at_utc=_ensure_utc(now_utc) if now_utc is not None else _utc_now(),
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def get_job(self, job_id: str) -> Optional[BacktestJob]:
        result = await self.session.execute(
            select(BacktestJob).where(BacktestJob.job_id == job_id).limit(1)
        )
        return result.scalar_one_or_none()

    async def list_for_user(self, user_id: int, *, limit: int = 20) -> list[BacktestJob]:
        safe_limit = max(1, min(int(limit), 50))
        result = await self.session.execute(
            select(BacktestJob)
            .where(BacktestJob.user_id == user_id)
            .order_by(BacktestJob.created_at_utc.desc(), BacktestJob.job_id.desc())
            .limit(safe_limit)
        )
        return list(result.scalars().all())

    async def active_counts(self, user_id: int, *, expired_before: datetime | None = None) -> tuple[int, int]:
        active = select(func.count(BacktestJob.job_id)).where(BacktestJob.status.in_(_ACTIVE))
        if expired_before is not None:
            active = active.where(BacktestJob.created_at_utc > expired_before)
        total_active = await self.session.scalar(active)
        user_active = await self.session.scalar(active.where(BacktestJob.user_id == user_id))
        return int(total_active or 0), int(user_active or 0)

    async def expire_for_user(self, user_id: int, *, expired_before: datetime) -> None:
        await self.session.execute(
            update(BacktestJob)
            .where(
                BacktestJob.user_id == user_id,
                BacktestJob.status.in_(_ACTIVE),
                BacktestJob.created_at_utc <= expired_before,
            )
            .values(status="failed", error=_TIMEOUT_ERROR, completed_at_utc=_utc_now())
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()

    async def mark_running(self, job_id: str) -> bool:
        result = await self.session.execute(
            update(BacktestJob)
            .where(BacktestJob.job_id == job_id, BacktestJob.status == "queued")
            .values(status="running")
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()
        return result.rowcount == 1

    async def mark_completed(
        self,
        job_id: str,
        result_json: dict[str, Any],
        *,
        now_utc: datetime | None = None,
    ) -> None:
        done_at = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        await self.session.execute(
            update(BacktestJob)
            .where(BacktestJob.job_id == job_id, BacktestJob.status.in_(_ACTIVE))
            .values(
                status="completed",
                result_json=result_json,
                error=None,
                completed_at_utc=done_at,
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()

    async def mark_failed(
        self,
        job_id: str,
        error: str,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        done_at = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        await self.session.execute(
            update(BacktestJob)
            .where(BacktestJob.job_id == job_id, BacktestJob.status.in_(_ACTIVE))
            .values(
                status="failed",
                error=error,
                completed_at_utc=done_at,
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()

    async def prune_user_history(self, user_id: int, *, keep: int = 50) -> int:
        safe_keep = max(1, int(keep))
        finished_ids = (
            await self.session.execute(
                select(BacktestJob.job_id)
                .where(
                    BacktestJob.user_id == user_id,
                    BacktestJob.status.in_(("completed", "failed")),
                )
                .order_by(BacktestJob.created_at_utc.desc(), BacktestJob.job_id.desc())
            )
        ).scalars().all()
        to_delete = list(finished_ids[safe_keep:])
        if not to_delete:
            return 0
        res = await self.session.execute(
            delete(BacktestJob)
            .where(
                BacktestJob.user_id == user_id,
                BacktestJob.job_id.in_(to_delete),
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()
        return int(res.rowcount or 0)

    async def reconcile_interrupted(
        self,
        *,
        now_utc: datetime | None = None,
        stale_minutes: int = 0,
    ) -> int:
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        cutoff = now - timedelta(minutes=max(0, int(stale_minutes)))
        res = await self.session.execute(
            update(BacktestJob)
            .where(
                BacktestJob.status.in_(("queued", "running")),
                BacktestJob.created_at_utc <= cutoff,
            )
            .values(
                status="failed",
                error=_INTERRUPTED_ERROR,
                completed_at_utc=now,
            )
            .execution_options(synchronize_session=False)
        )
        await self.session.flush()
        return int(res.rowcount or 0)


__all__ = ["BacktestJobRepository", "serialize_backtest_job"]
