"""FinAgent Core stdin/stream adapter for FinceptTerminal integration.

Mirrors the `--stdin [--stream]` JSON protocol used by
`FinceptTerminal/fincept-qt/scripts/agents/finagent_core/main.py` while keeping
the upstream `FinceptTerminal/` directory completely unmodified.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from custom.data.collector import DEFAULT_SYMBOLS, collect_market_whale_snapshot
from custom.data.historical import fetch_backtest_dataset
from custom.data.schemas import MarketWhaleSnapshot
from custom.engine.ai_desk import (
    ANALYST_CONFIG_FILENAME,
    DEFAULT_CONFIGS_DIR,
    SKEPTIC_CONFIG_FILENAME,
    AITradingDesk,
    _redact_secrets,
)
from custom.engine.backtester import WalkForwardBacktester
from custom.engine.copilot import CopilotManager
from custom.engine.models import RiskConfig
from custom.engine.paper_trader import PAPER_TRADING_ONLY, PaperTrader
from custom.engine.risk_gate import RiskGate

UPSTREAM_AGENT_LOADER_PATH = (
    Path(__file__).resolve().parents[2]
    / "FinceptTerminal"
    / "fincept-qt"
    / "scripts"
    / "agents"
    / "finagent_core"
    / "agent_loader.py"
)


def _stream_print(chunk_type: str, content: str) -> None:
    """Emit streaming line protocol matching `finagent_core/main.py:stream_print`."""
    cleaned = content.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")
    sys.stdout.write(f"{chunk_type.upper()}: {cleaned}\n")
    sys.stdout.flush()


@contextmanager
def _scoped_api_keys(api_keys: dict[str, Any]) -> Iterator[tuple[str, ...]]:
    """Temporarily apply payload `api_keys` to `os.environ` and restore cleanly on exit."""
    saved: dict[str, Optional[str]] = {}
    injected_secrets: list[str] = []
    for raw_key, raw_val in api_keys.items():
        env_name = str(raw_key).strip()
        if not env_name:
            continue
        val_str = "" if raw_val is None else str(raw_val).strip()
        if not val_str:
            continue
        saved[env_name] = os.environ.get(env_name)
        os.environ[env_name] = val_str
        injected_secrets.append(val_str)

    try:
        yield tuple(injected_secrets)
    finally:
        for env_name, prev_val in saved.items():
            if prev_val is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = prev_val


def _load_upstream_agent_card_class() -> Any:
    if not UPSTREAM_AGENT_LOADER_PATH.exists():
        raise FileNotFoundError(
            f"Upstream FinceptTerminal agent_loader.py not found at {UPSTREAM_AGENT_LOADER_PATH}"
        )
    spec = importlib.util.spec_from_file_location(
        "fincept_upstream_agent_loader", UPSTREAM_AGENT_LOADER_PATH
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {UPSTREAM_AGENT_LOADER_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.AgentCard


def load_custom_agent_cards(configs_dir: Optional[Path] = None) -> list[dict[str, Any]]:
    """Load custom futures JSON configs through upstream `AgentCard.from_dict()`."""
    AgentCard = _load_upstream_agent_card_class()
    target_dir = configs_dir if configs_dir is not None else DEFAULT_CONFIGS_DIR
    cards: list[dict[str, Any]] = []
    for filename in (ANALYST_CONFIG_FILENAME, SKEPTIC_CONFIG_FILENAME):
        cfg_path = target_dir / filename
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        card = AgentCard.from_dict(raw)
        cards.append(card.to_dict())
    return cards


def dispatch_finagent_payload(
    payload: dict[str, Any],
    *,
    stream: bool = False,
) -> dict[str, Any]:
    """Execute a `finagent_core`-shaped JSON action (`discover`, `run`, `debate`, `copilot_prepare`, `backtest`)."""
    if not isinstance(payload, dict):
        return {"success": False, "error": "Payload must be a JSON object."}

    action = str(payload.get("action") or "run").strip().lower()
    api_keys = payload.get("api_keys") or {}
    params = payload.get("params") or {}
    config = payload.get("config") or {}

    if not isinstance(api_keys, dict) or not isinstance(params, dict) or not isinstance(config, dict):
        return {"success": False, "error": "'api_keys', 'params', and 'config' must be JSON objects."}

    with _scoped_api_keys(api_keys) as secrets:
        try:
            if action == "discover":
                if stream:
                    _stream_print("thinking", "Discovering custom crypto futures agent cards...")
                cards = load_custom_agent_cards()
                if stream:
                    _stream_print("token", f"Discovered {len(cards)} custom agent card(s).")
                    _stream_print("done", "completed")
                return {
                    "success": True,
                    "action": "discover",
                    "paper_trading_only": PAPER_TRADING_ONLY,
                    "agents": cards,
                }

            if action in ("run", "debate"):
                raw_symbols = params.get("symbols")
                if raw_symbols is None:
                    sym = str(params.get("symbol") or "BTC").strip().upper()
                    symbols = [sym]
                elif isinstance(raw_symbols, str):
                    symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()]
                else:
                    symbols = [str(s).strip().upper() for s in raw_symbols if str(s).strip()]
                if not symbols:
                    symbols = list(DEFAULT_SYMBOLS)

                mode = str(params.get("mode") or config.get("mode") or "auto").strip().lower()
                strategy_profile = str(params.get("strategy_profile") or "regime_filtered").strip().lower()
                leverage = float(params.get("requested_leverage") or params.get("leverage") or 3.0)
                db_path = str(params.get("db_path") or "custom/paper_trading.db")
                equity_override = params.get("equity_usd")

                if stream:
                    _stream_print("thinking", f"Collecting MarketWhaleSnapshot for {','.join(symbols)}...")

                raw_snapshot = params.get("snapshot")
                if raw_snapshot is not None:
                    snapshot = MarketWhaleSnapshot.model_validate(raw_snapshot)
                else:
                    snapshot = collect_market_whale_snapshot(symbols=symbols)

                risk_cfg = RiskConfig.from_env()
                desk = AITradingDesk(
                    mode=mode,
                    risk_config=risk_cfg,
                    strategy_profile=strategy_profile,  # type: ignore[arg-type]
                )
                gate = RiskGate(config=risk_cfg)

                if equity_override is not None:
                    eq = float(equity_override)
                    daily_start = float(params.get("daily_start_equity_usd") or eq)
                    open_positions: list[Any] = []
                    closed_trades: list[Any] = []
                else:
                    with PaperTrader(db_path=db_path) as trader:
                        marks = {s: m.mark_price for s, m in snapshot.markets.items()}
                        state = trader.get_account_state(mark_prices=marks)
                        eq = state.equity_usd
                        daily_start = state.daily_start_equity_usd
                        open_positions = state.open_positions
                        closed_trades = trader.get_closed_trades(limit=25)

                if stream:
                    _stream_print("thinking", f"Running Analyst -> Bear Skeptic ({mode}/{strategy_profile})...")

                debates: dict[str, Any] = {}
                risk_decisions: dict[str, Any] = {}
                summary_lines: list[str] = []
                for sym in symbols:
                    if sym not in snapshot.markets:
                        continue
                    debate = desk.analyze_symbol(snapshot, sym, requested_leverage=leverage)
                    decision = gate.evaluate(
                        proposal=debate.proposal,
                        equity_usd=eq,
                        daily_start_equity_usd=daily_start,
                        open_positions=open_positions,
                        current_funding_hourly=snapshot.markets[sym].funding_rate_hourly,
                        recent_closed_trades=closed_trades,
                    )
                    debates[sym] = debate.model_dump(mode="json")
                    risk_decisions[sym] = decision.model_dump(mode="json")
                    status_tag = "APPROVED" if decision.approved else "REJECTED"
                    summary_lines.append(
                        f"{sym}: Analyst={debate.analyst_opinion.stance}, "
                        f"Skeptic={debate.skeptic_opinion.stance}, "
                        f"Proposal={debate.proposal.side}, RiskGate={status_tag}"
                    )

                response_text = "\n".join(summary_lines) or "No markets analyzed."
                if stream:
                    _stream_print("token", response_text)
                    _stream_print("done", "completed")

                return {
                    "success": True,
                    "action": action,
                    "paper_trading_only": PAPER_TRADING_ONLY,
                    "strategy_profile": strategy_profile,
                    "response": response_text,
                    "debates": debates,
                    "risk_decisions": risk_decisions,
                }

            if action == "copilot_prepare":
                sym = str(params.get("symbol") or "BTC").strip().upper()
                mode = str(params.get("mode") or "deterministic").strip().lower()
                strategy_profile = str(params.get("strategy_profile") or "regime_filtered").strip().lower()
                leverage = float(params.get("requested_leverage") or params.get("leverage") or 3.0)
                db_path = str(params.get("db_path") or "custom/paper_trading.db")

                if stream:
                    _stream_print("thinking", f"Preparing 1-click paper Copilot ticket for {sym}...")

                raw_snapshot = params.get("snapshot")
                if raw_snapshot is not None:
                    snapshot = MarketWhaleSnapshot.model_validate(raw_snapshot)
                else:
                    snapshot = collect_market_whale_snapshot(symbols=[sym])

                risk_cfg = RiskConfig.from_env()
                desk = AITradingDesk(
                    mode=mode,
                    risk_config=risk_cfg,
                    strategy_profile=strategy_profile,  # type: ignore[arg-type]
                )
                gate = RiskGate(config=risk_cfg)
                with PaperTrader(db_path=db_path) as trader:
                    copilot = CopilotManager(paper_trader=trader, risk_gate=gate, desk=desk)
                    ticket = copilot.prepare_ticket(snapshot, sym, requested_leverage=leverage)

                msg = f"Ticket {ticket.ticket_id} ({ticket.symbol} {ticket.side}) status={ticket.status}"
                if stream:
                    _stream_print("token", msg)
                    _stream_print("done", "completed")

                return {
                    "success": True,
                    "action": "copilot_prepare",
                    "paper_trading_only": PAPER_TRADING_ONLY,
                    "response": msg,
                    "ticket": ticket.model_dump(mode="json"),
                }

            if action == "backtest":
                raw_symbols = params.get("symbols") or list(DEFAULT_SYMBOLS)
                if isinstance(raw_symbols, str):
                    symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()]
                else:
                    symbols = [str(s).strip().upper() for s in raw_symbols if str(s).strip()]
                days = int(params.get("days") or 14)
                train_ratio = float(params.get("train_ratio") or 0.6)
                strategy_profile = str(params.get("strategy_profile") or "regime_filtered").strip().lower()

                if stream:
                    _stream_print("thinking", f"Running {days}d walk-forward backtest ({strategy_profile})...")

                dataset = params.get("dataset")
                if dataset is None:
                    dataset = fetch_backtest_dataset(symbols=symbols, days=days)
                bt = WalkForwardBacktester(
                    risk_config=RiskConfig.from_env(),
                    train_ratio=train_ratio,
                    strategy_profile=strategy_profile,  # type: ignore[arg-type]
                )
                report = bt.run(dataset, symbols=symbols)
                summary = (
                    f"{strategy_profile} {days}d backtest: OOS {report.out_of_sample.total_trades} trades, "
                    f"WR={report.out_of_sample.win_rate_pct:.1f}%, Ret={report.out_of_sample.net_return_pct:+.2f}%"
                )
                if stream:
                    _stream_print("token", summary)
                    _stream_print("done", "completed")

                return {
                    "success": True,
                    "action": "backtest",
                    "paper_trading_only": PAPER_TRADING_ONLY,
                    "response": summary,
                    "report": report.model_dump(mode="json"),
                }

            return {"success": False, "error": f"Unsupported action: {action!r}"}

        except Exception as exc:
            safe_err = _redact_secrets(str(exc), secrets)
            if stream:
                _stream_print("error", safe_err)
            return {"success": False, "error": safe_err}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="FinceptTerminal-compatible stdin/stream bridge for Fincept Futures custom agents."
    )
    parser.add_argument("--stdin", action="store_true", help="Read JSON request payload from stdin.")
    parser.add_argument("--stream", action="store_true", help="Emit THINKING:/TOKEN:/DONE: stream lines.")
    args = parser.parse_args(argv)

    if not args.stdin:
        parser.error("--stdin is required.")

    raw_input = sys.stdin.read().strip()
    if not raw_input:
        result: dict[str, Any] = {"success": False, "error": "Empty stdin JSON payload."}
    else:
        try:
            payload = json.loads(raw_input)
        except json.JSONDecodeError as exc:
            result = {"success": False, "error": f"Invalid stdin JSON: {exc}"}
        else:
            result = dispatch_finagent_payload(payload, stream=args.stream)

    sys.stdout.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
    sys.stdout.flush()
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
