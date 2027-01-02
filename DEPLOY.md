# Deployment Asteria

Pilih konfigurasi berdasarkan tempat FastAPI berjalan. **Root Directory di Vercel menentukan file konfigurasi yang dipakai.**

| Tujuan | Root Vercel | Backend | Worker |
| --- | --- | --- | --- |
| Preview satu proyek | `.` atau root repo | FastAPI dalam [vercel.json](vercel.json) | Snapshot diambil saat ada permintaan |
| Frontend dengan API terpisah | `web` | Server HTTPS melalui [rewrite Next.js](web/next.config.js) | Proses terpisah |
| Self-host | Tidak perlu Vercel | FastAPI di Docker | Container terpisah |

Untuk percobaan gratis, periksa paket sebelum membuat layanan. [Blueprint Render](render.yaml) menetapkan paket `starter` untuk API dan worker. Membuat keduanya dapat menimbulkan biaya.

## Preview satu proyek dengan Vercel Services

1. Import repo dengan root proyek di direktori yang memuat `vercel.json`, `requirements.txt` dan `web/`. Konfigurasi root mengarahkan `/api/*`, `/healthz` dan `/readyz` ke `custom.api.main:app`. Next.js menangani halaman.
2. Gunakan database PostgreSQL khusus preview, misalnya Neon. Set `DATABASE_URL` ke koneksi aplikasi. Jika memakai pooler, gunakan URL langsung untuk `DATABASE_URL_UNPOOLED` saat migrasi. Alternatif nama yang dibaca kode adalah `POSTGRES_URL` dan `POSTGRES_URL_NON_POOLING`. Jangan gunakan database produksi untuk preview.
3. Pada database kosong jalankan `.venv/bin/python -m alembic upgrade head` dengan variabel lingkungan database tujuan sebelum request pertama. Mode serverless dapat membuat tabel yang belum ada melalui `create_all`. Jika tabel sudah dibuat otomatis tanpa riwayat Alembic, periksa skema dan riwayat migrasi sebelum menjalankan migrasi awal.
4. Buat `ASTERIA_MASTER_KEY` dan `API_JWT_SECRET` sekali per lingkungan sesuai langkah di bawah. Simpan di pengaturan backend. Pertahankan nilai saat redeploy. Gunakan `COOKIE_SECURE=true`, `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True` dan `CORS_ORIGINS` berisi origin HTTPS web.
5. Kosongkan `NEXT_PUBLIC_API_URL` agar permintaan memakai origin halaman. Jangan arahkan variabel publik ke localhost atau mengisinya dengan secret. Isi `NEXT_PUBLIC_WS_URL` hanya jika menyediakan server WebSocket Asteria yang sesuai.
6. Setelah deploy, cek `/healthz`, `/readyz` dan `/api/v1/markets/latest` pada domain web. Pastikan `database_backend` bernilai `postgresql` untuk data yang perlu bertahan. Tanpa Redis, `redis_connected: false` dapat terjadi secara normal. Uji login, simpan satu item watchlist dan periksa lagi setelah reload.

**Batas preview.** Tanpa URL database, aplikasi di Vercel memakai SQLite di `/tmp` yang bisa hilang atau berbeda antar-instance. Jangan masukkan kunci BYOK atau data penting dalam kondisi tersebut. Pengambilan data sesuai permintaan tidak menjamin alert dan evaluasi posisi otomatis berjalan ketika web ditutup. Sejak revisi `fb08`, riwayat backtest disimpan di `backtest_jobs`. Saat simulasi baru diterima, 50 pekerjaan selesai atau gagal terakhir per akun dipertahankan. Rotasi snapshot pasar berjalan terpisah. Simulasi Vercel yang terputus selama 35 menit melepaskan slot dan terlihat gagal, dengan status disimpan saat pengajuan berikutnya oleh akun yang sama. Untuk pengumpulan kontinu, gunakan arsitektur di bawah.

Preview Vercel saja tidak menjalankan loop otomasi. Respons Start baru menyimpan perintah. Periksa heartbeat dan keputusan melalui [panduan operasi](docs/OPERATIONS_M65.md). Blueprint Render yang ada belum menambahkan runner. Jalankan layanan terpisah bila dibutuhkan setelah mengecek biayanya.

### Dependensi preview

