# Asteria — Master Roadmap & Rencana Arsitektur End-to-End (Dari Core Engine hingga Public Multi-User Web App)

Dokumen ini adalah rencana induk **Asteria — Crypto Futures AI & Whale Terminal** dari fase awal riset/core Python hingga rilis **Public Multi-User Web App** yang aman, terukur, jujur secara kuantitatif, dan siap produksi.

---

## 1. Visi Produk & Prinsip Non-Negotiable

**Asteria** adalah terminal riset, pemantauan *whale/orderbook*, komite AI derivatif kripto, dan simulator *paper trading* perpetual futures dengan disiplin manajemen risiko deterministik.

### Aturan Keras (Berlaku di Semua Fase — CLI maupun Web App)
1. **100% Paper Trading / Dry-Run ONLY (Default & Terkunci):**
   - `PAPER_TRADING_ONLY = True`, `PAPER_COPILOT_ONLY = True`, dan `LIVE_EXECUTION_HARD_DISABLED = True`.
   - Tidak ada penyimpanan *private key* exchange, tidak ada penandatanganan transaksi live, dan endpoint `/exchange` tidak pernah dipanggil.
2. **Hardcoded Deterministic Risk Engine (Server-Side Python, Nol LLM):**
   - Seluruh aturan risiko di `custom/engine/risk_gate.py` (SL wajib, risk budget `<= 1–2%` ekuitas, leverage cap & clamp, `R:R >= 2.0`, ATR noise floor, liquidation buffer `>= 25%`, correlation cluster cap, post-stop cooldown, daily 5% drawdown kill-switch) dijalankan di **backend Python** dan tidak pernah diserahkan ke LLM maupun frontend/browser.
3. **Nol Data Pasar Palsu & Nol Silent Exception:**
   - Semua data live berasal dari sumber nyata (Hyperliquid public `/info` & `wss://api.hyperliquid.xyz/ws`, Etherscan V2 opsional via `.env`). Bila layanan opsional tidak dikonfigurasi, sistem terdegradasi eksplisit (`disabled_no_api_key`) — tidak pernah memalsukan nilai `0`.
   - Nol bare `except:` atau `except ...: pass`. Semua model Pydantic v2 wajib `ConfigDict(allow_inf_nan=False)`.
4. **Kejujuran Kuantitatif & Anti-Overfitting:**
   - Hasil backtest Out-of-Sample (OOS) yang negatif dilaporkan apa adanya, tidak dipoles, dan tidak pernah dipakai untuk men-tuning parameter strategi.
   - Strategi tidak pernah dipromosikan ke eksekusi otomatis selama belum lulus **6/6 Graduation Gate** secara objektif.
5. **Isolasi Repo & Lingkungan:**
   - Direktori upstream `FinceptTerminal/` bersifat **100% read-only** (nol modifikasi, nol kompilasi C++20/Qt6).
   - Seluruh kode backend/engine Python memakai virtual environment terisolasi `.venv` (Python 3.14+).
   - Tidak menyalin kode inti dari proyek open-source lain; seluruh logika inti ditulis bersih dan modular agar mudah diaudit.

---

## 2. Peta Status Keseluruhan (Ringkasan Fase 0 – Fase 9)

