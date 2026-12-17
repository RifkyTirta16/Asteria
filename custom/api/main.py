"""FastAPI backend untuk Asteria (Fase 7).

Membungkus engine `custom/` (`AITradingDesk`, `RiskGate`, `PaperTrader`,
`WalkForwardBacktester`, `CopilotManager`) tanpa duplikasi logika. 100% paper
trading; eksekusi non-paper diblokir keras (`LIVE_EXECUTION_HARD_DISABLED`).
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import math
import os
from pathlib import Path
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from custom.logging import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)

import redis.asyncio as aioredis
from sqlalchemy import text
from fastapi import (
    BackgroundTasks,
    FastAPI,
    WebSocket,
    WebSocketDisconnect,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field

from custom.data.analytics import compute_correlation_and_vol_matrix
from custom.data.collector import collect_market_whale_snapshot
from custom.data.hyperliquid import (
    TIMEFRAME_INTERVAL_MS,
    compute_timeframe_indicators,
    fetch_candles,
    fetch_l2_book_levels,
    fetch_universe_screener,
)
from custom.data.news import fetch_live_crypto_news
from custom.data.schemas import (
    MarketWhaleSnapshot,
    OnChainFlowSummary,
    OrderbookSummary,
    PerpMarketData,
    WhalePosition,
    WhaleWalletSnapshot,
)
from custom.engine.ai_desk import AITradingDesk, SUPPORTED_MODES, SUPPORTED_STRATEGY_PROFILES
from custom.engine.alerts import evaluate_rule_condition
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    evaluate_graduation_gate,
)
from custom.engine.models import (
    BacktestReport,
    PaperPosition as DomainPaperPosition,
    RiskConfig,
    TradeProposal,
)
from custom.engine.paper_trader import PAPER_TRADING_ONLY
from custom.engine.risk_gate import RiskGate
from custom.storage.db import create_all as db_create_all, get_database_url, get_session_factory
from custom.storage.repositories import (
    UserRepository,
    BYOKRepository,
    PortfolioRepository,
    CopilotRepository,
    DebateRepository,
    SnapshotRepository,
    WatchlistAlertRepository,
    JournalRepository,
)
from custom.storage.encryption import EnvelopeEncryption
from custom.workers.market_ingestor import REDIS_CHANNEL
from custom.api.research_jobs import run_walk_forward
from custom.api.security import (
    hash_password,
    verify_password,
    hash_token,
    is_valid_email,
    create_access_token,
    encode_refresh_token,
    decode_token,
    generate_csrf_token,
    constant_time_compare,
    rate_limiter,
    client_ip,
    _COOKIE_NAME,
    _REFRESH_COOKIE_NAME,
    _CSRF_COOKIE_NAME,
)
from custom.api.deps import CurrentUser, DBSession

_MAX_DRIFT_BPS = 30.0
_SLIPPAGE_BPS = 5.0
_TAKER_FEE_BPS = 5.0
_DEFAULT_SYMBOLS = ("BTC", "ETH", "SOL")
_REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"

_websocket_clients: set[WebSocket] = set()
_redis_client: Optional[aioredis.Redis] = None
_redis_listener_task: Optional[asyncio.Task[None]] = None
_IS_VERCEL: bool = bool(os.getenv("VERCEL"))
_serverless_bootstrapped: bool = False
_serverless_bootstrap_lock = asyncio.Lock()
_serverless_seed_lock = asyncio.Lock()
_serverless_last_seed_mono: float = 0.0
_SERVERLESS_SEED_TTL_SECONDS = 45.0


async def _ensure_serverless_db_ready() -> None:
    global _serverless_bootstrapped
    if _serverless_bootstrapped:
        return
    async with _serverless_bootstrap_lock:
        if _serverless_bootstrapped:
            return
        # Idempotently ensures all 18 tables exist on both Neon Postgres & ephemeral SQLite
        await db_create_all()
        _serverless_bootstrapped = True


async def _ensure_serverless_live_snapshots(session: Any) -> None:
    """On Vercel serverless (no persistent ingestor daemon), seed real Hyperliquid data lazily."""
    global _serverless_last_seed_mono
    if not _IS_VERCEL:
        return
    await _ensure_serverless_db_ready()
    now_mono = time.monotonic()
    if _serverless_last_seed_mono > 0.0 and (now_mono - _serverless_last_seed_mono) < _SERVERLESS_SEED_TTL_SECONDS:
        return
    async with _serverless_seed_lock:
        now_mono = time.monotonic()
        if _serverless_last_seed_mono > 0.0 and (now_mono - _serverless_last_seed_mono) < _SERVERLESS_SEED_TTL_SECONDS:
            return
        try:
            snapshot = await asyncio.to_thread(
                collect_market_whale_snapshot,
                symbols=list(_DEFAULT_SYMBOLS),
                include_etherscan=False,
            )
        except Exception as exc:
            logger.warning("Serverless Hyperliquid live seed failed: %r", exc)
            return

        repo = SnapshotRepository(session)
        for sym, market in (snapshot.markets or {}).items():
            await repo.add_market_snapshot(
                symbol=sym,
                source="hyperliquid_serverless",
                mark_price=market.mark_price,
                funding_rate_hourly=market.funding_rate_hourly,
                open_interest_usd=market.open_interest_usd,
                volume_24h_usd=market.volume_24h_usd,
                spread_bps=market.orderbook.spread_bps,
                imbalance_ratio=market.orderbook.imbalance_ratio,
                regime_1h=(market.timeframes.get("1h").regime if market.timeframes.get("1h") else None),
                raw_json=market.model_dump(mode="json"),
            )
            await repo.add_orderbook_l2(
                symbol=sym,
                best_bid=market.orderbook.best_bid,
                best_ask=market.orderbook.best_ask,
                spread_bps=market.orderbook.spread_bps,
                imbalance_ratio=market.orderbook.imbalance_ratio,
                bid_depth_usd=market.orderbook.bid_notional_top_n,
                ask_depth_usd=market.orderbook.ask_notional_top_n,
                raw_json=market.orderbook.model_dump(mode="json"),
            )
        for whale in (snapshot.whales or []):
            await repo.add_whale_position(
                address=whale.wallet,
                label=whale.label,
                wallet_type=whale.wallet_type,
                account_value_usd=whale.account_value_usd,
                total_notional_usd=whale.total_notional_usd,
                positions_json=[p.model_dump(mode="json") for p in (whale.positions or [])],
                fetch_error=whale.fetch_error,
            )
        await session.commit()
        _serverless_last_seed_mono = time.monotonic()


async def _broadcast(payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, default=str, allow_nan=False)
    dead: list[WebSocket] = []
    for ws in list(_websocket_clients):
        try:
            await ws.send_text(encoded)
        except Exception as exc:
            logger.debug("Removing disconnected WS client: %r", exc)
            dead.append(ws)
    for ws in dead:
        _websocket_clients.discard(ws)


async def _redis_pubsub_loop(client: aioredis.Redis) -> None:
    pubsub = client.pubsub()
    try:
        await pubsub.subscribe(REDIS_CHANNEL)
        logger.info("Subscribed FastAPI WS fan-out to Redis channel %s", REDIS_CHANNEL)
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            raw_data = message.get("data")
            try:
                if isinstance(raw_data, bytes):
                    raw_data = raw_data.decode("utf-8")
                parsed = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                if isinstance(parsed, dict):
                    await _broadcast(parsed)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                logger.warning("Ignoring malformed Redis pub/sub payload: %r", exc)
    except asyncio.CancelledError:
        logger.debug("Redis pub/sub listener cancelled on shutdown")
        raise
    except Exception as exc:
        logger.warning("Redis pub/sub listener terminated: %r", exc)
    finally:
        try:
            await pubsub.unsubscribe(REDIS_CHANNEL)
            await pubsub.aclose()
        except Exception as exc:
            logger.debug("Redis pubsub cleanup error: %r", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _redis_client, _redis_listener_task
    # Ensure newly added SQLite tables exist idempotently on local dev startup
    if get_database_url().startswith("sqlite"):
        try:
            await db_create_all()
        except Exception as exc:
            logger.warning("SQLite schema bootstrap warning: %r", exc)
    redis_url = os.getenv("REDIS_URL", "").strip()
    if redis_url:
        try:
            client = aioredis.from_url(redis_url)
            await client.ping()
            _redis_client = client
            rate_limiter._redis = client
            _redis_listener_task = asyncio.create_task(_redis_pubsub_loop(client))
        except Exception as exc:
            logger.warning("Redis unavailable at startup (%s); WS fan-out & rate limiter degraded to local mode", exc)
            _redis_client = None
    local_stream: Optional[asyncio.Task[None]] = None
    if not _IS_VERCEL:
        local_stream = asyncio.create_task(_stream_local_snapshots())
    try:
        yield
    finally:
        if local_stream is not None:
            local_stream.cancel()
            await asyncio.gather(local_stream, return_exceptions=True)
        if _redis_listener_task is not None:
            _redis_listener_task.cancel()
            try:
                await _redis_listener_task
            except asyncio.CancelledError:
                logger.debug("Redis listener task cancelled cleanly")
            _redis_listener_task = None
        if _redis_client is not None:
            rate_limiter._redis = None
            await _redis_client.aclose()
            _redis_client = None


app = FastAPI(
    title="Asteria Crypto Futures AI & Whale Terminal (Paper Only)",
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# CORS & security headers
# ---------------------------------------------------------------------------

CORS_ORIGINS = [
    o.strip()
    for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
    if o.strip()
]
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

_SESSION_ENCRYPTION = (
    EnvelopeEncryption.from_env()
    if os.getenv("ASTERIA_MASTER_KEY")
    else EnvelopeEncryption()
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if _IS_VERCEL:
        await _ensure_serverless_db_ready()
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Paper-Trading"] = "true"
    return response


# ---------------------------------------------------------------------------
# Pydantic contracts (all strict: ConfigDict(allow_inf_nan=False))
# ---------------------------------------------------------------------------


class RegisterRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    email: str
    password: str = Field(min_length=8)


class LoginRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    email: str
    password: str


class DebateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbol: str = "BTC"
    mode: str = "deterministic"  # deterministic | byok | gemini | openai | deepseek | ollama
    provider: Optional[str] = None
    strategy_profile: Literal[
        "regime_filtered",
        "baseline_legacy",
        "range_mean_reversion",
        "structural_trend_v2",
    ] = "regime_filtered"
    leverage: float = Field(default=3.0, ge=1.0, le=10.0)
    allow_live_fetch: bool = False


class RiskConfigRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    max_risk_per_trade_pct: Optional[float] = Field(default=None, gt=0.0, le=0.02)
    max_leverage: Optional[float] = Field(default=None, ge=1.0, le=10.0)
    min_risk_reward: Optional[float] = Field(default=None, ge=2.0)


class BYOKRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    provider: Literal["gemini", "openai", "deepseek", "ollama"]
    secret_key: str = Field(min_length=1)


class CopilotPrepareRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbol: str = "BTC"
    side: Literal["LONG", "SHORT"] = "LONG"
    leverage: float = Field(default=3.0, ge=1.0, le=10.0)
    stop_loss: Optional[float] = Field(default=None, gt=0.0)
    take_profit: Optional[float] = Field(default=None, gt=0.0)
    allow_live_fetch: bool = False


class CopilotConfirmRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    ticket_id: str
    confirm_token: str
    current_mark_price: Optional[float] = Field(default=None, gt=0.0)


class ClosePositionRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    exit_price: Optional[float] = Field(default=None, gt=0.0)


class KillSwitchRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    active: bool


class BacktestCreateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbol: str = Field(default="BTC", pattern=r"^[A-Za-z0-9]{1,24}$")
    days: Literal[7, 14, 30] = 7
    strategy_profile: Literal[
        "regime_filtered",
        "baseline_legacy",
        "range_mean_reversion",
        "structural_trend_v2",
    ] = "regime_filtered"


AlertConditionLiteral = Literal[
    "PRICE_ABOVE",
    "PRICE_BELOW",
    "FUNDING_APR_ABOVE",
    "FUNDING_APR_BELOW",
    "CHANGE_24H_ABOVE",
    "CHANGE_24H_BELOW",
]


class WatchlistAddRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbol: str = Field(min_length=1, max_length=24)
    note: str = Field(default="", max_length=160)


class AlertRuleCreateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbol: str = Field(min_length=1, max_length=24)
    condition: AlertConditionLiteral
    threshold: float
    note: str = Field(default="", max_length=160)
    cooldown_seconds: int = Field(default=300, ge=30, le=86400)


class AlertRuleToggleRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    is_active: bool


class TradeJournalRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    strategy_tag: str = Field(default="manual", max_length=48)
    emotion_tag: str = Field(default="disciplined", max_length=32)
    notes: str = Field(default="", max_length=2000)


# ---------------------------------------------------------------------------
# Helpers: Real DB -> Domain Objects (ZERO fabricated prices)
# ---------------------------------------------------------------------------


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _compute_whale_health_metrics(positions_json: list[dict[str, Any]]) -> dict[str, Any]:
    long_total = 0.0
    long_uw = 0.0
    short_total = 0.0
    short_uw = 0.0
    for pos in positions_json or []:
        notional = abs(float(pos.get("notional_usd") or 0.0))
        if notional <= 0.0:
            continue
        side = str(pos.get("side") or "").upper()
        upnl = float(pos.get("unrealized_pnl_usd") or 0.0)
        is_uw = bool(pos.get("is_underwater")) if "is_underwater" in pos else (upnl < 0.0)
        if side == "LONG":
            long_total += notional
            if is_uw:
                long_uw += notional
        elif side == "SHORT":
            short_total += notional
            if is_uw:
                short_uw += notional

    uw_long_pct = round((long_uw / long_total) * 100.0, 2) if long_total > 0.0 else 0.0
    uw_short_pct = round((short_uw / short_total) * 100.0, 2) if short_total > 0.0 else 0.0
    total = long_total + short_total
    if total <= 0.0:
        quality = "neutral"
    elif (long_total >= short_total and uw_long_pct > 50.0) or (short_total > long_total and uw_short_pct > 50.0):
        quality = "underwater_bagholders"
    elif (long_total > 0.0 and uw_long_pct <= 25.0) or (short_total > 0.0 and uw_short_pct <= 25.0):
        quality = "high"
    else:
        quality = "mixed"
    return {
        "underwater_long_pct": uw_long_pct,
        "underwater_short_pct": uw_short_pct,
        "signal_quality": quality,
    }


def _risk_config_from_account(account_cfg: Optional[dict[str, Any]]) -> RiskConfig:
    base = RiskConfig.from_env()
    cfg = account_cfg or {}
    updates: dict[str, Any] = {}
    if "max_risk_per_trade_pct" in cfg:
        val = float(cfg["max_risk_per_trade_pct"])
        if math.isfinite(val) and 0.0 < val <= 0.02:
            updates["max_risk_per_trade_pct"] = val
    if "max_leverage" in cfg:
        val = float(cfg["max_leverage"])
        if math.isfinite(val) and 1.0 <= val <= 10.0:
            updates["max_leverage"] = val
    if "min_risk_reward" in cfg:
        val = float(cfg["min_risk_reward"])
        if math.isfinite(val) and val >= 2.0:
            updates["min_risk_reward"] = val
    return base.model_copy(update=updates)


def _orm_positions_to_domain(
    orm_positions: list[Any],
    mark_prices: dict[str, float],
) -> list[DomainPaperPosition]:
    domain_positions: list[DomainPaperPosition] = []
    for pos in orm_positions:
        sym = pos.symbol.upper()
        mark = mark_prices.get(sym, float(pos.entry_price))
        notional = float(pos.entry_price) * float(pos.size_coins)
        margin = max(1e-6, float(pos.margin_locked_usd))
        lev = max(1.0, min(10.0, notional / margin))
        sl = float(pos.stop_loss) if pos.stop_loss is not None else (
            float(pos.entry_price) * 0.98 if pos.side.upper() == "LONG" else float(pos.entry_price) * 1.02
        )
        tp = float(pos.take_profit) if pos.take_profit is not None else (
            float(pos.entry_price) * 1.04 if pos.side.upper() == "LONG" else float(pos.entry_price) * 0.96
        )
        liq = float(pos.liquidation_price) if pos.liquidation_price is not None else (
            float(pos.entry_price) * (1.0 - 0.9 / lev) if pos.side.upper() == "LONG" else float(pos.entry_price) * (1.0 + 0.9 / lev)
        )
        if pos.side.upper() == "LONG":
            upnl = (mark - float(pos.entry_price)) * float(pos.size_coins)
        else:
            upnl = (float(pos.entry_price) - mark) * float(pos.size_coins)
        domain_positions.append(
            DomainPaperPosition(
                position_id=f"POS-{pos.id}",
                symbol=sym,
                side="LONG" if pos.side.upper() == "LONG" else "SHORT",
                entry_price=float(pos.entry_price),
                size_coins=float(pos.size_coins),
                notional_usd=max(1e-6, notional),
                leverage=lev,
                margin_used_usd=margin,
                stop_loss=sl,
                take_profit=tp,
                liquidation_price=max(1e-6, liq),
                opened_at_utc=_ensure_utc(pos.opened_at_utc),
                mark_price=mark,
                unrealized_pnl_usd=upnl,
                entry_fee_usd=notional * (_TAKER_FEE_BPS / 10_000.0),
                entry_slippage_usd=0.0,
            )
        )
    return domain_positions


_ONDEMAND_CACHE_TTL_SECONDS = 15.0
_ondemand_market_cache: dict[str, tuple[float, PerpMarketData]] = {}


async def _fetch_live_perp_market_on_demand(symbol: str) -> PerpMarketData:
    """Build a real PerpMarketData on demand for any active Hyperliquid contract."""
    sym = symbol.strip().upper()
    now_mono = time.monotonic()
    cached = _ondemand_market_cache.get(sym)
    if cached is not None and (now_mono - cached[0]) < _ONDEMAND_CACHE_TTL_SECONDS:
        return cached[1]

    scr_rows, _ = await _get_screener_rows()
    meta = next((r for r in scr_rows if str(r.get("symbol", "")).upper() == sym), None)
    if meta is None:
        raise ValueError(f"Simbol '{sym}' tidak ditemukan di universe perpetual Hyperliquid.")

    ob_dict, candles_1h, candles_4h = await asyncio.gather(
        asyncio.to_thread(fetch_l2_book_levels, sym, top_n=10),
        asyncio.to_thread(fetch_candles, sym, "1h", lookback_candles=100),
        asyncio.to_thread(fetch_candles, sym, "4h", lookback_candles=100),
    )
    ob = OrderbookSummary(
        best_bid=float(ob_dict["best_bid"]),
        best_ask=float(ob_dict["best_ask"]),
        mid_price=float(ob_dict["mid_price"]),
        spread_bps=float(ob_dict["spread_bps"]),
        bid_notional_top_n=float(ob_dict["bid_depth_usd"]),
        ask_notional_top_n=float(ob_dict["ask_depth_usd"]),
        imbalance_ratio=max(-1.0, min(1.0, float(ob_dict["imbalance_ratio"]))),
        levels=max(1, int(ob_dict.get("levels") or 10)),
    )
    tf_1h = compute_timeframe_indicators("1h", candles_1h)
    tf_4h = compute_timeframe_indicators("4h", candles_4h)

    perp = PerpMarketData(
        symbol=sym,
        mark_price=float(meta["mark_price"]),
        oracle_price=meta.get("oracle_price"),
        mid_price=meta.get("mid_price"),
        funding_rate_hourly=float(meta["funding_rate_hourly"]),
        funding_rate_annualized_pct=float(meta["funding_rate_annualized_pct"]),
        open_interest_coins=float(meta["open_interest_coins"]),
        open_interest_usd=float(meta["open_interest_usd"]),
        volume_24h_usd=float(meta["volume_24h_usd"]),
        prev_day_price=meta.get("prev_day_price"),
        change_24h_pct=meta.get("change_24h_pct"),
        orderbook=ob,
        timeframes={"1h": tf_1h, "4h": tf_4h},
    )
    _ondemand_market_cache[sym] = (now_mono, perp)
    return perp


async def _build_snapshot_from_db(
    session: DBSession,
    symbol: str,
    *,
    allow_live_fetch: bool = False,
) -> tuple[MarketWhaleSnapshot, PerpMarketData]:
    """Reconstruct a real MarketWhaleSnapshot from DB rows (or on-demand Hyperliquid when opted-in)."""
    sym = symbol.upper()
    repo = SnapshotRepository(session)
    mkt_row = await repo.latest_market(sym)
    perp_market: Optional[PerpMarketData] = None
    snapshot_source = "db_snapshot"
    collected_at = datetime.now(timezone.utc)

    should_fetch_live = mkt_row is None or (
        allow_live_fetch and (mkt_row.source or "") == "hyperliquid_on_demand"
    )
    if should_fetch_live:
        if not allow_live_fetch:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Belum ada snapshot pasar live untuk {sym}. Jalankan market ingestor terlebih dahulu.",
            )
        try:
            perp_market = await _fetch_live_perp_market_on_demand(sym)
        except Exception as exc:
            logger.warning("On-demand live market build failed for %s: %r", sym, exc)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Gagal memuat data live Hyperliquid untuk {sym}: {exc}",
            )
        snapshot_source = "hyperliquid_on_demand"
        # Persist the real snapshot so subsequent copilot confirm/portfolio/close share it.
        tf_1h = perp_market.timeframes.get("1h")
        await repo.add_market_snapshot(
            symbol=sym,
            mark_price=perp_market.mark_price,
            funding_rate_hourly=perp_market.funding_rate_hourly,
            open_interest_usd=perp_market.open_interest_usd,
            volume_24h_usd=perp_market.volume_24h_usd,
            spread_bps=perp_market.orderbook.spread_bps,
            imbalance_ratio=perp_market.orderbook.imbalance_ratio,
            regime_1h=tf_1h.regime if tf_1h is not None else None,
            source=snapshot_source,
            raw_json=perp_market.model_dump(mode="json"),
        )
        await repo.add_orderbook_l2(
            symbol=sym,
            best_bid=perp_market.orderbook.best_bid,
            best_ask=perp_market.orderbook.best_ask,
            spread_bps=perp_market.orderbook.spread_bps,
            imbalance_ratio=perp_market.orderbook.imbalance_ratio,
            bid_depth_usd=perp_market.orderbook.bid_notional_top_n,
            ask_depth_usd=perp_market.orderbook.ask_notional_top_n,
            raw_json=perp_market.orderbook.model_dump(mode="json"),
        )
        await session.flush()
    else:
        collected_at = _ensure_utc(mkt_row.recorded_at_utc)
        snapshot_source = mkt_row.source or "db_snapshot"

    if perp_market is None and mkt_row is not None and isinstance(mkt_row.raw_json, dict) and mkt_row.raw_json.get("symbol") and mkt_row.raw_json.get("orderbook"):
        try:
            perp_market = PerpMarketData.model_validate(mkt_row.raw_json)
        except Exception as exc:
            logger.warning("Failed to validate stored raw_json for %s: %r", sym, exc)

    if perp_market is None and mkt_row is not None:
        ob_row = await repo.latest_orderbook(sym)
        mark = float(mkt_row.mark_price)
        if ob_row is not None and ob_row.best_bid > 0 and ob_row.best_ask > 0:
            ob = OrderbookSummary(
                best_bid=float(ob_row.best_bid),
                best_ask=float(ob_row.best_ask),
                mid_price=(float(ob_row.best_bid) + float(ob_row.best_ask)) / 2.0,
                spread_bps=float(ob_row.spread_bps),
                bid_notional_top_n=float(ob_row.bid_depth_usd),
                ask_notional_top_n=float(ob_row.ask_depth_usd),
                imbalance_ratio=max(-1.0, min(1.0, float(ob_row.imbalance_ratio))),
                levels=10,
            )
        else:
            half_spread = max(1e-6, mark * (max(0.0, float(mkt_row.spread_bps)) / 20_000.0))
            ob = OrderbookSummary(
                best_bid=max(1e-6, mark - half_spread),
                best_ask=mark + half_spread,
                mid_price=mark,
                spread_bps=max(0.0, float(mkt_row.spread_bps)),
                bid_notional_top_n=0.0,
                ask_notional_top_n=0.0,
                imbalance_ratio=max(-1.0, min(1.0, float(mkt_row.imbalance_ratio))),
                levels=0,
            )
        perp_market = PerpMarketData(
            symbol=sym,
            mark_price=mark,
            oracle_price=float(mkt_row.index_price) if mkt_row.index_price else mark,
            mid_price=ob.mid_price,
            funding_rate_hourly=float(mkt_row.funding_rate_hourly),
            funding_rate_annualized_pct=float(mkt_row.funding_rate_hourly) * 24.0 * 365.0 * 100.0,
            open_interest_coins=(float(mkt_row.open_interest_usd) / mark) if mark > 0 else 0.0,
            open_interest_usd=float(mkt_row.open_interest_usd),
            volume_24h_usd=float(mkt_row.volume_24h_usd),
            orderbook=ob,
            timeframes={},
        )

    whale_rows = await repo.latest_whales(limit=25)
    whales: list[WhaleWalletSnapshot] = []
    for wrow in whale_rows:
        parsed_positions: list[WhalePosition] = []
        for pdict in (wrow.positions_json or []):
            try:
                parsed_positions.append(WhalePosition.model_validate(pdict))
            except Exception as exc:
                logger.debug("Skipping unparseable whale position row: %r", exc)
        whales.append(
            WhaleWalletSnapshot(
                wallet=wrow.address,
                label=wrow.label,
                wallet_type=wrow.wallet_type if wrow.wallet_type in (
                    "directional_whale", "market_maker_vault", "allocator_vault", "unknown"
                ) else "unknown",
                account_value_usd=float(wrow.account_value_usd),
                withdrawable_usd=0.0,
                total_notional_usd=float(wrow.total_notional_usd),
                positions=parsed_positions,
                fetch_error=wrow.fetch_error,
            )
        )

    flow_row = await repo.latest_exchange_flow()
    if flow_row is not None and isinstance(flow_row.raw_json, dict) and flow_row.raw_json.get("status"):
        try:
            onchain = OnChainFlowSummary.model_validate(flow_row.raw_json)
        except Exception as exc:
            logger.debug("Falling back to minimal OnChainFlowSummary: %r", exc)
            onchain = OnChainFlowSummary(
                status=flow_row.status if flow_row.status in ("ok", "disabled_no_api_key", "error") else "disabled_no_api_key",
                reason="Loaded from stored exchange flow snapshot",
                net_inflow_eth=flow_row.net_inflow_eth,
                net_inflow_usd_stablecoins=flow_row.net_inflow_usd_stablecoins,
            )
    else:
        onchain = OnChainFlowSummary(
            status="disabled_no_api_key",
            reason="No Etherscan flow snapshot stored yet.",
        )

    assert perp_market is not None
    snapshot = MarketWhaleSnapshot(
        collected_at_utc=collected_at,
        source=snapshot_source,
        symbols=[sym],
        markets={sym: perp_market},
        whales=whales,
        onchain_flows=onchain,
    )
    return snapshot, perp_market


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def _set_auth_cookies(
    response: Response, access_token: str, refresh_token: str, csrf_token: str
) -> None:
    secure = os.getenv("COOKIE_SECURE", "true").lower() == "true"
    response.set_cookie(
        _COOKIE_NAME,
        access_token,
        httponly=True,
        secure=secure,
        samesite="Lax",
        max_age=15 * 60,
        path="/",
    )
    response.set_cookie(
        _REFRESH_COOKIE_NAME,
        refresh_token,
        httponly=True,
        secure=secure,
        samesite="Lax",
        max_age=7 * 24 * 60 * 60,
        path="/",
    )
    response.set_cookie(
        _CSRF_COOKIE_NAME,
        csrf_token,
        httponly=False,
        secure=secure,
        samesite="Lax",
        max_age=15 * 60,
        path="/",
    )


def _clear_auth_cookies(response: Response) -> None:
    for name in (_COOKIE_NAME, _REFRESH_COOKIE_NAME, _CSRF_COOKIE_NAME):
        response.delete_cookie(name, path="/")


def _enforce_csrf(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    csrf_cookie = request.cookies.get(_CSRF_COOKIE_NAME, "")
    csrf_header = request.headers.get("csrf-token", "")
    if not csrf_cookie or not csrf_header or not constant_time_compare(csrf_cookie, csrf_header):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token mismatch")


@app.post("/api/v1/auth/register")
async def auth_register(
    req: RegisterRequest,
    request: Request,
    session: DBSession,
):
    ip = client_ip(request)
    if not await rate_limiter.is_allowed(f"reg:{ip}", limit=5, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    email = req.email.strip().lower()
    if not is_valid_email(email):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid email format")
    repo = UserRepository(session)
    try:
        user = await repo.create_user(
            email=email,
            password_hash=hash_password(req.password),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await repo.create_audit_log(user.id, "register", target=user.email)
    await session.commit()
    return {"status": "ok", "user_id": user.id, "email": user.email}


@app.post("/api/v1/auth/login")
async def auth_login(req: LoginRequest, request: Request, response: Response, session: DBSession):
    ip = client_ip(request)
    if not await rate_limiter.is_allowed(f"login:{ip}", limit=10, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")
    repo = UserRepository(session)
    user = await repo.get_by_email(req.email.strip().lower())
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    access_token = create_access_token(user.id, user.email)
    refresh_token = encode_refresh_token(user.id)
    csrf_token = generate_csrf_token()
    await repo.create_refresh_session(
        user.id,
        hash_token(refresh_token),
        datetime.now(timezone.utc) + timedelta(seconds=7 * 24 * 60 * 60),
    )
    await repo.create_audit_log(user.id, "login", target=ip)
    await session.commit()
    _set_auth_cookies(response, access_token, refresh_token, csrf_token)
    return {"status": "ok", "user_id": user.id, "email": user.email}


@app.post("/api/v1/auth/logout")
async def auth_logout(request: Request, response: Response, session: DBSession, current_user: CurrentUser):
    _enforce_csrf(request)
    repo = UserRepository(session)
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME, "")
    if refresh_token:
        await repo.revoke_refresh_session(hash_token(refresh_token))
    else:
        await repo.revoke_all_refresh_sessions(current_user.id)
    await repo.create_audit_log(current_user.id, "logout")
    await session.commit()
    _clear_auth_cookies(response)
    return {"status": "ok"}


@app.post("/api/v1/auth/refresh")
async def auth_refresh(request: Request, response: Response, session: DBSession):
    refresh_token = request.cookies.get(_REFRESH_COOKIE_NAME, "")
    payload = decode_token(refresh_token) if refresh_token else None
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    try:
        user_id = int(payload["sub"])
    except (KeyError, TypeError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
    repo = UserRepository(session)
    token_digest = hash_token(refresh_token)
    active_session = await repo.get_active_refresh_session(user_id, token_digest)
    if active_session is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh session revoked or expired",
        )
    user = await repo.get_by_id(user_id)
    if user is None or user.status != "active":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    # Single-use rotation: revoke previous token hash and mint a new one.
    await repo.revoke_refresh_session(token_digest)
    access_token = create_access_token(user.id, user.email)
    new_refresh = encode_refresh_token(user.id)
    csrf_token = generate_csrf_token()
    await repo.create_refresh_session(
        user.id,
        hash_token(new_refresh),
        datetime.now(timezone.utc) + timedelta(seconds=7 * 24 * 60 * 60),
    )
    await session.commit()
    _set_auth_cookies(response, access_token, new_refresh, csrf_token)
    return {"status": "ok"}


@app.get("/api/v1/auth/me")
async def auth_me(current_user: CurrentUser):
    return {
        "user_id": current_user.id,
        "email": current_user.email,
        "role": current_user.role,
        "status": current_user.status,
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }


# ---------------------------------------------------------------------------
# Market & Whale (shared market plane, baca dari DB — nol harga palsu)
# ---------------------------------------------------------------------------


_CANDLE_CACHE_TTL_SECONDS = 5.0
_candle_cache: dict[tuple[str, str, int], tuple[float, dict[str, Any]]] = {}

_SCREENER_CACHE_TTL_SECONDS = 20.0
_screener_cache: Optional[tuple[float, list[dict[str, Any]]]] = None

_L2_CACHE_TTL_SECONDS = 10.0
_l2_cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}

_ANALYTICS_CACHE_TTL_SECONDS = 60.0
_analytics_cache: dict[tuple[tuple[str, ...], str, int], tuple[float, dict[str, Any]]] = {}

_NEWS_CACHE_TTL_SECONDS = 120.0
_news_cache: Optional[tuple[float, dict[str, Any]]] = None


async def _get_screener_rows() -> tuple[list[dict[str, Any]], bool]:
    """Fetch full Hyperliquid perp universe with 20s shared TTL cache."""
    global _screener_cache
    now_mono = time.monotonic()
    if _screener_cache is not None and (now_mono - _screener_cache[0]) < _SCREENER_CACHE_TTL_SECONDS:
        return _screener_cache[1], True
    rows = await asyncio.to_thread(fetch_universe_screener)
    _screener_cache = (now_mono, rows)
    return rows, False


@app.get("/api/v1/markets/screener")
async def markets_screener(
    q: Optional[str] = None,
    sort: str = "volume",
    order: str = "desc",
    limit: int = 100,
):
    """Full-universe Hyperliquid perpetuals screener with 20s server TTL cache."""
    try:
        rows, cached = await _get_screener_rows()
    except Exception as exc:
        logger.warning("Failed to fetch Hyperliquid universe screener: %r", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat screener universe Hyperliquid: {exc}",
        )

    total_oi = sum(float(r.get("open_interest_usd") or 0.0) for r in rows)
    total_vol = sum(float(r.get("volume_24h_usd") or 0.0) for r in rows)
    pos_funding = sum(1 for r in rows if float(r.get("funding_rate_hourly") or 0.0) > 0.0)
    neg_funding = sum(1 for r in rows if float(r.get("funding_rate_hourly") or 0.0) < 0.0)
    gainers_cnt = sum(1 for r in rows if (r.get("change_24h_pct") or 0.0) > 0.0)
    losers_cnt = sum(1 for r in rows if (r.get("change_24h_pct") or 0.0) < 0.0)

    # Liquid subset for highlights (volume >= $500k or fallback to all)
    liquid = [r for r in rows if float(r.get("volume_24h_usd") or 0.0) >= 500_000.0] or rows
    with_chg = [r for r in liquid if r.get("change_24h_pct") is not None]
    top_gainers = sorted(with_chg, key=lambda r: float(r["change_24h_pct"]), reverse=True)[:5]
    top_losers = sorted(with_chg, key=lambda r: float(r["change_24h_pct"]))[:5]
    top_funding_pos = sorted(liquid, key=lambda r: float(r["funding_rate_annualized_pct"]), reverse=True)[:5]
    top_funding_neg = sorted(liquid, key=lambda r: float(r["funding_rate_annualized_pct"]))[:5]

    filtered = rows
    if q and q.strip():
        needle = q.strip().upper()
        filtered = [r for r in rows if needle in str(r.get("symbol", "")).upper()]

    sort_key_map = {
        "volume": lambda r: float(r.get("volume_24h_usd") or 0.0),
        "oi": lambda r: float(r.get("open_interest_usd") or 0.0),
        "funding": lambda r: float(r.get("funding_rate_annualized_pct") or 0.0),
        "change": lambda r: float(r["change_24h_pct"]) if r.get("change_24h_pct") is not None else -1e9,
        "premium": lambda r: float(r["premium_bps"]) if r.get("premium_bps") is not None else -1e9,
        "price": lambda r: float(r.get("mark_price") or 0.0),
        "symbol": lambda r: str(r.get("symbol") or ""),
    }
    key_fn = sort_key_map.get(sort.strip().lower(), sort_key_map["volume"])
    reverse = order.strip().lower() != "asc"
    sorted_rows = sorted(filtered, key=key_fn, reverse=reverse)
    safe_limit = max(1, min(int(limit), 300))

    return {
        "universe_count": len(rows),
        "filtered_count": len(filtered),
        "cached": cached,
        "totals": {
            "total_oi_usd": round(total_oi, 2),
            "total_volume_24h_usd": round(total_vol, 2),
            "positive_funding_count": pos_funding,
            "negative_funding_count": neg_funding,
            "gainers_count": gainers_cnt,
            "losers_count": losers_cnt,
        },
        "highlights": {
            "top_gainers": top_gainers,
            "top_losers": top_losers,
            "top_funding_pos": top_funding_pos,
            "top_funding_neg": top_funding_neg,
        },
        "items": sorted_rows[:safe_limit],
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


def _running_ema_series(values: list[float], period: int) -> list[Optional[float]]:
    out: list[Optional[float]] = [None] * len(values)
    if len(values) < period or period <= 0:
        return out
    ema = sum(values[:period]) / float(period)
    out[period - 1] = round(ema, 6)
    alpha = 2.0 / (period + 1.0)
    for idx in range(period, len(values)):
        ema = alpha * values[idx] + (1.0 - alpha) * ema
        out[idx] = round(ema, 6)
    return out


@app.get("/api/v1/markets/overview")
async def markets_overview(session: DBSession, symbols: Optional[str] = None):
    """Unified read-only terminal overview from shared DB (0 direct Hyperliquid calls)."""
    await _ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    sym_list = (
        tuple(s.strip().upper() for s in symbols.split(",") if s.strip())
        if symbols
        else _DEFAULT_SYMBOLS
    )
    markets_out: dict[str, Any] = {}
    adx_vals: list[float] = []
    er_vals: list[float] = []
    imbalance_vals: list[float] = []
    funding_vals: list[float] = []
    trending_count = 0

    for sym in sym_list:
        row = await repo.latest_market(sym)
        if row is None:
            continue
        ob_row = await repo.latest_orderbook(sym)
        raw = row.raw_json if isinstance(row.raw_json, dict) else {}
        tfs = raw.get("timeframes") if isinstance(raw.get("timeframes"), dict) else {}
        tf_1h = tfs.get("1h") if isinstance(tfs.get("1h"), dict) else {}
        adx_1h = tf_1h.get("adx_14")
        er_1h = tf_1h.get("efficiency_ratio_20")
        regime_1h = row.regime_1h or tf_1h.get("regime")
        if isinstance(adx_1h, (int, float)) and math.isfinite(adx_1h):
            adx_vals.append(float(adx_1h))
        if isinstance(er_1h, (int, float)) and math.isfinite(er_1h):
            er_vals.append(float(er_1h))
        if regime_1h == "trending":
            trending_count += 1
        imbalance_vals.append(float(row.imbalance_ratio))
        funding_vals.append(float(row.funding_rate_hourly))

        markets_out[sym] = {
            "symbol": sym,
            "mark_price": row.mark_price,
            "oracle_price": raw.get("oracle_price", row.mark_price),
            "change_24h_pct": raw.get("change_24h_pct"),
            "funding_rate_hourly": row.funding_rate_hourly,
            "funding_rate_annualized_pct": raw.get(
                "funding_rate_annualized_pct", row.funding_rate_hourly * 24.0 * 365.0 * 100.0
            ),
            "open_interest_usd": row.open_interest_usd,
            "volume_24h_usd": row.volume_24h_usd,
            "spread_bps": row.spread_bps,
            "imbalance_ratio": row.imbalance_ratio,
            "regime_1h": regime_1h,
            "recorded_at_utc": _ensure_utc(row.recorded_at_utc).isoformat(),
            "orderbook": (
                {
                    "best_bid": ob_row.best_bid,
                    "best_ask": ob_row.best_ask,
                    "spread_bps": ob_row.spread_bps,
                    "imbalance_ratio": ob_row.imbalance_ratio,
                    "bid_depth_usd": ob_row.bid_depth_usd,
                    "ask_depth_usd": ob_row.ask_depth_usd,
                }
                if ob_row is not None
                else None
            ),
            "timeframes": tfs,
        }

    whale_rows = await repo.latest_whales(limit=25)
    whales_out = []
    total_tvl = 0.0
    bagholder_count = 0
    for w in whale_rows:
        health = _compute_whale_health_metrics(w.positions_json or [])
        total_tvl += float(w.account_value_usd or 0.0)
        if health["underwater_long_pct"] > 50.0 or health["underwater_short_pct"] > 50.0:
            bagholder_count += 1
        whales_out.append(
            {
                "address": w.address,
                "label": w.label,
                "wallet_type": w.wallet_type,
                "account_value_usd": w.account_value_usd,
                "total_notional_usd": w.total_notional_usd,
                "positions_count": len(w.positions_json or []),
                "underwater_long_pct": health["underwater_long_pct"],
                "underwater_short_pct": health["underwater_short_pct"],
                "signal_quality": health["signal_quality"],
                "recorded_at_utc": _ensure_utc(w.recorded_at_utc).isoformat(),
            }
        )

    delta_rows = await repo.list_whale_deltas(limit=20)
    flow_row = await repo.latest_exchange_flow()

    # Composite trend/regime pulse score (0-100) derived strictly from live indicators.
    avg_adx = sum(adx_vals) / len(adx_vals) if adx_vals else 0.0
    avg_er = sum(er_vals) / len(er_vals) if er_vals else 0.0
    avg_imb = sum(imbalance_vals) / len(imbalance_vals) if imbalance_vals else 0.0
    avg_fund_apr = (sum(funding_vals) / len(funding_vals) * 24.0 * 365.0 * 100.0) if funding_vals else 0.0
    trend_score = int(round(max(0.0, min(100.0, (min(avg_adx, 45.0) / 45.0) * 60.0 + min(avg_er, 0.5) / 0.5 * 40.0))))
    regime_label = "TRENDING" if trend_score >= 55 else ("TRANSITION" if trend_score >= 35 else "RANGING / CHOP")

    return {
        "markets": markets_out,
        "whales": whales_out,
        "whale_totals": {
            "total_tvl_usd": round(total_tvl, 2),
            "tracked_wallets": len(whales_out),
            "bagholder_alerts": bagholder_count,
        },
        "deltas": [
            {
                "address": d.address,
                "label": d.label,
                "wallet_type": d.wallet_type,
                "symbol": d.symbol,
                "event_type": d.event_type,
                "side": d.side,
                "delta_notional_usd": d.delta_notional_usd,
                "new_notional_usd": d.new_notional_usd,
                "recorded_at_utc": _ensure_utc(d.recorded_at_utc).isoformat(),
            }
            for d in delta_rows
        ],
        "exchange_flow": (
            {
                "status": flow_row.status,
                "net_inflow_eth": flow_row.net_inflow_eth,
                "net_inflow_usd_stablecoins": flow_row.net_inflow_usd_stablecoins,
                "recorded_at_utc": _ensure_utc(flow_row.recorded_at_utc).isoformat(),
            }
            if flow_row is not None
            else {"status": "disabled_no_api_key", "net_inflow_eth": None, "net_inflow_usd_stablecoins": None}
        ),
        "pulse": {
            "trend_score": trend_score,
            "regime_label": regime_label,
            "trending_symbols": trending_count,
            "total_symbols": len(markets_out),
            "avg_adx_1h": round(avg_adx, 2),
            "avg_er_1h": round(avg_er, 3),
            "avg_imbalance": round(avg_imb, 3),
            "avg_funding_apr_pct": round(avg_fund_apr, 2),
        },
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }


@app.get("/api/v1/markets/{symbol}/candles")
async def markets_candles(
    symbol: str,
    interval: str = "1h",
    limit: int = 120,
):
    """Fetch real Hyperliquid OHLCV candles with 30s shared TTL cache + EMA-20/50 overlays."""
    sym = symbol.strip().upper()
    tf = interval.strip().lower()
    if tf not in TIMEFRAME_INTERVAL_MS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported interval '{interval}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}",
        )
    safe_limit = max(20, min(int(limit), 500))
    cache_key = (sym, tf, safe_limit)
    now_mono = time.monotonic()
    cached_entry = _candle_cache.get(cache_key)
    if cached_entry is not None and (now_mono - cached_entry[0]) < _CANDLE_CACHE_TTL_SECONDS:
        return {**cached_entry[1], "cached": True}

    try:
        candles = await asyncio.to_thread(
            fetch_candles,
            sym,
            tf,  # type: ignore[arg-type]
            lookback_candles=safe_limit,
        )
    except Exception as exc:
        logger.warning("Failed to fetch live candles for %s (%s): %r", sym, tf, exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat candle live Hyperliquid untuk {sym} ({tf}): {exc}",
        )

    closes = [c.close for c in candles]
    ema20 = _running_ema_series(closes, 20)
    ema50 = _running_ema_series(closes, 50)
    indicators = compute_timeframe_indicators(tf, candles)  # type: ignore[arg-type]

    payload = {
        "symbol": sym,
        "interval": tf,
        "cached": False,
        "indicators": indicators.model_dump(mode="json"),
        "candles": [
            {
                "time": int(c.timestamp_ms // 1000),
                "open": c.open,
                "high": c.high,
                "low": c.low,
                "close": c.close,
                "volume": c.volume,
                "ema_20": ema20[idx],
                "ema_50": ema50[idx],
            }
            for idx, c in enumerate(candles)
        ],
    }
    _candle_cache[cache_key] = (now_mono, payload)
    return payload


@app.get("/api/v1/markets/latest")
async def markets_latest(session: DBSession, symbols: Optional[str] = None):
    await _ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    sym_list = (
        tuple(s.strip().upper() for s in symbols.split(",") if s.strip())
        if symbols
        else _DEFAULT_SYMBOLS
    )
    out: dict[str, Any] = {}
    for sym in sym_list:
        row = await repo.latest_market(sym)
        if row:
            out[sym] = {
                "symbol": sym,
                "mark_price": row.mark_price,
                "funding_rate_hourly": row.funding_rate_hourly,
                "open_interest_usd": row.open_interest_usd,
                "volume_24h_usd": row.volume_24h_usd,
                "spread_bps": row.spread_bps,
                "imbalance_ratio": row.imbalance_ratio,
                "regime_1h": row.regime_1h,
                "recorded_at_utc": _ensure_utc(row.recorded_at_utc).isoformat(),
            }
    return {"markets": out, "paper_trading_only": PAPER_TRADING_ONLY}


@app.get("/api/v1/markets/{symbol}/history")
async def markets_history(symbol: str, session: DBSession, limit: int = 200):
    sym = symbol.upper()
    repo = SnapshotRepository(session)
    rows = await repo.list_market_history(sym, limit=limit)
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Belum ada riwayat pasar untuk {sym}. Jalankan market ingestor terlebih dahulu.",
        )
    return {
        "symbol": sym,
        "history": [
            {
                "timestamp_ms": int(_ensure_utc(row.recorded_at_utc).timestamp() * 1000),
                "recorded_at_utc": _ensure_utc(row.recorded_at_utc).isoformat(),
                "mark_price": row.mark_price,
                "funding_rate_hourly": row.funding_rate_hourly,
                "open_interest_usd": row.open_interest_usd,
                "spread_bps": row.spread_bps,
                "imbalance_ratio": row.imbalance_ratio,
                "regime_1h": row.regime_1h,
            }
            for row in rows
        ],
    }


@app.get("/api/v1/markets/{symbol}/orderbook")
async def markets_orderbook(
    symbol: str,
    session: DBSession,
    live: bool = False,
    depth: int = 5,
):
    sym = symbol.strip().upper()
    safe_depth = max(1, min(int(depth), 20))
    if live:
        cache_key = (sym, safe_depth)
        now_mono = time.monotonic()
        cached_entry = _l2_cache.get(cache_key)
        if cached_entry is not None and (now_mono - cached_entry[0]) < _L2_CACHE_TTL_SECONDS:
            return {
                "symbol": sym,
                "available": True,
                "source": "hyperliquid_live",
                "cached": True,
                "orderbook": cached_entry[1],
            }
        try:
            ob_live = await asyncio.to_thread(fetch_l2_book_levels, sym, top_n=safe_depth)
            ob_live["recorded_at_utc"] = datetime.now(timezone.utc).isoformat()
            _l2_cache[cache_key] = (now_mono, ob_live)
            return {
                "symbol": sym,
                "available": True,
                "source": "hyperliquid_live",
                "cached": False,
                "orderbook": ob_live,
            }
        except Exception as exc:
            logger.warning("Live L2 orderbook fetch failed for %s: %r", sym, exc)

    repo = SnapshotRepository(session)
    row = await repo.latest_orderbook(sym)
    if row is None:
        return {
            "symbol": sym,
            "available": False,
            "source": "none",
            "orderbook": None,
            "note": "Belum ada snapshot orderbook L2; jalankan market ingestor atau aktifkan live=true.",
        }
    return {
        "symbol": sym,
        "available": True,
        "source": "db_snapshot",
        "orderbook": {
            "best_bid": row.best_bid,
            "best_ask": row.best_ask,
            "spread_bps": row.spread_bps,
            "imbalance_ratio": row.imbalance_ratio,
            "bid_depth_usd": row.bid_depth_usd,
            "ask_depth_usd": row.ask_depth_usd,
            "bids": [],
            "asks": [],
            "recorded_at_utc": _ensure_utc(row.recorded_at_utc).isoformat(),
        },
    }


@app.get("/api/v1/analytics/matrix")
async def analytics_matrix(
    symbols: str = "BTC,ETH,SOL,HYPE,DOGE,SUI",
    interval: str = "1h",
    limit: int = 120,
):
    """Cross-asset Pearson correlation matrix, realized vol, beta vs BTC & funding carry."""
    tf = interval.strip().lower()
    if tf not in TIMEFRAME_INTERVAL_MS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported interval '{interval}'. Expected one of {tuple(TIMEFRAME_INTERVAL_MS)}",
        )
    sym_list = tuple(dict.fromkeys(s.strip().upper() for s in symbols.split(",") if s.strip()))[:8]
    if len(sym_list) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Minimal 2 simbol diperlukan untuk matriks korelasi.",
        )
    safe_limit = max(30, min(int(limit), 240))
    cache_key = (sym_list, tf, safe_limit)
    now_mono = time.monotonic()
    cached_entry = _analytics_cache.get(cache_key)
    if cached_entry is not None and (now_mono - cached_entry[0]) < _ANALYTICS_CACHE_TTL_SECONDS:
        return {**cached_entry[1], "cached": True}

    screener_by_sym: dict[str, dict[str, Any]] = {}
    try:
        scr_rows, _ = await _get_screener_rows()
        screener_by_sym = {str(r["symbol"]).upper(): r for r in scr_rows}
    except Exception as exc:
        logger.warning("Screener metadata unavailable during analytics matrix: %r", exc)

    sem = asyncio.Semaphore(3)
    candles_by_sym: dict[str, Any] = {}
    errors: dict[str, str] = {}

    async def _fetch_one(sym: str) -> None:
        async with sem:
            try:
                candles = await asyncio.to_thread(
                    fetch_candles,
                    sym,
                    tf,  # type: ignore[arg-type]
                    lookback_candles=safe_limit,
                )
                candles_by_sym[sym] = candles
            except Exception as exc:
                errors[sym] = str(exc)[:140]

    await asyncio.gather(*[_fetch_one(s) for s in sym_list])

    if len(candles_by_sym) < 2:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Gagal memuat candle yang cukup untuk matriks analitik: {errors}",
        )

    ordered_candles = {s: candles_by_sym[s] for s in sym_list if s in candles_by_sym}
    result = compute_correlation_and_vol_matrix(
        ordered_candles,
        screener_by_sym,
        interval=tf,  # type: ignore[arg-type]
    )
    payload = {
        **result,
        "errors": errors,
        "cached": False,
        "computed_at_utc": datetime.now(timezone.utc).isoformat(),
        "paper_trading_only": PAPER_TRADING_ONLY,
    }
    _analytics_cache[cache_key] = (now_mono, payload)
    return payload


@app.get("/api/v1/news/latest")
async def news_latest(
    q: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 40,
):
    """Live public crypto & macro RSS news wire with 120s server TTL cache."""
    global _news_cache
    now_mono = time.monotonic()
    cached = False
    if _news_cache is not None and (now_mono - _news_cache[0]) < _NEWS_CACHE_TTL_SECONDS:
        base_payload = _news_cache[1]
        cached = True
    else:
        base_payload = await fetch_live_crypto_news()
        _news_cache = (now_mono, base_payload)

    items = list(base_payload.get("items") or [])
    if tag and tag.strip() and tag.strip().upper() != "ALL":
        want_tag = tag.strip().upper()
        items = [it for it in items if want_tag in (it.get("tags") or [])]
    if q and q.strip():
        needle = q.strip().lower()
        items = [
            it
            for it in items
            if needle in str(it.get("title", "")).lower() or needle in str(it.get("summary", "")).lower()
        ]
    safe_limit = max(1, min(int(limit), 100))
    return {
        "fetched_at_utc": base_payload.get("fetched_at_utc"),
        "cached": cached,
        "sources_status": base_payload.get("sources_status", []),
        "sentiment_note": base_payload.get("sentiment_note", ""),
        "total_items": len(items),
        "items": items[:safe_limit],
    }


@app.get("/api/v1/whales/latest")
async def whales_latest(session: DBSession, limit: int = 50):
    await _ensure_serverless_live_snapshots(session)
    repo = SnapshotRepository(session)
    rows = await repo.latest_whales(limit=limit)
    flow_row = await repo.latest_exchange_flow()
    whales_out = []
    for w in rows:
        health = _compute_whale_health_metrics(w.positions_json or [])
        whales_out.append(
            {
                "address": w.address,
                "label": w.label,
                "wallet_type": w.wallet_type,
                "account_value_usd": w.account_value_usd,
                "total_notional_usd": w.total_notional_usd,
                "positions_count": len(w.positions_json or []),
                "underwater_long_pct": health["underwater_long_pct"],
                "underwater_short_pct": health["underwater_short_pct"],
                "signal_quality": health["signal_quality"],
                "fetch_error": w.fetch_error,
                "recorded_at_utc": _ensure_utc(w.recorded_at_utc).isoformat(),
            }
        )
    note = "" if whales_out else "Belum ada snapshot whale; jalankan market ingestor."
    return {
        "whales": whales_out,
        "exchange_flow": (
            {
                "status": flow_row.status,
                "net_inflow_eth": flow_row.net_inflow_eth,
                "net_inflow_usd_stablecoins": flow_row.net_inflow_usd_stablecoins,
                "recorded_at_utc": _ensure_utc(flow_row.recorded_at_utc).isoformat(),
            }
            if flow_row is not None
            else {"status": "disabled_no_api_key", "net_inflow_eth": None, "net_inflow_usd_stablecoins": None}
        ),
        "note": note,
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@app.get("/api/v1/whales/deltas")
async def whales_deltas(session: DBSession, limit: int = 50, symbol: Optional[str] = None):
    repo = SnapshotRepository(session)
    rows = await repo.list_whale_deltas(limit=limit, symbol=symbol)
    return {
        "deltas": [
            {
                "address": d.address,
                "label": d.label,
                "wallet_type": d.wallet_type,
                "symbol": d.symbol,
                "event_type": d.event_type,
                "side": d.side,
                "delta_notional_usd": d.delta_notional_usd,
                "new_notional_usd": d.new_notional_usd,
                "recorded_at_utc": _ensure_utc(d.recorded_at_utc).isoformat(),
            }
            for d in rows
        ],
        "note": "" if rows else "Belum ada event perubahan posisi whale.",
    }


# ---------------------------------------------------------------------------
# WebSocket live fan-out (from Redis Pub/Sub `market:live`)
# ---------------------------------------------------------------------------


async def _stream_local_snapshots() -> None:
    """One DB reader per API process, only while local WS clients need it."""
    last_seen = None
    while True:
        if _websocket_clients and (_redis_listener_task is None or _redis_listener_task.done()):
            try:
                async with get_session_factory()() as session:
                    payload = await markets_latest(session)
                markets = payload["markets"]
                stamp = max((q["recorded_at_utc"] for q in markets.values()), default=None)
                if stamp and stamp != last_seen:
                    await _broadcast({"type": "snapshot", "data": {"collected_at_utc": stamp, "markets": markets}})
                    last_seen = stamp
            except Exception as exc:
                logger.warning("Local snapshot delivery failed: %r", exc)
        else:
            last_seen = None
        await asyncio.sleep(3)


@app.websocket("/api/v1/ws/live")
async def ws_live(websocket: WebSocket):
    await websocket.accept()
    _websocket_clients.add(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text(json.dumps({"type": "pong", "paper_trading_only": PAPER_TRADING_ONLY}))
    except WebSocketDisconnect:
        logger.debug("WebSocket klien terputus")
    finally:
        _websocket_clients.discard(websocket)


# ---------------------------------------------------------------------------
# AI Desk Debate (real DB snapshot + user RiskConfig + multi-user safe BYOK)
# ---------------------------------------------------------------------------


@app.post("/api/v1/desk/debate")
async def desk_debate(
    req: DebateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"debate:{current_user.id}", limit=20, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")

    symbol = req.symbol.strip().upper()
    snap, mkt = await _build_snapshot_from_db(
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
        byok_repo = BYOKRepository(session, _SESSION_ENCRYPTION)
        preferred_provider = (req.provider or ("" if requested_mode == "byok" else requested_mode)).strip().lower()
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

    domain_positions = _orm_positions_to_domain(orm_positions, mark_map)
    risk_cfg = _risk_config_from_account(account.risk_config_json)
    equity_usd = float(account.cash_balance) + sum(
        p.margin_used_usd + p.unrealized_pnl_usd for p in domain_positions
    )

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
        equity_usd=max(1.0, equity_usd),
        daily_start_equity_usd=max(1.0, float(account.peak_equity)),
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


@app.get("/api/v1/desk/history")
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
                "created_at": _ensure_utc(r.created_at).isoformat(),
            }
            for r in runs
        ]
    }


# ---------------------------------------------------------------------------
# Paper Portfolio
# ---------------------------------------------------------------------------


def _compute_portfolio_analytics(
    *,
    initial_equity: float,
    current_equity: float,
    account_created_at: datetime,
    trades: list[Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Compute deterministic realized trade metrics and cumulative equity curve."""
    chrono = sorted(trades, key=lambda t: _ensure_utc(t.closed_at_utc))
    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0
    total_fees = 0.0
    net_realized = 0.0
    reason_counts: dict[str, int] = {}

    start_ts = int(_ensure_utc(account_created_at).timestamp())
    now_ts = int(datetime.now(timezone.utc).timestamp())
    if start_ts >= now_ts:
        start_ts = now_ts - 60

    cum_eq = float(initial_equity)
    peak_eq = max(1e-6, cum_eq)
    max_dd_pct = 0.0
    curve: list[dict[str, Any]] = [
        {"time": start_ts, "equity": round(cum_eq, 2), "label": "INITIAL"}
    ]
    last_ts = start_ts

    for t in chrono:
        pnl = float(t.realized_pnl_usd or 0.0)
        fee = float(t.total_fee_usd or 0.0)
        reason = str(t.close_reason or "UNKNOWN")
        reason_counts[reason] = reason_counts.get(reason, 0) + 1
        total_fees += fee
        net_realized += pnl
        if pnl > 0.0:
            wins += 1
            gross_profit += pnl
        elif pnl < 0.0:
            losses += 1
            gross_loss += abs(pnl)

        cum_eq += pnl
        if cum_eq > peak_eq:
            peak_eq = cum_eq
        elif peak_eq > 0.0:
            dd = ((peak_eq - cum_eq) / peak_eq) * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd

        t_ts = int(_ensure_utc(t.closed_at_utc).timestamp())
        if t_ts <= last_ts:
            t_ts = last_ts + 1
        last_ts = t_ts
        curve.append(
            {
                "time": t_ts,
                "equity": round(cum_eq, 2),
                "label": f"{t.symbol} {t.side} ({reason})",
            }
        )

    final_ts = max(now_ts, last_ts + 1)
    if current_equity < peak_eq and peak_eq > 0.0:
        dd_now = ((peak_eq - current_equity) / peak_eq) * 100.0
        if dd_now > max_dd_pct:
            max_dd_pct = dd_now
    curve.append({"time": final_ts, "equity": round(float(current_equity), 2), "label": "LIVE"})

    total = len(chrono)
    win_rate = round((wins / total) * 100.0, 2) if total > 0 else 0.0
    expectancy = round(net_realized / total, 2) if total > 0 else 0.0
    profit_factor: Optional[float]
    if gross_loss > 0.0:
        profit_factor = round(gross_profit / gross_loss, 3)
    elif gross_profit > 0.0:
        profit_factor = round(gross_profit, 3)
    else:
        profit_factor = None

    perf = {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": win_rate,
        "profit_factor": profit_factor,
        "expectancy_usd": expectancy,
        "gross_profit_usd": round(gross_profit, 2),
        "gross_loss_usd": round(gross_loss, 2),
        "total_fees_usd": round(total_fees, 2),
        "net_realized_pnl_usd": round(net_realized, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "close_reason_counts": reason_counts,
    }
    return perf, curve


@app.get("/api/v1/portfolio")
async def portfolio(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    snap_repo = SnapshotRepository(session)
    journal_repo = JournalRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    positions = await port_repo.list_positions(current_user.id)
    trades = await port_repo.list_closed_trades(current_user.id, limit=200)
    journals_by_trade = await journal_repo.list_for_user(current_user.id)

    positions_out = []
    total_locked = 0.0
    total_upnl = 0.0
    live_quotes_cache: Optional[dict[str, dict[str, Any]]] = None
    for p in positions:
        sym = p.symbol.upper()
        mkt_row = await snap_repo.latest_market(sym)
        if mkt_row is not None and (mkt_row.source or "") != "hyperliquid_on_demand":
            mark = float(mkt_row.mark_price)
        else:
            if live_quotes_cache is None:
                live_quotes_cache = await _load_quotes_map_for_symbols(
                    session, [pos.symbol for pos in positions]
                )
            q_mark = live_quotes_cache.get(sym, {}).get("mark_price")
            if q_mark is not None and math.isfinite(float(q_mark)) and float(q_mark) > 0.0:
                mark = float(q_mark)
            elif mkt_row is not None:
                mark = float(mkt_row.mark_price)
            else:
                mark = float(p.entry_price)
        if p.side.upper() == "LONG":
            upnl = (mark - float(p.entry_price)) * float(p.size_coins)
        else:
            upnl = (float(p.entry_price) - mark) * float(p.size_coins)
        total_locked += float(p.margin_locked_usd)
        total_upnl += upnl
        positions_out.append(
            {
                "id": p.id,
                "symbol": sym,
                "side": p.side,
                "size_coins": p.size_coins,
                "entry_price": p.entry_price,
                "mark_price": mark,
                "stop_loss": p.stop_loss,
                "take_profit": p.take_profit,
                "liquidation_price": p.liquidation_price,
                "margin_locked_usd": p.margin_locked_usd,
                "unrealized_pnl_usd": round(upnl, 4),
                "opened_at_utc": _ensure_utc(p.opened_at_utc).isoformat(),
            }
        )

    equity_usd = float(account.cash_balance) + total_locked + total_upnl
    performance, equity_curve = _compute_portfolio_analytics(
        initial_equity=float(account.initial_equity),
        current_equity=equity_usd,
        account_created_at=account.created_at,
        trades=trades,
    )

    trades_out = []
    for t in trades[:50]:
        j = journals_by_trade.get(t.id)
        trades_out.append(
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "realized_pnl_usd": t.realized_pnl_usd,
                "total_fee_usd": t.total_fee_usd,
                "total_funding_usd": t.total_funding_usd,
                "close_reason": t.close_reason,
                "closed_at_utc": _ensure_utc(t.closed_at_utc).isoformat(),
                "journal": (
                    {
                        "strategy_tag": j.strategy_tag,
                        "emotion_tag": j.emotion_tag,
                        "notes": j.notes,
                        "updated_at": _ensure_utc(j.updated_at).isoformat(),
                    }
                    if j is not None
                    else None
                ),
            }
        )

    return {
        "account_id": account.id,
        "user_id": current_user.id,
        "name": account.name,
        "initial_equity": account.initial_equity,
        "cash_balance": account.cash_balance,
        "equity_usd": round(equity_usd, 4),
        "peak_equity": account.peak_equity,
        "kill_switch_active": account.kill_switch_active,
        "risk_config": account.risk_config_json,
        "positions": positions_out,
        "recent_trades": trades_out,
        "performance": performance,
        "equity_curve": equity_curve,
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@app.post("/api/v1/portfolio/mark-to-market")
async def portfolio_mark_to_market(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    """Evaluate open paper positions against live market prices and auto-close LIQ/SL/TP."""
    _enforce_csrf(request)
    if not PAPER_TRADING_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    open_positions = await port_repo.list_positions(current_user.id)
    if not open_positions:
        return {
            "checked_positions": 0,
            "auto_closed_count": 0,
            "closed_trades": [],
            "kill_switch_active": account.kill_switch_active,
            "cash_balance": round(account.cash_balance, 4),
            "paper_trading_only": PAPER_TRADING_ONLY,
        }

    quotes = await _load_quotes_map_for_symbols(session, [p.symbol for p in open_positions])
    mark_prices = {
        sym: float(q["mark_price"])
        for sym, q in quotes.items()
        if q.get("mark_price") is not None and math.isfinite(float(q["mark_price"])) and float(q["mark_price"]) > 0.0
    }
    closed = await port_repo.evaluate_sl_tp_for_account(
        account,
        mark_prices,
        slippage_bps=_SLIPPAGE_BPS,
        taker_fee_bps=_TAKER_FEE_BPS,
    )
    for t in closed:
        await repo_create_audit(
            session,
            current_user.id,
            "position_auto_close",
            target=str(t.id),
            detail={
                "symbol": t.symbol,
                "side": t.side,
                "close_reason": t.close_reason,
                "realized_pnl_usd": round(t.realized_pnl_usd, 4),
            },
        )
    await session.commit()
    return {
        "checked_positions": len(open_positions),
        "auto_closed_count": len(closed),
        "closed_trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "close_reason": t.close_reason,
                "realized_pnl_usd": round(t.realized_pnl_usd, 4),
                "total_fee_usd": round(t.total_fee_usd, 4),
                "closed_at_utc": _ensure_utc(t.closed_at_utc).isoformat(),
            }
            for t in closed
        ],
        "kill_switch_active": account.kill_switch_active,
        "cash_balance": round(account.cash_balance, 4),
        "paper_trading_only": PAPER_TRADING_ONLY,
    }


@app.put("/api/v1/portfolio/trades/{trade_id}/journal")
async def portfolio_trade_journal_upsert(
    trade_id: int,
    req: TradeJournalRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    jrepo = JournalRepository(session)
    entry = await jrepo.upsert_for_trade(
        user_id=current_user.id,
        account_id=account.id,
        closed_trade_id=trade_id,
        strategy_tag=req.strategy_tag,
        emotion_tag=req.emotion_tag,
        notes=req.notes,
    )
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Closed trade not found")
    await session.commit()
    return {
        "closed_trade_id": entry.closed_trade_id,
        "strategy_tag": entry.strategy_tag,
        "emotion_tag": entry.emotion_tag,
        "notes": entry.notes,
        "updated_at": _ensure_utc(entry.updated_at).isoformat(),
    }


@app.get("/api/v1/portfolio/journals")
async def portfolio_journals_list(current_user: CurrentUser, session: DBSession):
    jrepo = JournalRepository(session)
    entries = await jrepo.list_for_user(current_user.id)
    return {
        "journals": [
            {
                "closed_trade_id": cid,
                "strategy_tag": e.strategy_tag,
                "emotion_tag": e.emotion_tag,
                "notes": e.notes,
                "updated_at": _ensure_utc(e.updated_at).isoformat(),
            }
            for cid, e in entries.items()
        ]
    }


@app.post("/api/v1/portfolio/reset")
async def portfolio_reset(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    await port_repo.reset_account(current_user.id)
    await repo_create_audit(session, current_user.id, "portfolio_reset")
    await session.commit()
    return {"status": "ok", "message": "Paper account reset"}


@app.post("/api/v1/portfolio/kill-switch")
async def portfolio_kill_switch(
    req: KillSwitchRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    try:
        account = await port_repo.set_kill_switch(current_user.id, req.active)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    await repo_create_audit(
        session,
        current_user.id,
        "kill_switch_toggle",
        detail={"active": account.kill_switch_active},
    )
    await session.commit()
    return {"status": "ok", "kill_switch_active": account.kill_switch_active}


# ---------------------------------------------------------------------------
# 1-Click Paper Copilot (Real RiskGate + Drift Guard + PaperPosition Open)
# ---------------------------------------------------------------------------


async def repo_create_audit(
    session: DBSession,
    user_id: int,
    action: str,
    target: Optional[str] = None,
    detail: Optional[dict[str, Any]] = None,
) -> None:
    repo = UserRepository(session)
    await repo.create_audit_log(user_id, action, target=target, detail=detail)


def _derive_sl_tp(
    *,
    mark_price: float,
    side: Literal["LONG", "SHORT"],
    perp_market: PerpMarketData,
    stop_loss: Optional[float],
    take_profit: Optional[float],
) -> tuple[float, float, Optional[float]]:
    tf_1h = perp_market.timeframes.get("1h")
    atr = tf_1h.atr_14 if (tf_1h is not None and tf_1h.atr_14 is not None and tf_1h.atr_14 > 0) else None
    stop_dist = (atr * 2.2) if atr is not None else (mark_price * 0.015)
    if side == "LONG":
        sl = stop_loss if stop_loss is not None else max(1e-6, mark_price - stop_dist)
        tp = take_profit if take_profit is not None else mark_price + (mark_price - sl) * 2.8
    else:
        sl = stop_loss if stop_loss is not None else (mark_price + stop_dist)
        tp = take_profit if take_profit is not None else max(1e-6, mark_price - (sl - mark_price) * 2.8)
    return sl, tp, atr


@app.post("/api/v1/copilot/prepare")
async def copilot_prepare(
    req: CopilotPrepareRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    if not await rate_limiter.is_allowed(f"copilot:{current_user.id}", limit=10, window_seconds=60):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limited")

    sym = req.symbol.strip().upper()
    _snap, mkt = await _build_snapshot_from_db(
        session,
        sym,
        allow_live_fetch=req.allow_live_fetch,
    )

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    orm_positions = await port_repo.list_positions(current_user.id)
    domain_positions = _orm_positions_to_domain(orm_positions, {sym: mkt.mark_price})
    risk_cfg = _risk_config_from_account(account.risk_config_json)

    if account.kill_switch_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kill-switch aktif — tidak dapat menyiapkan tiket baru.",
        )

    sl, tp, atr = _derive_sl_tp(
        mark_price=mkt.mark_price,
        side=req.side,
        perp_market=mkt,
        stop_loss=req.stop_loss,
        take_profit=req.take_profit,
    )
    proposal = TradeProposal(
        symbol=sym,
        side=req.side,
        entry_price=mkt.mark_price,
        stop_loss=sl,
        take_profit=tp,
        requested_leverage=req.leverage,
        atr_value=atr,
        thesis=f"1-Click Paper Copilot {req.side} {sym}",
    )
    equity_usd = float(account.cash_balance) + sum(
        p.margin_used_usd + p.unrealized_pnl_usd for p in domain_positions
    )
    decision = RiskGate(risk_cfg).evaluate(
        proposal=proposal,
        equity_usd=max(1.0, equity_usd),
        daily_start_equity_usd=max(1.0, float(account.peak_equity)),
        open_positions=domain_positions,
        current_funding_hourly=mkt.funding_rate_hourly,
    )
    if not decision.approved:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="; ".join(decision.rejection_reasons) or "Rejected by RiskGate",
        )

    copilot_repo = CopilotRepository(session)
    ticket = await copilot_repo.create_ticket(
        account.id, current_user.id, sym, req.side, ttl_seconds=300
    )
    await repo_create_audit(
        session,
        current_user.id,
        "copilot_prepare",
        target=ticket.ticket_id,
        detail={
            "prepared_mark_price": mkt.mark_price,
            "stop_loss": sl,
            "take_profit": tp,
            "leverage": decision.effective_leverage,
            "atr": atr,
            "funding_rate_hourly": mkt.funding_rate_hourly,
        },
    )
    await session.commit()
    return {
        "ticket_id": ticket.ticket_id,
        "confirm_token": ticket.confirm_token,
        "symbol": ticket.symbol,
        "side": ticket.side,
        "status": ticket.status,
        "prepared_mark_price": mkt.mark_price,
        "stop_loss": sl,
        "take_profit": tp,
        "approved_leverage": decision.effective_leverage,
        "position_size_coins": decision.position_size_coins,
        "margin_required_usd": decision.margin_required_usd,
        "estimated_liquidation_price": decision.estimated_liquidation_price,
        "max_loss_usd": decision.actual_risk_usd,
        "expires_at": _ensure_utc(ticket.expires_at).isoformat(),
        "ttl_seconds": 300,
        "paper_only": PAPER_COPILOT_ONLY,
        "live_execution_blocked": LIVE_EXECUTION_HARD_DISABLED,
    }


@app.post("/api/v1/copilot/confirm")
async def copilot_confirm(
    req: CopilotConfirmRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    if not PAPER_COPILOT_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")

    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    copilot_repo = CopilotRepository(session)

    # Pre-check ticket existence, status, token, and TTL before opening position.
    existing = await copilot_repo.get_ticket(req.ticket_id, account.id)
    if existing is None or existing.confirm_token != req.confirm_token:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    if existing.status != "PENDING_CONFIRMATION":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ticket not pending")
    if datetime.now(timezone.utc) > _ensure_utc(existing.expires_at):
        existing.status = "EXPIRED"
        await session.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Ticket expired")

    user_repo = UserRepository(session)
    prep_log = await user_repo.get_audit_log_by_target(current_user.id, "copilot_prepare", existing.ticket_id)
    prep_detail = prep_log.detail_json if prep_log is not None else {}

    snap_repo = SnapshotRepository(session)
    mkt_row = await snap_repo.latest_market(existing.symbol)
    if req.current_mark_price is not None:
        current_mark = float(req.current_mark_price)
    elif mkt_row is not None:
        current_mark = float(mkt_row.mark_price)
    else:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Harga mark terkini untuk {existing.symbol} tidak tersedia.",
        )

    prepared_mark = float(prep_detail.get("prepared_mark_price") or current_mark)
    drift_bps = abs(current_mark - prepared_mark) / prepared_mark * 10_000.0 if prepared_mark > 0 else 0.0
    if drift_bps > _MAX_DRIFT_BPS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"PRICE_DRIFT_EXCEEDED: drift {drift_bps:.1f} bps > max {_MAX_DRIFT_BPS:.1f} bps",
        )

    side: Literal["LONG", "SHORT"] = "LONG" if existing.side.upper() == "LONG" else "SHORT"
    sl = float(prep_detail.get("stop_loss") or (current_mark * 0.98 if side == "LONG" else current_mark * 1.02))
    tp = float(prep_detail.get("take_profit") or (current_mark * 1.04 if side == "LONG" else current_mark * 0.96))
    lev = float(prep_detail.get("leverage") or 3.0)
    atr = prep_detail.get("atr")
    funding = float(prep_detail.get("funding_rate_hourly") or (mkt_row.funding_rate_hourly if mkt_row else 0.0))

    orm_positions = await port_repo.list_positions(current_user.id)
    domain_positions = _orm_positions_to_domain(orm_positions, {existing.symbol: current_mark})
    risk_cfg = _risk_config_from_account(account.risk_config_json)
    equity_usd = float(account.cash_balance) + sum(
        p.margin_used_usd + p.unrealized_pnl_usd for p in domain_positions
    )

    if account.kill_switch_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Kill-switch aktif — konfirmasi tiket diblokir.",
        )

    slip_frac = _SLIPPAGE_BPS / 10_000.0
    fill_entry = current_mark * (1.0 + slip_frac) if side == "LONG" else current_mark * (1.0 - slip_frac)
    proposal = TradeProposal(
        symbol=existing.symbol,
        side=side,
        entry_price=fill_entry,
        stop_loss=sl,
        take_profit=tp,
        requested_leverage=lev,
        atr_value=float(atr) if atr is not None else None,
        thesis=f"Confirmed Copilot ticket {existing.ticket_id}",
    )
    decision = RiskGate(risk_cfg).evaluate(
        proposal=proposal,
        equity_usd=max(1.0, equity_usd),
        daily_start_equity_usd=max(1.0, float(account.peak_equity)),
        open_positions=domain_positions,
        current_funding_hourly=funding,
    )
    if not decision.approved:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="RiskGate rejected at confirm: " + "; ".join(decision.rejection_reasons),
        )

    entry_fee = decision.notional_usd * (_TAKER_FEE_BPS / 10_000.0)
    try:
        position = await port_repo.open_position(
            account,
            symbol=existing.symbol,
            side=side,
            size_coins=decision.position_size_coins,
            entry_price=fill_entry,
            stop_loss=sl,
            take_profit=tp,
            liquidation_price=decision.estimated_liquidation_price or (fill_entry * 0.5),
            margin_locked_usd=decision.margin_required_usd,
            entry_fee_usd=entry_fee,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))

    ticket = await copilot_repo.confirm_ticket(req.ticket_id, account.id, req.confirm_token)
    if ticket is None or ticket.status != "CONFIRMED_PAPER":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ticket confirmation failed")

    await repo_create_audit(
        session,
        current_user.id,
        "copilot_confirm",
        target=ticket.ticket_id,
        detail={
            "position_id": position.id,
            "fill_entry": fill_entry,
            "drift_bps": round(drift_bps, 2),
            "size_coins": position.size_coins,
            "margin_locked_usd": position.margin_locked_usd,
        },
    )
    await session.commit()
    return {
        "status": "confirmed_paper",
        "ticket_id": ticket.ticket_id,
        "position_id": position.id,
        "symbol": ticket.symbol,
        "side": ticket.side,
        "entry_price": fill_entry,
        "size_coins": position.size_coins,
        "margin_locked_usd": position.margin_locked_usd,
        "drift_bps": round(drift_bps, 2),
        "message": "Paper position opened (simulated). No live execution.",
    }


