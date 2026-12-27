"""Copilot tickets and AI debate history."""

from __future__ import annotations

from datetime import timedelta, timezone
from typing import Optional

from sqlalchemy import and_, select, update

from custom.storage.models import CopilotTicket, DebateRun, PaperAccount
from custom.storage.repos.base import RepositoryBase, _token_hex, _utc_now


class CopilotRepository(RepositoryBase):
    async def create_ticket(
        self,
        account_id: int,
        user_id: int,
        symbol: str,
        side: str,
        ttl_seconds: int = 300,
    ) -> CopilotTicket:
        ticket_id = f"TKT-{symbol}-{_token_hex(6).upper()}"
        confirm_token = _token_hex(8)
        ticket = CopilotTicket(
            account_id=account_id,
            ticket_id=ticket_id,
            confirm_token=confirm_token,
            symbol=symbol.upper(),
            side=side.upper(),
            status="PENDING_CONFIRMATION",
            expires_at=_utc_now() + timedelta(seconds=ttl_seconds),
        )
        self.session.add(ticket)
        await self.session.flush()
        await self.session.refresh(ticket)
        return ticket

    async def get_ticket(self, ticket_id: str, account_id: int) -> Optional[CopilotTicket]:
        result = await self.session.execute(
            select(CopilotTicket).where(
                and_(CopilotTicket.ticket_id == ticket_id, CopilotTicket.account_id == account_id)
            )
        )
        return result.scalar_one_or_none()

    async def confirm_ticket(
        self, ticket_id: str, account_id: int, confirm_token: str
    ) -> Optional[CopilotTicket]:
        """Atomically claim a pending ticket so concurrent confirmations yield at most one winner."""
        ticket = await self.get_ticket(ticket_id, account_id)
        if ticket is None or ticket.confirm_token != confirm_token:
            return None
        if ticket.status != "PENDING_CONFIRMATION":
            return None

        now = _utc_now()
        expires_at = ticket.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if now > expires_at:
            await self.session.execute(
                update(CopilotTicket)
                .where(
                    and_(
                        CopilotTicket.ticket_id == ticket_id,
                        CopilotTicket.account_id == account_id,
                        CopilotTicket.status == "PENDING_CONFIRMATION",
                    )
                )
                .values(status="EXPIRED")
            )
            await self.session.flush()
            await self.session.refresh(ticket)
            return ticket

        claim_res = await self.session.execute(
            update(CopilotTicket)
            .where(
                and_(
                    CopilotTicket.ticket_id == ticket_id,
                    CopilotTicket.account_id == account_id,
                    CopilotTicket.confirm_token == confirm_token,
                    CopilotTicket.status == "PENDING_CONFIRMATION",
                )
            )
            .values(status="CONFIRMED_PAPER", confirmed_at_utc=now)
        )
        if claim_res.rowcount != 1:
            return None
        await self.session.flush()
        await self.session.refresh(ticket)
        return ticket

    async def cancel_ticket(self, ticket_id: str, account_id: int) -> bool:
        ticket = await self.get_ticket(ticket_id, account_id)
        if ticket is None or ticket.status != "PENDING_CONFIRMATION":
            return False
        ticket.status = "CANCELLED"
        await self.session.flush()
        return True

    async def list_tickets(self, user_id: int) -> list[CopilotTicket]:
        account = await self.session.execute(
            select(PaperAccount.id).where(PaperAccount.user_id == user_id).limit(1)
        )
        row = account.scalar_one_or_none()
        if row is None:
            return []
        result = await self.session.execute(
            select(CopilotTicket)
            .where(CopilotTicket.account_id == row)
            .order_by(CopilotTicket.created_at.desc())
        )
        return list(result.scalars().all())


# ---------------------------------------------------------------------------
# AI Desk Debate
# ---------------------------------------------------------------------------


class DebateRepository(RepositoryBase):
    async def create_debate_run(
        self,
        account_id: int,
        symbol: str,
        stance: str,
        verdict: str,
        result: dict,
    ) -> DebateRun:
        run = DebateRun(
            account_id=account_id,
            symbol=symbol.upper(),
            stance=stance.upper(),
            verdict=verdict.upper(),
            result_json=result,
        )
        self.session.add(run)
        await self.session.flush()
        await self.session.refresh(run)
        return run

    async def list_debate_runs(self, user_id: int, limit: int = 50) -> list[DebateRun]:
        account = await self.session.execute(
            select(PaperAccount.id).where(PaperAccount.user_id == user_id).limit(1)
        )
        row = account.scalar_one_or_none()
        if row is None:
            return []
        result = await self.session.execute(
            select(DebateRun)
            .where(DebateRun.account_id == row)
            .order_by(DebateRun.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())