| Fase | Fokus Utama | Status Saat Ini |
| :--- | :--- | :--- |
| **Fase 0** | Fondasi Workspace, `.venv`, Audit `FinceptTerminal/` Read-Only | **SELESAI** |
| **Fase 1** | Data Layer Hyperliquid/Whales, AI Desk 2-Tahap, RiskGate, PaperTrader SQLite, CLI | **SELESAI** |
| **Fase 2** | WebSocket Live Feed, Historical Pagination, Funding Accrual, Correlation Cap, Zero-Lookahead Backtester | **SELESAI** |
| **Fase 2B & 3** | Regime Filter (`ADX`/`ER`), Trailing Stop Non-Lookahead, 1-Click Paper Copilot, Bridge `finagent_core` & MCP | **SELESAI** |
| **Fase 4** | Graduation Gate & Audit Kesiapan Strategi (`45d`/`90d`) | **SELESAI** *(Gate 2/6 — tetap Paper Only)* |
| **Fase 5A** | Riset & Benchmark Jujur 180+ Hari (`1h+4h`) Rezim `ranging` + Multi-Fold Walk-Forward | **SELESAI** *(verifikasi final lulus: overflow guard Sharpe/Sortino di backtester.py, seluruh pytest offline 84 + test_walk_forward_ranging 9/9 + live smoke 3/3 + e2e R1/R3 40/48; R2 gagal karena `snapshot_store.py` belum ada = milik Fase 5B, di luar cakupan 5A) |
| **Fase 5B** | Persistent Snapshot Store (Whale + L2 + Ticks) via `--watch --ws` & Backtest Replay | **SELESAI** (`custom/data/snapshot_store.py` WAL + 6 tabel PostgreSQL-ready, point-in-time nol-lookahead; `cli.py` `--snapshot-db`/`--no-record-snapshots`/`--max-cycles`/`--max-seconds` + perekaman otomatis, shutdown bersih SIGTERM; `backtester.py` opsi `snapshot_store` replay; `pytest` non-live 146 + live 3/3 lulus) |
| **Fase 5C** | Riset Hipotesis Strategi Rezim `ranging` (First-Principles, Uji OOS Baru, Anti-Overfit) | **SELESAI** (`custom/research/fase5c_ranging_research.py` + `range_mean_reversion` di `ai_desk.py`, tes offline lulus; OOS tetap dievaluasi jujur lewat Graduation Gate) |
| **Fase 6** | Fondasi Data Multi-Tenant & Migrasi Repository (SQLite Dev → PostgreSQL Produksi) | **SELESAI** (`custom/storage/` SQLAlchemy 2.0 async, Alembic `fb01`, AES-256-GCM envelope encryption, isolasi multi-tenant terverifikasi) |
| **Fase 7** | Backend Web API (FastAPI), Auth Multi-User, Enkripsi BYOK & Shared Ingestion Worker + Redis Fan-Out | **SELESAI** (`custom/api/main.py` tanpa data dummy, refresh token hashed & single-use rotation, Redis WS fan-out, real Copilot + Close Position + multi-user safe BYOK, `custom/workers/market_ingestor.py` non-blocking + CLI entrypoint) |
| **Fase 8** | Frontend Public Web App (`web/` — Next.js TypeScript Terminal UI) | **SELESAI** (`web/` Next.js 16 + TS + Lightweight Charts tanpa harga/posisi dummy, Graduation Gate per-kriteria nyata, BYOK vault + close position + CSV export; `typecheck` & `build` lulus) |
| **Fase 9** | Hardening Produksi, Observability, CI/CD, Deployment Cloud & Governance | **SELESAI (READY FOR STAGING)** (`docker-compose.yml`, `docker-compose.prod.yml`, `Dockerfile.*`, `.github/workflows/ci.yml` dengan AST & paper-only audit, `custom/logging.py`; perlu PostgreSQL/Redis & secret produksi saat deploy live) |

---

## 3. Arsitektur Target: Public Multi-User Web App

Untuk skala **website publik multi-user**, arsitektur tidak boleh membiarkan tiap request browser memanggil API Hyperliquid secara langsung (pasti kena HTTP 429 dan lambat). Arsitektur target memisahkan **Shared Market Data Plane** (1 sumber penarik data untuk semua pengguna) dari **Private User Portfolio Plane** (terisolasi ketat per `user_id`).

```text
                       +-------------------------------------------+
                       |  UPSTREAM PUBLIC DATA (READ-ONLY)         |
                       |  - Hyperliquid REST /info & WS            |
                       |  - Etherscan V2 (System / Optional Key)   |
                       +---------------------+---------------------+
                                             | (1 Shared Connection — Anti-429)
                                             v
                       +-------------------------------------------+
                       |  SHARED MARKET INGESTION WORKER (Python)  |
                       |  custom/data/{hyperliquid,ws_feed,whales} |
                       |  - Normalisasi Pydantic (no NaN/Inf)      |
                       |  - Deteksi Whale Delta & Regime           |
                       +----------+--------------------+-----------+
                                  | Write              | Publish Live Events
                                  v                    v
      +------------------------------------+    +--------------------------+
      |  POSTGRESQL (+ Timescale/Index)    |    |  REDIS                   |
      |  [Shared Tables]                   |    |  - Pub/Sub Live Ticks    |
      |   - market_snapshots               |    |  - Rate Limit Counters   |
      |   - orderbook_l2_snapshots         |    |  - Short TTL Cache       |
      |   - whale_position_snapshots       |    |  - Job Queue (Backtest)  |
      |   - whale_delta_events             |    +------------+-------------+
      |  [Private Multi-Tenant Tables]     |                 |
      |   - users / oauth / sessions       |                 |
      |   - user_byok_keys (AES-256-GCM)   |                 |
      |   - portfolios (per user_id)       |                 |
      |   - paper_positions / closed_trades|                 |
      |   - funding_payments               |                 |
      |   - copilot_tickets / debate_runs  |                 |
      +------------------+-----------------+                 |
                         |                                   |
                         +-----------------+-----------------+
                                           v
                       +-------------------------------------------+
                       |  FASTAPI BACKEND API (custom/api/)        |
                       |  - Auth (JWT / HttpOnly Session, RBAC)    |
                       |  - REST API + WebSocket Fan-Out (/ws)     |
                       |  - Server-Side AI Desk + RiskGate         |
                       |  - Server-Side PaperTrader & Copilot      |
                       |  - PAPER_TRADING_ONLY=True (Hard Lock)    |
                       +---------------------+---------------------+
                                             | HTTPS / WSS
                                             v
                       +-------------------------------------------+
                       |  PUBLIC WEB APP FRONTEND (web/)           |
                       |  Next.js (App Router, TS) + Tailwind      |
                       |  + TradingView Lightweight Charts         |
                       |  - Live Terminal & Orderbook L2           |
                       |  - Whale Radar (DIR vs MM vs Bagholder)   |
                       |  - AI Debate Arena + 1-Click Paper Ticket |
                       |  - Paper Portfolio & Backtest/Gate Lab    |
                       +-------------------------------------------+
```

