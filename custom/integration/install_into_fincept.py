"""Native FinceptTerminal (C++20/Qt6) integrator for Asteria modules.

Registers Asteria cleanly inside the user's FinceptTerminal Community SQLite
database (`~/.local/share/com.fincept.terminal.community/data/fincept.db`)
without modifying a single file inside the read-only upstream `FinceptTerminal/`
source tree:

1. `mcp_servers` table:
   Registers `asteria_futures_mcp` pointing to `.venv/bin/python -m custom.integration.mcp_server`
   (with `PYTHONPATH`, `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`,
   `enabled=1`, `auto_start=1`), exposing all 5 Asteria MCP tools natively inside
   FinceptTerminal's MCP Servers and AI Chat screens.
2. `agent_configs` table (+ optional portable `finagent_core/configs/` sync):
   Registers `crypto_futures_analyst` and `bear_skeptic_agent` from `custom/configs/`
   with any API keys strictly stripped (matching `AgentConfigRepository.cpp`).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from custom.engine.copilot import LIVE_EXECUTION_HARD_DISABLED, PAPER_COPILOT_ONLY
from custom.engine.paper_trader import PAPER_TRADING_ONLY

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CUSTOM_CONFIGS_DIR = PROJECT_ROOT / "custom" / "configs"
DEFAULT_VENV_PYTHON = PROJECT_ROOT / ".venv" / "bin" / "python"
DEFAULT_FINCEPT_DATA_DIR = Path.home() / ".local" / "share" / "com.fincept.terminal.community" / "data"
DEFAULT_FINCEPT_DB = DEFAULT_FINCEPT_DATA_DIR / "fincept.db"
DEFAULT_PORTABLE_RUNTIME = (
    PROJECT_ROOT / "runtime" / "fincept-desktop" / "opt" / "fincept-terminal-community"
)

ASTERIA_MCP_SERVER_ID = "asteria_futures_mcp"
ASTERIA_AGENT_FILES = (
    "crypto_futures_analyst.json",
    "bear_skeptic_agent.json",
)


class InstallSummary(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    fincept_db_path: str
    mcp_server_id: str
    mcp_registered: bool
    agents_registered: list[str] = Field(default_factory=list)
    portable_configs_synced: list[str] = Field(default_factory=list)
    paper_trading_only: bool = PAPER_TRADING_ONLY
    paper_copilot_only: bool = PAPER_COPILOT_ONLY
    live_execution_hard_disabled: bool = LIVE_EXECUTION_HARD_DISABLED
    dry_run: bool = False


def _strip_model_api_key(config_block: dict[str, Any]) -> dict[str, Any]:
    cleaned = json.loads(json.dumps(config_block))
    model = cleaned.get("model")
    if isinstance(model, dict) and "api_key" in model:
        del model["api_key"]
    return cleaned


def _load_asteria_agent_cards(configs_dir: Path = CUSTOM_CONFIGS_DIR) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for filename in ASTERIA_AGENT_FILES:
        path = configs_dir / filename
        if not path.exists():
            raise FileNotFoundError(f"Asteria agent config not found: {path}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Agent config must be JSON object: {path}")
        for required_key in ("id", "name", "description", "category", "config"):
            if required_key not in raw:
                raise ValueError(f"Agent config {path} missing required key {required_key!r}")
        cards.append(raw)
    return cards


def _require_fincept_tables(conn: sqlite3.Connection, db_path: Path) -> None:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('mcp_servers', 'agent_configs')"
    ).fetchall()
    found = {r[0] for r in rows}
    missing = {"mcp_servers", "agent_configs"} - found
    if missing:
        raise RuntimeError(
            f"FinceptTerminal database {db_path} is missing tables {sorted(missing)}. "
            "Launch FinceptTerminal once first so its native SQLite migrations initialize fincept.db."
        )


def install_into_fincept(
    *,
    db_path: Path = DEFAULT_FINCEPT_DB,
    venv_python: Path = DEFAULT_VENV_PYTHON,
    project_root: Path = PROJECT_ROOT,
    configs_dir: Path = CUSTOM_CONFIGS_DIR,
    portable_runtime_dir: Optional[Path] = DEFAULT_PORTABLE_RUNTIME,
    auto_start_mcp: bool = True,
    dry_run: bool = False,
) -> InstallSummary:
    """Register Asteria MCP server and custom agents inside FinceptTerminal's native DB."""
    if not PAPER_TRADING_ONLY or not PAPER_COPILOT_ONLY or not LIVE_EXECUTION_HARD_DISABLED:
        raise PermissionError("LIVE_EXECUTION_BLOCKED: Asteria integration is strictly paper-only.")

    if not db_path.exists():
        raise FileNotFoundError(
            f"FinceptTerminal database not found at {db_path}. "
            "Launch FinceptTerminal once first so it creates its profile database."
        )

    cards = _load_asteria_agent_cards(configs_dir)
    mcp_args = json.dumps(["-m", "custom.integration.mcp_server"])
    mcp_env = json.dumps(
        {
            "PYTHONPATH": str(project_root),
            "PAPER_TRADING_ONLY": "True",
            "PAPER_COPILOT_ONLY": "True",
            "LIVE_EXECUTION_HARD_DISABLED": "True",
        }
    )

    registered_agents: list[str] = []
    synced_portable: list[str] = []

    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        _require_fincept_tables(conn, db_path)
        if not dry_run:
            conn.execute(
                """
                INSERT OR REPLACE INTO mcp_servers (
                    id, name, description, command, args, env,
                    category, icon, enabled, auto_start, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
                """,
                (
                    ASTERIA_MCP_SERVER_ID,
                    "Asteria Futures & Whale MCP (Paper Only)",
                    (
                        "Hyperliquid perpetuals + 6 classified whale vaults + 2-stage AI Debate "
                        "+ hardcoded deterministic RiskGate + walk-forward backtester + 1-Click Paper Copilot."
                    ),
                    str(venv_python),
                    mcp_args,
                    mcp_env,
                    "crypto_futures",
                    "terminal",
                    1,
                    1 if auto_start_mcp else 0,
                    "stopped",
                ),
            )
            for card in cards:
                safe_config = _strip_model_api_key(card["config"])
                conn.execute(
                    """
                    INSERT OR REPLACE INTO agent_configs (
                        id, name, description, config_json, category,
                        is_default, is_active, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
                    """,
                    (
                        str(card["id"]),
                        str(card["name"]),
                        str(card["description"]),
                        json.dumps(safe_config, ensure_ascii=False),
                        str(card.get("category") or "crypto_futures"),
                        0,
                        0,
                    ),
                )
                registered_agents.append(str(card["id"]))
            conn.commit()
        else:
            registered_agents = [str(card["id"]) for card in cards]
    finally:
        conn.close()

    # Optional: copy agent JSON cards into extracted portable FinceptTerminal scripts dir
    # (never touches the git-tracked upstream FinceptTerminal/ source directory).
    if portable_runtime_dir is not None:
        portable_configs_dir = (
            portable_runtime_dir / "bin" / "scripts" / "agents" / "finagent_core" / "configs"
        )
        if portable_configs_dir.is_dir():
            for filename in ASTERIA_AGENT_FILES:
                src = configs_dir / filename
                dst = portable_configs_dir / filename
                if not dry_run:
                    shutil.copy2(src, dst)
                synced_portable.append(str(dst))

    return InstallSummary(
        fincept_db_path=str(db_path),
        mcp_server_id=ASTERIA_MCP_SERVER_ID,
        mcp_registered=True,
        agents_registered=registered_agents,
        portable_configs_synced=synced_portable,
        dry_run=dry_run,
    )


