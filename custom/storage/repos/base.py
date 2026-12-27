"""Base class and server-side limits for session-backed repositories."""

from __future__ import annotations

import secrets
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

_MAX_RISK_PER_TRADE_PCT = 0.02
_MAX_LEVERAGE = 10.0
_MIN_RISK_REWARD = 2.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _token_hex(nbytes: int = 16) -> str:
    return secrets.token_hex(nbytes)


class RepositoryBase:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