> **Catatan Modularitas:** Seluruh core engine di `custom/data/` dan `custom/engine/` tetap menjadi *single source of truth*. Baik CLI (`custom/cli.py`), MCP Server (`custom/integration/mcp_server.py`), maupun FastAPI Web Backend (`custom/api/`) memanggil engine yang sama tanpa duplikasi logika.

---

## 4. Detail Rencana per Fase (Awal Hingga Akhir)

### Fase 0 — Fondasi Workspace & Riset Upstream `[SELESAI]`
- Menyiapkan workspace `/home/jarvis/fincept-futures` dengan `FinceptTerminal/` sebagai referensi read-only.
- Membuat virtual environment `.venv` terisolasi (`custom/requirements.txt`) dan `.env.example` tanpa *secret*.
- Mengaudit kompatibilitas skema JSON agen `finagent_core` dan protokol `fincept_mcp`.

---

### Fase 1 — MVP Core Engine, Whale Tracker, AI Desk, RiskGate & CLI `[SELESAI]`
- **Data & Skema (`custom/data/schemas.py`, `hyperliquid.py`, `whales.py`, `collector.py`):**
  - Parser live Hyperliquid `/info` (`metaAndAssetCtxs`, `l2Book`, `candleSnapshot`) dengan indikator pure-Python (`EMA-20/50`, Wilder `ATR-14`, swing high/low).
  - Pemantauan 6 vault mainnet terklasifikasi berdasarkan peran (`directional_whale`, `market_maker_vault`, `allocator_vault`) serta deteksi posisi *underwater/bagholder* agar sinyal whale tidak terdistorsi oleh posisi nyangkut.
  - Etherscan V2 opsional (`txlist` ETH + `tokentx` kanonik `USDT`/`USDC` dengan pemblokiran token spoof).
- **AI Trading Desk (`custom/engine/ai_desk.py`, `custom/configs/*.json`):**
  - Pipeline 2 tahap: *Crypto Futures Analyst* → *Contrarian Bear Risk Skeptic* (`PROCEED` / `CAUTION` / `VETO`).
  - Mendukung BYOK (`gemini` via header `x-goog-api-key` + redaksi secret, `openai`, `deepseek`, `ollama`) serta mode `deterministic_fallback`.
- **Hardcoded Risk Engine (`custom/engine/risk_gate.py`) & Paper Trader (`custom/engine/paper_trader.py`):**
  - Aturan risiko deterministik 100% Python + simulator *isolated margin* berbasis SQLite WAL dengan *adverse slippage*, *taker fee*, dan *wick-aware MTM*.
- **Terminal Dashboard (`custom/cli.py`) & Dokumentasi (`custom/GUIDE.md`):**
  - Tampilan responsif (80-kolom & wide) tanpa truncation `$…`.

---

### Fase 2 — WebSocket Feed, Historical Loader & Zero-Lookahead Backtester `[SELESAI]`
- **Live WebSocket (`custom/data/ws_feed.py`):** koneksi `wss://api.hyperliquid.xyz/ws` (`allMids`, `l2Book`, opsional `trades`) + `TickTracker` rentang harga intra-interval `(low, high)` thread-safe.
- **Historical Pagination (`custom/data/historical.py`):** penarikan candle multi-timeframe (`15m`/`1h`/`4h` + 60 bar warmup `4h`) dan `fundingHistory` melewati batas 500 entri per halaman dengan retry/backoff HTTP 429.
- **Upgrade Risk & Paper Engine:** akrual funding per jam UTC yang idempoten, *correlation/beta cluster cap* (`BTC`/`ETH`/`SOL` maks 2 posisi searah & maks 2% risiko gabungan), dan *fee/slippage cash buffer guard*.
- **Walk-Forward Backtester (`custom/engine/backtester.py`):** jaminan **strict zero-lookahead** (dibuktikan identik bit-per-bit saat candle/funding masa depan dimutasi), pembanding Buy & Hold, dan peringatan `LOW_SAMPLE_SIZE`.