@app.post("/api/v1/copilot/cancel")
async def copilot_cancel(
    req: CopilotConfirmRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    copilot_repo = CopilotRepository(session)
    ok = await copilot_repo.cancel_ticket(req.ticket_id, account.id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found or not pending")
    await repo_create_audit(session, current_user.id, "copilot_cancel", target=req.ticket_id)
    await session.commit()
    return {"status": "cancelled"}


@app.post("/api/v1/portfolio/positions/{position_id}/close")
async def close_position(
    position_id: int,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
    req: Optional[ClosePositionRequest] = None,
):
    _enforce_csrf(request)
    if not PAPER_TRADING_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="LIVE_EXECUTION_BLOCKED")
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    position = await port_repo.get_position(position_id, account.id)
    if position is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Position not found")

    if req is not None and req.exit_price is not None:
        exit_price = float(req.exit_price)
    else:
        snap_repo = SnapshotRepository(session)
        mkt_row = await snap_repo.latest_market(position.symbol)
        if mkt_row is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Harga mark terkini untuk {position.symbol} tidak tersedia.",
            )
        exit_price = float(mkt_row.mark_price)

    trade = await port_repo.close_position(
        account,
        position,
        exit_price=exit_price,
        slippage_bps=_SLIPPAGE_BPS,
        taker_fee_bps=_TAKER_FEE_BPS,
        close_reason="MANUAL_CLOSE",
    )
    await repo_create_audit(
        session,
        current_user.id,
        "position_close",
        target=str(position_id),
        detail={"symbol": trade.symbol, "realized_pnl_usd": trade.realized_pnl_usd},
    )
    await session.commit()
    return {
        "status": "closed_paper",
        "position_id": position_id,
        "trade_id": trade.id,
        "symbol": trade.symbol,
        "side": trade.side,
        "realized_pnl_usd": round(trade.realized_pnl_usd, 4),
        "total_fee_usd": round(trade.total_fee_usd, 4),
        "cash_balance": round(account.cash_balance, 4),
        "kill_switch_active": account.kill_switch_active,
    }


