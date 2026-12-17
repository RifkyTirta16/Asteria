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

## Menjalankan Asteria Web di localhost

Dari root repo, siapkan Python 3.14, Node 24, dan dependensi sekali saja.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r custom/requirements.txt
npm ci --prefix web
```

Setelah itu jalankan `.venv/bin/python -m custom.scripts.local`. Buka
[Terminal](http://127.0.0.1:3000/terminal). Gunakan Ctrl+C untuk menghentikan
API, pengumpul data pasar, dan Next.js bersama-sama. Hentikan salinan lama
terlebih dahulu agar tidak ada dua pengumpul yang menulis ke database yang sama.

- Launcher ini khusus localhost. Port default web dan API adalah 3000 dan 8000.
  Gunakan `ASTERIA_WEB_PORT` dan `ASTERIA_API_PORT` untuk menggantinya.
- Tanpa konfigurasi tambahan, penyimpanan memakai `custom/asteria_storage.db`.
  Jika sudah memiliki kunci enkripsi, tetapkan `ASTERIA_MASTER_KEY` dan
  `API_JWT_SECRET` lama di lingkungan atau `.env` sebelum memulai.
  Kunci lokal baru dibuat sekali di `data/local.env` sebagai cadangan konfigurasi.
  Lindungi berkas ini agar kunci BYOK tetap bisa dibuka setelah restart.
- Redis opsional. Tanpa Redis, API memeriksa snapshot baru setiap 3 detik
  selama ada klien WebSocket. Jika aliran berhenti, terminal tetap meminta
  pembaruan HTTP berkala. Chart meminta OHLCV setiap 30 detik saat tab terlihat.
  Alert dievaluasi setelah setiap siklus pengumpulan data yang berhasil.
- Backtest web memakai candle tertutup 1h dan 4h serta histori funding.
  Status pekerjaan disimpan di memori satu proses API, hilang saat restart,
  dan terpisah dari laporan riset tersimpan. Seluruh alur tetap paper-only.

### Uji browser dengan database sementara

Gunakan dua terminal, dari root repo dan tanpa server lain pada port uji.
Pengujian ini memakai data pasar publik, mendaftarkan akun simulasi dan
memerlukan Chromium Playwright atau `CHROMIUM_PATH` yang menunjuk executable Chromium.

```sh
# Terminal 1
DATABASE_URL="sqlite+aiosqlite:///$(mktemp -d)/test.db" ASTERIA_WEB_PORT=3317 ASTERIA_API_PORT=8317 .venv/bin/python -m custom.scripts.local

# Terminal 2
ASTERIA_TEST_DB=temporary npm run test:e2e --prefix web -- --workers=1
```
