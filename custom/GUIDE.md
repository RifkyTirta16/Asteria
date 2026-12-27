# Asteria — Panduan Teknis, Arsitektur & Debugging (MVP)

Dokumen ini adalah peta lengkap untuk membaca, melacak, men-debug secara manual, dan mengevaluasi secara kritis seluruh kode **Asteria** di direktori `custom/`.

> **STATUS KEAMANAN MVP (`PAPER TRADING ONLY`)**
> - Proyek ini **100% simulasi paper trading** (`PAPER_TRADING_ONLY = True`).
> - Tidak ada private key exchange, tidak ada endpoint penandatanganan/pengiriman order real-money (`/exchange` tidak pernah dipanggil), dan upstream `FinceptTerminal/` dibiarkan **strictly read-only** (nol perubahan).
> - Seluruh data pasar & whale berasal dari **Hyperliquid Public `/info` API** secara live (read-only, tanpa API key) serta **Etherscan API V2** yang opsional (terdegradasi jujur sebagai `disabled_no_api_key` bila `ETHERSCAN_API_KEY` kosong — tidak pernah memalsukan nilai `0`).

---

Panduan ini berfokus pada CLI. Untuk web, baca [README](../README.md) dan [panduan deployment](../DEPLOY.md). Tampilan CLI ada di [console](console/), evaluasi strategi di [deterministic.py](engine/deterministic.py) dan metrik di [backtest_metrics.py](engine/backtest_metrics.py).

## 1. Peta Arsitektur & Alur Data End-to-End

```text
+-----------------------------------------------------------------------------+
|  LIVE READ-ONLY SOURCES (Zero Fake Prices, Zero Live Execution)             |
|  1. Hyperliquid Public /info: metaAndAssetCtxs, l2Book, candleSnapshot,     |
|     clearinghouseState (6 verified mainnet vaults / custom watchlist)       |
|  2. Etherscan API V2 (Optional): account/txlist on exchange hot wallets     |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|  DATA LAYER (custom/data/)                                                  |
|  hyperliquid.py + whales.py + collector.py -> MarketWhaleSnapshot (Pydantic)|
|  Pure Python Wilder ATR-14, EMA-20/50, Swing High/Low, OB Imbalance,        |
|  Whale Net Exposure, Strict JSON (allow_inf_nan=False)                      |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|  AI TRADING DESK (custom/engine/ai_desk.py + custom/configs/*.json)         |
|  Stage 1: Crypto Futures Analyst  -> Thesis + Setup (LONG / SHORT / PASS)   |
|  Stage 2: Bear Risk Skeptic       -> Audit (PROCEED / CAUTION / VETO->PASS) |
|  Modes: BYOK LLM (Gemini/OpenAI/DeepSeek/Ollama) | Deterministic Fallback   |
+--------------------------------------+--------------------------------------+
                                       |  TradeProposal (UNTRUSTED)
                                       v
+-----------------------------------------------------------------------------+
|  HARDCODED DETERMINISTIC RISK GATE (custom/engine/risk_gate.py)             |
|  ZERO LLM! 10 Aturan Keras: Mandatory SL/TP, R:R >= 2.0, Max Risk <= 2%,    |
|  ATR Noise Floor >= 0.5x, Leverage Cap & Clamp, Liq Buffer >= 25%,          |
|  Max Positions/No Duplicate/Total Exposure, Funding Guard, Daily DD 5% KS   |
+--------------------------------------+--------------------------------------+
                                       |  RiskDecision (approved=True ONLY)
                                       v
+-----------------------------------------------------------------------------+
|  LOCAL SQLITE PAPER TRADER (custom/engine/paper_trader.py)                  |
|  Adverse Entry/Exit Slippage + Taker Fees + Isolated Margin + MTM Auto-Close|
|  (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT) + Honest Stats & Equity Curve    |
+--------------------------------------+--------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|  BLOOMBERG-STYLE TERMINAL UI (custom/cli.py)                                |
|  Rich Dashboard (4 Panel + Header) | --watch | --paper-execute | --json     |
+-----------------------------------------------------------------------------+
```

### Peta File demi File

