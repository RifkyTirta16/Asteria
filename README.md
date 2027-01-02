# Asteria

Terminal riset **crypto perpetuals** untuk memantau pasar Hyperliquid, membaca aktivitas whale, membandingkan strategi, dan berlatih mengelola posisi dengan saldo simulasi.

**Paper trading saja.** Jalur eksekusi Asteria tidak mengirim order ke exchange. Risiko diperiksa oleh [RiskGate](custom/engine/risk_gate.py) di Python. Mode deterministik dapat dipakai tanpa kunci AI.

[Mulai lokal](#mulai-lokal) · [Peta kode](#peta-kode) · [Pengujian](#pengujian) · [Deployment](DEPLOY.md) · [Panduan CLI](custom/GUIDE.md)

[Roadmap](ROADMAP.md) · [Arsitektur](docs/ARCHITECTURE.md) · [Tugas Gemini dan Codex](docs/DEVELOPMENT_TASKS.md) · [Panduan tes](docs/TESTING.md)

[Simulasi M12 selama 24 jam](docs/M12_LIVE_PAPER.md) membandingkan dua portofolio BTC virtual di [Mission Control](https://asteria-psi-nine.vercel.app/mission-control#live-paper), dengan dan tanpa filter Gemini. [Panduan penjadwalan](DEPLOY.md#m12-di-mission-control) menjelaskan persiapan server.

## Mulai lokal

Dari root repo, gunakan Python 3.14 dan Node.js 24. Contoh perintah memakai shell Linux atau macOS.

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r custom/requirements.txt
npm ci --prefix web
.venv/bin/python -m custom.scripts.local
```

Buka [Terminal](http://127.0.0.1:3000/terminal). Launcher menyalakan FastAPI, pengumpul data pasar, worker otomasi dan Next.js. Tekan `Ctrl+C` untuk menghentikan keempatnya. Kalau port sedang dipakai, hentikan salinan lama atau gunakan port dan database berbeda seperti pada [tes browser](#tes-browser).

| Coba di web | Yang bisa diperiksa |
| --- | --- |
| [Dashboard](http://127.0.0.1:3000/dashboard) | Harga, funding, open interest dan ringkasan akun |
| [Screener](http://127.0.0.1:3000/screener) dan [Terminal](http://127.0.0.1:3000/terminal) | Cari kontrak, ganti timeframe, lihat grafik tunggal atau empat grafik dan kedalaman pasar |
| [Whales](http://127.0.0.1:3000/whales) | Eksposur wallet dan perubahan posisi yang teramati |
| [Research](http://127.0.0.1:3000/research) | Laporan strategi, perbandingan buy-and-hold dan backtest pada periode terpisah |
| [Arena](http://127.0.0.1:3000/arena) | Bandingkan profil, verifikasi replay, [studi rezim M6](docs/REGIME_STUDY.md), dan [replay interaktif per candle (M7)](docs/INTERACTIVE_REPLAY.md). |
| [Mission Control](http://127.0.0.1:3000/mission-control) | Mulai dengan observe, periksa heartbeat dan jurnal. [Panduan M6.5](docs/OPERATIONS_M65.md) menjelaskan alasan bot menunggu, batas AI dan pemulihan. |
| [AI Desk](http://127.0.0.1:3000/desk) | Tesis analis, keberatan skeptis, keputusan risiko dan riwayat |
| [Portfolio](http://127.0.0.1:3000/portfolio) dan [Alerts](http://127.0.0.1:3000/alerts) | Posisi paper, jurnal, watchlist dan notifikasi per akun |

Daftar lewat [Register](http://127.0.0.1:3000/register) untuk fitur akun. Gunakan host yang sama selama login agar cookie tetap tersedia. Data publik memerlukan internet. Setelah pertama kali menyala, beri waktu bagi worker untuk menyimpan snapshot pertama.

### Pemantauan seluler M8

`GET /api/v1/monitoring/status` membaca status paper milik sesi aktif. [Panduan M8](docs/M8_MONITORING.md) menjelaskan cara memasangkan chat pribadi, membaca laporan dan mencabut akses. Notifikasi bersifat opsional. Worker Telegram terpisah dari empat layanan lokal, sehingga instalasi biasa tetap berjalan tanpa token. Panel pemasangan tersedia di [Pengaturan](http://127.0.0.1:3000/settings#telegram). Gunakan satu poller per token, termasuk saat daemon Vercel aktif.

Setelah migrasi `fb07`, siapkan `ASTERIA_TELEGRAM_BOT_ID` dan kunci enkripsi yang sama untuk API serta worker. Berikan `ASTERIA_TELEGRAM_BOT_TOKEN` hanya pada proses worker khusus lalu jalankan dari root repo.

```sh
.venv/bin/python -m custom.workers.telegram_monitor
```

### Operasi M9 dan riset M10

Untuk menguji ketahanan secara lokal, ikuti [panduan M9](docs/OPERATIONS_M9.md) dengan `.venv/bin/python -m custom.scripts.local --supervise` dan monitor terpisah. [Observasi terbatas di Vercel](DEPLOY.md#observasi-m9-di-vercel) memerlukan satu perintah dari sesi akun khusus. Biarkan `ASTERIA_M9_OBSERVE_REQUEST` kosong dalam penggunaan biasa.

[Audit M10](docs/M10_FOUNDATION.md) menjelaskan cara menjalankan `custom.research.m10_dataset` dan `custom.research.m10_benchmark`. [Hasil v2](custom/reports/m10_audit_90d.md) memisahkan validasi dari uji akhir dan menunjukkan dampak biaya ganda. Halaman `/research` kini menampilkan arsip baca-saja **M10 v2**, **M10-H1 (4H)**, dan **diagnosis transaksi M10.5** bersama laporan walk-forward 180 hari dan simulasi milik sesi (`PAPER ONLY`, `NO_AUTO_PROMOTION`).

[M10.5](docs/M10_5_TRADE_DIAGNOSTICS.md) menyediakan CLI offline `custom.research.m10_diagnostics` untuk memeriksa kontribusi harga, slippage, biaya, funding dan batas margin per transaksi. [Rincian BTC, ETH dan SOL](custom/reports/m10_diagnostics_90d.md) berasal dari simulasi historis.

[Uji OpenCode lokal](docs/OPENCODE_TRIAL.md) menjalankan `python -m custom.research.opencode_trial` pada data historis BTC. Model di Ollama hanya boleh menahan atau menyetujui usulan yang telah lolos pemeriksaan risiko. Simulasi selesai setelah satu kali pemutaran data.

[M11](docs/M11_LOCAL_AI_LAB.md) menyediakan CLI offline `custom.research.m11_lab` untuk membandingkan veto terstruktur `qwen2.5-coder:3b`, `qwen3.5:4b`, dan `nemotron-3-nano:4b` terhadap kontrol tanpa AI pada 4 periode BTC 1 jam ([hasil](../custom/reports/m11_local_ai.md)).

[M11 dengan Gemini](docs/M11_GEMINI_PREVIEW.md) menguji 24 sinyal BTC di Preview terpisah. Pengujian memerlukan sesi pemilik BYOK. Siapkan paket dengan `python -m custom.scripts.package_m11_preview`.

**Radar Sinyal Aktif (`GET /api/v1/desk/signals`)** memindai koin utama secara deterministik (`$0`, `PAPER ONLY`, baca-saja) dan menampilkan keputusan `LONG / SHORT / HOLD`, `Entry`, `Stop Loss`, `Take Profit`, `R:R`, dan alasan singkat Bahasa Indonesia di `/desk` dan `/dashboard` (serta pintasan `DESK` dari `/screener`).

### Konfigurasi dan data

- Launcher membaca variabel proses, lalu `.env` dan `data/local.env` sebagai cadangan. Lihat [.env.example](.env.example) untuk nama variabel. Kunci lokal dibuat sekali jika berkas cadangan belum ada.
- **Jika sudah memiliki data BYOK, pertahankan `ASTERIA_MASTER_KEY` yang lama.** Cadangkan kunci secara aman dan terpisah dari database. Jangan kirim `.env`, `data/local.env` atau URL database berisi kredensial ke Git.
- Web lokal memakai `custom/asteria_storage.db` secara default. Ledger CLI menggunakan penyimpanan terpisah. `DATABASE_URL` dapat menunjuk ke PostgreSQL. Jalankan migrasi pada database tujuan sebelum menyalakan API dan worker dengan PostgreSQL.
- Sebelum upgrade SQLite lama, hentikan proses lain yang memakai database yang sama. Launcher memeriksa revisi dan membuat backup privat di `data/backups/` bila diperlukan. Siapkan ruang kosong setidaknya sebesar database. [Detail pemulihan](docs/OPERATIONS_M65.md#pemulihan-sqlite).
- Runner dapat dijalankan terpisah dengan `.venv/bin/python -m custom.workers.automation_runner` setelah migrasi. Akun baru berhenti secara default. AI memerlukan pilihan provider, BYOK aktif dan dua batas biaya positif. Periksa pengaturan dan anggaran AI di Mission Control.
- Redis opsional untuk satu proses lokal. Tanpa Redis, API membaca snapshot terbaru dari database ketika ada klien WebSocket. Worker mengevaluasi alert setelah siklus pengumpulan berhasil.
- Grafik memakai data historis melalui REST dan pembaruan WebSocket langsung dari Hyperliquid. Saat koneksi exchange putus, tab aktif memakai polling REST. Sejak migrasi `fb08`, riwayat backtest tersimpan per akun di database persisten. Gunakan [panduan pemulihan](docs/OPERATIONS_M9.md) untuk simulasi yang terputus.

### CLI

```sh
.venv/bin/python -m custom.cli --help
.venv/bin/python -m custom.cli --mode deterministic --symbols BTC,ETH,SOL
.venv/bin/python -m custom.cli --backtest --symbols BTC --days 7 --timeframes 1h,4h --json
```

Backtester mengevaluasi bar `1h`. Interval tambahan harus valid dan tidak boleh duplikat. Gunakan [panduan teknis](custom/GUIDE.md) untuk memeriksa aturan risiko, simulasi biaya, funding dan pemrosesan snapshot.

## Peta kode

```mermaid
flowchart LR
    HL[Hyperliquid] -->|Snapshot| W[Worker]
    W --> DB[(SQLite atau PostgreSQL)]
    W -. Pub/Sub opsional .-> R[Redis]
    R -.-> API[FastAPI]
    DB <--> API
    API <-->|REST dan WebSocket| UI[Next.js]
    HL -->|Candle dan L2| UI
    API --> Engine[Strategi dan RiskGate]
    CLI[CLI] --> Engine
```

| Area | Mulai membaca dari |
| --- | --- |
| Web | [Halaman](web/app), [komponen terminal](web/components/terminal), [klien API per domain](web/lib/api) |
| FastAPI | [Registrasi aplikasi](custom/api/main.py), [router](custom/api/routers), [layanan bersama](custom/api/services), [model permintaan](custom/api/schemas.py), [WebSocket dan lifecycle](custom/api/runtime.py) |
| Data pasar | [Konektor dan parser](custom/data), [worker](custom/workers), [penyimpanan](custom/storage/repos), [migrasi](custom/storage/migrations) |
| Analisis dan simulasi | [AI Desk](custom/engine/ai_desk.py), [aturan deterministik](custom/engine/deterministic.py), [RiskGate](custom/engine/risk_gate.py), [ledger paper](custom/engine/paper_trader.py) |
| Riset | [Arena](custom/engine/arena.py), [studi rezim](custom/research/regime_study.py), [backtester](custom/engine/backtester.py), [metrik](custom/engine/backtest_metrics.py), [walk-forward](custom/research), [laporan yang dipakai web](custom/reports) |
| CLI dan desktop | [CLI](custom/cli.py), [tampilan Rich](custom/console), [integrasi Fincept dan MCP](custom/integration) |

[FinceptTerminal](FinceptTerminal/) adalah salinan source upstream yang masih dilacak Git dan dipakai untuk kompatibilitas desktop. Batas integrasinya ada di [upstream.py](custom/integration/upstream.py). Web bisa dijalankan tanpa membangun Qt. Lihat [lisensi upstream](FinceptTerminal/LICENSE).

## Pengujian

Jalankan dari root repo dengan environment pengujian. Gunakan salinan lokal tanpa kredensial produksi. Tes integrasi offline membuka server loopback dan memerlukan direktori Git FinceptTerminal yang bersih.

```sh
.venv/bin/python -m ruff check custom
.venv/bin/python -m pytest custom/tests -m "not live" -q
npm run typecheck --prefix web
npm run lint --prefix web
npm run format:check --prefix web
npm run build --prefix web
```

Untuk memeriksa REST, WebSocket, data historis dan CLI terhadap pasar publik, jalankan perintah berikut dengan akses internet.

```sh
.venv/bin/python -m pytest custom/tests -m live -q
```

### Tes browser

Pasang Chromium sekali dengan `cd web && npx playwright install chromium` atau gunakan `CHROMIUM_PATH` untuk menunjuk Chromium lokal. Jalankan kedua terminal dari root repo. Port 3317 dan 8317 harus kosong.

```sh
# Terminal 1. Database sementara terpisah dari akun lokal.
DATABASE_URL="sqlite+aiosqlite:///$(mktemp -d)/test.db" REDIS_URL="" ASTERIA_WEB_PORT=3317 ASTERIA_API_PORT=8317 .venv/bin/python -m custom.scripts.local
```

```sh
# Terminal 2. Hanya aktifkan pendaftaran akun uji pada database sementara.
ASTERIA_TEST_URL=http://127.0.0.1:3317 ASTERIA_TEST_DB=temporary npm run test:e2e --prefix web -- --workers=1
```

[CI](.github/workflows/ci.yml) menjalankan tes backend offline, migrasi PostgreSQL, build dan tes Chromium dengan data uji. Tes browser lengkap di atas juga memeriksa sesi login, watchlist, aliran data pasar, fallback REST dan backtest.

## Jika ada masalah

| Gejala | Pemeriksaan pertama |
| --- | --- |
| Dashboard kosong | Buka [healthz](http://127.0.0.1:3000/healthz) dan [readyz](http://127.0.0.1:3000/readyz), lalu periksa log worker dan akses Hyperliquid |
| Harga ada tetapi akun kosong | Periksa sesi login dan pastikan CLI serta web tidak disangka memakai ledger yang sama |
| Grafik masuk mode polling | Periksa apakah browser dapat terhubung ke WebSocket publik dan API lokal |
| Akun hilang setelah deploy | Periksa `DATABASE_URL`. SQLite di penyimpanan sementara serverless tidak menjamin persistensi |

Untuk preview Vercel dan layanan dengan worker terpisah, ikuti [panduan deployment](DEPLOY.md).
