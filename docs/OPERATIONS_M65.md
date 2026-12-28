# M6.5 · Menjalankan Asteria lokal

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Brief Gemini](../GEMINI.md)

## Dari Start sampai keputusan pertama

1. Setelah [instalasi](../README.md#mulai-lokal), jalankan `.venv/bin/python -m custom.scripts.local`. Launcher menyiapkan SQLite sebelum memulai FastAPI, market ingestor, automation runner dan Next.js. Biarkan proses tersebut berjalan. Menutup tab browser tidak menghentikan worker.
2. Masuk ke Mission Control. Akun baru berstatus `stopped`, mode `observe`, AI mati. Pilih Start dalam mode observasi. Respons `running` mengonfirmasi perintah tersimpan. Tunggu heartbeat dan lihat waktu candle pada keputusan pertama.
3. [Runner](../custom/workers/automation_runner.py) mengulang pemeriksaan sekitar 15 detik setelah putaran sebelumnya selesai. [Ingestor](../custom/workers/market_ingestor.py) menyimpan snapshot pasar bersama. Interval pengumpulan bawaan 30 detik ditambah waktu pengambilan.
4. Worker membaca BTC 1h, memeriksa 1h dan 4h serta 15m bila tersedia. Indikator dihitung ulang dari candle yang sudah tutup saat snapshot direkam. Mark, spread, kedalaman buku order, funding, volume dan open interest berasal dari snapshot. Worker ini tidak memasukkan data whale atau on-chain ke sinyal.
5. Satu candle tertutup menghasilkan paling banyak satu keputusan per akun, bot, simbol dan interval. `HOLD` adalah keputusan sah. Restart memeriksa klaim yang tertinggal dan tidak mengejar candle lama. Ubah mode hanya lewat perintah yang dikonfirmasi pengguna. Studi M6 tidak mengubah strategi worker.

Untuk diagnosis pada database uji yang sudah dimigrasi, jalankan `.venv/bin/python -m custom.workers.automation_runner --once`. Perintah ini menjalankan satu putaran penuh termasuk retensi. Pada akun aktif mode paper bisa terjadi order simulasi. Pada akun yang mengaktifkan BYOK bisa ada biaya. Untuk pengoperasian terus-menerus, hilangkan `--once`. Jangan menyalakan salinan ekstra bila launcher sudah berjalan.

## Membaca status

| Respons `GET /api/v1/automation/status` | Makna dan tindakan |
| --- | --- |
| `running`, `heartbeat_at: null` | Start atau Resume diterima. Tunggu worker. Bila tetap kosong, periksa proses runner dan kesamaan database. |
| Heartbeat lebih tua dari `stale_after_seconds` | Worker belum memberi kabar. Pertahankan state server dan tampilkan waktu terakhir. |
| `waiting_for_market` atau `stale_market_data` | Belum ada snapshot atau waktu di luar jendela 0–120 detik. Periksa koneksi dan ingestor. |
| `invalid_market_data`, `incomplete_closed_candles` atau `invalid_closed_candles` | Data tidak cukup, tidak valid atau berlubang. Entry diblokir. Periksa waktu UTC dan riwayat harga. |
| `running` dengan keputusan terakhir dan jadwal berikutnya | Tampilkan waktu keputusan dan waktu tutup candle secara terpisah. Heartbeat bisa lebih baru dari keputusan. |
| `paused` atau `degraded` | Tidak membuka posisi. Untuk keluar dari degraded gunakan Pause, tunggu data segar dan Resume. |
| `stopped` setelah Emergency Stop | Tidak membuka posisi otomatis. Konfirmasi eksplisit diperlukan untuk memulai kembali. |

Gangguan snapshot saat running mencatat event ketika alasannya berubah, tanpa mengambil slot. Worker mencoba lagi ketika data segar tersedia. Pause dan Emergency Stop tidak menutup posisi. Pemantauan SL, TP dan likuidasi tetap memerlukan ingestor aktif dengan harga valid.

## Risiko dan jurnal

- [RiskGate](../custom/engine/risk_gate.py) menilai proposal dengan batas akun, ekuitas isolated, ekuitas awal hari UTC, 25 penutupan terakhir untuk cooldown dan funding. Ekuitas awal hari memakai pengamatan pertama saat hari berganti. Pada database lama nilai awal dibentuk saat pertama dipakai. Puncak historis tetap dicatat terpisah.
- Konfirmasi tiket Copilot memakai mark server yang segar. Harga klien hanya dapat memicu penolakan jika berubah terlalu jauh. Periksa risiko setelah slippage. Posisi otomatis terhubung ke keputusan dalam transaksi yang sama. Perubahan status atau kebijakan saat menunggu AI memblokir order.
- Ingestor membukukan funding simulasi satu kali per jam UTC yang teramati untuk posisi yang sudah ada sebelum jam itu. Tarif positif mendebit long dan mengkredit short. Jam yang terlewat tidak direkonstruksi. `GET /api/v1/portfolio` menyertakan `funding_usd` dan `mark_stale` per posisi. Biaya masuk lama yang belum tersimpan memakai estimasi dari tarif saat penutupan.
- Penutupan posisi otomatis menulis evaluasi `ledger_v1` dengan biaya, funding dan PnL neto. Nilai ini diprioritaskan dalam ringkasan dan posisi dihitung sekali. Keputusan tanpa order mendapat `horizon_v1` setelah satu jam tanpa PnL. Kedua nama metode dicadangkan untuk server. Filter `as_of` tetap membatasi evaluasi yang terlihat.
- Saat startup dan pergantian tanggal UTC, worker menerapkan retensi per akun. Keputusan untuk posisi yang masih terbuka dipertahankan. Penghapusan manual tetap tersedia. Tagihan bulan berjalan dan reservasi yang belum jelas tetap diperhitungkan.

## Anggaran AI opsional

`GET /api/v1/automation/ai-usage` mengembalikan `policy`, `spend` dan `items`. `PUT /api/v1/automation/ai-policy` membutuhkan sesi dan header `csrf-token`. Respons memuat kebijakan dan belanja setelah penyimpanan. Contoh aman untuk menonaktifkan advisor berikut juga melepas pilihan provider.

```json
{
  "ai_enabled": false,
  "advisor_provider": null,
  "ai_requires_opinion": false,
  "retention_days": 90
}
```

- Pilih `gemini`, `openai` atau `deepseek` secara eksplisit. Kunci BYOK harus aktif untuk akun sesi dan worker harus memakai master key yang sama dengan API. Nilai `null` melepas pilihan. Jika field tidak dikirim, pilihan lama tetap berlaku selama AI aktif. Kebijakan lama yang belum memilih provider tidak dapat memicu panggilan.
- Kedua limit USD harus positif agar worker menghubungi provider. `daily_limit` tidak boleh melebihi `monthly_limit`. Gunakan `clear_daily_limit` atau `clear_monthly_limit` untuk menghapus batas. Retensi 7–365 hari. Pengaturan AI juga berlaku dalam mode observe.
- Worker memesan anggaran sebelum menghubungi provider. Belanja sudah mencakup dana tertahan. Jangan jumlahkan lagi `held_reservations_cost`. Tarif internal berversi merupakan estimasi, bisa berbeda dari tagihan vendor. Batas ini hanya mencakup advisor otomatis. Tidak mencakup penggunaan AI Desk atau aplikasi lain.
- Provider hanya menerima ringkasan numerik pasar dan usulan, simbol, arah, rezim serta jumlah dan hasil positif dari maksimal 20 transaksi sejenis yang sudah ditutup sebelum candle tersebut. Hanya `APPROVE` dapat meneruskan usulan awal. AI tidak mengubah harga, arah, ukuran atau batas risiko. Bila opini wajib tidak tersedia, hasilnya HOLD. Bila opsional, mesin dapat melanjutkan secara deterministik. Timeout menahan reservasi sebagai `UNCERTAIN_BILLING`.

## Pemulihan SQLite

Hentikan semua penulis sebelum migrasi. Launcher menjalankan [pemeriksaan lokal](../custom/scripts/local_schema.py) secara otomatis. Perintah mandiri `.venv/bin/python -m custom.scripts.local_schema` memakai URL database dari environment proses. Database baru dibuat langsung pada head. Database lama mendapat backup berizin 0600 di `data/backups/` sebelum migrasi. Untuk SQLite tanpa riwayat atau revisi fb01 yang sudah memiliki watchlist, skrip membandingkan kolom, tipe, kunci dan indeks dengan skema referensi sebelum memperbaiki revisi. Skema tak dikenal pada jalur tersebut menghentikan startup.

Jika perlu memulihkan, hentikan semua proses, simpan database sekarang beserta file WAL/SHM yang ada secara terpisah, lalu salin backup ke lokasi database kosong. Pertahankan master key asli secara terpisah. Verifikasi integritas dan jalankan migrasi yang sesuai sebelum membuka akses. Jangan commit atau membagikan database maupun backup.

## Bukti pengujian lokal

| Pemeriksaan | Hasil |
| --- | --- |
| Backend | 233 tes offline dan 4 tes baca-saja dengan data pasar publik lulus. Ruff dan audit AST untuk mode paper lulus. |
| Web sebelum UI Gemini | Typecheck, lint, format dan build lulus. Chromium 22/22 pada mode dev serta 22/22 pada build produksi lokal. Simulasi putus koneksi kini hanya menutup socket bursa agar koneksi Next.js dan stream lokal tetap asli. |
| SQLite | Upgrade versi tidak selaras diuji pada salinan dahulu. Sesudah migrasi lokal, jumlah baris sesuai backup untuk 18 tabel lama. Pemeriksaan integritas cepat dan foreign key lulus. |
| PostgreSQL 18 sementara | Database kosong ke fb06, turun ke fb05 lalu naik kembali. Dua worker berebut candle sama dengan strategi asli pada pasar sintetis. Satu order paper dan satu keputusan tercatat. Worker kedua mendapat `already_claimed`. |
| Launcher dan API | Akun sementara observe, Start, lima heartbeat, Pause, Resume dan Emergency Stop. Satu HOLD, nol panggilan AI, saldo tetap. |
| Replay | Ingestor mengumpulkan snapshot publik selama lebih dari lima jam. Replay terpisah memakai satu snapshot BTC dari masing-masing tujuh jam UTC. Tujuh HOLD, tujuh percobaan ulang ditolak setelah membuka ulang koneksi, tanpa posisi baru. |
| Advisor | Transport HTTP tiruan untuk tiga provider. Pemeriksaan kuota rendah, veto, timeout, respons terlambat setelah stop dan pemisahan akun. Tidak ada pembayaran atau pengujian kunci vendor sungguhan. |

Cakupan ini belum mencakup operasi bot aktif 24 jam, biaya nyata, deployment cloud, desktop Qt atau pengujian container. Kedua berkas Compose diperiksa sebagai YAML. Kinerja strategi dan profitabilitas tidak dapat disimpulkan dari hasil tes integrasi.
