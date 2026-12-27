"""Watchlist and alert ownership, cooldowns and events."""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from sqlalchemy import and_, delete, func, select, update

from custom.storage.models import UserAlertEvent, UserAlertRule, UserWatchlistItem
from custom.storage.repos.base import RepositoryBase, _utc_now


class WatchlistAlertRepository(RepositoryBase):
    async def list_watchlist(self, user_id: int) -> list[UserWatchlistItem]:
        result = await self.session.execute(
            select(UserWatchlistItem)
            .where(UserWatchlistItem.user_id == user_id)
            .order_by(UserWatchlistItem.created_at.asc())
        )
        return list(result.scalars().all())

    async def add_watchlist(self, user_id: int, symbol: str, note: str = "") -> UserWatchlistItem:
        sym = symbol.strip().upper()
        existing_res = await self.session.execute(
            select(UserWatchlistItem).where(
                and_(UserWatchlistItem.user_id == user_id, UserWatchlistItem.symbol == sym)
            )
        )
        existing = existing_res.scalar_one_or_none()
        if existing is not None:
            if note:
                existing.note = note[:160]
                await self.session.flush()
                await self.session.refresh(existing)
            return existing
        item = UserWatchlistItem(user_id=user_id, symbol=sym, note=note[:160])
        self.session.add(item)
        await self.session.flush()
        await self.session.refresh(item)
        return item

    async def remove_watchlist(self, user_id: int, symbol: str) -> bool:
        sym = symbol.strip().upper()
        res = await self.session.execute(
            delete(UserWatchlistItem).where(
                and_(UserWatchlistItem.user_id == user_id, UserWatchlistItem.symbol == sym)
            )
        )
        await self.session.flush()
        return (res.rowcount or 0) > 0

    async def list_rules(self, user_id: int) -> list[UserAlertRule]:
        result = await self.session.execute(
            select(UserAlertRule)
            .where(UserAlertRule.user_id == user_id)
            .order_by(UserAlertRule.created_at.desc())
        )
        return list(result.scalars().all())

    async def create_rule(
        self,
        *,
        user_id: int,
        symbol: str,
        condition: str,
        threshold: float,
        note: str = "",
        cooldown_seconds: int = 300,
    ) -> UserAlertRule:
        rule = UserAlertRule(
            user_id=user_id,
            symbol=symbol.strip().upper(),
            condition=condition.strip().upper(),
            threshold=float(threshold),
            note=note[:160],
            is_active=True,
            cooldown_seconds=max(30, min(int(cooldown_seconds), 86400)),
        )
        self.session.add(rule)
        await self.session.flush()
        await self.session.refresh(rule)
        return rule

    async def set_rule_active(self, user_id: int, rule_id: int, is_active: bool) -> Optional[UserAlertRule]:
        res = await self.session.execute(
            select(UserAlertRule).where(and_(UserAlertRule.id == rule_id, UserAlertRule.user_id == user_id))
        )
        rule = res.scalar_one_or_none()
        if rule is None:
            return None
        rule.is_active = bool(is_active)
        await self.session.flush()
        await self.session.refresh(rule)
        return rule

    async def delete_rule(self, user_id: int, rule_id: int) -> bool:
        res = await self.session.execute(
            delete(UserAlertRule).where(and_(UserAlertRule.id == rule_id, UserAlertRule.user_id == user_id))
        )
        await self.session.flush()
        return (res.rowcount or 0) > 0

    async def record_trigger(
        self,
        *,
        user_id: int,
        rule: UserAlertRule,
        observed_value: float,
        message: str,
    ) -> Optional[UserAlertEvent]:
        # Manual evaluation and the worker may race. Only the transaction which
        # atomically claims this user's still-active rule may insert its event.
        now = _utc_now()
        eligible = now - timedelta(seconds=rule.cooldown_seconds)
        claimed = await self.session.execute(
            update(UserAlertRule)
            .where(
                UserAlertRule.user_id == user_id,
                UserAlertRule.id == rule.id,
                UserAlertRule.is_active.is_(True),
                UserAlertRule.last_triggered_at.is_(None) | (UserAlertRule.last_triggered_at <= eligible),
            )
            .values(last_triggered_at=now)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            return None
        ev = UserAlertEvent(
            user_id=user_id,
            rule_id=rule.id,
            symbol=rule.symbol,
            condition=rule.condition,
            threshold=float(rule.threshold),
            observed_value=float(observed_value),
            message=message[:240],
            acknowledged=False,
            triggered_at_utc=now,
        )
        self.session.add(ev)
        await self.session.flush()
        await self.session.refresh(ev)
        return ev

    async def list_events(self, user_id: int, limit: int = 50) -> list[UserAlertEvent]:
        result = await self.session.execute(
            select(UserAlertEvent)
            .where(UserAlertEvent.user_id == user_id)
            .order_by(UserAlertEvent.triggered_at_utc.desc())
            .limit(max(1, min(int(limit), 200)))
        )
        return list(result.scalars().all())

    async def count_unacknowledged(self, user_id: int) -> int:
        res = await self.session.execute(
            select(func.count(UserAlertEvent.id)).where(
                and_(UserAlertEvent.user_id == user_id, UserAlertEvent.acknowledged.is_(False))
            )
        )
        return int(res.scalar_one() or 0)

    async def acknowledge_all(self, user_id: int) -> int:
        res = await self.session.execute(
            update(UserAlertEvent)
            .where(and_(UserAlertEvent.user_id == user_id, UserAlertEvent.acknowledged.is_(False)))
            .values(acknowledged=True)
        )
        await self.session.flush()
        return int(res.rowcount or 0)