---

### Fase 2B & 3 — Regime Filter, 1-Click Paper Copilot & Integrasi Fincept `[SELESAI]`
- **Deteksi Rezim Pasar (`custom/data/hyperliquid.py`, `custom/engine/ai_desk.py`):**
  - Penambahan Wilder `ADX-14` (`+DI`/`-DI`), Kaufman `Efficiency Ratio (ER-20)`, `ATR expansion ratio`, dan klasifikasi `trending` / `ranging` / `volatile_chop`.
  - Profil `regime_filtered` (menuntut keselarasan `4h` + `1h`, kondisi trending, anti-chasing `<= 3x ATR` dari EMA-20, SL `2.2x ATR`, TP min `2.8R`) dibanding profil lama `baseline_legacy`.
- **Pengaman Eksekusi:** post-stop cooldown 6 jam, circuit breaker kerugian beruntun (opsional), dan trailing stop non-lookahead (`breakeven+15bps` di `>= 1.5R`, trail di `>= 2.0R`).
- **1-Click Paper Copilot (`custom/engine/copilot.py`):**
  - Siklus `prepare_ticket` → `confirm_ticket` dengan token SHA-256 8 karakter, kedaluwarsa 5 menit, batas *price drift* `30 bps`, cek ulang `RiskGate` saat konfirmasi, dan `PermissionError("LIVE_EXECUTION_BLOCKED")` bila target selain `paper`.
- **Bridge Integrasi (`custom/integration/finagent_bridge.py`, `mcp_server.py`):**
  - Adapter `--stdin --stream` kompatibel `finagent_core` dan server MCP stdio `2024-11-05` dengan 5 tool.

---

### Fase 4 — Graduation Gate & Audit Kesiapan Awal `[SELESAI — TETAP PAPER ONLY]`
- Implementasi `evaluate_graduation_gate()` (6 syarat objektif: expectancy OOS positif, Profit Factor `>= 1.15`, sampel OOS `>= 15` trade, MaxDD OOS `<= 12%`, performa/proteksi terhadap B&H, dan kill-switch paper bersih).
- Benchmark nyata `45d` & `90d` (`BTC, ETH, SOL`): `regime_filtered` memangkas fee ~70% dan drawdown >50% dibanding `baseline_legacy`, namun **hanya lulus 2/6 kriteria** di OOS (expectancy & PF masih negatif).
- **Keputusan jujur:** sistem dikunci tetap di mode Paper / 1-Click Copilot.

---

### Fase 5A — Riset & Benchmark Jujur 180+ Hari (`1h+4h`) Rezim `ranging` `[SELESAI]`

**Yang sudah terbangun di workspace:**
- Modul riset: `custom/research/walk_forward_ranging.py`
- Laporan aktual: `custom/reports/walk_forward_ranging_180d_report.md` & `custom/reports/walk_forward_ranging_180d.json`
- Tes baru: `custom/tests/test_walk_forward_ranging.py` serta draf E2E di `custom/tests/e2e/` (`tier1`–`tier4`)

**Temuan jujur sementara dari 202,71 hari nyata (`4.865` bar `1h` tanpa gap, `BTC/ETH/SOL`, tanpa `15m` agar bebas kontaminasi antar-split):**
- `57,27%` waktu pasar berada di rezim `ranging` (`26,67%` `trending`, `16,05%` `volatile_chop`).
- Di OOS 40%: `regime_filtered` mencatat **`-5,08%`** (52 trade, PF `0,87`, MaxDD `14,02%`, 0 trade di `ranging`) vs `baseline_legacy` **`-19,91%`** (115 trade, PF `0,79`, MaxDD `24,09%`) vs Buy & Hold **`-44,79%`**.
- Di uji stabilitas 4-fold (anchored expanding & rolling): `regime_filtered` positif di `2/4` fold (mean `+0,36%`) vs `baseline_legacy` `0/4` fold (mean `-8,88%`).
- **Putusan jujur:** *edge* tetap belum terbukti positif di OOS; kerugian terbesar pada `regime_filtered` justru datang dari entry di `volatile_chop` dan `ETH`.

**Sisa pekerjaan untuk menuntaskan Fase 5A (seluruhnya sudah selesai & diverifikasi):**
1. *Numeric overflow guard* pada perhitungan Sharpe/Sortino di `custom/engine/backtester.py` — terpasang & diuji (`test_sharpe_sortino_and_split_metrics_overflow_and_degenerate_guards`).
2. Seluruh suite `pytest` non-live (termasuk `test_walk_forward_ranging.py` dan `custom/tests/e2e/`) hijau bersih: 146 lulus.
3. Audit statis: nol bare/silent `except`, semua model Pydantic `ConfigDict(allow_inf_nan=False)`, `FinceptTerminal/` 100% bersih, flag paper trading aktif `True`.

