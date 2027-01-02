"""M4 Decision Journal, Separate Evaluations, Redaction, and Atomic AI Budget Repository.

Implements `docs/AI_MEMORY.md`:
- Strict per-user isolation (`user_id` & `account_id`) on every read, export, and delete.
- Immutable original decisions (`AutomationDecision`) with separate evaluation records
  (`AutomationDecisionEvaluation`).
- Anti-look-ahead SQL queries (`candle_close_at <= as_of_utc` and `evaluated_at <= as_of_utc`).
- Transparent sample reporting; HOLD / OBSERVED / REJECTED are never counted as profitable trades.
- Defensive redaction blocking secrets, cookies, raw prompts, and `<think>` internal reasoning.
- Atomic per-account daily & monthly AI budget reservation (SQLite + PostgreSQL safe) with
  post-call reconciliation and reservation holding on `UNCERTAIN_BILLING` / provider timeouts.
"""

from __future__ import annotations

import base64
import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Final, Literal, Optional

from sqlalchemy import and_, delete, desc, func, or_, select, update
from sqlalchemy.exc import IntegrityError

from custom.logging import get_logger
from custom.storage.models import (
    AIUsageRecord,
    AutomationDecision,
    AutomationDecisionEvaluation,
    AutomationState,
    PaperPosition,
)
from custom.storage.repos.base import RepositoryBase, _token_hex, _utc_now

logger = get_logger(__name__)

AI_TARIFF_VERSION: Final[str] = "tariff_2027_01_v1"
AI_DEFAULT_CURRENCY: Final[str] = "USD"
MIN_EVALUATED_TRADE_SAMPLE: Final[int] = 5
MIN_RETENTION_DAYS: Final[int] = 7
MAX_RETENTION_DAYS: Final[int] = 365

# Versioned official per-1M-token rates in USD: (input_usd_per_1m, output_usd_per_1m).
# Unknown models return None and MUST NOT have costs guessed or estimated.
AI_MODEL_TARIFFS: Final[dict[str, tuple[float, float]]] = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-helium": (1.50, 7.50),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
    "deepseek-chat": (0.27, 1.10),
    "ollama/local": (0.0, 0.0),
}

_ACTIVE_SPEND_STATUSES: Final[tuple[str, ...]] = ("RESERVED", "SETTLED", "UNCERTAIN_BILLING")
_HELD_RESERVATION_STATUSES: Final[tuple[str, ...]] = ("RESERVED", "UNCERTAIN_BILLING")
_NON_EXECUTED_OUTCOMES: Final[frozenset[str]] = frozenset(
    {"HOLD", "OBSERVED", "REJECTED", "BLOCKED_STOPPED", "BLOCKED_STALE"}
)
_CLOSED_TRADE_STATUSES: Final[frozenset[str]] = frozenset(
    {"CLOSED_TP", "CLOSED_SL", "CLOSED_MANUAL", "CLOSED_LIQ", "CLOSED"}
)
_FORBIDDEN_FACTOR_KEYS: Final[frozenset[str]] = frozenset(
    {
        "raw_prompt",
        "prompt",
        "system_prompt",
        "user_prompt",
        "messages",
        "chain_of_thought",
        "thinking",
        "reasoning",
        "reasoning_content",
        "internal_reasoning",
        "cookie",
        "cookies",
        "set_cookie",
        "authorization",
        "api_key",
        "apikey",
        "secret",
        "secret_key",
        "password",
        "token",
        "access_token",
        "refresh_token",
        "csrf_token",
        "headers",
    }
)

