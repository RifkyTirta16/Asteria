"""Strategy Arena HTTP endpoints for simulation, persistence, replay and regime studies."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Sequence

from fastapi import APIRouter, HTTPException, Query, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import ArenaCompareRequest, ArenaRunCreateRequest
from custom.api.security import rate_limiter
from custom.api.services.access import enforce_csrf
from custom.api.services.accounts import repo_create_audit, risk_config_from_account
from custom.data.historical import fetch_backtest_dataset
from custom.engine.arena import (
    NO_AUTO_PROMOTION,
    PAPER_ARENA_ONLY,
    ArenaManifest,
    ArenaRunResult,
    deserialize_dataset_payload,
    replay_from_manifest,
    run_strategy_arena,
    serialize_dataset_payload,
    validate_run_comparability,
    verify_arena_replay_equivalence,
)
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.replay import PAPER_REPLAY_ONLY, ReplaySnapshotResponse, build_replay_frame
from custom.logging import get_logger
from custom.research.regime_study import RegimeStudy, run_regime_study
from custom.storage.repositories import ArenaRepository, PortfolioRepository

logger = get_logger(__name__)

router = APIRouter()


def load_arena_dataset(symbols: Sequence[str], days: int) -> tuple[dict[str, dict[str, Any]], str]:
    """Fetch strictly closed Hyperliquid candles & hourly funding for Arena comparison."""
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    dataset = fetch_backtest_dataset(
        symbols=list(symbols),
        days=days,
        timeframes=("1h", "4h"),
        end_time_utc=end,
    )
    return dataset, "hyperliquid_public"


@router.post("/api/v1/arena/runs")
async def create_arena_run(
    req: ArenaRunCreateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if not (
        PAPER_ARENA_ONLY
        and NO_AUTO_PROMOTION
        and PAPER_TRADING_ONLY
        and PAPER_COPILOT_ONLY
        and LIVE_EXECUTION_HARD_DISABLED
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")

    if not await rate_limiter.is_allowed(f"arena:{current_user.id}", limit=6, window_seconds=60):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Terlalu banyak permintaan Strategy Arena. Coba lagi sebentar lagi.",
        )

    cleaned_symbols = [s.strip().upper() for s in req.symbols if s.strip()]
    if not cleaned_symbols or any(not s.isalnum() or len(s) > 24 for s in cleaned_symbols):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Simbol tidak valid.")

    dedup_profiles = list(dict.fromkeys(req.profiles))
    if len(dedup_profiles) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pilih minimal 2 profil strategi berbeda untuk dibandingkan.",
        )

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    risk_cfg = risk_config_from_account(account.risk_config_json)

    try:
        dataset, source_label = await asyncio.to_thread(load_arena_dataset, cleaned_symbols, req.days)
    except Exception as exc:
        logger.warning("Arena dataset fetch failed for symbols=%s: %r", cleaned_symbols, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gagal mengambil riwayat candle & funding pasar publik untuk Strategy Arena.",
        )

    try:
        result = await asyncio.to_thread(
            run_strategy_arena,
            dataset,
            symbols=cleaned_symbols,
            profiles=dedup_profiles,
            dataset_source=source_label,
            risk_config=risk_cfg,
            initial_balance_usd=req.initial_balance_usd,
            slippage_bps=req.slippage_bps,
            taker_fee_bps=req.taker_fee_bps,
            requested_leverage=req.requested_leverage,
            train_ratio=req.train_ratio,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    dataset_payload = serialize_dataset_payload(dataset, cleaned_symbols)
    arena_repo = ArenaRepository(session)
    saved = await arena_repo.save_run(
        user_id=current_user.id,
        result=result,
        dataset_payload=dataset_payload,
    )
    await repo_create_audit(
        session,
        current_user.id,
        "arena_run_created",
        target=saved.run_id,
        detail={
            "symbols": cleaned_symbols,
            "profiles": dedup_profiles,
            "dataset_hash": saved.dataset_hash,
            "incomplete": saved.incomplete,
        },
    )
    await session.commit()
    return saved.result_json


@router.get("/api/v1/arena/runs")
async def list_arena_runs(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = Query(default=20, ge=1, le=50),
):
    arena_repo = ArenaRepository(session)
    items = await arena_repo.list_runs(current_user.id, limit=limit)
    return {
        "items": items,
        "paper_only": True,
        "no_auto_promotion": True,
    }


@router.get("/api/v1/arena/runs/{run_id}")
async def get_arena_run(
    run_id: str,
    current_user: CurrentUser,
    session: DBSession,
):
    arena_repo = ArenaRepository(session)
    row = await arena_repo.get_run(current_user.id, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arena run not found.")
    return row.result_json


@router.post("/api/v1/arena/runs/{run_id}/verify-replay")
async def verify_arena_run_replay(
    run_id: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    arena_repo = ArenaRepository(session)
    row = await arena_repo.get_run(current_user.id, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arena run not found.")
    if not row.dataset_json:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dataset beku tidak tersimpan pada run ini untuk replay otomatis.",
        )

    original = ArenaRunResult.model_validate(row.result_json)
    dataset = deserialize_dataset_payload(row.dataset_json)

    try:
        replayed = await asyncio.to_thread(replay_from_manifest, original.manifest, dataset)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    verification = verify_arena_replay_equivalence(original, replayed)
    return verification.model_dump(mode="json")


@router.get(
    "/api/v1/arena/runs/{run_id}/replay",
    responses={
        400: {"description": "Invalid replay cursor or symbol"},
        401: {"description": "Authentication required"},
        403: {"description": "Live execution blocked"},
        404: {"description": "Arena run not found for this account"},
        409: {"description": "Missing or inconsistent frozen dataset"},
    },
)
async def get_arena_replay_frame(
    run_id: str,
    current_user: CurrentUser,
    session: DBSession,
    cursor: int = Query(default=0, ge=0),
    symbol: str | None = Query(default=None, max_length=24),
) -> ReplaySnapshotResponse:
    """Return a single zero-lookahead replay frame for a saved Arena run."""
    if not (
        PAPER_REPLAY_ONLY
        and PAPER_ARENA_ONLY
        and NO_AUTO_PROMOTION
        and PAPER_TRADING_ONLY
        and PAPER_COPILOT_ONLY
        and LIVE_EXECUTION_HARD_DISABLED
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")

    row = await ArenaRepository(session).get_run(current_user.id, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arena run not found.")
    if not row.dataset_json:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Dataset beku tidak tersedia untuk replay interaktif.",
        )

    try:
        original = ArenaRunResult.model_validate(row.result_json)
        dataset = deserialize_dataset_payload(row.dataset_json)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Data Arena tidak valid untuk replay interaktif.",
        ) from exc

    try:
        return await asyncio.to_thread(
            build_replay_frame,
            original,
            dataset,
            cursor=cursor,
            symbol=symbol,
        )
    except ValueError as exc:
        msg = str(exc)
        code = status.HTTP_409_CONFLICT if "hash mismatch" in msg.lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=msg) from exc


@router.post(
    "/api/v1/arena/runs/{run_id}/regime-study",
    responses={
        401: {"description": "Authentication required"},
        403: {"description": "Invalid CSRF token"},
        404: {"description": "Arena run not found for this account"},
        409: {"description": "Incomplete or inconsistent frozen run"},
        429: {"description": "Study rate limit exceeded"},
    },
)
async def study_arena_regimes(
    run_id: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
) -> RegimeStudy:
    """Compare the reference and guarded policies without changing the saved run."""
    enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"regime-study:{current_user.id}", limit=3, window_seconds=60):
        raise HTTPException(status_code=429, detail="Batas studi rezim tercapai. Coba lagi nanti.")
    row = await ArenaRepository(session).get_run(current_user.id, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Arena run not found.")
    if not row.dataset_json:
        raise HTTPException(status_code=409, detail="Dataset beku tidak tersedia untuk studi rezim.")

    try:
        manifest = ArenaManifest.model_validate(row.manifest_json)
        dataset = deserialize_dataset_payload(row.dataset_json)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise HTTPException(status_code=409, detail="Data Arena tidak valid.") from exc

    try:
        return await asyncio.to_thread(run_regime_study, manifest, dataset)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/v1/arena/compare")
async def compare_arena_runs(
    req: ArenaCompareRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    arena_repo = ArenaRepository(session)
    row_a = await arena_repo.get_run(current_user.id, req.run_id_a)
    row_b = await arena_repo.get_run(current_user.id, req.run_id_b)
    if row_a is None or row_b is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arena run not found.")

    manifest_a = ArenaManifest.model_validate(row_a.manifest_json)
    manifest_b = ArenaManifest.model_validate(row_b.manifest_json)
    report = validate_run_comparability(manifest_a, manifest_b)
    return report.model_dump(mode="json")


@router.delete("/api/v1/arena/runs/{run_id}")
async def delete_arena_run(
    run_id: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    arena_repo = ArenaRepository(session)
    deleted = await arena_repo.delete_run(current_user.id, run_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Arena run not found.")
    await repo_create_audit(session, current_user.id, "arena_run_deleted", target=run_id)
    await session.commit()
    return {"deleted": True, "run_id": run_id}