# ---------------------------------------------------------------------------
# Research & backtest jobs (reads real JSON reports from disk)
# ---------------------------------------------------------------------------


_backtest_jobs: dict[str, dict[str, Any]] = {}


def _load_real_research_report() -> dict[str, Any]:
    report_path = _REPORTS_DIR / "walk_forward_ranging_180d.json"
    if not report_path.exists():
        return {
            "report_id": "walk_forward_ranging_180d",
            "available": False,
            "note": "Laporan walk_forward_ranging_180d.json belum ditemukan di custom/reports/.",
            "graduation_gate": {
                "passed": 0,
                "total": 6,
                "live_execution_unlocked": False,
                "ready_for_controlled_auto": False,
                "verdict": "UNAVAILABLE — PAPER ONLY",
                "checks": [],
            },
            "summary": None,
        }

    raw = json.loads(report_path.read_text(encoding="utf-8"))
    primary = raw.get("primary_walk_forward_60_40") or {}
    profiles = primary.get("profiles") or {}
    rf = profiles.get("regime_filtered")
    bl = profiles.get("baseline_legacy") or {}
    if not isinstance(rf, dict):
        return {
            "report_id": "walk_forward_ranging_180d",
            "available": False,
            "note": "Struktur primary_walk_forward_60_40.profiles.regime_filtered tidak ditemukan.",
            "graduation_gate": {
                "passed": 0,
                "total": 6,
                "live_execution_unlocked": False,
                "ready_for_controlled_auto": False,
                "verdict": "UNAVAILABLE — PAPER ONLY",
                "checks": [],
            },
            "summary": None,
        }

    meta = raw.get("metadata") or {}
    prov = raw.get("dataset_provenance") or {}
    rf_oos_raw = rf.get("out_of_sample") or {}
    bl_oos_raw = bl.get("out_of_sample") or {}
    bt_report = BacktestReport.model_validate(rf)
    gate = evaluate_graduation_gate(bt_report)
    passed_count = sum(1 for c in gate.checks if c.passed)
    regime_pct = (
        ((raw.get("regime_exposure_and_blocks") or {}).get("portfolio_overall") or {}).get("bar_regime_pct") or {}
    )

    rf_is_raw = rf.get("in_sample") or {}
    rf_all_raw = rf.get("overall") or {}
    bl_is_raw = bl.get("in_sample") or {}
    bl_all_raw = bl.get("overall") or {}
    trade_breakdown = raw.get("trade_regime_breakdown") or {}
    multi_fold = raw.get("multi_fold_walk_forward") or {}

    return {
        "report_id": "walk_forward_ranging_180d",
        "available": True,
        "generated_at_utc": meta.get("generated_at_utc"),
        "note": (
            "Sumber nyata: custom/reports/walk_forward_ranging_180d.json "
            "(benchmark jujur 1h+4h 202.71 hari, OOS negatif, sistem tetap PAPER ONLY)."
        ),
        "graduation_gate": {
            "passed": passed_count,
            "total": len(gate.checks),
            "live_execution_unlocked": False,
            "ready_for_controlled_auto": gate.ready_for_controlled_auto,
            "verdict": gate.verdict_summary,
            "checks": [c.model_dump(mode="json") for c in gate.checks],
        },
        "summary": {
            "symbols": meta.get("symbols", ["BTC", "ETH", "SOL"]),
            "evaluation_bars_1h": prov.get("eval_bars_common_aligned"),
            "evaluation_days": prov.get("eval_days_span"),
            "ranging_share_pct": regime_pct.get("ranging"),
            "trending_share_pct": regime_pct.get("trending"),
            "volatile_chop_share_pct": regime_pct.get("volatile_chop"),
            "regime_filtered_is": {
                "net_return_pct": rf_is_raw.get("net_return_pct"),
                "profit_factor": rf_is_raw.get("profit_factor"),
                "expectancy_usd": rf_is_raw.get("expectancy_usd"),
                "max_drawdown_pct": rf_is_raw.get("max_drawdown_pct"),
                "total_trades": rf_is_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_is_raw.get("buy_and_hold_return_pct"),
            },
            "regime_filtered_oos": {
                "net_return_pct": rf_oos_raw.get("net_return_pct"),
                "profit_factor": rf_oos_raw.get("profit_factor"),
                "expectancy_usd": rf_oos_raw.get("expectancy_usd"),
                "max_drawdown_pct": rf_oos_raw.get("max_drawdown_pct"),
                "total_trades": rf_oos_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_oos_raw.get("buy_and_hold_return_pct"),
            },
            "regime_filtered_overall": {
                "net_return_pct": rf_all_raw.get("net_return_pct"),
                "profit_factor": rf_all_raw.get("profit_factor"),
                "max_drawdown_pct": rf_all_raw.get("max_drawdown_pct"),
                "total_trades": rf_all_raw.get("total_trades"),
                "buy_and_hold_return_pct": rf_all_raw.get("buy_and_hold_return_pct"),
            },
            "baseline_legacy_is": {
                "net_return_pct": bl_is_raw.get("net_return_pct"),
                "profit_factor": bl_is_raw.get("profit_factor"),
                "max_drawdown_pct": bl_is_raw.get("max_drawdown_pct"),
                "total_trades": bl_is_raw.get("total_trades"),
            },
            "baseline_legacy_oos": {
                "net_return_pct": bl_oos_raw.get("net_return_pct"),
                "profit_factor": bl_oos_raw.get("profit_factor"),
                "max_drawdown_pct": bl_oos_raw.get("max_drawdown_pct"),
                "total_trades": bl_oos_raw.get("total_trades"),
            },
            "baseline_legacy_overall": {
                "net_return_pct": bl_all_raw.get("net_return_pct"),
                "profit_factor": bl_all_raw.get("profit_factor"),
                "max_drawdown_pct": bl_all_raw.get("max_drawdown_pct"),
                "total_trades": bl_all_raw.get("total_trades"),
            },
        },
        "trade_regime_breakdown": trade_breakdown,
        "multi_fold": multi_fold,
        "strategy_lab_v2": _load_strategy_lab_v2_summary(),
    }