_ENV_SECRET_NAMES: Final[tuple[str, ...]] = (
    "GEMINI_API_KEY",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "API_JWT_SECRET",
    "ASTERIA_MASTER_KEY",
    "COINGLASS_API_KEY",
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    return _ensure_utc(dt).isoformat() if dt is not None else None


def redact_memory_text(text: str, *, max_len: int = 240, extra_secrets: tuple[str, ...] = ()) -> str:
    """Strip internal reasoning tags, credentials, cookies, and API tokens from stored summaries."""
    cleaned = re.sub(r"<think>.*?</think>", " ", str(text or ""), flags=re.DOTALL | re.IGNORECASE)
    for secret in extra_secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for env_name in _ENV_SECRET_NAMES:
        val = os.getenv(env_name, "").strip()
        if val:
            cleaned = cleaned.replace(val, "[REDACTED]")
    cleaned = re.sub(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"\b(?:sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{12,}|gh[po]_[0-9A-Za-z]{12,})\b",
        "[REDACTED]",
        cleaned,
    )
    cleaned = re.sub(
        r"\b((?:cookie|set-cookie|authorization)\s*[:=]\s*)[^;\n]+",
        r"\1[REDACTED]",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"\b((?:asteria_access|asteria_refresh|asteria_csrf_token|asteria_csrf)=)[^;\s]+",
        r"\1[REDACTED]",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"([?&](?:key|api_key|apikey|token)=)[^&\s'\"]+",
        r"\1[REDACTED]",
        cleaned,
        flags=re.IGNORECASE,
    )
    normalized = " ".join(cleaned.split()).strip()
    return normalized[:max_len]


def sanitize_decision_factors(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Keep strictly measurable quantitative factors; strip prompts, secrets, and reasoning blobs."""
    if not isinstance(raw, dict):
        return {}
    safe: dict[str, Any] = {}
    for key, val in raw.items():
        clean_key = str(key).strip()[:48]
        if not clean_key:
            continue
        low_key = clean_key.lower()
        if low_key in _FORBIDDEN_FACTOR_KEYS or any(
            frag in low_key for frag in ("secret", "cookie", "prompt", "password", "token", "thinking")
        ):
            continue
        if val is None or isinstance(val, bool):
            safe[clean_key] = val
        elif isinstance(val, int):
            safe[clean_key] = val
        elif isinstance(val, float):
            if math.isfinite(val):
                safe[clean_key] = round(val, 6)
        elif isinstance(val, str):
            safe[clean_key] = redact_memory_text(val, max_len=160)
        elif isinstance(val, (list, tuple)):
            items: list[Any] = []
            for elem in val[:12]:
                if isinstance(elem, bool) or elem is None:
                    items.append(elem)
                elif isinstance(elem, int):
                    items.append(elem)
                elif isinstance(elem, float) and math.isfinite(elem):
                    items.append(round(elem, 6))
                elif isinstance(elem, str):
                    items.append(redact_memory_text(elem, max_len=120))
            safe[clean_key] = items
    return safe


def lookup_ai_tariff(model: str) -> Optional[tuple[float, float]]:
    """Return `(input_usd_per_1m, output_usd_per_1m)` for a registered model, or None."""
    normalized = (model or "").strip().lower()
    if not normalized:
        return None
    return AI_MODEL_TARIFFS.get(normalized)


def compute_ai_cost_usd(model: str, input_tokens: int, output_tokens: int) -> Optional[float]:
    """Compute exact USD cost from registered tariff; returns None if tariff missing or invalid."""
    tariff = lookup_ai_tariff(model)
    if tariff is None:
        return None
    if input_tokens < 0 or output_tokens < 0:
        return None
    in_rate, out_rate = tariff
    cost = (float(input_tokens) / 1_000_000.0) * in_rate + (float(output_tokens) / 1_000_000.0) * out_rate
    if not math.isfinite(cost) or cost < 0.0:
        return None
    return round(cost, 8)


def _encode_decision_cursor(candle_close_at: datetime, row_id: int) -> str:
    raw = f"{_ensure_utc(candle_close_at).isoformat()}|{row_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_decision_cursor(cursor: str) -> Optional[tuple[datetime, int]]:
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        ts_part, id_part = decoded.rsplit("|", 1)
        return _ensure_utc(datetime.fromisoformat(ts_part)), int(id_part)
    except (ValueError, UnicodeDecodeError):
        return None


def serialize_evaluation(row: AutomationDecisionEvaluation) -> dict[str, Any]:
    return {
        "evaluation_id": row.evaluation_id,
        "decision_id": row.decision_id,
        "evaluated_at": _ensure_utc(row.evaluated_at).isoformat(),
        "horizon": row.horizon,
        "position_status": row.position_status,
        "pnl_after_fees_usd": row.pnl_after_fees_usd,
        "funding_usd": row.funding_usd,
        "fees_usd": row.fees_usd,
        "method_version": row.method_version,
        "notes": row.notes,
        "created_at": _ensure_utc(row.created_at).isoformat(),
    }


def serialize_ai_usage_record(row: AIUsageRecord) -> dict[str, Any]:
    return {
        "usage_id": row.usage_id,
        "request_id": row.request_id,
        "provider": row.provider,
        "model": row.model,
        "tariff_version": row.tariff_version,
        "currency": row.currency,
        "input_tokens": int(row.input_tokens),
        "output_tokens": int(row.output_tokens),
        "reserved_cost": round(float(row.reserved_cost), 8),
        "actual_cost": round(float(row.actual_cost), 8) if row.actual_cost is not None else None,
        "effective_cost": round(float(row.effective_cost), 8),
        "status": row.status,
        "billing_day_utc": row.billing_day_utc,
        "billing_month_utc": row.billing_month_utc,
        "reason": row.reason,
        "created_at": _ensure_utc(row.created_at).isoformat(),
        "reconciled_at": _iso_utc(row.reconciled_at),
    }


def serialize_decision(
    row: AutomationDecision,
    *,
    evaluations: Optional[list[AutomationDecisionEvaluation]] = None,
    ai_usage: Optional[AIUsageRecord] = None,
) -> dict[str, Any]:
    return {
        "decision_id": row.decision_id,
        "bot_id": row.bot_id,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "candle_close_at": _ensure_utc(row.candle_close_at).isoformat(),
        "strategy_name": row.strategy_name,
        "strategy_version": row.strategy_version,
        "mode": row.mode,
        "regime": row.regime,
        "snapshot_recorded_at": _iso_utc(row.snapshot_recorded_at),
        "signal": row.signal,
        "outcome": row.outcome,
        "risk_approved": bool(row.risk_approved),
        "reason": row.reason,
        "order_position_id": row.order_position_id,
        "factors": sanitize_decision_factors(row.factors_json),
        "ai_usage": serialize_ai_usage_record(ai_usage) if ai_usage is not None else None,
        "evaluations": [serialize_evaluation(ev) for ev in (evaluations or [])],
        "created_at": _ensure_utc(row.created_at).isoformat(),
    }


@dataclass(frozen=True)
class BudgetReservationResult:
    allowed: bool
    status: str
    reason: str
    usage_record: Optional[AIUsageRecord] = None
    spent_today: float = 0.0
    spent_month: float = 0.0
    reserved_cost: float = 0.0
    replay: bool = False


class AIMemoryRepository(RepositoryBase):
    """Per-account decision memory, separate evaluations, atomic AI budget, export & delete."""

    async def get_spend_summary(
        self,
        account_id: int,
        *,
        now_utc: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Aggregate effective daily & monthly AI spend (including held reservations) in UTC."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        day_str = now.strftime("%Y-%m-%d")
        month_str = now.strftime("%Y-%m")

        day_res = await self.session.execute(
            select(func.coalesce(func.sum(AIUsageRecord.effective_cost), 0.0)).where(
                and_(
                    AIUsageRecord.account_id == account_id,
                    AIUsageRecord.billing_day_utc == day_str,
                    AIUsageRecord.status.in_(_ACTIVE_SPEND_STATUSES),
                )
            )
        )
        month_res = await self.session.execute(
            select(func.coalesce(func.sum(AIUsageRecord.effective_cost), 0.0)).where(
                and_(
                    AIUsageRecord.account_id == account_id,
                    AIUsageRecord.billing_month_utc == month_str,
                    AIUsageRecord.status.in_(_ACTIVE_SPEND_STATUSES),
                )
            )
        )
        held_res = await self.session.execute(
            select(
                func.count(AIUsageRecord.id),
                func.coalesce(func.sum(AIUsageRecord.effective_cost), 0.0),
            ).where(
                and_(
                    AIUsageRecord.account_id == account_id,
                    AIUsageRecord.billing_month_utc == month_str,
                    AIUsageRecord.status.in_(_HELD_RESERVATION_STATUSES),
                )
            )
        )
        held_count, held_cost = held_res.one()

        return {
            "billing_day_utc": day_str,
            "billing_month_utc": month_str,
            "spent_today": round(float(day_res.scalar_one() or 0.0), 8),
            "spent_month": round(float(month_res.scalar_one() or 0.0), 8),
            "held_reservations_count": int(held_count or 0),
            "held_reservations_cost": round(float(held_cost or 0.0), 8),
        }

    async def build_status_ai_usage(
        self,
        state_row: AutomationState,
        *,
        now_utc: Optional[datetime] = None,
    ) -> Optional[dict[str, Any]]:
        """Build the `ai_usage` field for `GET /api/v1/automation/status` (None when AI disabled)."""
        if not state_row.ai_enabled:
            return None
        summary = await self.get_spend_summary(state_row.account_id, now_utc=now_utc)
        return {
            "currency": state_row.ai_currency or AI_DEFAULT_CURRENCY,
            "spent_today": summary["spent_today"],
            "spent_month": summary["spent_month"],
            "daily_limit": state_row.ai_daily_limit,
            "monthly_limit": state_row.ai_monthly_limit,
        }

    async def reserve_ai_budget(
        self,
        *,
        user_id: int,
        account_id: int,
        request_id: str,
        provider: str,
        model: str,
        max_input_tokens: int,
        max_output_tokens: int,
        now_utc: Optional[datetime] = None,
    ) -> BudgetReservationResult:
        """Atomically reserve maximum AI call cost against daily & monthly per-account quotas.

        Concurrency safety:
        - On PostgreSQL, locks `AutomationState` with `SELECT ... FOR UPDATE`.
        - On both PostgreSQL and SQLite, executes a conditional version-checked UPDATE on
          `automation_states.ai_budget_version` so two concurrent requests at the quota
          boundary cannot both pass.
        """
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        day_str = now.strftime("%Y-%m-%d")
        month_str = now.strftime("%Y-%m")
        req_id = request_id.strip()[:64]
        if not req_id:
            raise ValueError("request_id must not be empty.")
        if max_input_tokens < 0 or max_output_tokens < 0:
            raise ValueError("Token bounds must be non-negative integers.")

        # Idempotent replay check on (account_id, request_id)
        existing_res = await self.session.execute(
            select(AIUsageRecord).where(
                and_(
                    AIUsageRecord.account_id == account_id,
                    AIUsageRecord.user_id == user_id,
                    AIUsageRecord.request_id == req_id,
                )
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is not None:
            spend = await self.get_spend_summary(account_id, now_utc=now)
            return BudgetReservationResult(
                replay=True,
                allowed=existing.status in ("RESERVED", "SETTLED"),
                status=existing.status,
                reason=existing.reason or "idempotent_replay",
                usage_record=existing,
                spent_today=spend["spent_today"],
                spent_month=spend["spent_month"],
                reserved_cost=float(existing.reserved_cost),
            )

        clean_provider = (provider or "unknown").strip().lower()[:32]
        clean_model = (model or "unknown").strip().lower()[:64]

        for _attempt in range(6):
            state_stmt = select(AutomationState).where(
                and_(
                    AutomationState.user_id == user_id,
                    AutomationState.account_id == account_id,
                )
            )
            if self.session.bind is not None and self.session.bind.dialect.name == "postgresql":
                state_stmt = state_stmt.with_for_update()

            state_row = (await self.session.execute(state_stmt)).scalar_one_or_none()
            if state_row is None or not state_row.ai_enabled:
                return BudgetReservationResult(
                    allowed=False,
                    status="AI_DISABLED",
                    reason="AI berbayar nonaktif secara default untuk akun ini.",
                )

            expected_budget_version = int(state_row.ai_budget_version)
            spend = await self.get_spend_summary(account_id, now_utc=now)
            spent_today = spend["spent_today"]
            spent_month = spend["spent_month"]

            max_cost = compute_ai_cost_usd(clean_model, max_input_tokens, max_output_tokens)
            if max_cost is None:
                no_tariff_rec = AIUsageRecord(
                    usage_id=f"aiu-{_token_hex(8)}",
                    request_id=req_id,
                    user_id=user_id,
                    account_id=account_id,
                    provider=clean_provider,
                    model=clean_model,
                    tariff_version="unavailable",
                    currency=state_row.ai_currency or AI_DEFAULT_CURRENCY,
                    input_tokens=0,
                    output_tokens=0,
                    reserved_cost=0.0,
                    actual_cost=0.0,
                    effective_cost=0.0,
                    status="NO_TARIFF",
                    billing_day_utc=day_str,
                    billing_month_utc=month_str,
                    reason=redact_memory_text(
                        f"Tarif resmi tidak tersedia untuk model '{clean_model}'; panggilan AI diblokir."
                    ),
                    created_at=now,
                    reconciled_at=now,
                )
                self.session.add(no_tariff_rec)
                await self.session.flush()
                return BudgetReservationResult(
                    allowed=False,
                    status="NO_TARIFF",
                    reason=no_tariff_rec.reason,
                    usage_record=no_tariff_rec,
                    spent_today=spent_today,
                    spent_month=spent_month,
                    reserved_cost=0.0,
                )

            daily_limit = state_row.ai_daily_limit
            monthly_limit = state_row.ai_monthly_limit

            exceeds_daily = daily_limit is not None and (spent_today + max_cost > float(daily_limit) + 1e-9)
            exceeds_monthly = monthly_limit is not None and (
                spent_month + max_cost > float(monthly_limit) + 1e-9
            )
            if exceeds_daily or exceeds_monthly:
                scope_label = "harian" if exceeds_daily else "bulanan"
                blocked_reason = redact_memory_text(
                    f"Batas anggaran AI {scope_label} tercapai; reservasi ${max_cost:.6f} ditolak."
                )
                blocked_rec = AIUsageRecord(
                    usage_id=f"aiu-{_token_hex(8)}",
                    request_id=req_id,
                    user_id=user_id,
                    account_id=account_id,
                    provider=clean_provider,
                    model=clean_model,
                    tariff_version=AI_TARIFF_VERSION,
                    currency=state_row.ai_currency or AI_DEFAULT_CURRENCY,
                    input_tokens=0,
                    output_tokens=0,
                    reserved_cost=max_cost,
                    actual_cost=0.0,
                    effective_cost=0.0,
                    status="BLOCKED_BUDGET",
                    billing_day_utc=day_str,
                    billing_month_utc=month_str,
                    reason=blocked_reason,
                    created_at=now,
                    reconciled_at=now,
                )
                self.session.add(blocked_rec)
                await self.session.flush()
                return BudgetReservationResult(
                    allowed=False,
                    status="BLOCKED_BUDGET",
                    reason=blocked_reason,
                    usage_record=blocked_rec,
                    spent_today=spent_today,
                    spent_month=spent_month,
                    reserved_cost=max_cost,
                )

            # Atomic optimistic lock bump so two concurrent callers at quota boundary serialize cleanly.
            upd = await self.session.execute(
                update(AutomationState)
                .where(
                    and_(
                        AutomationState.id == state_row.id,
                        AutomationState.ai_budget_version == expected_budget_version,
                    )
                )
                .values(ai_budget_version=expected_budget_version + 1, updated_at=now)
            )
            if upd.rowcount != 1:
                logger.debug(
                    "AI budget concurrent contention for account_id=%s; retrying reservation.",
                    account_id,
                )
                continue

            rec = AIUsageRecord(
                usage_id=f"aiu-{_token_hex(8)}",
                request_id=req_id,
                user_id=user_id,
                account_id=account_id,
                provider=clean_provider,
                model=clean_model,
                tariff_version=AI_TARIFF_VERSION,
                currency=state_row.ai_currency or AI_DEFAULT_CURRENCY,
                input_tokens=0,
                output_tokens=0,
                reserved_cost=max_cost,
                actual_cost=None,
                effective_cost=max_cost,
                status="RESERVED",
                billing_day_utc=day_str,
                billing_month_utc=month_str,
                reason="Anggaran maksimum dipesan sebelum panggilan provider AI.",
                created_at=now,
                reconciled_at=None,
            )
            try:
                async with self.session.begin_nested():
                    self.session.add(rec)
                    await self.session.flush()
            except IntegrityError:
                replay = (
                    await self.session.execute(
                        select(AIUsageRecord).where(
                            and_(
                                AIUsageRecord.account_id == account_id,
                                AIUsageRecord.request_id == req_id,
                            )
                        )
                    )
                ).scalar_one()
                return BudgetReservationResult(
                    replay=True,
                    allowed=replay.status in ("RESERVED", "SETTLED"),
                    status=replay.status,
                    reason=replay.reason or "idempotent_replay",
                    usage_record=replay,
                    spent_today=spent_today,
                    spent_month=spent_month,
                    reserved_cost=float(replay.reserved_cost),
                )

            await self.session.refresh(rec)
            return BudgetReservationResult(
                allowed=True,
                status="RESERVED",
                reason="reserved",
                usage_record=rec,
                spent_today=round(spent_today + max_cost, 8),
                spent_month=round(spent_month + max_cost, 8),
                reserved_cost=max_cost,
            )

        return BudgetReservationResult(
            allowed=False,
            status="BLOCKED_BUDGET",
            reason="Konflik serentak pada reservasi anggaran AI; panggilan dibatalkan.",
        )

    async def reconcile_ai_usage(
        self,
        *,
        user_id: int,
        usage_id: str,
        outcome: Literal["settled", "uncertain_billing", "released", "provider_failed"],
        input_tokens: int = 0,
        output_tokens: int = 0,
        reason: str = "",
        now_utc: Optional[datetime] = None,
    ) -> Optional[AIUsageRecord]:
        """Reconcile a reserved AI call after response or hold reservation when billing is unclear."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        rec = (
            await self.session.execute(
                select(AIUsageRecord).where(
                    and_(AIUsageRecord.usage_id == usage_id, AIUsageRecord.user_id == user_id)
                )
            )
        ).scalar_one_or_none()
        if rec is None:
            return None

        clean_reason = redact_memory_text(reason) if reason else rec.reason
        if outcome == "settled":
            actual = compute_ai_cost_usd(rec.model, max(0, int(input_tokens)), max(0, int(output_tokens)))
            if actual is None:
                rec.status = "UNCERTAIN_BILLING"
                rec.actual_cost = None
                rec.effective_cost = float(rec.reserved_cost)
                rec.reason = redact_memory_text(
                    "Tarif rekonsiliasi tidak tersedia; reservasi biaya tetap ditahan."
                )
            else:
                rec.input_tokens = max(0, int(input_tokens))
                rec.output_tokens = max(0, int(output_tokens))
                rec.actual_cost = actual
                rec.effective_cost = actual
                rec.status = "SETTLED"
                rec.reason = clean_reason or "Biaya aktual direkonsiliasi dari token respons."
        elif outcome == "uncertain_billing":
            # Hold full reservation so timeouts/network drops cannot bypass quota.
            rec.status = "UNCERTAIN_BILLING"
            rec.actual_cost = None
            rec.effective_cost = float(rec.reserved_cost)
            rec.reason = clean_reason or "Status penagihan provider belum jelas; reservasi ditahan."
        elif outcome == "released":
            rec.status = "RELEASED"
            rec.actual_cost = 0.0
            rec.effective_cost = 0.0
            rec.reason = clean_reason or "Reservasi dilepas sebelum panggilan terkirim."
        else:
            rec.status = "PROVIDER_FAILED"
            rec.actual_cost = 0.0
            rec.effective_cost = 0.0
            rec.reason = clean_reason or "Provider gagal sebelum penagihan."

        rec.reconciled_at = now
        await self.session.flush()
        await self.session.refresh(rec)
        return rec

    async def list_ai_usage(
        self,
        user_id: int,
        *,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 100))
        rows = (
            await self.session.execute(
                select(AIUsageRecord)
                .where(AIUsageRecord.user_id == user_id)
                .order_by(desc(AIUsageRecord.created_at), desc(AIUsageRecord.id))
                .limit(safe_limit)
            )
        ).scalars().all()
        return [serialize_ai_usage_record(r) for r in rows]

    async def update_ai_policy(
        self,
        *,
        state_row: AutomationState,
        ai_enabled: Optional[bool] = None,
        ai_requires_opinion: Optional[bool] = None,
        daily_limit: Optional[float] = None,
        monthly_limit: Optional[float] = None,
        clear_daily_limit: bool = False,
        clear_monthly_limit: bool = False,
        retention_days: Optional[int] = None,
        now_utc: Optional[datetime] = None,
    ) -> AutomationState:
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        if ai_enabled is not None:
            state_row.ai_enabled = bool(ai_enabled)
        if ai_requires_opinion is not None:
            state_row.ai_requires_opinion = bool(ai_requires_opinion)
        if clear_daily_limit:
            state_row.ai_daily_limit = None
        elif daily_limit is not None:
            val = float(daily_limit)
            if not math.isfinite(val) or val < 0.0:
                raise ValueError("daily_limit must be a finite non-negative number.")
            state_row.ai_daily_limit = round(val, 6)
        if clear_monthly_limit:
            state_row.ai_monthly_limit = None
        elif monthly_limit is not None:
            val = float(monthly_limit)
            if not math.isfinite(val) or val < 0.0:
                raise ValueError("monthly_limit must be a finite non-negative number.")
            state_row.ai_monthly_limit = round(val, 6)
        if retention_days is not None:
            days = int(retention_days)
            if days < MIN_RETENTION_DAYS or days > MAX_RETENTION_DAYS:
                raise ValueError(
                    f"retention_days must be between {MIN_RETENTION_DAYS} and {MAX_RETENTION_DAYS}."
                )
            state_row.ai_retention_days = days
        if (
            state_row.ai_daily_limit is not None
            and state_row.ai_monthly_limit is not None
            and state_row.ai_daily_limit > state_row.ai_monthly_limit
        ):
            raise ValueError("daily_limit cannot exceed monthly_limit.")
        state_row.updated_at = now
        await self.session.flush()
        await self.session.refresh(state_row)
        return state_row

    async def record_evaluation(
        self,
        *,
        user_id: int,
        decision_id: str,
        evaluated_at: datetime,
        horizon: str,
        position_status: str,
        pnl_after_fees_usd: Optional[float] = None,
        funding_usd: Optional[float] = None,
        fees_usd: Optional[float] = None,
        method_version: str = "eval_v1",
        notes: str = "",
    ) -> Optional[AutomationDecisionEvaluation]:
        """Attach a separate post-hoc evaluation to an immutable decision (owner-verified)."""
        dec = (
            await self.session.execute(
                select(AutomationDecision).where(
                    and_(
                        AutomationDecision.decision_id == decision_id,
                        AutomationDecision.user_id == user_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if dec is None:
            return None

        eval_ts = _ensure_utc(evaluated_at)
        if eval_ts < _ensure_utc(dec.candle_close_at):
            raise ValueError("evaluated_at cannot precede the decision candle_close_at timestamp.")

        clean_horizon = (horizon or "closed").strip().lower()[:24]
        clean_status = (position_status or "HOLD_NO_TRADE").strip().upper()[:32]
        clean_method = (method_version or "eval_v1").strip()[:32]

        # Enforce M4 invariant: non-executed decisions (HOLD/OBSERVED/REJECTED) never carry trade PnL.
        if dec.outcome.upper() in _NON_EXECUTED_OUTCOMES:
            if pnl_after_fees_usd is not None:
                raise ValueError(
                    f"Decision outcome '{dec.outcome}' was not executed; cannot record trade PnL."
                )
            if clean_status in _CLOSED_TRADE_STATUSES:
                raise ValueError(
                    f"Decision outcome '{dec.outcome}' cannot use executed trade status '{clean_status}'."
                )

        for label, num in (
            ("pnl_after_fees_usd", pnl_after_fees_usd),
            ("funding_usd", funding_usd),
            ("fees_usd", fees_usd),
        ):
            if num is not None and not math.isfinite(float(num)):
                raise ValueError(f"{label} must be finite.")

        existing = (
            await self.session.execute(
                select(AutomationDecisionEvaluation).where(
                    and_(
                        AutomationDecisionEvaluation.decision_id == dec.decision_id,
                        AutomationDecisionEvaluation.horizon == clean_horizon,
                        AutomationDecisionEvaluation.method_version == clean_method,
                    )
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ValueError(
                f"Evaluation already recorded for decision={dec.decision_id} "
                f"horizon={clean_horizon} method={clean_method}."
            )

        ev = AutomationDecisionEvaluation(
            evaluation_id=f"eval-{_token_hex(8)}",
            decision_id=dec.decision_id,
            user_id=user_id,
            account_id=dec.account_id,
            evaluated_at=eval_ts,
            horizon=clean_horizon,
            position_status=clean_status,
            pnl_after_fees_usd=round(float(pnl_after_fees_usd), 6) if pnl_after_fees_usd is not None else None,
            funding_usd=round(float(funding_usd), 6) if funding_usd is not None else None,
            fees_usd=round(float(fees_usd), 6) if fees_usd is not None else None,
            method_version=clean_method,
            notes=redact_memory_text(notes),
            created_at=_utc_now(),
        )
        self.session.add(ev)
        await self.session.flush()
        await self.session.refresh(ev)
        return ev

    async def query_decisions(
        self,
        user_id: int,
        *,
        symbol: Optional[str] = None,
        timeframe: Optional[str] = None,
        regime: Optional[str] = None,
        strategy_name: Optional[str] = None,
        strategy_version: Optional[str] = None,
        outcome: Optional[str] = None,
        signal: Optional[str] = None,
        as_of_utc: Optional[datetime] = None,
        limit: int = 20,
        cursor: Optional[str] = None,
    ) -> dict[str, Any]:
        """Query user-scoped decisions & anti-look-ahead evaluations with transparent sample metrics."""
        safe_limit = max(1, min(int(limit), 100))
        cutoff = _ensure_utc(as_of_utc) if as_of_utc is not None else None

        filters = [AutomationDecision.user_id == user_id]
        if symbol:
            filters.append(AutomationDecision.symbol == symbol.strip().upper())
        if timeframe:
            filters.append(AutomationDecision.timeframe == timeframe.strip().lower())
        if regime:
            filters.append(AutomationDecision.regime == regime.strip().upper())
        if strategy_name:
            filters.append(AutomationDecision.strategy_name == strategy_name.strip().lower())
        if strategy_version:
            filters.append(AutomationDecision.strategy_version == strategy_version.strip())
        if outcome:
            filters.append(AutomationDecision.outcome == outcome.strip().upper())
        if signal:
            filters.append(AutomationDecision.signal == signal.strip().upper())
        if cutoff is not None:
            filters.append(AutomationDecision.candle_close_at <= cutoff)

        # Load matched decision set for transparent sample statistics (bounded safely to user history).
        all_matched = list(
            (
                await self.session.execute(
                    select(AutomationDecision)
                    .where(and_(*filters))
                    .order_by(desc(AutomationDecision.candle_close_at), desc(AutomationDecision.id))
                )
            )
            .scalars()
            .all()
        )

        matched_ids = [d.decision_id for d in all_matched]
        evals_by_decision: dict[str, list[AutomationDecisionEvaluation]] = {}
        if matched_ids:
            eval_filters = [
                AutomationDecisionEvaluation.user_id == user_id,
                AutomationDecisionEvaluation.decision_id.in_(matched_ids),
            ]
            if cutoff is not None:
                # Anti-look-ahead: exclude evaluations unavailable before `as_of_utc`.
                eval_filters.append(AutomationDecisionEvaluation.evaluated_at <= cutoff)
            eval_rows = (
                await self.session.execute(
                    select(AutomationDecisionEvaluation)
                    .where(and_(*eval_filters))
                    .order_by(desc(AutomationDecisionEvaluation.evaluated_at), desc(AutomationDecisionEvaluation.id))
                )
            ).scalars().all()
            for ev in eval_rows:
                evals_by_decision.setdefault(ev.decision_id, []).append(ev)

        # Compute transparent summary without ever treating HOLD/OBSERVED as profitable trades.
        total_decisions = len(all_matched)
        hold_count = sum(1 for d in all_matched if d.outcome.upper() == "HOLD")
        observed_count = sum(1 for d in all_matched if d.outcome.upper() == "OBSERVED")
        rejected_count = sum(1 for d in all_matched if d.outcome.upper() == "REJECTED")
        paper_order_count = sum(1 for d in all_matched if d.outcome.upper() == "PAPER_ORDER")

        evaluated_decisions = 0
        missing_evaluations_count = 0
        trade_evaluated_count = 0
        trade_win_count = 0
        trade_loss_count = 0
        trade_net_pnl_usd = 0.0

        for d in all_matched:
            evs = evals_by_decision.get(d.decision_id, [])
            if evs:
                evaluated_decisions += 1
            else:
                missing_evaluations_count += 1

            # Only executed PAPER_ORDER decisions with closed trade evaluations count toward trade win/PnL.
            if d.outcome.upper() == "PAPER_ORDER":
                closed_eval = next(
                    (
                        e
                        for e in sorted(evs, key=lambda e: e.method_version != "ledger_v1")
                        if e.position_status.upper() in _CLOSED_TRADE_STATUSES
                        and e.pnl_after_fees_usd is not None
                    ),
                    None,
                )
                if closed_eval is not None and closed_eval.pnl_after_fees_usd is not None:
                    trade_evaluated_count += 1
                    pnl_val = float(closed_eval.pnl_after_fees_usd)
                    trade_net_pnl_usd += pnl_val
                    if pnl_val > 0.0:
                        trade_win_count += 1
                    elif pnl_val < 0.0:
                        trade_loss_count += 1

        sufficient_sample = trade_evaluated_count >= MIN_EVALUATED_TRADE_SAMPLE
        limitations: list[str] = []
        if total_decisions == 0:
            limitations.append("Belum ada rekaman keputusan untuk filter ini.")
        else:
            if not sufficient_sample:
                limitations.append(
                    f"Sampel transaksi terevaluasi belum cukup ({trade_evaluated_count} < {MIN_EVALUATED_TRADE_SAMPLE}); statistik belum representatif."
                )
            if missing_evaluations_count > 0:
                limitations.append(
                    f"{missing_evaluations_count} dari {total_decisions} keputusan belum memiliki evaluasi hasil."
                )
            if hold_count > 0 or observed_count > 0:
                limitations.append(
                    "Keputusan HOLD dan OBSERVED tidak pernah dihitung sebagai transaksi menguntungkan."
                )
            if cutoff is not None:
                limitations.append(
                    f"Mode anti-look-ahead aktif: hanya keputusan & evaluasi hingga {cutoff.isoformat()}."
                )

        period_start = _iso_utc(all_matched[-1].candle_close_at) if all_matched else None
        period_end = _iso_utc(all_matched[0].candle_close_at) if all_matched else None

        # Paginate items with cursor on (candle_close_at DESC, id DESC).
        page_stmt = select(AutomationDecision).where(and_(*filters))
        if cursor:
            decoded = _decode_decision_cursor(cursor)
            if decoded is not None:
                cur_ts, cur_id = decoded
                page_stmt = page_stmt.where(
                    or_(
                        AutomationDecision.candle_close_at < cur_ts,
                        and_(
                            AutomationDecision.candle_close_at == cur_ts,
                            AutomationDecision.id < cur_id,
                        ),
                    )
                )
        page_rows = list(
            (
                await self.session.execute(
                    page_stmt.order_by(
                        desc(AutomationDecision.candle_close_at), desc(AutomationDecision.id)
                    ).limit(safe_limit + 1)
                )
            )
            .scalars()
            .all()
        )
        has_more = len(page_rows) > safe_limit
        page = page_rows[:safe_limit]
        next_cursor = (
            _encode_decision_cursor(page[-1].candle_close_at, page[-1].id) if (has_more and page) else None
        )

        # Fetch linked AI usage records in one query for the current page.
        usage_ids = [d.ai_usage_id for d in page if d.ai_usage_id is not None]
        usage_map: dict[int, AIUsageRecord] = {}
        if usage_ids:
            u_rows = (
                await self.session.execute(
                    select(AIUsageRecord).where(
                        and_(AIUsageRecord.user_id == user_id, AIUsageRecord.id.in_(usage_ids))
                    )
                )
            ).scalars().all()
            usage_map = {u.id: u for u in u_rows}

        return {
            "items": [
                serialize_decision(
                    d,
                    evaluations=evals_by_decision.get(d.decision_id, []),
                    ai_usage=usage_map.get(d.ai_usage_id) if d.ai_usage_id is not None else None,
                )
                for d in page
            ],
            "next_cursor": next_cursor,
            "summary": {
                "total_decisions": total_decisions,
                "evaluated_decisions": evaluated_decisions,
                "missing_evaluations_count": missing_evaluations_count,
                "paper_order_count": paper_order_count,
                "hold_count": hold_count,
                "observed_count": observed_count,
                "rejected_count": rejected_count,
                "trade_evaluated_count": trade_evaluated_count,
                "trade_win_count": trade_win_count,
                "trade_loss_count": trade_loss_count,
                "trade_win_rate_pct": (
                    round((trade_win_count / trade_evaluated_count) * 100.0, 2)
                    if trade_evaluated_count > 0
                    else None
                ),
                "trade_net_pnl_usd": round(trade_net_pnl_usd, 6) if trade_evaluated_count > 0 else None,
                "min_sample_size": MIN_EVALUATED_TRADE_SAMPLE,
                "sufficient_sample": sufficient_sample,
                "period_start_utc": period_start,
                "period_end_utc": period_end,
                "as_of_utc": _iso_utc(cutoff),
                "limitations": limitations,
            },
        }

    async def get_decision_detail(
        self,
        user_id: int,
        decision_id: str,
        *,
        as_of_utc: Optional[datetime] = None,
    ) -> Optional[dict[str, Any]]:
        dec = (
            await self.session.execute(
                select(AutomationDecision).where(
                    and_(
                        AutomationDecision.decision_id == decision_id,
                        AutomationDecision.user_id == user_id,
                    )
                )
            )
        ).scalar_one_or_none()
        if dec is None:
            return None
        cutoff = _ensure_utc(as_of_utc) if as_of_utc is not None else None
        if cutoff is not None and _ensure_utc(dec.candle_close_at) > cutoff:
            return None

        eval_filters = [
            AutomationDecisionEvaluation.user_id == user_id,
            AutomationDecisionEvaluation.decision_id == dec.decision_id,
        ]
        if cutoff is not None:
            eval_filters.append(AutomationDecisionEvaluation.evaluated_at <= cutoff)
        evals = list(
            (
                await self.session.execute(
                    select(AutomationDecisionEvaluation)
                    .where(and_(*eval_filters))
                    .order_by(desc(AutomationDecisionEvaluation.evaluated_at), desc(AutomationDecisionEvaluation.id))
                )
            )
            .scalars()
            .all()
        )
        ai_rec: Optional[AIUsageRecord] = None
        if dec.ai_usage_id is not None:
            ai_rec = (
                await self.session.execute(
                    select(AIUsageRecord).where(
                        and_(AIUsageRecord.id == dec.ai_usage_id, AIUsageRecord.user_id == user_id)
                    )
                )
            ).scalar_one_or_none()
        return serialize_decision(dec, evaluations=evals, ai_usage=ai_rec)

    async def export_user_memory(
        self,
        user_id: int,
        state_row: AutomationState,
        *,
        now_utc: Optional[datetime] = None,
    ) -> dict[str, Any]:
        """Export user-scoped redacted decision memory, evaluations, and AI usage ledger."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        query_res = await self.query_decisions(user_id, limit=100)
        usage_rows = await self.list_ai_usage(user_id, limit=100)
        return {
            "exported_at_utc": now.isoformat(),
            "retention_days": int(state_row.ai_retention_days),
            "tariff_version": AI_TARIFF_VERSION,
            "currency": state_row.ai_currency or AI_DEFAULT_CURRENCY,
            "ai_enabled": bool(state_row.ai_enabled),
            "ai_requires_opinion": bool(state_row.ai_requires_opinion),
            "summary": query_res["summary"],
            "decisions": query_res["items"],
            "ai_usage_records": usage_rows,
        }

    async def evaluate_due(self, now: datetime) -> None:
        """Mark non-trades after an hour, without simulating a hypothetical profit."""
        evaluated = select(AutomationDecisionEvaluation.id).where(
            AutomationDecisionEvaluation.decision_id == AutomationDecision.decision_id,
            AutomationDecisionEvaluation.method_version == "horizon_v1"
        ).exists()
        rows = await self.session.scalars(select(AutomationDecision).where(
            AutomationDecision.outcome.in_(_NON_EXECUTED_OUTCOMES),
            AutomationDecision.created_at <= now - timedelta(hours=1), ~evaluated
        ).order_by(AutomationDecision.id).limit(100))
        for decision in rows:
            try:
                async with self.session.begin_nested():
                    await self.record_evaluation(
                        user_id=decision.user_id, decision_id=decision.decision_id, evaluated_at=now,
                        horizon="1h", method_version="horizon_v1",
                        position_status="HOLD_NO_TRADE" if decision.outcome == "HOLD" else "NOT_EXECUTED",
                    )
            except (IntegrityError, ValueError):
                # Another runner may have recorded this horizon first.
                continue

    async def apply_retention(self, now: datetime) -> None:
        rows = await self.session.execute(select(
            AutomationState.user_id, AutomationState.account_id, AutomationState.ai_retention_days
        ))
        for uid, aid, days in rows:
            await self.delete_user_memory(uid, aid, older_than_days=days, now_utc=now)

    async def delete_user_memory(
        self,
        user_id: int,
        account_id: int,
        *,
        older_than_days: Optional[int] = None,
        now_utc: Optional[datetime] = None,
    ) -> dict[str, int]:
        """Delete user-scoped decision journal, separate evaluations, and AI usage records."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        current_month = now.strftime("%Y-%m")
        cutoff: Optional[datetime] = None
        if older_than_days is not None:
            if int(older_than_days) < 1:
                raise ValueError("older_than_days must be >= 1.")
            cutoff = now - timedelta(days=int(older_than_days))

        # Preserve current-month billed/reserved rows so memory deletion cannot reset active quotas.
        deletable_usage_clause = or_(
            AIUsageRecord.billing_month_utc < current_month,
            AIUsageRecord.effective_cost <= 0.0,
        )

        if cutoff is not None:
            # Keep journal linkage until the position has closed. Explicit deletion still wins.
            expired = select(AutomationDecision.decision_id).where(
                AutomationDecision.user_id == user_id, AutomationDecision.account_id == account_id,
                AutomationDecision.candle_close_at < cutoff,
                ~select(PaperPosition.id).where(
                    PaperPosition.account_id == account_id,
                    PaperPosition.automation_decision_id == AutomationDecision.decision_id
                ).exists(),
            )
            eval_del = await self.session.execute(
                delete(AutomationDecisionEvaluation).where(AutomationDecisionEvaluation.decision_id.in_(expired))
            )
            dec_del = await self.session.execute(
                delete(AutomationDecision).where(AutomationDecision.decision_id.in_(expired))
            )
            await self.session.execute(update(AutomationState).where(
                AutomationState.account_id == account_id, AutomationState.user_id == user_id,
                ~select(AutomationDecision.id).where(AutomationDecision.account_id == account_id).exists()
            ).values(last_decision_json=None))
            usage_del = await self.session.execute(
                delete(AIUsageRecord).where(
                    and_(
                        AIUsageRecord.user_id == user_id,
                        AIUsageRecord.created_at < cutoff,
                        AIUsageRecord.status.notin_(_HELD_RESERVATION_STATUSES),
                        deletable_usage_clause,
                    )
                )
            )
        else:
            eval_del = await self.session.execute(
                delete(AutomationDecisionEvaluation).where(
                    AutomationDecisionEvaluation.user_id == user_id
                )
            )
            dec_del = await self.session.execute(
                delete(AutomationDecision).where(AutomationDecision.user_id == user_id)
            )
            usage_del = await self.session.execute(
                delete(AIUsageRecord).where(
                    and_(
                        AIUsageRecord.user_id == user_id,
                        AIUsageRecord.status.notin_(_HELD_RESERVATION_STATUSES),
                        deletable_usage_clause,
                    )
                )
            )
            await self.session.execute(
                update(AutomationState)
                .where(
                    and_(
                        AutomationState.user_id == user_id,
                        AutomationState.account_id == account_id,
                    )
                )
                .values(last_decision_json=None, updated_at=now)
            )

        preserved_count = int(
            (
                await self.session.execute(
                    select(func.count(AIUsageRecord.id)).where(
                        and_(
                            AIUsageRecord.user_id == user_id,
                            AIUsageRecord.billing_month_utc == current_month,
                            AIUsageRecord.effective_cost > 0.0,
                        )
                    )
                )
            ).scalar_one()
            or 0
        )

        await self.session.flush()
        return {
            "deleted_decisions": int(dec_del.rowcount or 0),
            "deleted_evaluations": int(eval_del.rowcount or 0),
            "deleted_ai_usage": int(usage_del.rowcount or 0),
            "preserved_active_billing_records": preserved_count,
        }


__all__ = [
    "AI_DEFAULT_CURRENCY",
    "AI_MODEL_TARIFFS",
    "AI_TARIFF_VERSION",
    "AIMemoryRepository",
    "BudgetReservationResult",
    "MAX_RETENTION_DAYS",
    "MIN_EVALUATED_TRADE_SAMPLE",
    "MIN_RETENTION_DAYS",
    "compute_ai_cost_usd",
    "lookup_ai_tariff",
    "redact_memory_text",
    "sanitize_decision_factors",
    "serialize_ai_usage_record",
    "serialize_decision",
    "serialize_evaluation",
]
