"""AI debate and user-scoped history."""

from __future__ import annotations

import asyncio
from typing import Optional

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import DebateRequest
from custom.api.security import rate_limiter
from custom.api.services.access import SESSION_ENCRYPTION, enforce_csrf
from custom.api.services.accounts import compute_domain_isolated_equity, ensure_utc, orm_positions_to_domain, risk_config_from_account
from custom.api.services.market_data import build_snapshot_from_db
from custom.engine.ai_desk import SUPPORTED_MODES, SUPPORTED_STRATEGY_PROFILES, AITradingDesk
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.risk_gate import RiskGate
from custom.storage.repositories import (
    BYOKRepository,
    DebateRepository,
    PortfolioRepository,
    SnapshotRepository,
)

router = APIRouter()


@router.post("/api/v1/desk/debate")
async def desk_debate(
    req: DebateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"debate:{current_user.id}", limit=20, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")

    symbol = req.symbol.strip().upper()
    snap, mkt = await build_snapshot_from_db(
        session,
        symbol,
        allow_live_fetch=req.allow_live_fetch,
    )

    requested_mode = (req.mode or "deterministic").strip().lower()
    api_keys: dict[str, str] = {}
    resolved_mode = "deterministic"

    if requested_mode == "deterministic":
        resolved_mode = "deterministic"
    elif requested_mode == "byok" or requested_mode in ("gemini", "openai", "deepseek", "ollama"):
        byok_repo = BYOKRepository(session, SESSION_ENCRYPTION)
        preferred_provider = (
            (req.provider or ("" if requested_mode == "byok" else requested_mode)).strip().lower()
        )
        candidates = [preferred_provider] if preferred_provider else ["gemini", "openai", "deepseek"]
        chosen_provider: Optional[str] = None
        for prov in candidates:
            if prov == "ollama":
                chosen_provider = "ollama"
                break
            secret = await byok_repo.decrypt_secret(current_user.id, prov)
            if secret:
                api_keys[prov] = secret
                chosen_provider = prov
                break
        if chosen_provider is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mode BYOK dipilih tetapi belum ada kunci API aktif. Simpan kunci di Pengaturan terlebih dahulu.",
            )
        resolved_mode = chosen_provider
    elif requested_mode in SUPPORTED_MODES:
        resolved_mode = requested_mode
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported mode: {req.mode}")

    strategy_profile = (
        req.strategy_profile if req.strategy_profile in SUPPORTED_STRATEGY_PROFILES else "regime_filtered"
    )

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    orm_positions = await port_repo.list_positions(current_user.id)
    snap_repo = SnapshotRepository(session)
    mark_map: dict[str, float] = {symbol: mkt.mark_price}
    for pos in orm_positions:
        psym = pos.symbol.upper()
        if psym not in mark_map:
            prow = await snap_repo.latest_market(psym)
            if prow is not None:
                mark_map[psym] = float(prow.mark_price)

    domain_positions = orm_positions_to_domain(orm_positions, mark_map)
    risk_cfg = risk_config_from_account(account.risk_config_json)
    equity_usd = compute_domain_isolated_equity(account.cash_balance, domain_positions)

    desk = AITradingDesk(
        mode=resolved_mode,
        risk_config=risk_cfg,
        strategy_profile=strategy_profile,
        api_keys=api_keys or None,
    )
    debate = await asyncio.to_thread(
        desk.analyze_symbol,
        snap,
        symbol,
        requested_leverage=req.leverage,
    )
    gate = RiskGate(risk_cfg)
    decision = gate.evaluate(
        proposal=debate.proposal,
        equity_usd=equity_usd,
        **await port_repo.risk_inputs(account, equity_usd),
        open_positions=domain_positions,
        current_funding_hourly=mkt.funding_rate_hourly,
    )
    if account.kill_switch_active and decision.approved:
        decision = decision.model_copy(
            update={
                "approved": False,
                "kill_switch_triggered": True,
                "rejection_reasons": [
                    *decision.rejection_reasons,
                    "Account daily drawdown / emergency kill-switch is active.",
                ],
            }
        )
    result = {
        "symbol": symbol,
        "mode": resolved_mode,
        "analysis_mode": debate.analysis_mode,
        "provider_used": debate.provider_used,
        "strategy_profile": strategy_profile,
        "mark_price": mkt.mark_price,
        "verdict": debate.skeptic_opinion.stance,
        "analyst": debate.analyst_opinion.model_dump(mode="json"),
        "skeptic": debate.skeptic_opinion.model_dump(mode="json"),
        "proposal": debate.proposal.model_dump(mode="json"),
        "notes": list(debate.notes),
        "decision": decision.model_dump(mode="json"),
        "paper_only": PAPER_TRADING_ONLY,
        "live_execution_blocked": LIVE_EXECUTION_HARD_DISABLED,
    }
    drepo = DebateRepository(session)
    await drepo.create_debate_run(
        account.id,
        symbol,
        debate.analyst_opinion.stance,
        debate.skeptic_opinion.stance,
        result,
    )
    await session.commit()
    return result


@router.get("/api/v1/desk/history")
async def desk_history(current_user: CurrentUser, session: DBSession, limit: int = 50):
    drepo = DebateRepository(session)
    runs = await drepo.list_debate_runs(current_user.id, limit=limit)
    return {
        "debates": [
            {
                "symbol": r.symbol,
                "stance": r.stance,
                "result": r.result_json,
                "verdict": r.verdict,
                "created_at": ensure_utc(r.created_at).isoformat(),
            }
            for r in runs
        ]
    }
