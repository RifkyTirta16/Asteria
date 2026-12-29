# Arsitektur Asteria

[Roadmap](../ROADMAP.md) · [Peta kode](../README.md#peta-kode) · [Deployment](../DEPLOY.md)

## Aliran data saat ini

```mermaid
flowchart LR
  H[Hyperliquid publik] --> W[Market ingestor]
  W --> D[(SQLite atau PostgreSQL)]
  W --> A[Alert, funding dan exit paper]
  D --> B[Automation runner]
  B --> R
  B -->|Keputusan dan ledger| D
  D --> F[FastAPI]
  F -->|REST dan WebSocket| N[Next.js]
  H -->|Candle real-time| N
  N -->|Sesi dan tiket simulasi| F
  F --> R[RiskGate]
  F -->|Data per akun| D
  D -->|Status paper| T[Worker Telegram opsional]
  T -->|Tautan, offset dan deduplikasi| D
  T <-->|Polling dan laporan privat| P[Telegram]
  C[CLI] --> R
  C --> L[(Ledger SQLite CLI)]
```

- [Worker](../custom/workers/market_ingestor.py) mengumpulkan snapshot bersama. [Evaluasi alert](../custom/workers/market_alerts.py) berjalan setelah siklus pengumpulan berhasil.
- [Pemantauan M8](M8_MONITORING.md) mengambil ringkasan akun dari database tanpa membuat akun atau mengirim aksi trading. Bot terpisah hanya menerima chat pribadi pemilik terverifikasi untuk membaca laporan. Tautan awal disetujui dari sesi web.
- [Runtime API](../custom/api/runtime.py) mengelola koneksi dan WebSocket. Redis opsional untuk pengembangan satu proses. Tanpa Redis, API membaca snapshot database untuk klien terhubung.
- [Copilot web](../custom/api/routers/copilot.py) memeriksa risiko saat menyiapkan dan mengonfirmasi tiket. Ambil pemilik akun dari sesi pada setiap operasi privat. Ledger CLI terpisah dari portofolio web.
- [Riset](../custom/api/routers/research.py) memakai hasil tersimpan dan pekerjaan backtest. Status pekerjaan masih disimpan di memori proses. Persistensi pekerjaan memerlukan perubahan tersendiri.
- Untuk pengembangan lokal ikuti [README](../README.md). Preview serverless tidak menjamin worker terus berjalan atau file SQLite bertahan setelah instans diganti.

## Otomasi lokal M6.5

[Lihat panduan operasi dan pemulihan](OPERATIONS_M65.md).

[Worker otonom](AUTONOMOUS_CORE.md) membaca candle tertutup dan menyimpan keputusan per akun. [Mission Control](MISSION_CONTROL.md) membaca hasil melalui API. Worker tidak memerlukan tab browser terbuka. [Memori AI](AI_MEMORY.md) hanya membaca riwayat yang diizinkan. [Arena](STRATEGY_ARENA.md) memisahkan eksperimen dari portofolio pengguna.

Simpan waktu dalam UTC. Bedakan waktu data pasar, waktu keputusan dan waktu penerimaan server. Tampilkan nilai yang tidak diketahui secara eksplisit. Jika sumber data hilang, blokir entry baru dan pertahankan pemeriksaan posisi terbuka sejauh harga tepercaya tersedia.