---

### Fase 5B — Persistent Snapshot Store (Whale + Orderbook L2 + Ticks) & Replay Backtester `[SELESAI]`

Fase ini punya **dua tujuan sekaligus**: (a) memungkinkan backtest historis sinyal Whale & L2 di masa depan, dan (b) menjadi skema *read-store* resmi untuk Web App.

**Deliverables:**
1. **Abstraksi Penyimpanan (`custom/data/snapshot_store.py`):**
   - Interface bersih `SnapshotStore` (implementasi awal `SQLiteSnapshotStore` mode WAL; dirancang dengan tipe kolom & indeks yang langsung bisa dipetakan ke PostgreSQL pada Fase 6).
   - Tabel terstruktur:
     - `snapshot_runs` (`run_id`, `recorded_at_utc`, `symbols_json`, `source_mode`, `ws_enabled`, `errors_json`)
     - `market_l2_snapshots` (`run_id`, `symbol`, `recorded_at_utc`, `mark_price`, `index_price`, `funding_rate_hourly`, `open_interest_usd`, `volume_24h_usd`, `best_bid`, `best_ask`, `spread_bps`, `imbalance_ratio`, `bid_depth_usd`, `ask_depth_usd`, `regime_1h`, `adx_1h`, `er_1h`, `raw_json`) — index `(symbol, recorded_at_utc)`
     - `whale_wallet_snapshots` (`run_id`, `recorded_at_utc`, `address`, `label`, `wallet_type`, `account_value_usd`, `total_notional_usd`, `fetch_error`, `positions_json`) — index `(address, recorded_at_utc)`
     - `whale_symbol_summaries` (`run_id`, `symbol`, `recorded_at_utc`, `net_notional_usd`, `healthy_net_notional_usd`, `directional_healthy_net_notional_usd`, `market_maker_net_notional_usd`, `underwater_long_pct`, `underwater_short_pct`, `bagholder_warning`, `signal_quality`) — index `(symbol, recorded_at_utc)`
     - `whale_delta_events` (`run_id`, `recorded_at_utc`, `address`, `label`, `wallet_type`, `symbol`, `event_type`, `side`, `delta_notional_usd`, `new_notional_usd`) — index `(symbol, recorded_at_utc)`
     - `exchange_flow_snapshots` (`run_id`, `recorded_at_utc`, `status`, `net_inflow_eth`, `net_inflow_usd_stablecoins`, `raw_json`)
   - Kebijakan retensi / compaction opsional agar ukuran DB terkendali.
2. **Integrasi CLI `--watch --ws` (`custom/cli.py`):**
   - Merekam snapshot whale & L2 secara otomatis ke SQLite (default `custom/market_snapshots.db`, dapat dikonfigurasi via `--snapshot-db` / `--no-record-snapshots`), termasuk opsi `--max-cycles` untuk *smoke-run* terkendali yang keluar bersih tanpa meninggalkan proses background.
3. **Point-in-Time Replay di Backtester (`custom/engine/backtester.py`):**
   - Mendukung opsional `snapshot_store` saat backtest: untuk tiap bar `t_i`, mengambil snapshot L2 & whale terakhir dengan `recorded_at_utc <= bar_close_utc` (strict zero-lookahead, dengan batas *staleness* maksimum agar snapshot basi tidak dipakai).
4. **Verifikasi:**
   - Unit test offline (write/read, query point-in-time zero-lookahead, validasi anti-`NaN/Inf`, error handling tanpa bare `except`).
   - Satu *smoke-run* live `--watch --ws --max-cycles 2` yang merekam snapshot nyata dan berhenti bersih.

---

### Fase 5C — Riset Hipotesis Strategi Rezim `ranging` (Opsional Sebelum/Paralel Web App) `[BELUM]`
- **Prinsip disiplin:** Dilarang men-tuning parameter `regime_filtered` di atas OOS yang sudah dilihat.
- Rancang profil strategi baru terpisah (mis. `range_mean_reversion` atau `hybrid_regime_v2`) dari prinsip pertama:
  - Hanya aktif pada rezim `ranging` (`adx_14 < 18` & `er_20 < 0.20`) dengan konfirmasi struktur range (Bollinger/Donchian/VWAP deviation + batas *volatility expansion*) serta filter anti-`volatile_chop`.
  - Setelah data Fase 5B terkumpul (min. beberapa minggu rekaman L2 + whale), uji apakah sinyal `directional_healthy_net_notional_usd` + `imbalance_ratio` memberi tambahan *edge* nyata di OOS.
