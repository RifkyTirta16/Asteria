"""Offline tests for native FinceptTerminal integration (`install_into_fincept.py`)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from custom.integration.install_into_fincept import (
    ASTERIA_MCP_SERVER_ID,
    install_into_fincept,
    uninstall_from_fincept,
)


def _create_mock_fincept_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE mcp_servers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                command TEXT NOT NULL,
                args TEXT,
                env TEXT,
                category TEXT,
                icon TEXT,
                enabled INTEGER DEFAULT 1,
                auto_start INTEGER DEFAULT 0,
                status TEXT DEFAULT 'stopped',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );
            CREATE TABLE agent_configs (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT,
                config_json TEXT NOT NULL DEFAULT '{}',
                category TEXT DEFAULT 'general',
                is_default INTEGER DEFAULT 0,
                is_active INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            );
            """
        )
        conn.commit()
    finally:
        conn.close()


def test_install_and_uninstall_into_fincept_db_and_portable_runtime(tmp_path: Path) -> None:
    db_path = tmp_path / "fincept.db"
    _create_mock_fincept_db(db_path)

    portable_runtime = tmp_path / "opt" / "fincept-terminal-community"
    portable_cfg_dir = portable_runtime / "bin" / "scripts" / "agents" / "finagent_core" / "configs"
    portable_cfg_dir.mkdir(parents=True)

    summary = install_into_fincept(
        db_path=db_path,
        portable_runtime_dir=portable_runtime,
    )
    assert summary.mcp_registered is True
    assert summary.mcp_server_id == ASTERIA_MCP_SERVER_ID
    assert summary.paper_trading_only is True
    assert summary.live_execution_hard_disabled is True
    assert set(summary.agents_registered) == {"crypto_futures_analyst", "bear_skeptic_agent"}
    assert len(summary.portable_configs_synced) == 2

    conn = sqlite3.connect(str(db_path))
    try:
        mcp_row = conn.execute(
            "SELECT id, command, args, env, enabled, auto_start FROM mcp_servers WHERE id = ?",
            (ASTERIA_MCP_SERVER_ID,),
        ).fetchone()
        assert mcp_row is not None
        assert json.loads(mcp_row[2]) == ["-m", "custom.integration.mcp_server"]
        env_obj = json.loads(mcp_row[3])
        assert env_obj["PAPER_TRADING_ONLY"] == "True"
        assert env_obj["LIVE_EXECUTION_HARD_DISABLED"] == "True"
        assert mcp_row[4] == 1 and mcp_row[5] == 1

        agents = conn.execute("SELECT id, config_json FROM agent_configs").fetchall()
        assert {r[0] for r in agents} == {"crypto_futures_analyst", "bear_skeptic_agent"}
        for _, cfg_str in agents:
            cfg = json.loads(cfg_str)
            assert "api_key" not in (cfg.get("model") or {})
    finally:
        conn.close()

    # Idempotent re-install
    summary_again = install_into_fincept(db_path=db_path, portable_runtime_dir=portable_runtime)
    assert summary_again.mcp_registered is True

    # Uninstall cleans up both DB rows and portable JSON copies
    res = uninstall_from_fincept(db_path=db_path, portable_runtime_dir=portable_runtime)
    assert res["status"] == "uninstalled"
    assert len(res["removed_portable_configs"]) == 2
    assert not (portable_cfg_dir / "crypto_futures_analyst.json").exists()


def test_install_fails_clearly_when_db_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        install_into_fincept(db_path=tmp_path / "missing.db", portable_runtime_dir=None)
