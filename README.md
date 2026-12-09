# Asteria — AI & Whale Terminal

Asteria is a financial terminal and AI-assisted research project focused on **Crypto Futures / Perpetuals** and **On-Chain Whale & Wallet Tracking**. Its source tree includes FinceptTerminal alongside Asteria's custom modules; both are stored directly in this repository.

## Struktur Direktori
- `FinceptTerminal/` — Source code FinceptTerminal (C++20 / Qt6 UI & Trading Engine + Python Agents, Data Connectors, & MCP), included as regular project files.
- `custom/` — Modul Asteria (On-Chain Etherscan/Hyperliquid Whale Tracker, Komite AI Futures, & Custom Strategies).

## Fokus Kustomisasi Kita
1. **Crypto Futures & Perpetuals Core**: Fokus eksekusi & analisa derivatif (*Funding Rate, Open Interest, Liquidations, Orderbook Imbalance*).
2. **On-Chain & Whale Radar**: Integrasi Etherscan API V2 + Hyperliquid Whale Positions + CoinGecko/DefiLlama.
3. **Multi-Agent Futures Desk**: Tim agen AI khusus derivatif crypto (Market Structure, Whale/Derivatives Flow, Contrarian Bear, dan Hardcoded Risk Gate).
4. **Execution Modes**: Paper Trading -> 1-Click Copilot -> Controlled Auto-Execution.