- Uji pada jendela walk-forward baru dan nilai ulang lewat `evaluate_graduation_gate()`.

---

### Fase 6 — Fondasi Data Multi-Tenant & Migrasi ke PostgreSQL `[BELUM]`

Karena target akhirnya adalah **Public Multi-User Web App**, SQLite hanya dipakai untuk CLI/dev lokal. Fase 6 menyiapkan lapisan data multi-tenant yang aman dan skalabel.

**Deliverables (`custom/storage/`):**
1. **Abstraksi Repository Layer:**
   - Pisahkan akses DB dari logika bisnis `PaperTrader`, `CopilotManager`, dan `SnapshotStore` ke antarmuka repository (`PortfolioRepository`, `CopilotRepository`, `DebateRepository`, `UserRepository`, `SnapshotRepository`).
   - Mendukung dua backend: SQLite (untuk unit test cepat & CLI lokal) dan **PostgreSQL (`asyncpg` / SQLAlchemy 2.0 + Alembic migrations)** untuk Web App.
2. **Skema Multi-Tenant PostgreSQL:**
   - **Shared Market Plane (read-only bagi user, ditulis hanya oleh Ingestion Worker):** tabel-tabel snapshot dari Fase 5B (siap partisi bulanan / TimescaleDB hypertable).
   - **Private User Plane (wajib punya `user_id` + foreign key + index + PostgreSQL Row-Level Security / RLS):**
     - `users` (`id`, `email`, `password_hash` Argon2id, `role`, `status`, `created_at`)
     - `oauth_identities` / `refresh_sessions` (rotasi refresh token + revokasi)
     - `user_llm_credentials` (`user_id`, `provider`, `encrypted_key_ciphertext`, `encrypted_dek`, `key_hint_last4`, `created_at`, `revoked_at`) — **envelope encryption (AES-256-GCM + master KEK di env/KMS)**, nol plaintext di database maupun log.
     - `paper_accounts` (`id`, `user_id`, `name`, `initial_equity`, `cash_balance`, `peak_equity`, `risk_config_json`, `kill_switch_active`, `created_at`)
     - `paper_positions`, `closed_trades`, `funding_payments`, `copilot_tickets`, `debate_runs` (semua terikat ke `account_id` + `user_id`)
     - `audit_logs` (mencatat setiap login, ubah risk config, prepare/confirm/cancel tiket, reset akun).
3. **Invarian Multi-Tenant Wajib:**
   - Setiap query user wajib terfilter oleh `user_id` terautentikasi dari session/JWT (anti-IDOR).
   - User hanya boleh mengubah `RiskConfig` dalam koridor aman server (mis. `max_risk_per_trade_pct <= 0.02`, `max_leverage <= 10.0`, `min_risk_reward >= 2.0`, tidak bisa mematikan SL wajib atau kill-switch).

---

### Fase 7 — Backend Web API, Auth & Shared Real-Time Streaming (`custom/api/`) `[BELUM]`

**Stack Backend:** Python 3.14 + **FastAPI** + **Uvicorn** + **Pydantic v2** + **PostgreSQL** + **Redis** + **ARQ/Celery** (untuk job backtest berat).

**Komponen Utama:**
1. **Shared Market Ingestion Service (`custom/workers/market_ingestor.py`):**
   - Menjalankan **1** koneksi `HyperliquidWebSocketFeed` + loop periodik REST/Whale/Etherscan untuk simbol yang didukung (`BTC`, `ETH`, `SOL`, dapat diperluas via daftar terkelola).
   - Menulis snapshot periodik ke PostgreSQL dan mem-broadcast tick/L2/whale delta ke **Redis Pub/Sub**.
   - Menyediakan *health heartbeat* (`ingestor_last_tick_utc`, `ws_connected`, `rate_limit_429_count`).
