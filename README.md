# Fincept Futures AI & Whale Terminal

Custom financial terminal & AI futures trading project built on top of **FinceptTerminal**, tailored specifically for **Crypto Futures / Perpetuals** and **On-Chain Whale & Wallet Tracking**.

## Struktur Direktori
- `FinceptTerminal/` — Source code utama FinceptTerminal (C++20 / Qt6 UI & Trading Engine + Python Agents, Data Connectors, & MCP).
- `custom/` *(rencana)* — Modul tambahan khusus kita (On-Chain Etherscan/Hyperliquid Whale Tracker, Komite AI Futures, & Custom Strategies).

## Fokus Kustomisasi Kita
1. **Crypto Futures & Perpetuals Core**: Fokus eksekusi & analisa derivatif (*Funding Rate, Open Interest, Liquidations, Orderbook Imbalance*).
2. **On-Chain & Whale Radar**: Integrasi Etherscan API V2 + Hyperliquid Whale Positions + CoinGecko/DefiLlama.
3. **Multi-Agent Futures Desk**: Tim agen AI khusus derivatif crypto (Market Structure, Whale/Derivatives Flow, Contrarian Bear, dan Hardcoded Risk Gate).
4. **Execution Modes**: Paper Trading -> 1-Click Copilot -> Controlled Auto-Execution.
