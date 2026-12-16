"""Shared pytest configuration and fixtures for Asteria AI & Whale Terminal."""

from __future__ import annotations

from pathlib import Path

import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[2]
CUSTOM_DIR = PROJECT_ROOT / "custom"
CONFIGS_DIR = CUSTOM_DIR / "configs"
UPSTREAM_AGENT_LOADER = (
    PROJECT_ROOT
    / "FinceptTerminal"
    / "fincept-qt"
    / "scripts"
    / "agents"
    / "finagent_core"
    / "agent_loader.py"
)


def pytest_configure(config: pytest.Config) -> None:
    """Register custom pytest markers without touching repo-root config files."""
    config.addinivalue_line(
        "markers",
        "live: tests that call real external public APIs (Hyperliquid).",
    )
    if hasattr(config.option, "asyncio_mode"):
        config.option.asyncio_mode = "auto"