2. **Backend API Server (`custom/api/`):**
   - **Auth & User Management:**
     - `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/auth/me`
     - Cookie `HttpOnly; Secure; SameSite=Lax`, proteksi CSRF, proteksi brute-force login, opsi OAuth (Google/GitHub).
   - **Shared Market & Whale Radar (baca dari PostgreSQL/Redis — 0 hit langsung ke Hyperliquid per user):**
     - `GET /api/v1/markets/latest`
     - `GET /api/v1/markets/{symbol}/history?interval=1h&limit=500`
     - `GET /api/v1/markets/{symbol}/orderbook-history`
     - `GET /api/v1/whales/latest` & `GET /api/v1/whales/deltas`
     - `WS /api/v1/ws/live` (fan-out dari Redis Pub/Sub ke browser, dengan heartbeat & backpressure drop-oldest).
   - **AI Trading Desk (per user, rate-limited):**
     - `POST /api/v1/desk/debate` — menjalankan `AITradingDesk` (mode `deterministic` gratis atau BYOK LLM milik user) + langsung melewati `RiskGate` milik akun user, menyimpan log ke `debate_runs`.
     - `GET /api/v1/desk/history`
   - **Paper Portfolio & 1-Click Paper Copilot (terisolasi per user):**
     - `GET /api/v1/portfolio` (ekuitas, margin terpakai, unrealized PnL, posisi terbuka, stats, kill-switch status)
     - `GET /api/v1/portfolio/trades` & `GET /api/v1/portfolio/funding`
     - `POST /api/v1/portfolio/reset` (reset simulasi paper ke modal awal)
     - `POST /api/v1/copilot/prepare` → menerbitkan tiket `PENDING` (token + TTL 5m)
     - `POST /api/v1/copilot/confirm` → validasi token, TTL, drift harga `<= 30 bps`, cek ulang `RiskGate`, lalu eksekusi di `PaperTrader` milik user (target selain `paper` ditolak keras `403 LIVE_EXECUTION_BLOCKED`)
     - `POST /api/v1/copilot/cancel` & `POST /api/v1/portfolio/positions/{id}/close`
   - **Backtest & Research Lab (async job queue agar tidak memblokir API):**
     - `GET /api/v1/research/reports` (menyajikan laporan benchmark 180+ hari & Graduation Gate)
     - `POST /api/v1/backtests` (mengantrekan job walk-forward di worker, rate-limited per user) & `GET /api/v1/backtests/{job_id}`
   - **User Settings & BYOK Vault:**
     - `GET/PUT /api/v1/settings/risk` (dibatasi koridor aman server)
     - `POST/DELETE /api/v1/settings/byok` (test & simpan key terenkripsi; key asli tidak pernah dikirim balik ke frontend).
3. **Keamanan & Anti-Abuse Publik:**
   - Rate limiting berbasis Redis per IP dan per `user_id`.
   - Strict CORS allowlist, security headers (`CSP`, `HSTS`, `X-Content-Type-Options`), validasi ukuran payload, dan timeout panggilan LLM BYOK yang terisolasi.

---

### Fase 8 — Frontend Public Web App (`web/`) `[BELUM]`

**Stack Frontend:** **Next.js (App Router + TypeScript)** + **Tailwind CSS** + **TradingView Lightweight Charts** + **TanStack Query** + **Zod** (sinkronisasi tipe dari OpenAPI FastAPI).

**Struktur Halaman & Fitur UI:**
1. **Landing & Auth (`/`, `/login`, `/register`):**
   - Penjelasan jujur tentang Asteria (*Paper Trading & Derivatives Research Terminal*, bukan bot janji profit), login/register, dan onboarding akun paper `$10,000` otomatis.
2. **Terminal Utama (`/terminal`):**
   - Header global: status koneksi live WS, badge permanen `PAPER ONLY`, ekuitas user, daily drawdown meter, indikator Kill-Switch.
   - Chart interaktif `15m`/`1h`/`4h` (EMA-20/50, ATR, badge rezim `TRENDING` / `RANGING` / `VOLATILE_CHOP`, penanda level SL/TP posisi terbuka).
   - Panel L2 Orderbook Imbalance, spread bps, funding rate annualized, dan Open Interest.
3. **Whale & On-Chain Radar (`/whales`):**
   - Tabel vault/whale berlabel peran (`DIR`, `MM`, `ALLOC`), indikator tegas posisi sehat (*in-profit*) vs *underwater bagholder* (agar user tidak terkecoh posisi nyangkut).
   - Timeline *Whale Delta Events* real-time + panel Etherscan ETH/Stablecoin exchange flows (menampilkan status jujur bila tidak aktif).
4. **AI Desk & 1-Click Paper Copilot (`/desk` atau panel samping `/terminal`):**
   - Tombol jalankan analisa (Deterministic Gratis / BYOK milik user).
   - Kartu debat transparan: **Stage 1 Analyst** → **Stage 2 Bear Skeptic** (`PROCEED`/`CAUTION`/`VETO`) → **Stage 3 Hardcoded RiskGate** (checklist 12 aturan dengan alasan lolos/tolak).
   - Modal **1-Click Paper Ticket**: hitung mundur TTL 5 menit, indikator *price drift* live terhadap batas `30 bps`, preview ukuran posisi, risiko dolar & %, estimasi harga likuidasi, tombol *Confirm Paper Trade* / *Cancel*.
5. **Paper Portfolio & Journal (`/portfolio`):**
   - Equity curve interaktif, daftar posisi terbuka (unrealized PnL, funding accrued, trailing stop level, tombol close manual), riwayat closed trades dengan filter rezim & ekspor CSV/JSON.
