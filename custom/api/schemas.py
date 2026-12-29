"""HTTP request models shared by the Asteria routers."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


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


class AutomationActionRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    action: Literal["start", "pause", "resume", "emergency_stop"]
    request_id: str = Field(min_length=1, max_length=64)
    expected_version: int = Field(ge=1)
    acknowledge_emergency_stop: bool = False
    mode: Optional[Literal["observe", "paper"]] = None


class DecisionEvaluationCreateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    evaluated_at: Optional[str] = None
    horizon: str = Field(default="closed", min_length=1, max_length=24)
    position_status: Literal[
        "HOLD_NO_TRADE",
        "OBSERVED_NO_TRADE",
        "REJECTED_NO_TRADE",
        "OPEN",
        "CLOSED_TP",
        "CLOSED_SL",
        "CLOSED_MANUAL",
        "CLOSED_LIQ",
        "CLOSED",
    ]
    pnl_after_fees_usd: Optional[float] = None
    funding_usd: Optional[float] = None
    fees_usd: Optional[float] = None
    method_version: str = Field(default="eval_v1", min_length=1, max_length=32)
    notes: str = Field(default="", max_length=240)


class AIPolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    advisor_provider: Literal["gemini", "openai", "deepseek"] | None = None
    ai_enabled: Optional[bool] = None
    ai_requires_opinion: Optional[bool] = None
    daily_limit: Optional[float] = Field(default=None, ge=0.0)
    monthly_limit: Optional[float] = Field(default=None, ge=0.0)
    clear_daily_limit: bool = False
    clear_monthly_limit: bool = False
    retention_days: Optional[int] = Field(default=None, ge=7, le=365)


ArenaProfileLiteral = Literal[
    "baseline_legacy",
    "regime_filtered",
    "range_mean_reversion",
    "structural_trend_v2",
]


class ArenaRunCreateRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    symbols: list[str] = Field(default_factory=lambda: ["BTC"], min_length=1, max_length=3)
    profiles: list[ArenaProfileLiteral] = Field(
        default_factory=lambda: ["baseline_legacy", "regime_filtered"],
        min_length=2,
        max_length=4,
    )
    days: Literal[7, 14, 30] = 7
    train_ratio: float = Field(default=0.6, ge=0.2, le=0.8)
    initial_balance_usd: float = Field(default=10_000.0, ge=100.0, le=10_000_000.0)
    slippage_bps: float = Field(default=5.0, ge=0.0, le=100.0)
    taker_fee_bps: float = Field(default=5.0, ge=0.0, le=100.0)
    requested_leverage: float = Field(default=3.0, ge=1.0, le=10.0)


class ArenaCompareRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    run_id_a: str = Field(min_length=1, max_length=64)
    run_id_b: str = Field(min_length=1, max_length=64)


class TelegramConfirmation(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", strict=True)
    code: str = Field(pattern=r"^[a-f0-9]{16}$")


class TelegramPreferences(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid", strict=True)
    notifications: bool
