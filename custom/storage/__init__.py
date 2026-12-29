"""Lapisan penyimpanan multi-tenant Asteria (Fase 6).

Repository Pattern (`UserRepository`, `PortfolioRepository`, `CopilotRepository`,
`DebateRepository`, `SnapshotRepository`, `BYOKRepository`) yang mendukung SQLite
(dev/uji) dan PostgreSQL (produksi, SQLAlchemy 2.0 async + asyncpg). Semua tabel
Private User Plane difilter oleh `user_id` (anti-IDOR).
"""

from custom.storage.db import Base, create_all, dispose_engine, get_engine, get_session, get_session_factory
from custom.storage.encryption import EnvelopeEncryption, EnvelopeCiphertext, require_master_key
from custom.storage.repositories import (
    RepositoryBase,
    UserRepository,
    BYOKRepository,
    PortfolioRepository,
    CopilotRepository,
    DebateRepository,
    SnapshotRepository,
)
from custom.storage.models import (  # noqa: F401
    BacktestJob,
    User,
    RefreshSession,
    UserLLMCredential,
    PaperAccount,
    PaperPosition,
    ClosedTrade,
    CopilotTicket,
    DebateRun,
    AuditLog,
    MarketSnapshot,
    OrderbookL2Snapshot,
    WhalePositionSnapshot,
    WhaleDeltaEvent,
    ExchangeFlowSnapshot,
)

__all__ = [
    "Base",
    "create_all",
    "dispose_engine",
    "get_engine",
    "get_session",
    "get_session_factory",
    "EnvelopeEncryption",
    "EnvelopeCiphertext",
    "require_master_key",
    "RepositoryBase",
    "UserRepository",
    "BYOKRepository",
    "PortfolioRepository",
    "CopilotRepository",
    "DebateRepository",
    "SnapshotRepository",
    "BacktestJob",
]