| File | Tanggung Jawab Utama | Simbol / API Kunci |
| :--- | :--- | :--- |
| `custom/data/schemas.py` | Kontrak data Pydantic v2 (`allow_inf_nan=False`, normalisasi UTC) — mencakup kualitas posisi whale (*in-profit* vs *underwater bagholders*), peran wallet (`directional_whale` / `market_maker_vault` / `allocator_vault`), `WhaleDeltaEvent`, `FundingHistoryPoint`, `TickPriceWindow`, dan `net_inflow_usd_stablecoins`. | `Candle`, `TimeframeIndicators`, `OrderbookSummary`, `PerpMarketData`, `WhalePosition`, `WhaleWalletSnapshot`, `WhaleDeltaEvent`, `FundingHistoryPoint`, `TickPriceWindow`, `MarketWhaleSnapshot` (`whale_summary_for_symbol()` dgn `directional_healthy_net_notional_usd`, `market_maker_net_notional_usd`, `bagholder_warning`, `signal_quality`) |
| `custom/data/hyperliquid.py` | Konektor HTTP read-only ke `https://api.hyperliquid.xyz/info` (retry/backoff 429/5xx) + fungsi parser & indikator teknikal murni (tanpa pandas). | `HyperliquidAPIError`, `parse_meta_and_asset_ctxs`, `parse_l2_book`, `parse_candles`, `compute_ema`, `compute_wilder_atr`, `detect_recent_swings`, `compute_timeframe_indicators`, `fetch_perp_markets` |
| `custom/data/whales.py` | Tracker posisi perpetual Hyperliquid `clearinghouseState` dengan klasifikasi peran vault (`DIR`/`MM`/`ALLOC`), detektor `compute_whale_deltas()` (5 tipe event), serta monitor Etherscan V2 native ETH (`txlist`) + ERC-20 stablecoin kanonik `USDT`/`USDC` (`tokentx`). | `DEFAULT_WHALE_WATCHLIST_TYPED`, `compute_whale_deltas`, `parse_clearinghouse_state`, `parse_etherscan_txlist`, `parse_etherscan_tokentx`, `fetch_etherscan_exchange_flows` |
| `custom/data/ws_feed.py` | Konektor WebSocket publik read-only (`wss://api.hyperliquid.xyz/ws`) untuk `allMids`, `l2Book`, dan opsional `trades` dengan ping/pong, reconnect backoff, dan pelacak rentang harga intra-interval `(low, high)` thread-safe. | `HyperliquidWebSocketFeed`, `TickTracker`, `collect_ws_ticks`, `parse_ws_all_mids`, `parse_ws_l2_book`, `parse_ws_trades` |
| `custom/data/historical.py` | Loader historis terpaginasi untuk `candleSnapshot` (`15m`/`1h`/`4h` + warmup `4h` masa lalu) dan `fundingHistory` (melewati batas 500 entri/halaman Hyperliquid) dengan zero fake data. | `parse_funding_history`, `fetch_historical_candles`, `fetch_historical_funding`, `fetch_backtest_dataset` |
| `custom/data/collector.py` | Orkestrator sinkron yang menggabungkan pasar perpetual, whale + delta antar-snapshot, dan Etherscan ETH + stablecoin flow menjadi satu `MarketWhaleSnapshot`. | `DEFAULT_SYMBOLS = ("BTC", "ETH", "SOL")`, `collect_market_whale_snapshot()` |
| `custom/configs/crypto_futures_analyst.json` | Definisi agen **Crypto Perpetuals & Futures Analyst** (kompatibel 100% dengan `AgentCard.from_dict()` milik upstream `FinceptTerminal`). | `id="crypto_futures_analyst"`, `config.instructions`, `config.model`, `output_format="json"` |
| `custom/configs/bear_skeptic_agent.json` | Definisi agen adversarial **Contrarian Bear & Derivatives Risk Skeptic** yang mampu mengeluarkan `PROCEED`, `CAUTION`, atau `VETO`. | `id="bear_skeptic_agent"`, `config.instructions`, `config.model`, `output_format="json"` |
| `custom/engine/models.py` | Domain model Pydantic v2 untuk Risk Config (termasuk correlation cluster & fee-buffer guard), Debate, Risk Decision, Paper Position, FundingPayment, Closed Trade, Account Stats, dan Backtest Report. | `RiskConfig` (`from_env()`), `TradeProposal`, `DebateResult`, `RiskDecision`, `PaperPosition`, `ClosedTrade`, `FundingPayment`, `AccountState`, `AccountStats`, `BacktestSplitMetrics`, `BacktestReport` |
| `custom/engine/ai_desk.py` | Orkestrator debat 2 tahap (Analyst -> Bear Skeptic). Mendukung BYOK LLM (`gemini`, `openai`, `deepseek`, `ollama` CPU-friendly 180s) via `httpx` + fallback deterministik berbasis `directional_healthy_net_notional_usd` (memisahkan MM vault dari whale arah murni) + redaksi otomatis API key. | `AITradingDesk`, `LLMProviderError`, `load_agent_config`, `_redact_secrets` |
| `custom/engine/risk_gate.py` | Mesin risiko Python deterministik (0 panggilan LLM). Enforces 10+ gerbang termasuk **Portfolio Correlation/Beta Guard** (`BTC`/`ETH`/`SOL` max 2 posisi searah & risk cap klaster 2%) dan **Fee+Slippage Cash Buffer Guard** (0.2%). | `RiskGate.evaluate()`, `estimate_isolated_liquidation_price()` |
| `custom/engine/paper_trader.py` | Simulator paper trading isolated-margin SQLite (`WAL` mode + auto-migrasi skema Phase 1 -> Phase 2) dengan slippage 2 arah, taker fee, **akrual funding per jam UTC (idempoten)**, dan **wick-aware MTM** (`LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT`). | `PAPER_TRADING_ONLY = True`, `PaperTrader` (`open_position`, `close_position`, `update_mark_to_market`, `apply_funding_rates`, `get_funding_payments`, `get_stats`) |
| `custom/engine/backtester.py` | Mesin **Walk-Forward Out-of-Sample Backtest** dengan jaminan **strict zero-lookahead** (hanya candle close `<= t_i` & close `4h <= t_i + 1h`), slippage, fee, funding historis, benchmark Buy-and-Hold, dan peringatan `LOW_SAMPLE_SIZE`. | `WalkForwardBacktester.run()` |
| `custom/cli.py` | Dashboard terminal Bloomberg responsif (`80` & `140` col, 0 `$…`) + `--ws` / `--ws-seconds` (WebSocket real-time), `--backtest` (`--days`, `--train-ratio`, `--json`), `--llm-timeout`, role tag `DIR`/`MM`/`ALLOC`, Whale Deltas, dan Funding Paid/Recvd. | `main()`, `run_once()`, `run_backtest()`, `render_dashboard()`, `render_backtest_report()` |
| `custom/tests/` | Suite `pytest` (69 test: 66 offline unit tests + 3 live Hyperliquid smoke tests: REST, 5s WS, 7d Historical+Backtest). | `test_data_parsers.py`, `test_risk_gate.py`, `test_paper_trader.py`, `test_ai_desk_and_configs.py`, `test_ws_and_historical.py`, `test_phase2_engine.py`, `test_live_hyperliquid.py` |
| `custom/requirements.txt` & `.env.example` | Dependensi Python 3.14 (`httpx`, `pydantic`, `rich`, `python-dotenv`, `pytest`, `websockets>=14.0`) & template env tanpa secret. | Virtual environment terisolasi di `.venv/` |

