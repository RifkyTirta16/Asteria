"""Repository for per-account Autonomous Core state, lease claims, decisions, events, and commands."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from typing import Any, Literal, Optional

from sqlalchemy import and_, desc, or_, select, update
from sqlalchemy.exc import IntegrityError

from custom.logging import get_logger
from custom.storage.models import (
    AutomationClaim,
    AutomationCommand,
    AutomationDecision,
    AutomationEvent,
    AutomationState,
    User,
)
from custom.storage.repos.ai_memory import redact_memory_text, sanitize_decision_factors
from custom.storage.repos.base import RepositoryBase, _token_hex, _utc_now

logger = get_logger(__name__)

AutomationActionLiteral = Literal["start", "pause", "resume", "emergency_stop"]
AutomationModeLiteral = Literal["observe", "paper"]

_MAX_REASON_LEN = 240


class StaleClaimOwnershipError(RuntimeError):
    """Raised when a worker attempts to finalize a claim whose ownership token was taken over."""


class AutomationConflictError(RuntimeError):
    """Raised on expected_version mismatch or request_id payload conflict (HTTP 409)."""


class AutomationForbiddenError(RuntimeError):
    """Raised when an action is not permitted in the current state (HTTP 403)."""


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _iso_utc(dt: Optional[datetime]) -> Optional[str]:
    return _ensure_utc(dt).isoformat() if dt is not None else None


def _sanitize_summary(text: str) -> str:
    cleaned = redact_memory_text(str(text or ""), max_len=_MAX_REASON_LEN)
    return cleaned if cleaned else "no_detail"


def _encode_event_cursor(occurred_at: datetime, row_id: int) -> str:
    raw = f"{_ensure_utc(occurred_at).isoformat()}|{row_id}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def _decode_event_cursor(cursor: str) -> Optional[tuple[datetime, int]]:
    try:
        decoded = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        ts_part, id_part = decoded.rsplit("|", 1)
        return _ensure_utc(datetime.fromisoformat(ts_part)), int(id_part)
    except (ValueError, UnicodeDecodeError):
        return None


def compute_allowed_actions(
    state_row: AutomationState,
    *,
    controls_enabled: bool = True,
) -> list[str]:
    if not controls_enabled:
        return []
    st = (state_row.state or "stopped").lower()
    if st == "stopped":
        return ["start"]
    if st == "running":
        return ["pause", "emergency_stop"]
    if st == "paused":
        return ["resume", "emergency_stop"]
    if st == "degraded":
        return ["pause", "emergency_stop"]
    return []


def serialize_automation_status(
    state_row: AutomationState,
    *,
    controls_enabled: bool = True,
    ai_usage_override: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Serialize AutomationState to the exact Mission Control G2/G3 HTTP contract."""
    strategy_payload: Optional[dict[str, str]]
    if state_row.state == "stopped" and state_row.reason == "never_started" and state_row.heartbeat_at is None:
        strategy_payload = None
    else:
        strategy_payload = {
            "name": state_row.strategy_name,
            "version": state_row.strategy_version,
            "symbol": state_row.symbol,
            "timeframe": state_row.timeframe,
        }

    ai_usage_payload: Optional[dict[str, Any]] = None
    if ai_usage_override is not None:
        ai_usage_payload = ai_usage_override
    elif state_row.ai_enabled:
        ai_usage_payload = {
            "currency": state_row.ai_currency,
            "spent_today": 0.0,
            "spent_month": 0.0,
            "daily_limit": state_row.ai_daily_limit,
            "monthly_limit": state_row.ai_monthly_limit,
        }

    return {
        "state": state_row.state,
        "mode": state_row.mode,
        "version": int(state_row.version),
        "heartbeat_at": _iso_utc(state_row.heartbeat_at),
        "stale_after_seconds": int(state_row.stale_after_seconds),
        "strategy": strategy_payload,
        "next_evaluation_at": _iso_utc(state_row.next_evaluation_at),
        "last_decision": state_row.last_decision_json,
        "reason": state_row.reason,
        "allowed_actions": compute_allowed_actions(state_row, controls_enabled=controls_enabled),
        "ai_usage": ai_usage_payload,
    }


