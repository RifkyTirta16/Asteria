"""Repository Pattern untuk lapisan penyimpanan Asteria (Fase 6).

Setiap repository menerima `AsyncSession` SQLAlchemy. Semua tabel Private User Plane
difilter oleh `user_id` dari sesi terautentikasi (anti-IDOR). `UserRepository`,
`PortfolioRepository`, `CopilotRepository`, `DebateRepository`, `SnapshotRepository`.

Batas risiko server (tidak boleh diubah oleh user melalui API):
- max_risk_per_trade_pct <= 0.02 (2%)
- max_leverage <= 10.0
- min_risk_reward >= 2.0
- SL wajib (tidak boleh matikan), kill-switch tidak boleh dimatikan oleh user
"""

from custom.storage.repos.ai_memory import AIMemoryRepository
from custom.storage.repos.alerts import WatchlistAlertRepository
from custom.storage.repos.arena import ArenaRepository
from custom.storage.repos.backtests import BacktestJobRepository
from custom.storage.repos.automation import (
    AutomationConflictError,
    AutomationForbiddenError,
    AutomationRepository,
    StaleClaimOwnershipError,
)
from custom.storage.repos.base import _MAX_LEVERAGE, _MAX_RISK_PER_TRADE_PCT, _MIN_RISK_REWARD, RepositoryBase
from custom.storage.repos.copilot import CopilotRepository, DebateRepository
from custom.storage.repos.journals import JournalRepository
from custom.storage.repos.monitoring import MonitoringRepository
from custom.storage.repos.portfolio import PortfolioRepository
from custom.storage.repos.snapshots import SnapshotRepository
from custom.storage.repos.users import BYOKRepository, UserRepository

__all__ = [
    "RepositoryBase",
    "UserRepository",
    "BYOKRepository",
    "PortfolioRepository",
    "CopilotRepository",
    "DebateRepository",
    "SnapshotRepository",
    "WatchlistAlertRepository",
    "JournalRepository",
    "MonitoringRepository",
    "AIMemoryRepository",
    "ArenaRepository",
    "BacktestJobRepository",
    "AutomationRepository",
    "AutomationConflictError",
    "AutomationForbiddenError",
    "StaleClaimOwnershipError",
    "_MAX_RISK_PER_TRADE_PCT",
    "_MAX_LEVERAGE",
    "_MIN_RISK_REWARD",
]