### Konvensi Unit yang Penting (Wajib Diperhatikan Saat Membaca Kode)
Agar tidak terjadi kesalahan skala 100x saat debugging atau ekstensi:
- **Fraksi desimal** (`0.01 = 1%`, `0.05 = 5%`):
  - Semua field `*_pct` di `RiskConfig` (`max_risk_per_trade_pct`, `max_daily_drawdown_pct`, `min_liquidation_buffer_pct`)
  - Semua field `*_pct` di `RiskDecision` (`actual_risk_pct`, `stop_distance_pct`, `liquidation_buffer_pct`, `daily_drawdown_pct`)
  - `AccountState.daily_drawdown_pct`
  - `PerpMarketData.funding_rate_hourly` (`0.0001 = 0.01%/jam`)
  - `OrderbookSummary.imbalance_ratio` (`[-1.0, +1.0]`)
- **Percentage points** (`5.0 = 5.0%`):
  - `AccountStats` (`win_rate_pct`, `return_pct`, `max_drawdown_pct`, `daily_drawdown_pct`)
  - `ClosedTrade.return_on_margin_pct`
  - `PerpMarketData.funding_rate_annualized_pct`, `PerpMarketData.change_24h_pct`, `TimeframeIndicators.atr_pct`

---

## 2. Perintah Lengkap Menjalankan Dashboard, Paper Trade, & Tests

Semua perintah dijalankan dari root workspace menggunakan Python terisolasi `.venv/bin/python` (jangan gunakan `pip` global).

### A. Konfigurasi Opsional `.env`
Terminal berjalan langsung **tanpa `.env` dan tanpa API key** (menggunakan mode `deterministic_fallback` + data live Hyperliquid). Untuk mengaktifkan BYOK LLM atau Etherscan V2:

```bash
cp .env.example .env
# Edit .env lalu isi salah satu GEMINI_API_KEY / OPENAI_API_KEY / DEEPSEEK_API_KEY
# atau ETHERSCAN_API_KEY bila ingin memantau exchange hot-wallet ETH flows.
```