Backend memakai Python 3.14 dari [`.python-version`](.python-version) dan dependensi runtime dari [`requirements.txt`](requirements.txt) di root. [`.vercelignore`](.vercelignore) mengecualikan dua file khusus pengembangan. `custom/requirements.txt` mengimpor manifest induk dan menambahkan alat pengujian. `pyproject.toml` hanya mengonfigurasi pytest dan Ruff. Bila Vercel memilih file ini saat instalasi, paket FastAPI tidak ikut terpasang. Instalasi lokal dan GitHub Actions tetap memakai manifest lengkap di `custom/`.

## Pemantauan Telegram M8

Pertahankan konfigurasi standar jika tidak memerlukan Telegram. Untuk mengaktifkannya, gunakan satu worker jangka panjang per bot khusus dan database persisten yang sama dengan API. Vercel preview sendiri tidak menjalankan poller. Hindari SQLite sementara di Vercel untuk tautan akun.

1. Hentikan penulis, buat backup dan jalankan `python -m alembic upgrade head` dengan konfigurasi database tujuan. Pastikan `alembic current` melaporkan `fb07` atau lebih baru.
2. Samakan `ASTERIA_TELEGRAM_BOT_ID` (angka ID bot dari `getMe`), `DATABASE_URL` dan `ASTERIA_MASTER_KEY` persisten milik instalasi pada API dan worker. Jangan mengganti kunci BYOK yang sudah ada. Hanya worker menerima `ASTERIA_TELEGRAM_BOT_TOKEN` lewat pengelola rahasia atau environment proses. Jangan taruh token di `.env` bersama, build frontend, log, atau command line.
3. Gunakan `python -m custom.workers.telegram_monitor` atau profil opsional `docker compose --profile telegram up -d --build telegram`. Untuk produksi gunakan `docker compose -f docker-compose.prod.yml --profile telegram up -d --build telegram`. Kedua profil membutuhkan kunci eksplisit. Hanya aktifkan satu dari pilihan ini.
4. Cek `telegram.available` lewat sesi yang sah, lalu ikuti [uji penerimaan M8](docs/M8_MONITORING.md). Untuk menonaktifkan layanan, cabut tautan pengguna lalu hentikan worker dan hapus konfigurasi ID bot. Menghentikan worker saja tidak menghapus tautan. Tidak perlu menurunkan skema untuk mematikan notifikasi.

## Observasi M9 di Vercel

