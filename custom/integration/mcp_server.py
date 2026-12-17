"""MCP JSON-RPC 2.0 stdio server exposing Asteria tools.

Follows MCP 2024-11-05 newline-delimited JSON-RPC over stdin/stdout:
- stdout is reserved exclusively for JSON-RPC responses (UTF-8, strict JSON).
- All diagnostics go to stderr.
- Notifications (`notifications/*` without `id`) emit zero stdout output.
- Strictly paper-only (`PAPER_COPILOT_ONLY = True`, `LIVE_EXECUTION_HARD_DISABLED = True`).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
from typing import Any, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _resolve_db_path(raw: Optional[Any]) -> str:
    """Resolve relative DB paths against the Asteria workspace root so MCP works from any cwd."""
    text = str(raw or "custom/paper_trading.db").strip()
    if text == ":memory:":
        return text
    path = Path(text)
    if path.is_absolute():
        return str(path)
    return str(_PROJECT_ROOT / path)

from custom.data.collector import DEFAULT_SYMBOLS, collect_market_whale_snapshot
from custom.data.historical import fetch_backtest_dataset
from custom.engine.ai_desk import AITradingDesk
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import (
    LIVE_EXECUTION_HARD_DISABLED,
    PAPER_COPILOT_ONLY,
    CopilotManager,
)
from custom.engine.models import RiskConfig
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "asteria-custom-mcp"
SERVER_VERSION = "1.0.0"

_JSONRPC_INVALID_REQUEST = -32600
_JSONRPC_METHOD_NOT_FOUND = -32601
_JSONRPC_INVALID_PARAMS = -32602
_JSONRPC_PARSE_ERROR = -32700

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "futures_market_whale_snapshot",
        "description": (
            "Fetch live Hyperliquid perpetual market data (mark, funding, OI, OB imbalance, "
            "15m/1h/4h ATR/EMA/ADX/ER regime) plus Hyperliquid whale positions and optional "
            "Etherscan V2 exchange flows."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["BTC", "ETH", "SOL"],
                    "description": "Perpetual symbols to query (e.g. ['BTC', 'ETH', 'SOL']).",
                }
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "futures_ai_debate",
        "description": (
            "Run the 2-stage Crypto Futures Analyst -> Bear Skeptic debate and evaluate "
            "every proposal through the deterministic hardcoded RiskGate."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["BTC", "ETH", "SOL"],
                },
                "mode": {
                    "type": "string",
                    "enum": ["auto", "deterministic", "gemini", "openai", "deepseek", "ollama"],
                    "default": "deterministic",
                },
                "strategy_profile": {
                    "type": "string",
                    "enum": [
                        "regime_filtered",
                        "baseline_legacy",
                        "range_mean_reversion",
                        "structural_trend_v2",
                    ],
                    "default": "regime_filtered",
                },
                "leverage": {"type": "number", "minimum": 1.0, "maximum": 10.0, "default": 3.0},
                "db_path": {"type": "string", "default": "custom/paper_trading.db"},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "futures_backtest_walk_forward",
        "description": (
            "Run zero-lookahead walk-forward backtest on real historical Hyperliquid candles "
            "and hourly funding rates (In-Sample vs Out-of-Sample vs Buy-and-Hold)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "symbols": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["BTC", "ETH", "SOL"],
                },
                "days": {"type": "integer", "minimum": 3, "maximum": 208, "default": 14},
                "strategy_profile": {
                    "type": "string",
                    "enum": [
                        "regime_filtered",
                        "baseline_legacy",
                        "range_mean_reversion",
                        "structural_trend_v2",
                    ],
                    "default": "regime_filtered",
                },
                "train_ratio": {"type": "number", "minimum": 0.1, "maximum": 0.9, "default": 0.6},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "futures_paper_portfolio",
        "description": (
            "Read current SQLite paper-trading account state, open positions, recent closed "
            "trades, and fee/funding-inclusive performance statistics."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "db_path": {"type": "string", "default": "custom/paper_trading.db"},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "futures_copilot_ticket",
        "description": (
            "Manage human-in-the-loop 1-click paper trading Copilot tickets "
            "(prepare, confirm, cancel, list). Strictly paper-only; live execution is hard-disabled."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["operation"],
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["prepare", "confirm", "cancel", "list"],
                },
                "symbol": {"type": "string", "default": "BTC"},
                "ticket_id": {"type": "string"},
                "confirm_token": {"type": "string"},
                "execution_target": {"type": "string", "default": "paper"},
                "mode": {
                    "type": "string",
                    "enum": ["auto", "deterministic", "gemini", "openai", "deepseek", "ollama"],
                    "default": "deterministic",
                },
                "strategy_profile": {
                    "type": "string",
                    "enum": [
                        "regime_filtered",
                        "baseline_legacy",
                        "range_mean_reversion",
                        "structural_trend_v2",
                    ],
                    "default": "regime_filtered",
                },
                "leverage": {"type": "number", "minimum": 1.0, "maximum": 10.0, "default": 3.0},
                "db_path": {"type": "string", "default": "custom/paper_trading.db"},
            },
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
]

_TOOL_NAMES = frozenset(t["name"] for t in TOOL_DEFINITIONS)


def _normalize_symbols(raw: Any) -> list[str]:
    if raw is None:
        return list(DEFAULT_SYMBOLS)
    if isinstance(raw, str):
        syms = [s.strip().upper() for s in raw.split(",") if s.strip()]
        return syms or list(DEFAULT_SYMBOLS)
    if isinstance(raw, (list, tuple)):
        syms = [str(s).strip().upper() for s in raw if str(s).strip()]
        return syms or list(DEFAULT_SYMBOLS)
    raise ValueError(f"'symbols' must be an array of strings or comma-separated string, got {raw!r}")


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "futures_market_whale_snapshot":
        symbols = _normalize_symbols(arguments.get("symbols"))
        snapshot = collect_market_whale_snapshot(symbols=symbols)
        return snapshot.to_json_dict()

    if name == "futures_ai_debate":
        symbols = _normalize_symbols(arguments.get("symbols"))
        mode = str(arguments.get("mode") or "deterministic").strip().lower()
        strategy_profile = str(arguments.get("strategy_profile") or "regime_filtered").strip().lower()
        leverage = float(arguments.get("leverage") or 3.0)
        db_path = _resolve_db_path(arguments.get("db_path"))

        snapshot = collect_market_whale_snapshot(symbols=symbols)
        risk_cfg = RiskConfig.from_env()
        desk = AITradingDesk(
            mode=mode,
            risk_config=risk_cfg,
            strategy_profile=strategy_profile,  # type: ignore[arg-type]
        )
        gate = RiskGate(config=risk_cfg)
        marks = {s: m.mark_price for s, m in snapshot.markets.items()}

        with PaperTrader(db_path=db_path) as trader:
            state = trader.get_account_state(mark_prices=marks)
            closed_trades = trader.get_closed_trades(limit=25)

        debates: dict[str, Any] = {}
        risk_decisions: dict[str, Any] = {}
        for sym in symbols:
            if sym not in snapshot.markets:
                continue
            debate = desk.analyze_symbol(snapshot, sym, requested_leverage=leverage)
            decision = gate.evaluate(
                proposal=debate.proposal,
                equity_usd=state.equity_usd,
                daily_start_equity_usd=state.daily_start_equity_usd,
                open_positions=state.open_positions,
                current_funding_hourly=snapshot.markets[sym].funding_rate_hourly,
                recent_closed_trades=closed_trades,
            )
            debates[sym] = debate.model_dump(mode="json")
            risk_decisions[sym] = decision.model_dump(mode="json")

        return {
            "paper_trading_only": PAPER_TRADING_ONLY,
            "symbols": symbols,
            "strategy_profile": strategy_profile,
            "debates": debates,
            "risk_decisions": risk_decisions,
        }

    if name == "futures_backtest_walk_forward":
        symbols = _normalize_symbols(arguments.get("symbols"))
        days = int(arguments.get("days") or 14)
        strategy_profile = str(arguments.get("strategy_profile") or "regime_filtered").strip().lower()
        train_ratio = float(arguments.get("train_ratio") or 0.6)

        dataset = fetch_backtest_dataset(symbols=symbols, days=days)
        bt = WalkForwardBacktester(
            risk_config=RiskConfig.from_env(),
            train_ratio=train_ratio,
            strategy_profile=strategy_profile,  # type: ignore[arg-type]
        )
        report = bt.run(dataset, symbols=symbols)
        return report.model_dump(mode="json")

    if name == "futures_paper_portfolio":
        db_path = _resolve_db_path(arguments.get("db_path"))
        with PaperTrader(db_path=db_path) as trader:
            state = trader.get_account_state()
            stats = trader.get_stats()
            closed = trader.get_closed_trades(limit=20)
            return {
                "paper_trading_only": PAPER_TRADING_ONLY,
                "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
                "account_state": state.model_dump(mode="json"),
                "stats": stats.model_dump(mode="json"),
                "recent_closed_trades": [t.model_dump(mode="json") for t in closed],
            }

    if name == "futures_copilot_ticket":
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in ("prepare", "confirm", "cancel", "list"):
            raise ValueError(
                f"Invalid operation={operation!r}; expected one of prepare, confirm, cancel, list."
            )
        db_path = _resolve_db_path(arguments.get("db_path"))
        mode = str(arguments.get("mode") or "deterministic").strip().lower()
        strategy_profile = str(arguments.get("strategy_profile") or "regime_filtered").strip().lower()
        leverage = float(arguments.get("leverage") or 3.0)

        risk_cfg = RiskConfig.from_env()
        desk = AITradingDesk(
            mode=mode,
            risk_config=risk_cfg,
            strategy_profile=strategy_profile,  # type: ignore[arg-type]
        )
        gate = RiskGate(config=risk_cfg)

        with PaperTrader(db_path=db_path) as trader:
            copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)

            if operation == "list":
                tickets = copilot.list_tickets(limit=20)
                return {
                    "paper_copilot_only": PAPER_COPILOT_ONLY,
                    "live_execution_hard_disabled": LIVE_EXECUTION_HARD_DISABLED,
                    "tickets": [t.model_dump(mode="json") for t in tickets],
                }

            if operation == "prepare":
                sym = str(arguments.get("symbol") or "BTC").strip().upper()
                snapshot = collect_market_whale_snapshot(symbols=[sym])
                ticket = copilot.prepare_ticket(snapshot, sym, requested_leverage=leverage)
                return ticket.model_dump(mode="json")

            ticket_id = str(arguments.get("ticket_id") or "").strip()
            if not ticket_id:
                raise ValueError(f"'ticket_id' is required for operation={operation!r}.")

            if operation == "cancel":
                ticket = copilot.cancel_ticket(ticket_id)
                return ticket.model_dump(mode="json")

            # operation == "confirm"
            confirm_token = str(arguments.get("confirm_token") or "").strip()
            if not confirm_token:
                raise ValueError("'confirm_token' is required for operation='confirm'.")
            execution_target = str(arguments.get("execution_target") or "paper").strip().lower()
            if execution_target != "paper":
                raise PermissionError(
                    "LIVE_EXECUTION_BLOCKED: LIVE_EXECUTION_HARD_DISABLED=True; "
                    "only execution_target='paper' is permitted."
                )

            # Look up ticket symbol to fetch live mark price
            row = copilot._get_ticket_row(ticket_id)
            t_obj = copilot._row_to_ticket(row)
            snapshot = collect_market_whale_snapshot(
                symbols=[t_obj.symbol], include_etherscan=False
            )
            live_mark = snapshot.markets[t_obj.symbol].mark_price
            updated_ticket, position = copilot.confirm_ticket(
                ticket_id=ticket_id,
                confirm_token=confirm_token,
                current_mark_price=live_mark,
                execution_target=execution_target,
            )
            return {
                "ticket": updated_ticket.model_dump(mode="json"),
                "paper_position": position.model_dump(mode="json") if position else None,
            }

    raise KeyError(f"Unknown MCP tool: {name}")


def handle_jsonrpc_message(msg: Any) -> Optional[dict[str, Any]]:
    """Handle one parsed MCP JSON-RPC 2.0 request or notification.

    Returns `None` for notifications (which must receive no stdout reply).
    """
    if not isinstance(msg, dict):
        return _jsonrpc_error(None, _JSONRPC_INVALID_REQUEST, "Request must be a JSON object.")

    req_id = msg.get("id")
    has_id = "id" in msg
    method = msg.get("method")
    if not isinstance(method, str) or not method:
        return _jsonrpc_error(req_id, _JSONRPC_INVALID_REQUEST, "Missing or invalid 'method'.")

    # JSON-RPC notifications have no id (e.g., notifications/initialized) -> emit no reply
    if not has_id or method.startswith("notifications/"):
        return None

    params = msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return _jsonrpc_error(req_id, _JSONRPC_INVALID_PARAMS, "'params' must be a JSON object.")

    if method == "initialize":
        return _jsonrpc_result(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or tool_name not in _TOOL_NAMES:
            return _jsonrpc_error(
                req_id, _JSONRPC_INVALID_PARAMS, f"Unknown or missing tool name: {tool_name!r}."
            )
        arguments = params.get("arguments")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _jsonrpc_error(req_id, _JSONRPC_INVALID_PARAMS, "'arguments' must be an object.")

        try:
            data = _execute_tool(tool_name, arguments)
            return _jsonrpc_result(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False),
                        }
                    ],
                    "structuredContent": data,
                    "isError": False,
                },
            )
        except Exception as exc:
            return _jsonrpc_result(
                req_id,
                {
                    "content": [{"type": "text", "text": f"Tool error ({tool_name}): {exc}"}],
                    "isError": True,
                },
            )

    return _jsonrpc_error(req_id, _JSONRPC_METHOD_NOT_FOUND, f"Method not found: {method!r}")


def main() -> int:
    """Run the newline-delimited JSON-RPC stdio server loop."""
    sys.stderr.write(
        f"[{SERVER_NAME}] MCP stdio server v{SERVER_VERSION} ready "
        f"(paper_only={PAPER_COPILOT_ONLY}, live_disabled={LIVE_EXECUTION_HARD_DISABLED}).\n"
    )
    sys.stderr.flush()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _jsonrpc_error(None, _JSONRPC_PARSE_ERROR, f"Invalid JSON: {exc}")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False, allow_nan=False) + "\n")
            sys.stdout.flush()
            continue

        if isinstance(parsed, list):
            replies = [r for r in (handle_jsonrpc_message(item) for item in parsed) if r is not None]
            if replies:
                sys.stdout.write(json.dumps(replies, ensure_ascii=False, allow_nan=False) + "\n")
                sys.stdout.flush()
        else:
            reply = handle_jsonrpc_message(parsed)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False, allow_nan=False) + "\n")
                sys.stdout.flush()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