### B. Menjalankan Dashboard Terminal (1 Perintah)
```bash
# Render sekali (default --once) dengan data live BTC, ETH, SOL:
.venv/bin/python -m custom.cli

# Eksplisit mode deterministik (nol pemanggilan LLM):
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic

# Mode lokal Ollama (CPU-friendly default: timeout 180s/request, num_predict=512, think=false):
OLLAMA_MODEL=qwen2.5-coder:3b .venv/bin/python -m custom.cli --symbols SOL --mode ollama

# Override timeout LLM per request (mis. untuk model 4B di CPU tanpa GPU):
OLLAMA_MODEL=qwen3.5:4b .venv/bin/python -m custom.cli --symbols SOL --mode ollama --llm-timeout 300

# Mode live watch + WebSocket real-time (wick-aware MTM + Whale Deltas + hourly funding):
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic --watch 30 --ws

# Tangkap live WebSocket ticks 5 detik secara standalone sebelum render:
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic --ws-seconds 5

# Walk-Forward Out-of-Sample Backtest (14 hari data historis Hyperliquid nyata, zero-lookahead):
.venv/bin/python -m custom.cli --backtest --symbols BTC,ETH,SOL --days 14 --train-ratio 0.6

# Walk-Forward Backtest output strict JSON:
.venv/bin/python -m custom.cli --backtest --symbols BTC,ETH,SOL --days 14 --json > /tmp/backtest.json

# Pilih simbol custom & leverage request:
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL,HYPE --leverage 2.5
```

### C. Simulasi Paper Trading (Eksekusi & Penutupan Posisi)
```bash
# Evaluasi SOL lewat AI Desk + Hardcoded Risk Gate; buka posisi PAPER HANYA bila APPROVED:
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic --paper-execute SOL

# Tutup posisi paper terbuka berdasarkan Position ID pada harga mark live saat ini:
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --paper-close PAPER-SOL-XXXXXXXX

# Gunakan database SQLite terpisah (mis. untuk eksperimen):
.venv/bin/python -m custom.cli --db custom/paper_experiment.db --paper-execute BTC
```

### D. Dump Strict JSON (untuk Scripting / Integrasi MCP)
```bash
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic --json > /tmp/snapshot.json
```

### E. Menjalankan Unit Tests & Live Smoke Test
```bash
# 1. Jalankan seluruh unit tests offline (tanpa koneksi ke penyedia eksternal):
.venv/bin/python -m pytest custom/tests -m "not live" -v

# 2. Jalankan hanya live smoke tests ke Hyperliquid Public API (REST + 5s WebSocket + 7d Backtest):
.venv/bin/python -m pytest custom/tests -m live -v -s

# 3. Jalankan SEMUA test:
.venv/bin/python -m pytest custom/tests -v

# 4. Paksa lebar layout CLI tertentu (kompak 80-kolom vs wide Bloomberg 140-kolom):
COLUMNS=80 .venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic
COLUMNS=140 .venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic
```

---

## 3. Cara Membaca, Melacak, & Men-debug Secara Manual

### 1. Inspeksi Snapshot JSON & Keputusan AI Desk
Gunakan `--json` untuk memeriksa angka mentah persis seperti yang dilihat Analyst, Bear Skeptic, dan Risk Gate:

```bash
.venv/bin/python -m custom.cli --symbols BTC,ETH,SOL --mode deterministic --json | \
  .venv/bin/python -c '
import sys, json
data = json.load(sys.stdin)
for sym, m in data["snapshot"]["markets"].items():
    tf1h = m["timeframes"]["1h"]
    deb = data["debates"][sym]
    risk = data["risk_decisions"][sym]
    print(f"=== {sym} ===")
    print("  Mark:", m["mark_price"], "Funding/hr:", m["funding_rate_hourly"], "1h ATR:", tf1h["atr_14"])
    print("  Whale Summary:", data["snapshot"]["whales"][0]["label"], "-> net via CLI")
    print("  Analyst:", deb["analyst_opinion"]["stance"], "| Skeptic:", deb["skeptic_opinion"]["stance"])
    print("  Desk Notes:", deb["notes"])
    print("  RiskGate Approved:", risk["approved"], "| Reasons:", risk["rejection_reasons"])
'
```

### 2. Inspeksi Langsung Database SQLite Paper Trading
`PaperTrader` menyimpan seluruh riwayat ke 4 tabel SQLite: `account_meta`, `open_positions`, `closed_trades`, dan `equity_snapshots`. Anda dapat mengaudit akuntansi secara manual:

