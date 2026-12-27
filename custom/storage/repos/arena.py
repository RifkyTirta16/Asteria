"""User-scoped persistence repository for M5 Strategy Arena runs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, delete, desc, select

from custom.engine.arena import ArenaRunResult
from custom.storage.models import ArenaRun
from custom.storage.repos.base import RepositoryBase, _token_hex, _utc_now


def _iso_utc(dt: datetime) -> str:
    utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc.isoformat()


def serialize_arena_run_summary(row: ArenaRun) -> dict[str, Any]:
    result_dict = row.result_json or {}
    manifest_dict = row.manifest_json or {}
    participants = result_dict.get("participants") or []
    profile_summaries = []
    for p in participants:
        oos = p.get("out_of_sample") or {}
        overall = p.get("overall") or {}
        profile_summaries.append(
            {
                "profile": p.get("profile"),
                "oos_net_return_pct": oos.get("net_return_pct"),
                "oos_max_drawdown_pct": oos.get("max_drawdown_pct"),
                "oos_total_trades": oos.get("total_trades"),
                "oos_low_sample_size": oos.get("low_sample_size"),
                "overall_net_return_pct": overall.get("net_return_pct"),
                "overall_total_trades": overall.get("total_trades"),
            }
        )
    return {
        "run_id": row.run_id,
        "status": row.status,
        "symbols": list(row.symbols_json or []),
        "profiles": list(row.profiles_json or []),
        "dataset_hash": row.dataset_hash,
        "assumptions_fingerprint": row.assumptions_fingerprint,
        "incomplete": bool(row.incomplete),
        "start_utc": manifest_dict.get("start_utc"),
        "split_utc": manifest_dict.get("split_utc"),
        "end_utc": manifest_dict.get("end_utc"),
        "slippage_bps": manifest_dict.get("slippage_bps"),
        "taker_fee_bps": manifest_dict.get("taker_fee_bps"),
        "has_replay_dataset": row.dataset_json is not None,
        "profile_summaries": profile_summaries,
        "created_at": _iso_utc(row.created_at),
    }


class ArenaRepository(RepositoryBase):
    """Per-user Strategy Arena run storage with strict anti-IDOR `user_id` isolation."""

    async def save_run(
        self,
        *,
        user_id: int,
        result: ArenaRunResult,
        dataset_payload: Optional[dict[str, Any]] = None,
    ) -> ArenaRun:
        run_id = result.manifest.run_id
        # Ensure unique run_id across repeated identical runs or distinct accounts.
        existing = (
            await self.session.execute(select(ArenaRun.id).where(ArenaRun.run_id == run_id))
        ).scalar_one_or_none()
        if existing is not None:
            run_id = f"{run_id[:48]}-{_token_hex(4)}"

        manifest_dict = result.manifest.model_dump(mode="json")
        manifest_dict["run_id"] = run_id
        result_dict = result.model_dump(mode="json")
        result_dict["manifest"] = manifest_dict

        row = ArenaRun(
            run_id=run_id,
            user_id=user_id,
            status="incomplete" if result.manifest.incomplete else "completed",
            symbols_json=list(result.manifest.symbols),
            profiles_json=list(result.manifest.profiles),
            dataset_hash=result.manifest.dataset_hash,
            assumptions_fingerprint=result.manifest.assumptions_fingerprint,
            incomplete=bool(result.manifest.incomplete),
            manifest_json=manifest_dict,
            result_json=result_dict,
            dataset_json=dataset_payload,
            created_at=_utc_now(),
        )
        self.session.add(row)
        await self.session.flush()
        await self.session.refresh(row)
        return row

    async def list_runs(self, user_id: int, *, limit: int = 20) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 50))
        rows = (
            await self.session.execute(
                select(ArenaRun)
                .where(ArenaRun.user_id == user_id)
                .order_by(desc(ArenaRun.created_at), desc(ArenaRun.id))
                .limit(safe_limit)
            )
        ).scalars().all()
        return [serialize_arena_run_summary(r) for r in rows]

    async def get_run(self, user_id: int, run_id: str) -> Optional[ArenaRun]:
        return (
            await self.session.execute(
                select(ArenaRun).where(
                    and_(ArenaRun.user_id == user_id, ArenaRun.run_id == run_id)
                )
            )
        ).scalar_one_or_none()

    async def delete_run(self, user_id: int, run_id: str) -> bool:
        res = await self.session.execute(
            delete(ArenaRun).where(
                and_(ArenaRun.user_id == user_id, ArenaRun.run_id == run_id)
            )
        )
        await self.session.flush()
        return int(res.rowcount or 0) > 0


__all__ = ["ArenaRepository", "serialize_arena_run_summary"]
