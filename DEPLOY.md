# Panduan Deploy Publik — Asteria Terminal (Paper Trading Only)

Asteria berjalan dengan arsitektur **3-lapis**:
1. **Frontend Next.js 16 (`web/`)** — di-deploy di **Vercel** (memproksi `/api/*` same-origin via `web/next.config.js` sehingga cookie `HttpOnly; SameSite=Lax; Secure` bekerja mulus di seluruh browser).
2. **Backend FastAPI (`custom/api/Dockerfile.backend`)** — menjalankan migrasi `alembic upgrade head` otomatis saat boot, melayani REST API + WebSocket fan-out.
3. **Shared Market Ingestor Worker (`custom/workers/Dockerfile.ingestor`)** — menarik data Hyperliquid 24/7 + menjalankan evaluasi otomatis `STOP_LOSS` / `TAKE_PROFIT` / `LIQUIDATION` tiap 30 detik.
4. **PostgreSQL 16 + Redis 7** — penyimpanan multi-tenant terisolasi per user + pub/sub WebSocket & rate-limiter bersama.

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

## Opsi B: Vercel (Frontend) + Railway (Backend, Worker, Postgres, Redis)

1. Buat project baru di [Railway](https://railway.app/) → tambahkan **PostgreSQL** dan **Redis** dari catalog.
2. Tambah service dari GitHub `RifkyTirta16/Asteria` untuk **API** (otomatis membaca `railway.toml` → `custom/api/Dockerfile.backend`), lalu hubungkan env:
   - `DATABASE_URL=${{Postgres.DATABASE_URL}}` *(otomatis dinormalisasi `postgres://` → `postgresql+asyncpg://` oleh `db.py` & `alembic/env.py`)*
   - `REDIS_URL=${{Redis.REDIS_URL}}`
   - `ASTERIA_MASTER_KEY`, `API_JWT_SECRET`, `CORS_ORIGINS=https://<domain-vercel>`, `COOKIE_SECURE=true`, `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`.
3. Tambah service kedua dari repo yang sama untuk **Market Ingestor** dengan override **Dockerfile Path** = `custom/workers/Dockerfile.ingestor`, hubungkan `DATABASE_URL` & `REDIS_URL`, serta set `SYMBOLS=BTC,ETH,SOL` dan `COLLECTION_INTERVAL_SECONDS=30`.
4. Deploy frontend `web/` di Vercel sama persis seperti Opsi A (arahkan `BACKEND_INTERNAL_URL` dan `NEXT_PUBLIC_WS_URL` ke domain publik Railway API).

---

## Opsi C: VPS / Self-Hosted Docker Compose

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
```

Pasang reverse proxy HTTPS (Caddy / Nginx + Let's Encrypt) di depan port `3000` (frontend) dan `8000` (WebSocket `/api/v1/ws/live`).

---

## Checklist Verifikasi Pasca-Deploy

1. `GET https://<backend>/healthz` → `{"status":"ok","paper_trading_only":true,"live_execution_hard_disabled":true,"redis_connected":true}`
2. `GET https://<backend>/readyz` → `{"status":"ready",...}` (memastikan PostgreSQL aktif dan migrasi `fb02` sukses)
3. Buka `https://<frontend>/register`, buat akun baru, login di `/login`, pastikan header menampilkan email + `LOGOUT` + `PAPER ONLY`.
4. Cek `/dashboard`, `/screener` (170+ kontrak live), `/terminal` (OHLCV + Top-5 L2 Ladder + `2×2 QUAD`), `/analytics`, `/news`, `/alerts`, `/desk`, `/research`, dan `/portfolio`.
