# M9 · Operasi 24 Jam & Uji Pemulihan

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Operasi Lokal M6.5](OPERATIONS_M65.md) · [Deployment](../DEPLOY.md)

Tujuan M9 adalah membuktikan stabilitas Asteria (API, ingestor, automation runner, pemantauan M8, dan pertumbuhan database) selama **24 jam kontinu** dalam mode **paper-only** sebelum memutuskan migrasi ke VPS berbayar.

## 1. Peralatan yang Tersedia

1. **Launcher dengan supervisor backoff** — [local.py](../custom/scripts/local.py)
   - Flag `--supervise`: menghidupkan ulang layanan yang berhenti mendadak (`api`, `ingestor`, `automation`, `web`, dan opsional `telegram`) dengan exponential backoff `2 → 4 → 8 → 16 → 32 → 60 detik`.
   - Circuit breaker otomatis menghentikan supervisi jika satu layanan mengalami `>= 10` restart dalam 10 menit.
   - Setiap kejadian (`started`, `crashed`, `restarted`, `crash_loop_abort`, `shutdown`) ditulis ke `runtime/soak_incidents.jsonl` tanpa secret/token/env.
   - Flag `--with-telegram`: menyertakan worker Telegram **hanya** bila `ASTERIA_TELEGRAM_BOT_ID` dan `ASTERIA_TELEGRAM_BOT_TOKEN` sudah cocok di environment proses.
2. **Shutdown bersih `SIGTERM`/`SIGINT`** — [automation_runner.py](../custom/workers/automation_runner.py)
   - Menutup loop polling segera saat sinyal diterima tanpa menunggu sisa `POLL_SECONDS`, lalu menutup koneksi database lewat `dispose_engine()`.
3. **Probe Soak 24 Jam baca-saja** — [soak_monitor.py](../custom/scripts/soak_monitor.py)
   - Memeriksa `/healthz`, `/readyz`, dan `/api/v1/markets/latest` (tanpa mengirim order, kredensial, atau data pribadi).
   - Mencatat latensi API, umur snapshot pasar, status `paper_trading_only` & `live_execution_hard_disabled`, ukuran file SQLite (beserta `-wal`/`-shm`), laju pertumbuhan DB per jam, dan pemakaian RSS monitor.
   - Memperbarui laporan Markdown (`runtime/soak_report.md`) secara atomik di setiap sampel (dan saat menerima `SIGTERM`/`SIGINT`), lengkap dengan tabel **Evaluasi Kriteria M9-SOAK-24H**.
   - Flag `--summarize-only`: meringkas file JSONL yang sudah ada ke `--report-out` tanpa mengirim probe jaringan baru.
4. **Telemetri stabilitas koneksi di Mission Control**
   - Kartu **KONEKSI & SINKRONISASI** menampilkan `Gangguan Beruntun` dan `Pemulihan Sesi` (murni di memori tab, tanpa storage API).
5. **Retensi snapshot & kompaksi `raw_json` otomatis** — [snapshots.py](../custom/storage/repos/snapshots.py) & [market_ingestor.py](../custom/workers/market_ingestor.py)
   - Temuan awal soak riil (`M9-SOAK-24H`) menunjukkan pertumbuhan ~450 KiB/menit (~650–680 MiB/hari) bila `market_snapshots.raw_json` dan tabel bantu tidak dipangkas.
   - `MarketIngestor` menjalankan `SnapshotRepository.prune_snapshots()` secara berkala (default siklus ke-1 lalu tiap 10 siklus) dengan menjaga **baris terbaru per kunci** (simbol/alamat) tetap utuh, mengosongkan `raw_json` historis menjadi `{}`, dan memangkas baris lama.
   - Variabel lingkungan opsional: `SNAPSHOT_PRUNE_EVERY_CYCLES` (`10`), `SNAPSHOT_MARKET_RETENTION_HOURS` (`24`), `SNAPSHOT_AUX_RETENTION_MINUTES` (`30`), dan `SNAPSHOT_WHALE_DELTA_RETENTION_HOURS` (`168`).
6. **Hardening Docker Compose & preflight 24/7** — [docker-compose.prod.yml](../docker-compose.prod.yml), [docker-compose.yml](../docker-compose.yml), & [preflight_deploy.py](../custom/scripts/preflight_deploy.py)
   - `docker-compose.prod.yml`: seluruh 7 service memakai `restart: unless-stopped` dan rotasi log `json-file` (`max-size: 10m`, `max-file: 5`).
   - `backend`, `ingestor`, `automation`, dan `telegram` memakai `stop_grace_period: 30s` agar penutupan `SIGTERM` selesai rapi.
   - `preflight_deploy.py --check` memvalidasi konsistensi `ASTERIA_TELEGRAM_BOT_ID` dan prefix numerik `ASTERIA_TELEGRAM_BOT_TOKEN` tanpa pernah mencetak nilai token.
7. **Persistensi backtest (`fb08`), pruning serverless & backup SQLite** — [backtests.py](../custom/storage/repos/backtests.py), [serverless.py](../custom/api/services/serverless.py), & [backup_db.py](../custom/scripts/backup_db.py)
   - Status dan hasil pekerjaan `POST /api/v1/backtests` kini bertahan di tabel `backtest_jobs` (SQLite & PostgreSQL), tersedia melalui `GET /api/v1/backtests`, dan pekerjaan yang terputus saat restart direkonsiliasi otomatis menjadi `failed`.
   - `ensure_serverless_live_snapshots` memanggil `prune_snapshots()` agar database Neon Free tidak membengkak.
   - `python -m custom.scripts.backup_db --db-path data/asteria_storage.db --out-dir data/backups --keep 14` membuat backup online (`0o600`), memvalidasi `PRAGMA quick_check`, dan merotasi salinan lama.