```bash
.venv/bin/python -c '
import sqlite3
conn = sqlite3.connect("custom/paper_trading.db")
conn.row_factory = sqlite3.Row

meta = dict(conn.execute("SELECT * FROM account_meta WHERE id = 1").fetchone())
print("ACCOUNT META:", meta)

opens = [dict(r) for r in conn.execute("SELECT position_id, symbol, side, size_coins, entry_fill_price, mark_price, stop_loss, take_profit, liquidation_price, margin_locked_usd, unrealized_pnl_usd FROM open_positions")]
print("OPEN POSITIONS:", opens)

closed = [dict(r) for r in conn.execute("SELECT trade_id, symbol, side, close_reason, total_fee_usd, gross_pnl_usd, realized_pnl_usd, bankruptcy_capped FROM closed_trades ORDER BY closed_at_utc DESC LIMIT 10")]
print("CLOSED TRADES:", closed)

sum_net = conn.execute("SELECT COALESCE(SUM(realized_pnl_usd), 0.0) FROM closed_trades").fetchone()[0]
if not opens:
    diff = (meta["cash_balance"] - meta["initial_balance"]) - sum_net
    print(f"ACCOUNTING RECONCILIATION (no open pos): diff = {diff:.10f} (harus ~0.0)")
'
```

### 3. Men-debug `RiskGate` Secara Terisolasi di Python REPL
Jika Anda heran mengapa suatu proposal ditolak atau di-clamp, uji langsung dengan `RiskGate`:

```bash
.venv/bin/python -c '
from custom.engine import RiskConfig, RiskGate, TradeProposal

gate = RiskGate(RiskConfig.from_env())
proposal = TradeProposal(
    symbol="BTC",
    side="LONG",
    entry_price=60000.0,
    stop_loss=59000.0,
    take_profit=62200.0,
    requested_leverage=3.0,
    atr_value=500.0,
)
decision = gate.evaluate(
    proposal=proposal,
    equity_usd=10000.0,
    daily_start_equity_usd=10000.0,
    open_positions=[],
    current_funding_hourly=0.00001,
)
print(decision.model_dump_json(indent=2))
'
```

### 4. Memverifikasi Kompatibilitas Config JSON dengan Upstream `FinceptTerminal`
```bash
.venv/bin/python -c '
import importlib.util, json
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "agent_loader",
    Path("FinceptTerminal/fincept-qt/scripts/agents/finagent_core/agent_loader.py"),
)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

for name in ("crypto_futures_analyst.json", "bear_skeptic_agent.json"):
    card = mod.AgentCard.from_dict(json.loads(Path("custom/configs", name).read_text()))
    print(card.id, "|", card.name, "| category:", card.category, "| provider:", card.config["model"]["provider"])
'
```

### 5. Checklist Debugging Cepat Jika Ada Error
- **Hyperliquid HTTP 429 / Timeout**: `custom/data/hyperliquid.py` otomatis melakukan retry (hingga 3x dengan exponential backoff + `Retry-After`). Jika masih gagal, `HyperliquidAPIError` akan naik eksplisit (tidak pernah diam-diam mengembalikan harga palsu).
- **LLM API Error / Key Kosong**: Periksa `DebateResult.notes` di panel 3 atau `--json`. Error provider ditulis transparan dan API key otomatis disensor (`[REDACTED]`). Untuk memaksa gagal keras tanpa fallback deterministik, buat `AITradingDesk(..., allow_fallback=False)`.
- **Paper Execute Ditolak Padahal RiskGate APPROVED**: Periksa pesan error — kasus langka ini bisa terjadi bila posisi terkena *leverage clamp* ke 100% ekuitas sehingga margin saja sudah menghabiskan seluruh `cash_balance` dan tidak tersisa kas bebas untuk `entry_fee` + adverse entry slippage.

---

## 4. Kejujuran Teknis: Status Fase 2, Hasil Backtest Nyata & Asumsi Kritis

Bagian ini merangkum audit jujur atas apa yang **sudah diselesaikan di Fase 2** dan keterbatasan nyata yang **masih harus diwaspadai sebelum menyentuh uang sungguhan**:

