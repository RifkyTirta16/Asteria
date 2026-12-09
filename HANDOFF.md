# Project Handoff — Fincept Futures AI & Whale Terminal

## Workspace & Repo Layout
- Root workspace: `/home/jarvis/fincept-futures`
- Upstream cloned repo: `/home/jarvis/fincept-futures/FinceptTerminal` (FinceptTerminal v4.0.1, C++20/Qt6 UI + embedded Python scripts)
- Custom code directory: `/home/jarvis/fincept-futures/custom/` (isolated here so upstream stays clean and easy to integrate)

## Key Verified Findings from FinceptTerminal
1. **Native Hyperliquid C++ code:** `FinceptTerminal/fincept-qt/src/trading/exchanges/hyperliquid/`
2. **Existing Futures Python scripts:** `FinceptTerminal/fincept-qt/scripts/exchange/` (`fetch_funding_rate.py`, `fetch_open_interest.py`, `fetch_mark_price.py`, `fetch_positions.py`, `set_leverage.py`, `place_order.py`, `exchange_daemon.py`)
3. **AI Agent Config System (JSON-driven):** `FinceptTerminal/fincept-qt/scripts/agents/finagent_core/configs/`
   - Note: default `trading_agent.json` is US-equities only (`yfinance`, shares, earnings). We are building Crypto Perpetuals / Futures equivalents modeled after its strict structured-output & risk-discipline philosophy.
4. **Local Machine Environment:**
   - OS: Linux, Python `3.14.8` (`httpx`, `requests`, `aiohttp`, `pandas`, `numpy`, `websockets` available; create an isolated `.venv` inside `/home/jarvis/fincept-futures/.venv` for any extra packages like `pytest`, `rich`, `pydantic`).
   - `cmake`, `ninja`, and `Qt 6.8.3` are **NOT installed** yet — do **NOT** attempt a full C++/Qt6 compile in Phase 1. Focus on a rock-solid, tested, runnable Python core + terminal UI first, keeping schemas compatible with `finagent_core` / `fincept_mcp` for later GUI integration.

## Non-Negotiable Engineering Rules
- **Paper Trading ONLY** in MVP — zero live real-money order execution.
- **Hardcoded Risk Engine (deterministic Python, never delegated to LLM):** mandatory Stop-Loss, max 1–2% account risk per trade, leverage cap, minimum R:R >= 2.0, and daily max-drawdown kill-switch.
- **Zero fake / hardcoded live prices:** live endpoints (Hyperliquid public `/info` API, optional Binance Futures public API, optional Etherscan V2 API via `.env`) must be tested against real responses, with mocked fixtures used strictly inside `pytest` unit tests.
- **Maintainable & educational:** keep code clean, well-typed, modular, and include a concise walkthrough so the developer can read, trace, and debug every core module manually.
