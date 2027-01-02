"""AI debate and user-scoped history."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import time
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request, status

from custom.api.deps import CurrentUser, DBSession
from custom.api.schemas import DebateRequest
from custom.api.security import rate_limiter
from custom.api.services.access import SESSION_ENCRYPTION, enforce_csrf
from custom.api.services.accounts import (
    compute_domain_isolated_equity,
    ensure_utc,
    orm_positions_to_domain,
    risk_config_from_account,
)
from custom.api.services.market_data import (
    _fetch_live_perp_market_on_demand,
    build_snapshot_from_db,
)
from custom.data.schemas import MarketWhaleSnapshot, OnChainFlowSummary, PerpMarketData
from custom.engine.ai_desk import SUPPORTED_MODES, SUPPORTED_STRATEGY_PROFILES, AITradingDesk
from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.risk_gate import RiskGate
from custom.logging import get_logger
from custom.storage.repositories import (
    BYOKRepository,
    DebateRepository,
    PortfolioRepository,
    SnapshotRepository,
)

logger = get_logger(__name__)

router = APIRouter()

_SIGNAL_RADAR_CACHE_TTL_SECONDS = 60.0
_SIGNAL_RADAR_MAX_AGE_SECONDS = 600.0
_SIGNAL_RADAR_CACHE: dict[tuple[tuple[str, ...], str, float], tuple[float, dict[str, Any]]] = {}


def _build_signal_reason_id(
    *,
    action: str,
    analyst_stance: str,
    skeptic_verdict: str,
    regime_1h: Optional[str],
    trend_4h: Optional[str],
    adx_1h: Optional[float],
    strategy_profile: str,
    risk_reward: Optional[float],
    vetoed: bool,
) -> str:
    reg = (regime_1h or "unknown").lower()
    t4 = (trend_4h or "neutral").lower()
    if action == "LONG":
        rr_txt = f", R:R 1:{risk_reward:.2f}" if risk_reward is not None else ""
        return f"Setup LONG ({strategy_profile}): tren 4j {t4}, rezim 1j {reg}{rr_txt}."
    if action == "SHORT":
        rr_txt = f", R:R 1:{risk_reward:.2f}" if risk_reward is not None else ""
        return f"Setup SHORT ({strategy_profile}): tren 4j {t4}, rezim 1j {reg}{rr_txt}."
    if vetoed or skeptic_verdict == "VETO":
        return f"HOLD — diveto Skeptic (usulan awal {analyst_stance}, risiko {reg})."
    if reg == "volatile_chop":
        return "HOLD — pasar sedang chop (bergerak liar bolak-balik, rawan stop loss)."
    if reg == "ranging":
        return f"HOLD — pasar sideways/ranging (tren 4j {t4}, belum ada pemicu {strategy_profile})."
    if adx_1h is not None and adx_1h < 22.0:
        return f"HOLD — kekuatan tren lemah (ADX 1j {adx_1h:.1f})."
    return f"HOLD — belum ada pemicu entry bersih ({strategy_profile}, tren 4j {t4})."


def _evaluate_signal_item(
    market: PerpMarketData,
    *,
    source: str,
    strategy_profile: str,
    leverage: float,
) -> dict[str, Any]:
    sym = market.symbol.upper()
    snap = MarketWhaleSnapshot(
        collected_at_utc=datetime.now(timezone.utc),
        source=source,
        symbols=[sym],
        markets={sym: market},
        whales=[],
        onchain_flows=OnChainFlowSummary(status="disabled_no_api_key", reason="Public signal radar"),
    )
    desk = AITradingDesk(mode="deterministic", strategy_profile=strategy_profile)
    debate = desk.analyze_symbol(snap, sym, requested_leverage=leverage)
    proposal = debate.proposal
    analyst = debate.analyst_opinion
    skeptic = debate.skeptic_opinion

    tf_1h = market.timeframes.get("1h")
    tf_4h = market.timeframes.get("4h")
    regime_1h = tf_1h.regime if tf_1h is not None else None
    trend_1h = tf_1h.trend_bias if tf_1h is not None else None
    trend_4h = tf_4h.trend_bias if tf_4h is not None else None
    adx_1h = float(tf_1h.adx_14) if (tf_1h is not None and tf_1h.adx_14 is not None) else None

    vetoed = bool(debate.vetoed_by_skeptic or skeptic.stance == "VETO")
    if proposal.side == "LONG" and not vetoed:
        action = "LONG"
    elif proposal.side == "SHORT" and not vetoed:
        action = "SHORT"
    else:
        action = "HOLD"

    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    stop_distance_pct: Optional[float] = None
    target_distance_pct: Optional[float] = None
    risk_reward: Optional[float] = None

    if action in {"LONG", "SHORT"} and proposal.entry_price and proposal.stop_loss and proposal.take_profit:
        entry_price = float(proposal.entry_price)
        stop_loss = float(proposal.stop_loss)
        take_profit = float(proposal.take_profit)
        stop_dist = abs(entry_price - stop_loss)
        target_dist = abs(take_profit - entry_price)
        if entry_price > 0:
            stop_distance_pct = round((stop_dist / entry_price) * 100.0, 2)
            target_distance_pct = round((target_dist / entry_price) * 100.0, 2)
        if stop_dist > 0:
            risk_reward = round(target_dist / stop_dist, 2)
    else:
        action = "HOLD"

    thesis_raw = (proposal.thesis or analyst.thesis or "").strip()
    thesis = thesis_raw[:220]
    reason_id = _build_signal_reason_id(
        action=action,
        analyst_stance=analyst.stance,
        skeptic_verdict=skeptic.stance,
        regime_1h=regime_1h,
        trend_4h=trend_4h,
        adx_1h=adx_1h,
        strategy_profile=strategy_profile,
        risk_reward=risk_reward,
        vetoed=vetoed,
    )

    return {
        "symbol": sym,
        "action": action,
        "mark_price": float(market.mark_price),
        "entry_price": entry_price,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "stop_distance_pct": stop_distance_pct,
        "target_distance_pct": target_distance_pct,
        "risk_reward": risk_reward,
        "analyst_stance": analyst.stance,
        "skeptic_verdict": skeptic.stance,
        "regime_1h": regime_1h,
        "trend_1h": trend_1h,
        "trend_4h": trend_4h,
        "adx_1h": round(adx_1h, 2) if adx_1h is not None else None,
        "funding_rate_hourly": float(market.funding_rate_hourly),
        "funding_rate_annualized_pct": float(
            market.funding_rate_annualized_pct
            if market.funding_rate_annualized_pct is not None
            else float(market.funding_rate_hourly) * 24.0 * 365.0 * 100.0
        ),
        "reason_id": reason_id,
        "thesis": thesis,
        "source": source,
    }


@router.get("/api/v1/desk/signals")
async def desk_signals(
    request: Request,
    session: DBSession,
    symbols: str = "BTC,ETH,SOL,HYPE,DOGE,SUI,XRP",
    strategy_profile: str = "regime_filtered",
    leverage: float = 3.0,
    refresh: bool = False,
):
    """Public read-only deterministic signal radar (LONG / SHORT / HOLD, $0 LLM cost)."""
    profile = strategy_profile.strip()
    if profile not in SUPPORTED_STRATEGY_PROFILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported strategy_profile '{strategy_profile}'.",
        )
    sym_list = tuple(
        dict.fromkeys(
            s.strip().upper() for s in symbols.split(",") if s.strip() and s.strip().isalnum()
        )
    )[:8]
    if not sym_list:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Minimal 1 simbol valid diperlukan.",
        )
    safe_leverage = round(max(1.0, min(float(leverage), 10.0)), 2)
    cache_key = (sym_list, profile, safe_leverage)
    now_mono = time.monotonic()

    if refresh:
        client_ip = request.client.host if request.client else "unknown"
        if not await rate_limiter.is_allowed(f"desk_signals_refresh:{client_ip}", limit=10, window_seconds=60):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    else:
        cached_entry = _SIGNAL_RADAR_CACHE.get(cache_key)
        if cached_entry is not None and (now_mono - cached_entry[0]) < _SIGNAL_RADAR_CACHE_TTL_SECONDS:
            return {**cached_entry[1], "cached": True}

    now_utc = datetime.now(timezone.utc)
    snap_repo = SnapshotRepository(session)
    resolved: dict[str, tuple[PerpMarketData, str]] = {}
    missing_syms: list[str] = []

    # Step 1: Read DB snapshots sequentially (never share AsyncSession across gather).
    for sym in sym_list:
        row = await snap_repo.latest_market(sym)
        if row is not None and isinstance(row.raw_json, dict) and row.raw_json.get("symbol"):
            age_s = (now_utc - ensure_utc(row.recorded_at_utc)).total_seconds()
            if age_s <= _SIGNAL_RADAR_MAX_AGE_SECONDS:
                try:
                    mkt = PerpMarketData.model_validate(row.raw_json)
                    if mkt.mark_price > 0 and "1h" in mkt.timeframes and "4h" in mkt.timeframes:
                        resolved[sym] = (mkt, row.source or "db_snapshot")
                        continue
                except ValueError as exc:
                    logger.warning("Invalid cached snapshot raw_json for %s: %s", sym, type(exc).__name__)
        missing_syms.append(sym)

    errors: dict[str, str] = {}
    # Step 2: Fetch missing/stale symbols concurrently without touching DB session.
    if missing_syms:
        sem = asyncio.Semaphore(3)

        async def _fetch_missing(sym: str) -> None:
            async with sem:
                try:
                    mkt = await _fetch_live_perp_market_on_demand(sym)
                    resolved[sym] = (mkt, "hyperliquid_on_demand")
                except Exception as exc:
                    logger.warning("Signal radar fetch failed for %s: %s", sym, type(exc).__name__)
                    errors[sym] = str(exc)[:140]

        await asyncio.gather(*[_fetch_missing(s) for s in missing_syms])

    # Step 3: Evaluate deterministically in worker threads.
    order_index = {sym: idx for idx, sym in enumerate(sym_list)}
    signals: list[dict[str, Any]] = []
    for sym in sym_list:
        entry = resolved.get(sym)
        if entry is None:
            continue
        market, src = entry
        try:
            item = await asyncio.to_thread(
                _evaluate_signal_item,
                market,
                source=src,
                strategy_profile=profile,
                leverage=safe_leverage,
            )
            signals.append(item)
        except Exception as exc:
            logger.warning("Signal radar evaluation failed for %s: %s", sym, type(exc).__name__)
            errors[sym] = str(exc)[:140]

    signals.sort(
        key=lambda it: (
            0 if it["action"] in {"LONG", "SHORT"} else 1,
            -(it["adx_1h"] if it["adx_1h"] is not None else -1.0),
            order_index.get(it["symbol"], 999),
        )
    )
    active_count = sum(1 for it in signals if it["action"] in {"LONG", "SHORT"})
    hold_count = len(signals) - active_count

    payload: dict[str, Any] = {
        "strategy_profile": profile,
        "leverage": safe_leverage,
        "scanned_at_utc": now_utc.isoformat(),
        "cached": False,
        "active_count": active_count,
        "hold_count": hold_count,
        "signals": signals,
        "errors": errors,
        "paper_only": PAPER_TRADING_ONLY,
        "live_execution_blocked": LIVE_EXECUTION_HARD_DISABLED,
        "no_auto_promotion": True,
    }
    _SIGNAL_RADAR_CACHE[cache_key] = (now_mono, payload)
    return payload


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
