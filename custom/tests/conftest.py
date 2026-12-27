"""Shared pytest configuration and fixtures for Asteria AI & Whale Terminal."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CUSTOM_DIR = PROJECT_ROOT / "custom"
CONFIGS_DIR = CUSTOM_DIR / "configs"
