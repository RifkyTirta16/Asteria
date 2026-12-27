"""User risk settings and BYOK credentials."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import BYOKRequest, RiskConfigRequest
from custom.api.services.access import SESSION_ENCRYPTION, enforce_csrf
from custom.api.services.accounts import ensure_utc, repo_create_audit
from custom.storage.repositories import BYOKRepository, PortfolioRepository

router = APIRouter()


@router.get("/api/v1/settings/risk")
async def settings_risk(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    return account.risk_config_json


@router.put("/api/v1/settings/risk")
async def settings_risk_put(
    req: RiskConfigRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    updates = dict(account.risk_config_json or {})
    if req.max_risk_per_trade_pct is not None:
        updates["max_risk_per_trade_pct"] = req.max_risk_per_trade_pct
    if req.max_leverage is not None:
        updates["max_leverage"] = req.max_leverage
    if req.min_risk_reward is not None:
        updates["min_risk_reward"] = req.min_risk_reward
    account = await port_repo.update_risk_config(current_user.id, updates)
    await repo_create_audit(session, current_user.id, "risk_config_update", detail=account.risk_config_json)
    await session.commit()
    return account.risk_config_json


@router.get("/api/v1/settings/byok")
async def settings_byok_list(current_user: CurrentUser, session: DBSession):
    byok = BYOKRepository(session, SESSION_ENCRYPTION)
    hints = await byok.list_hints(current_user.id)
    return {
        "credentials": [
            {
                "provider": h["provider"],
                "key_hint_last4": h["key_hint_last4"],
                "created_at": ensure_utc(h["created_at"]).isoformat() if h.get("created_at") else None,
            }
            for h in hints
        ]
    }


@router.post("/api/v1/settings/byok")
async def settings_byok(
    req: BYOKRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    byok = BYOKRepository(session, SESSION_ENCRYPTION)
    await byok.store_credential(current_user.id, req.provider, req.secret_key)
    await repo_create_audit(session, current_user.id, "byok_store", target=req.provider)
    await session.commit()
    return {
        "status": "ok",
        "provider": req.provider,
        "key_hint_last4": req.secret_key[-4:] if len(req.secret_key) >= 4 else req.secret_key,
        "note": "Secret key encrypted (AES-256-GCM envelope); plaintext never stored or returned.",
    }


@router.delete("/api/v1/settings/byok/{provider}")
async def settings_byok_delete(
    provider: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    enforce_csrf(request)
    byok = BYOKRepository(session, SESSION_ENCRYPTION)
    revoked = await byok.revoke_credential(current_user.id, provider)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Credential not found")
    await repo_create_audit(session, current_user.id, "byok_revoke", target=provider)
    await session.commit()
    return {"status": "revoked", "provider": provider}