### 1. Hasil Brutally Honest Walk-Forward Backtest 14 Hari (Hyperliquid Live `BTC`, `ETH`, `SOL`)
Pengujian zero-lookahead pada data historis nyata Hyperliquid (`280` bar `1h`, split `60%` In-Sample / `40%` Out-of-Sample, slippage `5 bps`, taker fee `5 bps`, funding rate historis nyata per jam):
- **Overall (`280` bar)**: `20` trade (`4W / 16L`, Win Rate `20.0%`), `Profit Factor = 0.50`, `Expectancy = -$47.18/trade`, Return **`-9.44%`** (`$10,000 -> $9,056.46`) vs Buy-and-Hold **`-1.70%`** (`Excess = -7.74%`), `Max DD = 13.71%`, `Fees = $123.38`, `Funding = -$3.62`.
- **In-Sample (`168` bar)**: `12` trade (`4W / 8L`, `33.3%` WR), `PF = 0.88`, Return **`-0.46%`** vs B&H `+0.74%`, `Max DD = 5.49%` (`LOW_SAMPLE_SIZE`).
- **Out-of-Sample (`112` bar)**: `8` trade (`0W / 8L`, `0.0%` WR), `PF = 0.00`, Return **`-9.02%`** vs B&H `-2.46%`, `Max DD = 9.02%` (`LOW_SAMPLE_SIZE`).
- **Per-Symbol Buy & Hold**: `BTC -2.73%` | `ETH -4.27%` | `SOL +1.91%`.
- **Kesimpulan Jujur**: Infrastruktur risiko, akuntansi, funding, dan zero-lookahead backtester bekerja presisi, **TETAPI heuristik deterministik EMA-20/50 + ATR-14 murni saat ini mengalami whipsaw berat di pasar choppy (negative expectancy)**. Sistem ini **BELUM layak untuk eksekusi real-money** sampai ada strategi dengan *positive OOS expectancy* pada sampel `>= 50–100` trade melintasi berbagai rezim pasar!

### 2. Apa yang Sudah Diselesaikan di Fase 2
- **Real-Time Hyperliquid WebSocket (`ws_feed.py`) & Wick-Aware MTM (`paper_trader.py`)**: `--watch SECONDS --ws` dan `--ws-seconds N` melacak rentang `(low, high)` tick intra-interval sehingga wick yang menyentuh SL lalu memantul tetap terdeteksi dengan urutan konservatif `LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT`.
- **Akrual Funding Rate Per Jam (`apply_funding_rates`) + Auto-Migrasi SQLite**: `PaperTrader` kini mendebit/mengkredit funding per jam secara idempoten tiap batas jam UTC dengan identitas akuntansi eksak (`final_equity - initial == sum(realized_pnl_usd)`) dan migrasi `ALTER TABLE` otomatis untuk database Phase 1.
- **Portfolio Correlation/Beta Guard & Fee-Buffer Guard (`risk_gate.py`)**: Membatasi maksimal `2` posisi searah dalam klaster `crypto_majors` (`BTC`/`ETH`/`SOL`), batas risiko gabungan `2%` per arah klaster, serta buffer kas `0.2%` untuk fee/slippage agar posisi leverage-clamped tidak gagal di `PaperTrader`.
- **Pemisahan Peran Whale (`DIR`/`MM`/`ALLOC`), Whale Deltas, & Etherscan ERC-20 (`USDT`/`USDC`)**: Market-maker vault (`HLP Strategy A`, `Growi HF Vault`) dipisahkan dari directional whale (`directional_healthy_net_notional_usd`), perubahan posisi dilacak via `compute_whale_deltas()`, dan kontrak kanonik `USDT`/`USDC` memfilter token palsu.

### 3. Keterbatasan Teknis yang Masih Tersisa
- **Data Historis L2 & Whale Tidak Tersedia di Public API**: Hyperliquid tidak menyediakan histori orderbook L2 maupun snapshot posisi whale historis, sehingga `--backtest` memakai synthetic neutral orderbook (`imbalance=0.0, spread=1.0bps`) dan `whales=[]` (hanya menguji inti EMA/ATR/funding).
- **Aproksimasi Likuidasi Isolated Statis (`MMR = 0.5%`)**: Bursa nyata memakai *tiered maintenance margin* berbasis notional dan sering memakai *cross margin*; biaya backstop/liquidation bursa dapat lebih besar saat volatilitas ekstrem.
- **Candle Berjalan (*Forming Candle*) pada Live Dashboard**: Mode live REST masih menyertakan bar terakhir yang belum close (sedangkan `--backtest` secara ketat hanya memakai bar yang sudah close!).
- **Etherscan V2 Scope**: `txlist` + `tokentx` mencakup native ETH dan ERC-20 kanonik `USDT`/`USDC` pada hot wallet yang terdaftar, namun tidak menangkap internal contract transfers atau rotasi internal antar cold/hot wallet bursa.