def uninstall_from_fincept(
    *,
    db_path: Path = DEFAULT_FINCEPT_DB,
    portable_runtime_dir: Optional[Path] = DEFAULT_PORTABLE_RUNTIME,
) -> dict[str, Any]:
    """Remove Asteria MCP server and custom agents from FinceptTerminal's DB."""
    if not db_path.exists():
        raise FileNotFoundError(f"FinceptTerminal database not found: {db_path}")

    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        _require_fincept_tables(conn, db_path)
        conn.execute("DELETE FROM mcp_servers WHERE id = ?", (ASTERIA_MCP_SERVER_ID,))
        for agent_id in ("crypto_futures_analyst", "bear_skeptic_agent"):
            conn.execute("DELETE FROM agent_configs WHERE id = ?", (agent_id,))
        conn.commit()
    finally:
        conn.close()

    removed_files: list[str] = []
    if portable_runtime_dir is not None:
        portable_configs_dir = (
            portable_runtime_dir / "bin" / "scripts" / "agents" / "finagent_core" / "configs"
        )
        for filename in ASTERIA_AGENT_FILES:
            target = portable_configs_dir / filename
            if target.exists():
                target.unlink()
                removed_files.append(str(target))

    return {
        "status": "uninstalled",
        "fincept_db_path": str(db_path),
        "removed_portable_configs": removed_files,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Register Asteria MCP server & Crypto Futures agents inside native FinceptTerminal."
    )
    parser.add_argument("--db-path", type=Path, default=DEFAULT_FINCEPT_DB)
    parser.add_argument("--runtime-dir", type=Path, default=DEFAULT_PORTABLE_RUNTIME)
    parser.add_argument("--no-auto-start", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)

    if args.uninstall:
        result = uninstall_from_fincept(db_path=args.db_path, portable_runtime_dir=args.runtime_dir)
        print(json.dumps(result, indent=2))
        return 0

    summary = install_into_fincept(
        db_path=args.db_path,
        portable_runtime_dir=args.runtime_dir,
        auto_start_mcp=not args.no_auto_start,
        dry_run=args.dry_run,
    )
    print(summary.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