8. **Runner observasi terautentikasi 24 jam opsional (`M9-9`)** — [observe_soak.py](../custom/workers/observe_soak.py) & [vercel_daemon.py](../custom/workers/vercel_daemon.py)
   - Dijalankan hanya bila `ASTERIA_M9_OBSERVE_REQUEST` cocok dengan satu perintah `start` mode `observe` aktif (`m9-<32-hex>`).
   - Terisolasi dari token bot Telegram, kunci BYOK, dan JWT secret; otomatis mem-pause tepat di batas 24 jam, tanpa order simulasi atau panggilan AI berbayar.

## 2. Menjalankan Uji Soak 24 Jam Lokal

Jalankan pada terminal terpisah di root repo:

```bash
# Terminal 1 — stack lokal tersupervisi (mode paper-only)
.venv/bin/python -m custom.scripts.local --supervise

# Terminal 2 — monitor soak baca-saja selama 24 jam (interval 60 detik)
.venv/bin/python -m custom.scripts.soak_monitor \
  --api-url http://127.0.0.1:8000 \
  --db-path data/asteria_storage.db \
  --interval-seconds 60 \
  --duration-seconds 86400 \
  --jsonl-out runtime/soak_samples.jsonl \
  --incidents-in runtime/soak_incidents.jsonl \
  --report-out runtime/soak_report.md
```

Untuk uji cepat (*smoke test*) 1 menit:

```bash
.venv/bin/python -m custom.scripts.soak_monitor --interval-seconds 5 --duration-seconds 30
```

> **Jangan** menyalakan `--with-telegram` pada mesin lokal jika daemon Telegram `@Zuixuabot` masih aktif di Vercel Daemons — dua poller pada token bot yang sama akan memicu `HTTP 409 Conflict`.

## 3. Daftar Periksa Uji Pemulihan (*Recovery Drill*)

1. Hentikan proses `ingestor` sementara selama 3 menit → pastikan Mission Control dan `soak_monitor` mencatat `degraded` / `stale_market_data` tanpa memutus API.
2. Pastikan supervisor menghidupkan ulang `ingestor` → pastikan `recovery_count` bertambah dan snapshot kembali `fresh`.
3. Hentikan `automation_runner` dengan `SIGTERM` → pastikan log mencatat `Automation runner stopped cleanly` dan restart pada candle yang sama menghasilkan `already_claimed` (tanpa keputusan/posisi ganda).
4. Matikan koneksi jaringan browser sejenak → pastikan `Gangguan Beruntun` naik, lalu kembali `0` dengan `Pemulihan Sesi` naik saat koneksi pulih.
5. Periksa `runtime/soak_report.md`: tidak boleh ada email, token, ID chat, atau saldo pengguna.

## 4. Kriteria Lulus Soak 24 Jam (`M9-SOAK-24H`)

- Total sampel `>= 1.400` (interval 60 detik selama ~24 jam).
- Ketersediaan API (`healthy + degraded`) `>= 99%`.
- `paper_only_verified = true` di **100%** sampel yang terjangkau.
- Nol crash-loop (`crash_loop_abort = 0`).
- Nol keputusan/order ganda pada candle tertutup yang sama.
- Pertumbuhan database wajar dan terukur untuk estimasi ukuran disk VPS.

## 5. Perbandingan Biaya Hosting Sebelum Memilih VPS

| Opsi | Perkiraan Biaya | Kelebihan | Batasan |
| --- | --- | --- | --- |
| **Lokal (PC sendiri)** | $0/bln | Gratis, aman untuk soak 24 jam & riset | Bergantung listrik/internet rumah |
| **Vercel Hobby + Neon Free** | $0/bln | Preview & UI cepat, TLS otomatis, daemon beta tersedia | Kuota *Provisioned Memory* bulanan Hobby terbatas untuk worker 24/7 |
| **Railway / Render Starter** | ~$7–15/bln per stack | Worker 24/7 tanpa batas serverless | Biaya bertambah per service (API, ingestor, automation, DB, Redis) |
| **VPS 2 vCPU / 2–4 GiB (Docker Compose)** | ~$5–12/bln flat | Biaya tetap, semua worker + PostgreSQL + Redis + Telegram dalam 1 mesin | Perlu backup & pembaruan OS mandiri |

*Angka biaya adalah estimasi umum per Desember 2026 — periksa harga terbaru penyedia sebelum berlangganan.*

## 6. Hasil Verifikasi `M9-SOAK-24H`

Uji soak lokal 24 jam penuh (`2026-12-29T19:52:42Z` → `2026-12-30T19:52:42Z`, SQLite `fb08`) **LULUS semua kriteria**:

- **Total sampel**: `1.441` (`1.441` `healthy`, `0` `degraded`, `0` `outage`, ketersediaan **`100.00%`**)
- **Latensi maksimum API**: `69.84 ms` · **umur snapshot maksimum**: `34.69 dtk` · **crash / restart supervisor**: `0 / 0`
- **Pertumbuhan DB**: `736.0 KiB → 24.24 MiB` (`+23.52 MiB`, `1003.7 KiB/jam`, turun ~96,5% setelah retensi `M9-5`)
- **Integritas**: `PRAGMA quick_check: ok`, backup online `BACKUP_OK`, `Paper-Only & Hard-Lock Live` terverifikasi `100%`
- Laporan terarsip: [m9_soak_24h_report.md](../custom/reports/m9_soak_24h_report.md)
