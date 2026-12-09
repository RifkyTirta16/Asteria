"""Integration bridges between Fincept Futures Custom Engine and FinceptTerminal.

Attributes are resolved lazily (PEP 562) so `python -m custom.integration.mcp_server`
and `python -m custom.integration.finagent_bridge` do not trigger runpy's
"found in sys.modules" RuntimeWarning.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_ATTRS: dict[str, str] = {
    "MCP_PROTOCOL_VERSION": "custom.integration.mcp_server",
    "TOOL_DEFINITIONS": "custom.integration.mcp_server",
    "handle_jsonrpc_message": "custom.integration.mcp_server",
    "UPSTREAM_AGENT_LOADER_PATH": "custom.integration.finagent_bridge",
    "dispatch_finagent_payload": "custom.integration.finagent_bridge",
    "load_custom_agent_cards": "custom.integration.finagent_bridge",
}

__all__ = sorted(_LAZY_ATTRS)


def __getattr__(name: str) -> Any:
    module_name = _LAZY_ATTRS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(module_name), name)