[Konfigurasi root](vercel.json) mendefinisikan satu daemon `telegram-monitor` dengan [Dockerfile.telegram](Dockerfile.telegram). Periksa [kuota daemon](https://vercel.com/docs/daemons/limits), compute dan penyimpanan Neon serta instans yang sudah aktif sebelum memulai. Jangan menjalankan salinan kedua poller Telegram. Tanpa permintaan M9, daemon hanya menangani Telegram.

1. Gunakan basis data persisten yang sama untuk API dan daemon. Pastikan migrasi sampai `fb08` dan fungsi Telegram sehat. Siapkan akun observasi terpisah, posisi kosong, kill switch aktif dan AI nonaktif.
2. Buat satu ID acak berformat `m9-` diikuti 32 digit heksadesimal kecil. Tetapkan `ASTERIA_M9_OBSERVE_REQUEST` hanya di lingkungan yang diuji. Aktifkan konfigurasi lewat deployment. Pendamping hanya menerima koneksi database, ID tersebut dan variabel proses minimal.
3. Dalam 30 menit sejak daemon menyala, gunakan sesi login akun uji dan CSRF. Baca versi dari `GET /api/v1/automation/status`. Kirim `POST /api/v1/automation/actions` dengan `action=start`, `mode=observe`, `expected_version` yang sesuai dan `request_id` yang sama. Hanya perintah ini yang dipantau.
4. Periksa heartbeat dan keputusan di akun uji. [Panduan M9](docs/OPERATIONS_M9.md) menjabarkan pengukuran 24 jam. Gunakan Pause melalui sesi tersebut bila ingin berhenti lebih awal. Sesudah tenggat pastikan status jeda dan hilangkan variabel permintaan dari konfigurasi deployment selanjutnya. Jangan menghapus konfigurasi Telegram.

## Riset M10.5

Jalankan [diagnosis transaksi](docs/M10_5_TRADE_DIAGNOSTICS.md) dengan `python -m custom.research.m10_diagnostics` pada checkout riset lokal. CLI membaca bundle dan laporan M10 v2 dari disk. Tidak perlu deployment, migrasi, variabel lingkungan baru atau restart daemon untuk menjalankan analisis ini.

## OpenCode lokal

[Uji OpenCode](docs/OPENCODE_TRIAL.md) memakai `python -m custom.research.opencode_trial` pada laptop yang menjalankan Ollama di `127.0.0.1:11434`. Biarkan akses Ollama terbatas pada laptop. Perintah ini tidak memerlukan kunci API, akses akun, migrasi, perubahan daemon M9 atau konfigurasi Vercel. Semua posisi simulasi disimpan di memori selama pengujian.

Untuk perbandingan terstruktur multi-model lokal tanpa sesi agen per sinyal, lihat [Lab AI lokal M11](docs/M11_LOCAL_AI_LAB.md) (`python -m custom.research.m11_lab report` berjalan offline tanpa memanggil Ollama).

## Preview riset Gemini

Gunakan [petunjuk paket terpisah M11](docs/M11_GEMINI_PREVIEW.md) dengan `python -m custom.scripts.package_m11_preview`. Paket hanya berjalan di Preview dan tidak berisi daemon maupun konfigurasi lokal.

## Layanan terpisah


Untuk menjalankan otomasi sepanjang waktu, siapkan komponen berikut.
1. **Frontend Next.js 16 (`web/`)** — di-deploy di **Vercel** (memproksi `/api/*` same-origin via `web/next.config.js` sehingga cookie `HttpOnly; SameSite=Lax; Secure` bekerja mulus di seluruh browser).
2. **Backend FastAPI (`custom/api/Dockerfile.backend`)** — menjalankan migrasi `alembic upgrade head` otomatis saat boot, melayani REST API + WebSocket fan-out.
3. **Shared Market Ingestor Worker (`custom/workers/Dockerfile.ingestor`)** — menarik data Hyperliquid 24/7 + menjalankan evaluasi otomatis `STOP_LOSS` / `TAKE_PROFIT` / `LIQUIDATION` tiap 30 detik.
4. **Automation runner** memakai image ingestor dengan entrypoint `python -m custom.workers.automation_runner`. Service `automation` tersedia di kedua berkas Compose. Gunakan database yang sama dengan API. Untuk BYOK tetapkan `ASTERIA_MASTER_KEY` yang sama pada API dan runner.
5. **PostgreSQL 16 + Redis 7** — penyimpanan multi-tenant terisolasi per user + pub/sub WebSocket & rate-limiter bersama.

Untuk instalasi lama, hentikan penulis dan buat backup. Pada PostgreSQL jalankan `python -m alembic upgrade head` sebelum worker. Revisi M8 adalah `fb07` dan M9 menambah tabel riwayat backtest pada `fb08`. Untuk SQLite Compose lama yang revisinya tidak sesuai, jalankan `DATABASE_URL=sqlite+aiosqlite:///./data/asteria_storage.db .venv/bin/python -m custom.scripts.local_schema` dari host sebelum startup. Simpan backup dan kunci secara privat.

> **Keamanan Hard-Lock:** `PAPER_TRADING_ONLY=True` dan `LIVE_EXECUTION_HARD_DISABLED=True` dikunci di kode dan environment produksi. Tidak ada eksekusi uang asli dan tidak ada private key exchange yang diterima.

---

## Langkah 0 — Generate Secret Produksi (Jalankan Lokal, Jangan Commit!)

```bash
.venv/bin/python -m custom.scripts.preflight_deploy --generate-secrets
```

Simpan hasil `ASTERIA_MASTER_KEY` (32-byte base64 untuk enkripsi AES-256-GCM BYOK) dan `API_JWT_SECRET` (64-char hex) untuk diisi di dashboard Render / Railway / VPS.

---

## Opsi A (Direkomendasikan): Vercel (Frontend) + Render Blueprint (Backend, Worker, Postgres, Redis)

### 1. Deploy Backend + Ingestor + PostgreSQL + Redis di Render
1. Buka [Render Dashboard](https://dashboard.render.com/) → **New +** → **Blueprint**.
2. Pilih repo GitHub `RifkyTirta16/Asteria` (branch `main`). Render otomatis membaca `render.yaml`.
3. Isi 2 secret yang diminta (`sync: false`):
   - `ASTERIA_MASTER_KEY`: hasil dari Langkah 0.
   - `CORS_ORIGINS`: sementara isi `https://asteria.vercel.app` (nanti sesuaikan dengan domain Vercel final).
4. Klik **Apply**. Render otomatis membangun:
   - `asteria-db` (PostgreSQL)
   - `asteria-redis` (Redis / Key Value)
   - `asteria-api` (menjalankan `alembic upgrade head` hingga revisi `fb02` lalu start Uvicorn)
   - `asteria-ingestor` (worker Hyperliquid + Auto SL/TP)
5. Catat URL publik backend, mis. `https://asteria-api.onrender.com`, lalu cek `https://asteria-api.onrender.com/healthz` dan `/readyz`.

### 2. Deploy Frontend di Vercel
1. Buka [Vercel Dashboard](https://vercel.com/new) → import repo `RifkyTirta16/Asteria`.
2. **Root Directory**: ubah ke `web` (penting!).
3. **Environment Variables** di Vercel:
   - `BACKEND_INTERNAL_URL` = `https://asteria-api.onrender.com` *(tanpa garis miring akhir)*
   - `NEXT_PUBLIC_API_URL` = *(kosongkan / `""` agar memakai same-origin rewrite Next.js!)*
   - `NEXT_PUBLIC_WS_URL` = `wss://asteria-api.onrender.com`
4. Klik **Deploy**.
5. Setelah mendapat URL final Vercel (mis. `https://asteria-xxx.vercel.app`), pastikan `CORS_ORIGINS` di service `asteria-api` Render sudah sama persis dengan URL Vercel tersebut, lalu redeploy `asteria-api` bila berubah.

---

## Opsi B — Vercel (Frontend) + Railway (Backend, Worker, Postgres, Redis)

1. Buat project baru di [Railway](https://railway.app/) → tambahkan **PostgreSQL** dan **Redis** dari catalog.
2. Tambah service dari GitHub `RifkyTirta16/Asteria` untuk **API** (otomatis membaca `railway.toml` → `custom/api/Dockerfile.backend`), lalu hubungkan env:
   - `DATABASE_URL=${{Postgres.DATABASE_URL}}` *(otomatis dinormalisasi `postgres://` → `postgresql+asyncpg://` oleh `db.py` & `alembic/env.py`)*
   - `REDIS_URL=${{Redis.REDIS_URL}}`
   - `ASTERIA_MASTER_KEY`, `API_JWT_SECRET`, `CORS_ORIGINS=https://<domain-vercel>`, `COOKIE_SECURE=true`, `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`.
3. Tambah service kedua dari repo yang sama untuk **Market Ingestor** dengan override **Dockerfile Path** = `custom/workers/Dockerfile.ingestor`, hubungkan `DATABASE_URL` & `REDIS_URL`, serta set `SYMBOLS=BTC,ETH,SOL` dan `COLLECTION_INTERVAL_SECONDS=30`.
4. Deploy frontend `web/` di Vercel sama persis seperti Opsi A (arahkan `BACKEND_INTERNAL_URL` dan `NEXT_PUBLIC_WS_URL` ke domain publik Railway API).

---

## Opsi C — VPS / Self-Hosted Docker Compose

```bash
# 1. Buat secret PostgreSQL
mkdir -p secrets
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(24))" > secrets/pg_password.txt
chmod 600 secrets/pg_password.txt

# 2. Siapkan .env produksi (isi ASTERIA_MASTER_KEY, API_JWT_SECRET, PG_PASSWORD, CORS_ORIGINS, NEXT_PUBLIC_WS_URL)
cp .env.example .env

# 3. Validasi preflight sebelum menjalankan
set -a && source .env && set +a
.venv/bin/python -m custom.scripts.preflight_deploy --check

# 4. Build & jalankan seluruh stack
docker compose -f docker-compose.prod.yml up -d --build

# 5. Backup & verifikasi SQLite lokal/staging (opsional bila memakai SQLite)
.venv/bin/python -m custom.scripts.backup_db --db-path data/asteria_storage.db --out-dir data/backups --keep 14
```

Pasang reverse proxy HTTPS (Caddy / Nginx + Let's Encrypt) di depan port `3000` (frontend) dan `8000` (WebSocket `/api/v1/ws/live`). Template siap pakai tersedia di folder [`deploy/`](deploy/):
- [`deploy/Caddyfile`](deploy/Caddyfile): reverse proxy TLS otomatis dengan header keamanan, HSTS, dan routing langsung `/api/v1/ws/*`, `/healthz`, `/readyz` ke FastAPI.
- [`deploy/backup_postgres.sh`](deploy/backup_postgres.sh): backup online `pg_dump -Fc` terverifikasi `pg_restore --list` (`umask 077`, rotasi default 14 arsip). `KEEP_COUNT` harus bilangan bulat desimal positif 1–9 digit. Gunakan direktori khusus untuk tiap database. Lakukan uji pemulihan ke database kosong secara berkala.
- [`deploy/asteria-compose.service`](deploy/asteria-compose.service): template unit systemd agar stack Compose aktif otomatis setelah VPS reboot.

---

## Checklist Verifikasi Pasca-Deploy

1. `GET https://<backend>/healthz` → `{"status":"ok","paper_trading_only":true,"live_execution_hard_disabled":true,"redis_connected":true}`
2. `GET https://<backend>/readyz` → `{"status":"ready",...}` (memastikan PostgreSQL aktif dan migrasi sampai `fb08` sukses)
3. Buka `https://<frontend>/register`, buat akun baru, login di `/login`, pastikan header menampilkan email + `LOGOUT` + `PAPER ONLY`.
4. Cek `/dashboard`, `/screener` (170+ kontrak live), `/terminal` (OHLCV + Top-5 L2 Ladder + `2×2 QUAD`), `/analytics`, `/news`, `/alerts`, `/desk`, `/research`, dan `/portfolio`.

## M12 di Mission Control

Deploy layanan aplikasi lengkap dari root. FastAPI tetap memakai `custom.api.main:app`. Sertakan `requirements.txt` dan `Dockerfile.telegram`. Di dalam kontainer, `ASTERIA_M12_DAEMON=1` menjalankan `custom.workers.m12_dispatch` berdampingan dengan Telegram. Jadwal disimpan di database oleh API dan dibaca ulang oleh daemon setelah restart. Preview layanan gabungan tidak menjalankan daemon. Server memerlukan konfigurasi database, enkripsi dan autentikasi yang sudah ada, HTTPS dan variabel sistem `VERCEL_ENV` serta `VERCEL_DEPLOYMENT_ID`. Tidak diperlukan kunci Google global, migrasi baru, cron atau daemon tambahan.

Periksa build produksi sebelum promosi. Periksa konfigurasi daemon saat inspeksi. Pastikan `/healthz`, `/readyz` dan `/mission-control` merespons 200, serta `/api/v1/m12/status` merespons 401 tanpa sesi. Sesudah promosi periksa ulang domain dan daemon Telegram. Aktivasi hanya melalui tombol di [Mission Control](docs/M12_LIVE_PAPER.md) dengan persetujuan pemilik sesi. Periksa satu instance daemon siap, log `M12 paper scheduler ready` dan harga awal di halaman setelah aktivasi. Jangan mengaktifkan penjadwal produksi di mesin pengembangan.

## Preview M12

Untuk pengujian terisolasi, paket opsional berikut tetap tersedia. Jangan gunakan paket ini untuk merilis aplikasi lengkap.


[Simulasi M12](docs/M12_LIVE_PAPER.md) memakai satu FastAPI terpisah dan satu subscriber privat [Vercel Queues untuk Python](https://vercel.com/docs/queues/python-sdk). Siapkan paket di folder baru dari root checkout.

```sh
.venv/bin/python -m custom.scripts.package_m12_preview --out runtime/m12-preview
```

Entrypoint HTTP adalah `custom.api.m12_preview:app`. Paket menetapkan `custom.workers.m12_queue` sebagai subscriber dan menyertakan `vercel-queue==0.11.6`. Deploy hanya isi folder paket ke target **Preview terproteksi**. Jangan promosikan ke production atau mengubah domain utama. Paket tidak memuat daemon Telegram, kumpulan data lokal atau berkas konfigurasi rahasia.

Gunakan konfigurasi Preview yang sudah disiapkan pemilik untuk akun BYOK. Server memerlukan `DATABASE_URL`, `ASTERIA_MASTER_KEY`, `API_JWT_SECRET`, cookie HTTPS dan variabel sistem Vercel termasuk `VERCEL_DEPLOYMENT_ID`. Jangan menyalin atau mencetak nilai rahasia. Tidak ada migrasi atau registrasi pengguna di Preview. Pastikan `/healthz` menampilkan batas 24 jam dan 24 panggilan, `/api/m12/status` mengembalikan 401 tanpa sesi, dan subscriber muncul pada hasil inspeksi deployment. Sesudah aktivasi, periksa harga awal di halaman pemilik.