### 4. Realitas Inferensi Ollama Lokal di CPU (3B/4B) vs Deterministic Engine
- **Timeout & Parameter CPU**: Secara default `ai_desk.py` menggunakan timeout `180s`/request untuk `ollama` (vs `30s` untuk cloud API `gemini`/`openai`/`deepseek`), bisa di-override via env `LLM_TIMEOUT_SECONDS` atau flag CLI `--llm-timeout`. Env `OLLAMA_NUM_PREDICT=512` membatasi panjang generasi token dan `OLLAMA_THINK=false` mematikan chain-of-thought panjang di Ollama agar hemat waktu CPU (serta tag `<think>...</think>` tetap dibersihkan defensif sebelum `json.loads()`).
- **Benchmark CPU Host (`7.1 GiB` RAM, tanpa GPU)**:
  - `qwen2.5-coder:3b` (`1.93 GB`) muat di RAM dan menyelesaikan debat 2-tahap (`Analyst` + `Bear Skeptic`) pada 1 simbol (`SOL`) dengan JSON valid tanpa timeout (`~213s` total di CPU murni).
  - `qwen3.5:4b` (`3.32 GB`) memicu swap pada RAM host ~7 GiB sehingga timeout di 180s pada CPU-only — butuh GPU atau `--llm-timeout 300+`.
- **Keterbatasan Kualitas Penalaran Model Kecil (3B)**: Pada uji side-by-side live di `SOL`, `qwen2.5-coder:3b` menghasilkan JSON valid namun Bear Skeptic menyalin tesis Analyst kata demi kata dengan `risk_flags=[]` dan melewatkan `97%` LONG bagholder serta `-86%` ask-skewed orderbook. Untuk riset serius tanpa GPU lokal, gunakan mode `deterministic` atau BYOK cloud model (`gemini-2.5-flash` / `gpt-4o-mini` / `deepseek-chat`).

---

## 5. Fase 2B, 3 & 4 — Filter Rezim, Copilot, Integrasi Fincept & Graduation Gate

### 5.1 File Baru / Diubah
| File | Fungsi |
| :--- | :--- |
| `custom/data/hyperliquid.py` | + `compute_wilder_adx`, `compute_efficiency_ratio`, `classify_market_regime` (`trending` / `ranging` / `volatile_chop` / `unknown`); `TimeframeIndicators` kini punya `adx_14`, `plus_di_14`, `minus_di_14`, `efficiency_ratio_20`, `atr_expansion_ratio`, `regime`. Backoff HTTP 429 lebih sabar (1.5s/3s/6s). |
| `custom/engine/ai_desk.py` | `AITradingDesk(strategy_profile="regime_filtered" \| "baseline_legacy")`. Profil `regime_filtered`: wajib 4h+1h searah, wajib rezim trending (atau ADX 4h ≥ 25), konfirmasi +DI/−DI, blokir entry kejar harga (> 3× ATR dari EMA-20 1h), SL 2.2× ATR (dibawah swing low/high 1h), TP ≥ 2.8R. Alasan blokir kini muncul di tesis `PASS`. |
| `custom/engine/risk_gate.py` | + Aturan 11 *consecutive-loss circuit breaker* (`RISK_MAX_CONSECUTIVE_LOSSES`, default 0 = nonaktif) dan Aturan 12 *post-stop cooldown* (`RISK_COOLDOWN_MINUTES_AFTER_STOP`, default 360 menit, per simbol+arah). |
| `custom/engine/paper_trader.py` | + trailing stop (breakeven+15bps di ≥ 1.5R, trail 1.5×jarak awal di ≥ 2R) yang dievaluasi **setelah** cek SL/TP bar itu (tanpa lookahead), tabel `copilot_tickets`, auto-migrasi SQLite. |
| `custom/engine/copilot.py` | `CopilotManager` (prepare → confirm/cancel; token 8 karakter, TTL 300s, batas drift harga 30 bps, re-check RiskGate saat confirm), `build_fincept_prepare_command` (preview `place_order.py ... --prepare-only`), `evaluate_graduation_gate`. Konstanta `PAPER_COPILOT_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`; `execution_target != "paper"` → `PermissionError`. |
| `custom/integration/finagent_bridge.py` | Adapter `--stdin [--stream]` kompatibel protokol `finagent_core/main.py` (aksi `discover`, `run`/`debate`, `copilot_prepare`, `backtest`); API key hanya dipasang sementara ke `os.environ` lalu dipulihkan. |
| `custom/integration/mcp_server.py` | Server MCP JSON-RPC 2.0 via stdio (5 tool: snapshot, debat AI, backtest, portfolio paper, copilot ticket). Semua log ke stderr. |
| `custom/tests/test_phase2b_and_phase3.py` | 9 test baru (ADX/ER, filter rezim, cooldown & circuit breaker, trailing stop, copilot lifecycle, bridge, MCP, graduation gate, CLI 80/140 kolom). |

Total test sekarang: **78** (75 offline + 3 live Hyperliquid).