def serialize_automation_event(row: AutomationEvent) -> dict[str, Any]:
    return {
        "id": row.event_id,
        "occurred_at": _ensure_utc(row.occurred_at).isoformat(),
        "kind": row.kind,
        "symbol": row.symbol,
        "reason": row.reason,
        "decision_id": row.decision_id,
    }


class AutomationRepository(RepositoryBase):
    """Per-account autonomous state, claims, decisions, events, and idempotent commands."""

    async def get_or_create_state(
        self,
        user_id: int,
        account_id: int,
        *,
        bot_id: str = "btc-1h-observer",
        symbol: str = "BTC",
        timeframe: str = "1h",
        strategy_name: str = "regime_filtered",
        strategy_version: str = "1.0",
    ) -> AutomationState:
        res = await self.session.execute(
            select(AutomationState).where(
                and_(AutomationState.user_id == user_id, AutomationState.account_id == account_id)
            )
        )
        row = res.scalar_one_or_none()
        if row is not None:
            return row

        row = AutomationState(
            user_id=user_id,
            account_id=account_id,
            bot_id=bot_id,
            state="stopped",
            mode="observe",
            version=1,
            strategy_name=strategy_name,
            strategy_version=strategy_version,
            symbol=symbol.strip().upper(),
            timeframe=timeframe.strip().lower(),
            heartbeat_at=None,
            stale_after_seconds=120,
            next_evaluation_at=None,
            last_decision_json=None,
            reason="never_started",
            emergency_stop_ack_required=False,
            ai_enabled=False,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(row)
                await self.session.flush()
        except IntegrityError:
            res_existing = await self.session.execute(
                select(AutomationState).where(
                    and_(AutomationState.user_id == user_id, AutomationState.account_id == account_id)
                )
            )
            existing = res_existing.scalar_one()
            return existing
        await self.session.refresh(row)
        return row

    async def get_state(self, user_id: int, account_id: int) -> Optional[AutomationState]:
        res = await self.session.execute(
            select(AutomationState).where(
                and_(AutomationState.user_id == user_id, AutomationState.account_id == account_id)
            )
        )
        return res.scalar_one_or_none()

    async def observation_start(self, request_id: str) -> Optional[AutomationCommand]:
        """A request ID is unique per account. Refuse ambiguous cross-account matches."""
        commands = list(await self.session.scalars(
            select(AutomationCommand)
            .join(User, User.id == AutomationCommand.user_id)
            .where(
                AutomationCommand.request_id == request_id,
                AutomationCommand.action == "start",
                AutomationCommand.resulting_state == "running",
                User.status == "active",
            ).limit(2)
        ))
        if len(commands) != 1 or commands[0].response_json.get("mode") != "observe":
            return None
        return commands[0]

    async def list_active_states(self) -> list[AutomationState]:
        res = await self.session.execute(
            select(AutomationState).where(AutomationState.state.in_(("running", "paused", "degraded")))
        )
        return list(res.scalars().all())

    async def slot_completed(self, state: AutomationState, close: datetime) -> bool:
        return await self.session.scalar(select(AutomationClaim.id).where(
            AutomationClaim.account_id == state.account_id, AutomationClaim.bot_id == state.bot_id,
            AutomationClaim.symbol == state.symbol, AutomationClaim.timeframe == state.timeframe,
            AutomationClaim.candle_close_at == close, AutomationClaim.status == "COMPLETED"
        )) is not None

    async def pulse(self, state: AutomationState, now: datetime, reason: str, *, blocked=False, next_close=None):
        values = dict(heartbeat_at=now, reason=reason, updated_at=now)
        if blocked:
            values["next_evaluation_at"] = None
        elif next_close:
            values["next_evaluation_at"] = next_close
        previous = state.reason
        result = await self.session.execute(
            update(AutomationState).where(AutomationState.id == state.id,
                AutomationState.version == state.version, AutomationState.state == state.state
            ).values(**values)
        )
        if result.rowcount and blocked and previous != reason:
            await self.record_event(user_id=state.user_id, account_id=state.account_id, kind="stale_blocked",
                                    symbol=state.symbol, reason=reason, occurred_at=now)

    async def record_event(
        self,
        *,
        user_id: int,
        account_id: int,
        kind: str,
        reason: str,
        symbol: Optional[str] = None,
        decision_id: Optional[str] = None,
        occurred_at: Optional[datetime] = None,
    ) -> AutomationEvent:
        ev = AutomationEvent(
            event_id=f"ev-{_token_hex(8)}",
            user_id=user_id,
            account_id=account_id,
            occurred_at=_ensure_utc(occurred_at) if occurred_at is not None else _utc_now(),
            kind=kind.strip().lower()[:32],
            symbol=symbol.strip().upper()[:24] if symbol else None,
            reason=_sanitize_summary(reason),
            decision_id=decision_id,
        )
        self.session.add(ev)
        await self.session.flush()
        await self.session.refresh(ev)
        return ev

    async def list_events(
        self,
        user_id: int,
        *,
        limit: int = 20,
        cursor: Optional[str] = None,
    ) -> tuple[list[dict[str, Any]], Optional[str]]:
        safe_limit = max(1, min(int(limit), 100))
        stmt = select(AutomationEvent).where(AutomationEvent.user_id == user_id)

        if cursor:
            decoded = _decode_event_cursor(cursor)
            if decoded is not None:
                cur_ts, cur_id = decoded
                stmt = stmt.where(
                    or_(
                        AutomationEvent.occurred_at < cur_ts,
                        and_(AutomationEvent.occurred_at == cur_ts, AutomationEvent.id < cur_id),
                    )
                )

        stmt = stmt.order_by(desc(AutomationEvent.occurred_at), desc(AutomationEvent.id)).limit(
            safe_limit + 1
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        has_more = len(rows) > safe_limit
        page = rows[:safe_limit]
        next_cursor = _encode_event_cursor(page[-1].occurred_at, page[-1].id) if (has_more and page) else None
        return [serialize_automation_event(r) for r in page], next_cursor

    async def list_decisions(self, user_id: int, *, limit: int = 50) -> list[AutomationDecision]:
        res = await self.session.execute(
            select(AutomationDecision)
            .where(AutomationDecision.user_id == user_id)
            .order_by(desc(AutomationDecision.created_at), desc(AutomationDecision.id))
            .limit(max(1, min(int(limit), 200)))
        )
        return list(res.scalars().all())

    async def claim_candle_slot(
        self,
        *,
        user_id: int,
        account_id: int,
        bot_id: str,
        symbol: str,
        timeframe: str,
        candle_close_at: datetime,
        lease_seconds: int = 60,
        now_utc: Optional[datetime] = None,
    ) -> tuple[bool, Optional[str], Optional[AutomationClaim]]:
        """Atomically claim one evaluation slot; supports safe takeover only after lease expiry."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        close_utc = _ensure_utc(candle_close_at)
        sym = symbol.strip().upper()
        tf = timeframe.strip().lower()
        token = _token_hex(16)
        lease_exp = now + timedelta(seconds=max(5, int(lease_seconds)))

        claim = AutomationClaim(
            user_id=user_id,
            account_id=account_id,
            bot_id=bot_id,
            symbol=sym,
            timeframe=tf,
            candle_close_at=close_utc,
            owner_token=token,
            lease_expires_at=lease_exp,
            status="CLAIMED",
            decision_id=None,
            created_at=now,
            updated_at=now,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(claim)
                await self.session.flush()
            await self.session.refresh(claim)
            return True, token, claim
        except IntegrityError:
            logger.debug(
                "Candle slot already exists for account_id=%s bot=%s symbol=%s close=%s",
                account_id,
                bot_id,
                sym,
                close_utc.isoformat(),
            )

        existing_res = await self.session.execute(
            select(AutomationClaim).where(
                and_(
                    AutomationClaim.account_id == account_id,
                    AutomationClaim.bot_id == bot_id,
                    AutomationClaim.symbol == sym,
                    AutomationClaim.timeframe == tf,
                    AutomationClaim.candle_close_at == close_utc,
                )
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is None:
            return False, None, None
        if existing.status != "CLAIMED":
            return False, None, existing

        existing_lease = _ensure_utc(existing.lease_expires_at)
        if existing_lease > now:
            return False, None, existing

        # Expired lease takeover: conditional update guarantees strictly ONE winner.
        old_token = existing.owner_token
        takeover_res = await self.session.execute(
            update(AutomationClaim)
            .where(
                and_(
                    AutomationClaim.id == existing.id,
                    AutomationClaim.status == "CLAIMED",
                    AutomationClaim.owner_token == old_token,
                )
            )
            .values(owner_token=token, lease_expires_at=lease_exp, updated_at=now)
        )
        if takeover_res.rowcount != 1:
            return False, None, existing
        await self.session.flush()
        await self.session.refresh(existing)
        return True, token, existing

    async def finalize_claim_and_record(
        self,
        *,
        state_row: AutomationState,
        claim: AutomationClaim,
        owner_token: str,
        signal: str,
        outcome: str,
        risk_approved: bool,
        reason: str,
        snapshot_recorded_at: Optional[datetime] = None,
        order_position_id: Optional[int] = None,
        next_evaluation_at: Optional[datetime] = None,
        now_utc: Optional[datetime] = None,
        event_kind: Optional[str] = None,
        regime: Optional[str] = None,
        factors: Optional[dict[str, Any]] = None,
        ai_usage_id: Optional[int] = None,
    ) -> AutomationDecision:
        """Atomically finalize claim (verifying ownership token) + write decision & event."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        decision_id = f"dec-{_token_hex(8)}"
        safe_reason = _sanitize_summary(reason)

        upd = await self.session.execute(
            update(AutomationClaim)
            .where(
                and_(
                    AutomationClaim.id == claim.id,
                    AutomationClaim.owner_token == owner_token,
                    AutomationClaim.status == "CLAIMED",
                )
            )
            .values(status="COMPLETED", decision_id=decision_id, updated_at=now)
        )
        if upd.rowcount != 1:
            raise StaleClaimOwnershipError(
                f"Claim {claim.id} ownership lost or already finalized before commit."
            )

        decision = AutomationDecision(
            decision_id=decision_id,
            user_id=state_row.user_id,
            account_id=state_row.account_id,
            bot_id=state_row.bot_id,
            symbol=claim.symbol,
            timeframe=claim.timeframe,
            candle_close_at=_ensure_utc(claim.candle_close_at),
            strategy_name=state_row.strategy_name,
            strategy_version=state_row.strategy_version,
            mode=state_row.mode,
            snapshot_recorded_at=_ensure_utc(snapshot_recorded_at) if snapshot_recorded_at else None,
            signal=signal.upper()[:16],
            outcome=outcome.upper()[:32],
            risk_approved=bool(risk_approved),
            reason=safe_reason,
            order_position_id=order_position_id,
            regime=regime.strip().upper()[:24] if regime else None,
            factors_json=sanitize_decision_factors(factors) if factors is not None else {},
            ai_usage_id=ai_usage_id,
            created_at=now,
        )
        self.session.add(decision)

        derived_kind = event_kind or {
            "OBSERVED": "observation",
            "HOLD": "decision_hold",
            "REJECTED": "risk_rejected",
            "PAPER_ORDER": "paper_order",
            "BLOCKED_STALE": "stale_blocked",
            "BLOCKED_STOPPED": "state_blocked",
        }.get(outcome.upper(), "decision_hold")

        await self.record_event(
            user_id=state_row.user_id,
            account_id=state_row.account_id,
            kind=derived_kind,
            symbol=claim.symbol,
            reason=safe_reason,
            decision_id=decision_id,
            occurred_at=now,
        )

        state_row.heartbeat_at = now
        if next_evaluation_at is not None:
            state_row.next_evaluation_at = _ensure_utc(next_evaluation_at)
        state_row.last_decision_json = {
            "decision_id": decision_id,
            "occurred_at": now.isoformat(),
            "candle_close_at": _ensure_utc(claim.candle_close_at).isoformat(),
            "symbol": claim.symbol,
            "timeframe": claim.timeframe,
            "signal": signal.upper(),
            "outcome": outcome.upper(),
            "reason": safe_reason,
            "strategy_version": state_row.strategy_version,
            "order_id": str(order_position_id) if order_position_id is not None else None,
        }
        state_row.updated_at = now
        await self.session.flush()
        await self.session.refresh(decision)
        return decision

    async def reconcile_pending_claims(
        self,
        *,
        now_utc: Optional[datetime] = None,
        max_candle_age_seconds: int = 3900,
    ) -> dict[str, int]:
        """Reconcile orphaned CLAIMED rows after restart without re-executing missed old candles."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        res = await self.session.execute(
            select(AutomationClaim).where(AutomationClaim.status == "CLAIMED")
        )
        pending = list(res.scalars().all())
        reconciled_completed = 0
        expired_stale = 0

        for claim in pending:
            dec_res = await self.session.execute(
                select(AutomationDecision).where(
                    and_(
                        AutomationDecision.account_id == claim.account_id,
                        AutomationDecision.bot_id == claim.bot_id,
                        AutomationDecision.symbol == claim.symbol,
                        AutomationDecision.timeframe == claim.timeframe,
                        AutomationDecision.candle_close_at == claim.candle_close_at,
                    )
                )
            )
            existing_dec = dec_res.scalar_one_or_none()
            if existing_dec is not None:
                claim.status = "COMPLETED"
                claim.decision_id = existing_dec.decision_id
                claim.updated_at = now
                reconciled_completed += 1
                continue

            lease_exp = _ensure_utc(claim.lease_expires_at)
            candle_age = (now - _ensure_utc(claim.candle_close_at)).total_seconds()
            if lease_exp <= now and candle_age > float(max_candle_age_seconds):
                claim.status = "FAILED"
                claim.updated_at = now
                await self.record_event(
                    user_id=claim.user_id,
                    account_id=claim.account_id,
                    kind="stale_blocked",
                    symbol=claim.symbol,
                    reason=(
                        "Klaim tertunda melewati batas usia candle setelah restart; "
                        "candle terlewat tidak dieksekusi ulang."
                    ),
                    occurred_at=now,
                )
                expired_stale += 1

        await self.session.flush()
        return {"reconciled_completed": reconciled_completed, "expired_stale": expired_stale}

    async def apply_action(
        self,
        *,
        user_id: int,
        account_id: int,
        action: AutomationActionLiteral,
        request_id: str,
        expected_version: int,
        acknowledge_emergency_stop: bool = False,
        requested_mode: Optional[AutomationModeLiteral] = None,
        kill_switch_active: bool = False,
        fresh_data_verified: bool = True,
        now_utc: Optional[datetime] = None,
        ai_usage_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Idempotently validate and apply a state transition with optimistic version locking (C3)."""
        now = _ensure_utc(now_utc) if now_utc is not None else _utc_now()
        req_id = request_id.strip()
        if not req_id:
            raise ValueError("request_id must not be empty")

        state_row = await self.get_or_create_state(user_id, account_id)

        # 1. Idempotency check by (account_id, request_id)
        existing_cmd_res = await self.session.execute(
            select(AutomationCommand).where(
                and_(
                    AutomationCommand.account_id == account_id,
                    AutomationCommand.request_id == req_id,
                )
            )
        )
        existing_cmd = existing_cmd_res.scalar_one_or_none()
        if existing_cmd is not None:
            if existing_cmd.action != action:
                raise AutomationConflictError(
                    f"request_id '{req_id}' already used for action '{existing_cmd.action}'."
                )
            return dict(existing_cmd.response_json)

        # 2. Optimistic version check
        if int(state_row.version) != int(expected_version):
            raise AutomationConflictError(
                f"Version conflict: expected {expected_version}, current server version is {state_row.version}."
            )

        # 3. Transition & safety validation
        allowed = compute_allowed_actions(state_row, controls_enabled=True)
        if action not in allowed:
            raise AutomationForbiddenError(
                f"Action '{action}' is not allowed while bot state is '{state_row.state}'."
            )

        next_state = state_row.state
        next_mode = state_row.mode
        next_reason = state_row.reason
        next_ack_required = bool(state_row.emergency_stop_ack_required)

        if action == "start":
            if state_row.emergency_stop_ack_required and not acknowledge_emergency_stop:
                raise AutomationForbiddenError(
                    "Emergency stop requires explicit acknowledgement before restarting."
                )
            if requested_mode is not None:
                next_mode = requested_mode
            if next_mode == "paper" and kill_switch_active:
                raise AutomationForbiddenError(
                    "Account kill-switch is active; cannot start automated paper execution."
                )
            next_state = "running"
            next_reason = "running"
            next_ack_required = False
        elif action == "pause":
            next_state = "paused"
            next_reason = "user_paused"
        elif action == "resume":
            if not fresh_data_verified:
                raise AutomationForbiddenError(
                    "Cannot resume while market data freshness is unverified."
                )
            if state_row.mode == "paper" and kill_switch_active:
                raise AutomationForbiddenError(
                    "Account kill-switch is active; cannot resume automated paper execution."
                )
            next_state = "running"
            next_reason = "running"
        elif action == "emergency_stop":
            next_state = "stopped"
            next_reason = "emergency_stop"
            next_ack_required = True

        next_version = int(state_row.version) + 1

        # 4. Conditional atomic version-checked UPDATE
        upd = await self.session.execute(
            update(AutomationState)
            .where(
                and_(
                    AutomationState.id == state_row.id,
                    AutomationState.version == expected_version,
                )
            )
            .values(
                state=next_state,
                mode=next_mode,
                version=next_version,
                reason=next_reason,
                emergency_stop_ack_required=next_ack_required,
                heartbeat_at=None if action in ("start", "resume") else AutomationState.heartbeat_at,
                next_evaluation_at=None if action in ("start","resume","emergency_stop") else AutomationState.next_evaluation_at,
                updated_at=now,
            )
        )
        if upd.rowcount != 1:
            raise AutomationConflictError("Concurrent state update detected; reload status and retry.")

        await self.session.flush()
        await self.session.refresh(state_row)

        response_payload = serialize_automation_status(
            state_row,
            controls_enabled=True,
            ai_usage_override=ai_usage_override,
        )

        cmd_row = AutomationCommand(
            user_id=user_id,
            account_id=account_id,
            request_id=req_id,
            action=action,
            expected_version=expected_version,
            resulting_version=next_version,
            resulting_state=next_state,
            response_json=response_payload,
            created_at=now,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(cmd_row)
                await self.session.flush()
        except IntegrityError:
            replay_res = await self.session.execute(
                select(AutomationCommand).where(
                    and_(
                        AutomationCommand.account_id == account_id,
                        AutomationCommand.request_id == req_id,
                    )
                )
            )
            replay = replay_res.scalar_one_or_none()
            if replay is not None and replay.action == action:
                return dict(replay.response_json)
            raise AutomationConflictError(f"Duplicate request_id '{req_id}' conflict.")

        event_reason_map = {
            "start": f"Bot dijalankan dalam mode {next_mode} (v{next_version}).",
            "pause": f"Bot dijeda oleh pengguna; entri baru dihentikan (v{next_version}).",
            "resume": f"Bot dilanjutkan setelah verifikasi data segar (v{next_version}).",
            "emergency_stop": (
                f"Emergency stop dikonfirmasi (v{next_version}): entri baru diblokir, "
                "posisi terbuka tidak dilikuidasi otomatis."
            ),
        }
        await self.record_event(
            user_id=user_id,
            account_id=account_id,
            kind="emergency_stop" if action == "emergency_stop" else "state_changed",
            symbol=state_row.symbol,
            reason=event_reason_map[action],
            occurred_at=now,
        )
        await self.session.flush()
        return response_payload


__all__ = [
    "AutomationRepository",
    "AutomationConflictError",
    "AutomationForbiddenError",
    "StaleClaimOwnershipError",
    "compute_allowed_actions",
    "serialize_automation_status",
    "serialize_automation_event",
]
