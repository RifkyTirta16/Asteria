"""User-scoped trade journals."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import and_, select

from custom.storage.models import ClosedTrade, TradeJournalEntry
from custom.storage.repos.base import RepositoryBase, _utc_now


class JournalRepository(RepositoryBase):
    async def list_for_user(self, user_id: int) -> dict[int, TradeJournalEntry]:
        res = await self.session.execute(
            select(TradeJournalEntry).where(TradeJournalEntry.user_id == user_id)
        )
        return {entry.closed_trade_id: entry for entry in res.scalars().all()}

    async def upsert_for_trade(
        self,
        *,
        user_id: int,
        account_id: int,
        closed_trade_id: int,
        strategy_tag: str,
        emotion_tag: str,
        notes: str,
    ) -> Optional[TradeJournalEntry]:
        # Verify ClosedTrade belongs strictly to this user's PaperAccount (anti-IDOR)
        trade_res = await self.session.execute(
            select(ClosedTrade).where(
                and_(ClosedTrade.id == closed_trade_id, ClosedTrade.account_id == account_id)
            )
        )
        if trade_res.scalar_one_or_none() is None:
            return None

        existing_res = await self.session.execute(
            select(TradeJournalEntry).where(
                and_(
                    TradeJournalEntry.user_id == user_id,
                    TradeJournalEntry.closed_trade_id == closed_trade_id,
                )
            )
        )
        existing = existing_res.scalar_one_or_none()
        clean_strat = (strategy_tag or "manual").strip()[:48] or "manual"
        clean_emo = (emotion_tag or "disciplined").strip()[:32] or "disciplined"
        clean_notes = (notes or "").strip()[:2000]
        if existing is not None:
            existing.strategy_tag = clean_strat
            existing.emotion_tag = clean_emo
            existing.notes = clean_notes
            existing.updated_at = _utc_now()
            await self.session.flush()
            await self.session.refresh(existing)
            return existing

        entry = TradeJournalEntry(
            user_id=user_id,
            closed_trade_id=closed_trade_id,
            strategy_tag=clean_strat,
            emotion_tag=clean_emo,
            notes=clean_notes,
            updated_at=_utc_now(),
        )
        self.session.add(entry)
        await self.session.flush()
        await self.session.refresh(entry)
        return entry