### 5.2 Perintah
```bash
# Bandingkan strategi lama vs baru pada dataset yang sama (1x fetch)
.venv/bin/python -m custom.cli --backtest --symbols BTC,ETH,SOL --days 45 --strategy compare
.venv/bin/python -m custom.cli --backtest --symbols BTC,ETH,SOL --days 90 --strategy compare

# Gerbang kelulusan Fase 4 (objektif, berbasis OOS)
.venv/bin/python -m custom.cli --graduation-check --symbols BTC,ETH,SOL --days 45

# 1-Click Copilot (paper only)
.venv/bin/python -m custom.cli --copilot-prepare SOL
.venv/bin/python -m custom.cli --copilot-list
.venv/bin/python -m custom.cli --copilot-confirm TKT-SOL-XXXXXXXX --confirm-token TOKEN
.venv/bin/python -m custom.cli --copilot-cancel TKT-SOL-XXXXXXXX

# Integrasi Fincept
echo '{"action":"discover","api_keys":{},"params":{},"config":{}}' | .venv/bin/python -m custom.integration.finagent_bridge --stdin --stream
echo '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | .venv/bin/python -m custom.integration.mcp_server
```

### 5.3 Hasil Backtest Nyata (Hyperliquid live, zero-lookahead, fee 5bps + slippage 5bps + funding historis)
**45 hari** (`15m+1h+4h`, B&H −36.64%):

| Window | Profil | Trade (W/L) | PF | Net Ret | MaxDD | Fees |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| In-Sample | baseline | 38 (13/25) | 0.78 | −6.88% | 17.38% | $348 |
| In-Sample | regime_filtered | 16 (6/10) | 1.20 | +2.37% | 7.90% | $83 |
| Out-of-Sample | baseline | 26 (6/20) | 0.51 | −11.63% | 14.76% | $140 |
| Out-of-Sample | regime_filtered | 10 (2/8) | 0.36 | −5.63% | 8.14% | $41 |
| Overall | baseline | 64 | 0.67 | −17.71% | 20.58% | $488 |
| Overall | regime_filtered | 26 | 0.84 | −3.39% | 8.14% | $124 |

**88 hari** (`1h+4h`, B&H −34.62%): baseline −34.35% (MaxDD 36.59%, fee $969) vs regime_filtered **−12.67%** (MaxDD 15.98%, fee $287). OOS: baseline −10.70% vs regime_filtered −3.06% (PF 0.82).

**Graduation Gate (45 hari, regime_filtered)** — `2/6 lulus`:
`oos_positive_expectancy` FAIL (−$57.77/trade), `oos_profit_factor` FAIL (0.36 < 1.15), `oos_sample_size` FAIL (10 < 15), `oos_beats_or_protects_vs_bh` FAIL (−5.59%), `oos_max_drawdown` PASS (8.14%), `paper_kill_switch_clean` PASS.

### 5.4 Pembacaan Jujur
- Filter rezim **mengurangi kerugian**, bukan menghasilkan profit: fee turun ~70% dan MaxDD turun >50%, tetapi expectancy OOS masih negatif. Di jendela ini pasar turun ~35% — strategi yang kebanyakan SHORT & keluar cepat "kalah lebih sedikit", itu bukan edge terbukti.
- Sampel kecil (OOS 10–23 trade): selisih antar profil belum signifikan secara statistik. Jangan men-tune parameter memakai OOS.
- Backtest tidak memuat L2 orderbook & posisi whale historis, sehingga bagian whale/AI-desk **tidak teruji** di sini.
- Hyperliquid hanya menyimpan ~5000 bar per request (15m ≈ 52 hari), jadi `--days` > 52 efektif hanya `1h+4h` untuk 15m.
- Kesimpulan: tetap **Paper / 1-Click Copilot**. Eksekusi live dikunci keras di kode (`LIVE_EXECUTION_HARD_DISABLED=True`); membukanya butuh perubahan kode yang disengaja, bukan flag.

---

## 6. Roadmap Berikutnya

1. **Riset strategi di data lebih panjang** (`1h+4h`, 180+ hari) dengan aturan *mean-reversion* khusus rezim `ranging`, lalu validasi walk-forward berulang (bukan sekali) sebelum menyentuh gate lagi.
2. **Rekam snapshot L2 + whale ke SQLite** lewat `--watch --ws` agar fitur whale ikut bisa di-backtest tanpa bias.
3. **Integrasi GUI Qt6 FinceptTerminal** setelah toolchain (`cmake`, `ninja`, Qt 6.8.3) terpasang; `finagent_bridge` dan `mcp_server` sudah siap dipanggil dari sisi sana.