6. **Research & Graduation Gate Lab (`/research`):**
   - Visualisasi benchmark walk-forward 180+ hari (`regime_filtered` vs `baseline_legacy` vs Buy & Hold), grafik breakdown `ranging` vs `trending` vs `volatile_chop`, multi-fold stability chart, dan papan status 6 kriteria **Graduation Gate** secara jujur.
7. **Pengaturan Akun (`/settings`):**
   - Manajemen API key BYOK (Gemini/OpenAI/DeepSeek) dengan status terenkripsi & tombol *revoke*, pengaturan parameter `RiskConfig` di dalam batas aman, serta reset portofolio paper.

---

### Fase 9 — Hardening Produksi, Observability & Deployment Cloud `[BELUM]`

1. **Infrastruktur & Deployment:**
   - `docker-compose.yml` untuk pengembangan lokal full-stack (PostgreSQL, Redis, Market Ingestor, FastAPI API, Backtest Worker, Next.js Web).
   - Deployment produksi terpisah: Frontend (Vercel / Cloudflare / Docker behind Nginx/Caddy TLS), Backend + Worker (VPS/Cloud Run/Fly.io/Kubernetes), Managed PostgreSQL + Automated Daily Backups, Managed Redis.
2. **Observability & Reliabilitas:**
   - Structured JSON logging (dengan scrubber anti-secret), endpoint `/healthz` & `/readyz`, metrik Prometheus/Grafana atau OpenTelemetry (WS uptime, lag ingestor, HTTP 429 upstream, error rate API, latency debat LLM, jumlah klien WS aktif).
   - Alerting otomatis jika Market Ingestor berhenti >60 detik atau error rate melonjak.
3. **Quality Gates & CI/CD (GitHub Actions):**
   - Backend: `pytest` offline unit tests + PostgreSQL multi-tenant isolation tests (verifikasi user A tidak bisa mengakses/mengubah data user B) + static AST audit (zero bare `except`, zero `allow_inf_nan=True`, `PAPER_TRADING_ONLY=True`).
   - Frontend: TypeScript strict check, ESLint, Playwright E2E test alur utama (register → terminal → debate → prepare/confirm paper ticket → close position).
   - Guard repo: `FinceptTerminal/` harus selalu bersih tanpa modifikasi.
4. **Kebijakan Tata Kelola Pasca-Launch (Keamanan & Legal):**
   - Disclaimer risiko yang jelas di UI dan Terms of Service bahwa Asteria adalah alat riset & simulasi *paper trading*, bukan nasihat keuangan.
   - `LIVE_EXECUTION_HARD_DISABLED = True` tetap aktif secara permanen di produk publik; pembukaan fitur eksekusi non-paper (jika suatu saat dipertimbangkan) memerlukan proyek terpisah dengan syarat minimum lulus 6/6 Graduation Gate OOS multi-rezim, audit keamanan eksternal, arsitektur *non-custodial*, dan tinjauan kepatuhan hukum.

---

## 5. Urutan Eksekusi Terdekat (Actionable Next Steps)

Agar tidak lompat-lompat dan setiap lapisan solid sebelum lapisan berikutnya dibangun, urutan eksekusi yang disarankan mulai sekarang adalah:

1. **Tuntaskan Fase 5A (Verifikasi R1):** audit *overflow guard* Sharpe/Sortino di `custom/engine/backtester.py`, jalankan & pastikan seluruh `pytest` (`custom/tests/` termasuk `test_walk_forward_ranging.py` dan `e2e`) hijau bersih.
2. **Bangun Fase 5B (Snapshot Store SQLite + `--watch --ws`):** buat `custom/data/snapshot_store.py` dengan skema yang *PostgreSQL-ready*, hubungkan ke `custom/cli.py --watch --ws`, tambahkan replay point-in-time di `backtester.py`, verifikasi via unit test offline + 1 *smoke-run* live singkat.
3. **Masuk Fase 6 (Repository Layer & Skema Multi-Tenant PostgreSQL):** ekstrak abstraksi penyimpanan untuk `PaperTrader`, `CopilotManager`, `SnapshotStore`, dan `Users/BYOK` + migrasi Alembic + tes isolasi multi-user.
4. **Masuk Fase 7 (FastAPI Backend + Shared Market Ingestor + Auth):** bangun `custom/api/` dan `custom/workers/market_ingestor.py` lengkap dengan Redis Pub/Sub fan-out, enkripsi BYOK, dan OpenAPI schema.
5. **Masuk Fase 8 (Next.js Web App `web/`):** bangun UI terminal interaktif yang terhubung penuh ke API & WebSocket backend.
6. **Masuk Fase 9 (Docker, CI/CD, Observability & Deploy):** siapkan deployment produksi, backup DB, dan pengujian beban/keamanan multi-user sebelum dibuka ke publik.