def _load_strategy_lab_v2_summary() -> Optional[dict[str, Any]]:
    lab_path = _REPORTS_DIR / "strategy_research_v2_180d.json"
    if not lab_path.exists():
        return None
    try:
        raw = json.loads(lab_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Failed to parse strategy_research_v2_180d.json: %s", exc)
        return None

    meta = raw.get("metadata") or {}
    prov = raw.get("dataset_provenance") or {}
    profiles_raw = raw.get("profiles") or {}
    multi_fold_raw = raw.get("multi_fold") or {}

    profiles_out: list[dict[str, Any]] = []
    for prof_name in meta.get("profiles_evaluated") or list(profiles_raw.keys()):
        card = profiles_raw.get(prof_name)
        if not isinstance(card, dict):
            continue
        bt = card.get("backtest_report") or {}
        gate = card.get("graduation_gate") or {}
        trb_overall = (card.get("trade_regime_breakdown") or {}).get("overall") or {}
        profiles_out.append(
            {
                "profile": prof_name,
                "trailing_stop_enabled": bool(card.get("trailing_stop_enabled", False)),
                "graduation_passed_count": int(card.get("graduation_passed_count", 0)),
                "graduation_total_checks": int(card.get("graduation_total_checks", 6)),
                "ready_for_controlled_auto": bool(gate.get("ready_for_controlled_auto", False)),
                "live_execution_unlocked": False,
                "graduation_verdict": gate.get("verdict_summary", ""),
                "graduation_checks": gate.get("checks") or [],
                "in_sample": bt.get("in_sample") or {},
                "out_of_sample": bt.get("out_of_sample") or {},
                "overall": bt.get("overall") or {},
                "trade_regime_overall": trb_overall,
            }
        )

    multi_fold_summaries: dict[str, Any] = {}
    for scheme in ("anchored_expanding", "rolling_window"):
        suite = multi_fold_raw.get(scheme)
        if isinstance(suite, dict):
            multi_fold_summaries[scheme] = {
                "total_folds": len(suite.get("folds") or []),
                "profile_summaries": suite.get("profile_summaries") or {},
            }

    return {
        "report_id": "strategy_research_v2_180d",
        "generated_at_utc": meta.get("generated_at_utc"),
        "symbols": meta.get("symbols") or ["BTC", "ETH", "SOL"],
        "evaluation_days": prov.get("eval_days_span"),
        "evaluation_bars_1h": prov.get("eval_bars_common_aligned"),
        "oos_parameter_tuning_performed": bool(meta.get("oos_parameter_tuning_performed", False)),
        "hypothesis_pre_commitment": meta.get("hypothesis_pre_commitment", ""),
        "buy_and_hold": raw.get("buy_and_hold") or {},
        "regime_distribution_overall": raw.get("regime_distribution_overall") or {},
        "verdict": raw.get("verdict") or {},
        "profiles": profiles_out,
        "multi_fold_summaries": multi_fold_summaries,
        "limitations_and_disclosures": raw.get("limitations_and_disclosures") or [],
    }


@app.get("/api/v1/research/reports")
async def research_reports():
    return _load_real_research_report()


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


@app.post("/api/v1/backtests")
async def create_backtest(
    request: Request,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    session: DBSession,
    req: Optional[BacktestCreateRequest] = None,
):
    _enforce_csrf(request)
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


@app.get("/api/v1/backtests/{job_id}")
async def get_backtest(job_id: str, current_user: CurrentUser):
    job = _backtest_jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if job["user_id"] != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not your job")
    return job


# ---------------------------------------------------------------------------
# Settings (risk corridor + BYOK vault)
# ---------------------------------------------------------------------------


@app.get("/api/v1/settings/risk")
async def settings_risk(current_user: CurrentUser, session: DBSession):
    port_repo = PortfolioRepository(session)
    account = await port_repo.get_or_create_account(current_user.id)
    return account.risk_config_json


@app.put("/api/v1/settings/risk")
async def settings_risk_put(
    req: RiskConfigRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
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


@app.get("/api/v1/settings/byok")
async def settings_byok_list(current_user: CurrentUser, session: DBSession):
    byok = BYOKRepository(session, _SESSION_ENCRYPTION)
    hints = await byok.list_hints(current_user.id)
    return {
        "credentials": [
            {
                "provider": h["provider"],
                "key_hint_last4": h["key_hint_last4"],
                "created_at": _ensure_utc(h["created_at"]).isoformat() if h.get("created_at") else None,
            }
            for h in hints
        ]
    }


@app.post("/api/v1/settings/byok")
async def settings_byok(
    req: BYOKRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    byok = BYOKRepository(session, _SESSION_ENCRYPTION)
    await byok.store_credential(current_user.id, req.provider, req.secret_key)
    await repo_create_audit(session, current_user.id, "byok_store", target=req.provider)
    await session.commit()
    return {
        "status": "ok",
        "provider": req.provider,
        "key_hint_last4": req.secret_key[-4:] if len(req.secret_key) >= 4 else req.secret_key,
        "note": "Secret key encrypted (AES-256-GCM envelope); plaintext never stored or returned.",
    }


@app.delete("/api/v1/settings/byok/{provider}")
async def settings_byok_delete(
    provider: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    byok = BYOKRepository(session, _SESSION_ENCRYPTION)
    revoked = await byok.revoke_credential(current_user.id, provider)
    if not revoked:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Credential not found")
    await repo_create_audit(session, current_user.id, "byok_revoke", target=provider)
    await session.commit()
    return {"status": "revoked", "provider": provider}


# ---------------------------------------------------------------------------
# Per-User Watchlist & Deterministic Alert Engine (anti-IDOR)
# ---------------------------------------------------------------------------


async def _load_quotes_map_for_symbols(
    session: DBSession,
    symbols: list[str],
) -> dict[str, dict[str, Any]]:
    quotes: dict[str, dict[str, Any]] = {}
    if not symbols:
        return quotes
    try:
        rows, _ = await _get_screener_rows()
        for r in rows:
            sym = str(r.get("symbol") or "").upper()
            if sym:
                quotes[sym] = r
    except Exception as exc:
        logger.warning("Screener quotes unavailable for watchlist/alerts; falling back to DB: %r", exc)

    snap_repo = SnapshotRepository(session)
    for raw_sym in symbols:
        sym = raw_sym.strip().upper()
        if sym in quotes:
            continue
        row = await snap_repo.latest_market(sym)
        if row is not None:
            raw = row.raw_json if isinstance(row.raw_json, dict) else {}
            quotes[sym] = {
                "symbol": sym,
                "mark_price": float(row.mark_price),
                "change_24h_pct": raw.get("change_24h_pct"),
                "funding_rate_hourly": float(row.funding_rate_hourly),
                "funding_rate_annualized_pct": raw.get(
                    "funding_rate_annualized_pct", float(row.funding_rate_hourly) * 24.0 * 365.0 * 100.0
                ),
                "open_interest_usd": float(row.open_interest_usd),
                "volume_24h_usd": float(row.volume_24h_usd),
            }
    return quotes


@app.get("/api/v1/watchlist")
async def watchlist_list(current_user: CurrentUser, session: DBSession):
    repo = WatchlistAlertRepository(session)
    items = await repo.list_watchlist(current_user.id)
    quotes = await _load_quotes_map_for_symbols(session, [i.symbol for i in items])
    out = []
    for it in items:
        q = quotes.get(it.symbol.upper(), {})
        out.append(
            {
                "id": it.id,
                "symbol": it.symbol,
                "note": it.note,
                "created_at": _ensure_utc(it.created_at).isoformat(),
                "mark_price": q.get("mark_price"),
                "change_24h_pct": q.get("change_24h_pct"),
                "funding_rate_annualized_pct": q.get("funding_rate_annualized_pct"),
                "open_interest_usd": q.get("open_interest_usd"),
                "volume_24h_usd": q.get("volume_24h_usd"),
            }
        )
    return {"items": out, "count": len(out)}


@app.post("/api/v1/watchlist")
async def watchlist_add(
    req: WatchlistAddRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    sym = req.symbol.strip().upper()
    if not sym.isalnum():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Simbol hanya boleh terdiri dari huruf dan angka.",
        )
    repo = WatchlistAlertRepository(session)
    item = await repo.add_watchlist(current_user.id, sym, req.note.strip())
    await session.commit()
    return {
        "id": item.id,
        "symbol": item.symbol,
        "note": item.note,
        "created_at": _ensure_utc(item.created_at).isoformat(),
    }


@app.delete("/api/v1/watchlist/{symbol}")
async def watchlist_remove(
    symbol: str,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    removed = await repo.remove_watchlist(current_user.id, symbol)
    if not removed:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Symbol not in watchlist")
    await session.commit()
    return {"status": "removed", "symbol": symbol.strip().upper()}


@app.get("/api/v1/alerts/rules")
async def alerts_rules_list(current_user: CurrentUser, session: DBSession):
    repo = WatchlistAlertRepository(session)
    rules = await repo.list_rules(current_user.id)
    quotes = await _load_quotes_map_for_symbols(session, [r.symbol for r in rules])
    return {
        "rules": [
            {
                "id": r.id,
                "symbol": r.symbol,
                "condition": r.condition,
                "threshold": r.threshold,
                "note": r.note,
                "is_active": r.is_active,
                "cooldown_seconds": r.cooldown_seconds,
                "last_triggered_at": _ensure_utc(r.last_triggered_at).isoformat() if r.last_triggered_at else None,
                "created_at": _ensure_utc(r.created_at).isoformat(),
                "current_mark_price": quotes.get(r.symbol.upper(), {}).get("mark_price"),
                "current_funding_apr_pct": quotes.get(r.symbol.upper(), {}).get("funding_rate_annualized_pct"),
            }
            for r in rules
        ]
    }


@app.post("/api/v1/alerts/rules")
async def alerts_rule_create(
    req: AlertRuleCreateRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    sym = req.symbol.strip().upper()
    if not sym.isalnum():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Simbol hanya boleh terdiri dari huruf dan angka.",
        )
    repo = WatchlistAlertRepository(session)
    rule = await repo.create_rule(
        user_id=current_user.id,
        symbol=sym,
        condition=req.condition,
        threshold=req.threshold,
        note=req.note.strip(),
        cooldown_seconds=req.cooldown_seconds,
    )
    await repo_create_audit(
        session,
        current_user.id,
        "alert_rule_create",
        target=f"{sym}:{req.condition}",
        detail={"rule_id": rule.id, "threshold": rule.threshold},
    )
    await session.commit()
    return {
        "id": rule.id,
        "symbol": rule.symbol,
        "condition": rule.condition,
        "threshold": rule.threshold,
        "note": rule.note,
        "is_active": rule.is_active,
        "cooldown_seconds": rule.cooldown_seconds,
        "created_at": _ensure_utc(rule.created_at).isoformat(),
    }


@app.patch("/api/v1/alerts/rules/{rule_id}")
async def alerts_rule_toggle(
    rule_id: int,
    req: AlertRuleToggleRequest,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    updated = await repo.set_rule_active(current_user.id, rule_id, req.is_active)
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    await session.commit()
    return {"id": updated.id, "is_active": updated.is_active}


@app.delete("/api/v1/alerts/rules/{rule_id}")
async def alerts_rule_delete(
    rule_id: int,
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    deleted = await repo.delete_rule(current_user.id, rule_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    await session.commit()
    return {"status": "deleted", "rule_id": rule_id}


@app.post("/api/v1/alerts/evaluate")
async def alerts_evaluate(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    rules = await repo.list_rules(current_user.id)
    active_rules = [r for r in rules if r.is_active]
    quotes = await _load_quotes_map_for_symbols(session, [r.symbol for r in active_rules])
    now = datetime.now(timezone.utc)
    new_events = []
    for r in active_rules:
        if r.last_triggered_at is not None:
            elapsed = (now - _ensure_utc(r.last_triggered_at)).total_seconds()
            if elapsed < float(r.cooldown_seconds):
                continue
        quote = quotes.get(r.symbol.upper())
        if quote is None:
            continue
        matched, obs, msg = evaluate_rule_condition(r.condition, r.threshold, quote)
        if matched and obs is not None:
            ev = await repo.record_trigger(
                user_id=current_user.id,
                rule=r,
                observed_value=obs,
                message=msg,
            )
            if ev is None:  # another evaluator already claimed this cooldown
                continue
            new_events.append(
                {
                    "id": ev.id,
                    "rule_id": ev.rule_id,
                    "symbol": ev.symbol,
                    "condition": ev.condition,
                    "threshold": ev.threshold,
                    "observed_value": ev.observed_value,
                    "message": ev.message,
                    "acknowledged": ev.acknowledged,
                    "triggered_at_utc": _ensure_utc(ev.triggered_at_utc).isoformat(),
                }
            )
    unread_count = await repo.count_unacknowledged(current_user.id)
    await session.commit()
    return {
        "evaluated_rules": len(active_rules),
        "triggered_count": len(new_events),
        "unread_count": unread_count,
        "new_events": new_events,
    }


@app.get("/api/v1/alerts/events")
async def alerts_events_list(
    current_user: CurrentUser,
    session: DBSession,
    limit: int = 50,
):
    repo = WatchlistAlertRepository(session)
    events = await repo.list_events(current_user.id, limit=limit)
    unread = await repo.count_unacknowledged(current_user.id)
    return {
        "unread_count": unread,
        "events": [
            {
                "id": e.id,
                "rule_id": e.rule_id,
                "symbol": e.symbol,
                "condition": e.condition,
                "threshold": e.threshold,
                "observed_value": e.observed_value,
                "message": e.message,
                "acknowledged": e.acknowledged,
                "triggered_at_utc": _ensure_utc(e.triggered_at_utc).isoformat(),
            }
            for e in events
        ],
    }


@app.post("/api/v1/alerts/events/ack")
async def alerts_events_ack(
    request: Request,
    current_user: CurrentUser,
    session: DBSession,
):
    _enforce_csrf(request)
    repo = WatchlistAlertRepository(session)
    acked = await repo.acknowledge_all(current_user.id)
    await session.commit()
    return {"status": "ok", "acknowledged_count": acked, "unread_count": 0}


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/healthz")
async def healthz():
    return {
        "status": "ok",
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
        "redis_connected": _redis_listener_task is not None and not _redis_listener_task.done(),
        "database_backend": "postgresql" if get_database_url().startswith("postgresql") else "sqlite",
        "service": "api",
    }


@app.get("/readyz")
async def readyz(session: DBSession):
    await session.execute(text("SELECT 1"))
    return {
        "status": "ready",
        "paper_trading_only": PAPER_TRADING_ONLY,
        "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
    }


__all__ = ["app"]
