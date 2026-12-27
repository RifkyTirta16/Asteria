"""Only the optional desktop integration and compatibility tests need this tree."""

from pathlib import Path

FINCEPT_ROOT = Path(__file__).resolve().parents[2] / "FinceptTerminal"
AGENT_LOADER = FINCEPT_ROOT / "fincept-qt/scripts/agents/finagent_core/agent_loader.py"
