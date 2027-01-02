# Mission Control

[Penugasan G1–G3](DEVELOPMENT_TASKS.md) · [Brief Gemini](../GEMINI.md) · [Worker](AUTONOMOUS_CORE.md)

Tujuan halaman `/mission-control` adalah menjawab apakah data masih segar, mengapa bot berhenti dan kapan keputusan terakhir dibuat.

## M8 · Pemantauan seluler

Gunakan [kontrak pemantauan](M8_MONITORING.md) untuk ringkasan sesi dan pengaturan tautan Telegram. Laporan bersifat baca-saja. Kontrol web tetap mengikuti kontrak C3 dan validasi server yang ada.

## G1 · Sumber yang sudah ada di FastAPI

| Sumber | Tampilan | Batas interpretasi |
| --- | --- | --- |
| [GET /healthz](../custom/api/runtime.py) | Status API, jenis DB, flag paper-only dan listener Redis | Jenis DB tidak membuktikan koneksi. Redis opsional. |
| [GET /readyz](../custom/api/runtime.py) | Kesiapan setelah kueri DB | Bila permintaan gagal, tulis “Kesiapan belum terverifikasi” dan waktu sukses terakhir. |
| [GET /api/v1/markets/latest](../custom/api/routers/markets.py) | Waktu snapshot bila tersedia | Snapshot lama tidak membuktikan worker mati. |
| [GET /api/v1/portfolio](../custom/api/routers/portfolio.py) | Ekuitas dan posisi akun aktif | Hanya saat login. Hapus data lama saat sesi berubah. |

Periksa apakah rute dapat dijangkau melalui konfigurasi web yang aktif. Gunakan klien API proyek. Jangan hardcode localhost. Bedakan loading, kosong, gagal dan kedaluwarsa. Sediakan coba lagi, label teks selain warna, navigasi keyboard dan tata letak satu kolom pada ponsel. Hindari polling tumpang tindih. Saat tab tersembunyi hentikan penyegaran berkala.

## G2 · Kontrak status C2

[Router FastAPI](../custom/api/routers/automation.py) melayani kontrak ini. Semua rute berikut membutuhkan sesi. Contoh ini untuk dokumentasi dan fixture tes saja.

`GET /api/v1/automation/status` mengembalikan satu ringkasan akun.

```json
{
  "state": "stopped",
  "mode": "observe",
  "version": 1,
  "heartbeat_at": null,
  "stale_after_seconds": 120,
  "strategy": null,
  "next_evaluation_at": null,
  "last_decision": null,
  "reason": "never_started",
  "allowed_actions": [],
  "ai_usage": null
}
```

Waktu memakai ISO 8601 UTC. Nilai null berarti belum tersedia. Ambang kedaluwarsa berasal dari server. Jika heartbeat terlambat, tandai stale tanpa menimpa state server. Saat tersedia, ai_usage berisi currency, spent_today, spent_month, daily_limit dan monthly_limit dalam satu mata uang. Jangan menaksir biaya tanpa tarif.

`GET /api/v1/automation/events?limit=20` mengembalikan items dan next_cursor. Gunakan cursor untuk halaman berikutnya. Urutkan terbaru dahulu, hapus duplikat berdasarkan id. Tiap item memiliki id, occurred_at, kind, symbol, reason dan decision_id yang boleh null. Gunakan ringkasan aman tanpa prompt mentah.

## G3 · Perintah C3

`POST /api/v1/automation/actions` menerima action (start, pause, resume atau emergency_stop), request_id unik dan expected_version. Server memeriksa sesi, versi, izin transisi serta request_id. Kirim ulang permintaan yang sama dengan ID yang sama saat timeout. Tampilkan status baru hanya setelah konfirmasi server.

- 401 menghapus data akun. 403 menonaktifkan tindakan. 409 meminta pembacaan ulang status. Saat 5xx atau koneksi putus, tampilkan hasil belum diketahui.
- Nonaktifkan tombol saat permintaan berlangsung atau tindakan tidak ada di allowed_actions. Konfirmasi emergency_stop dengan penjelasan dampak pada posisi terbuka.
- Tombol bot tidak boleh menggunakan endpoint reset atau kill-switch portofolio sebagai pengganti. Uji dua tab, klik berulang dan sesi berganti.


## Integrasi M6.5

Baca [tabel status](OPERATIONS_M65.md#membaca-status) dan [anggaran](OPERATIONS_M65.md#anggaran-ai-opsional). Start dan Resume mengosongkan heartbeat sampai runner benar-benar bekerja. Gunakan `mode` eksplisit saat Start, terutama jika mode terakhir adalah paper. Setelah emergency stop, kirim `acknowledge_emergency_stop: true` hanya dengan persetujuan pengguna. Harga posisi yang ditandai `mark_stale` harus terlihat kedaluwarsa. Gunakan `funding_usd` sebagai nilai bertanda.

## M12 · Live Paper BTC 24 jam

Panel [Live Paper](../web/components/mission-control/forward-paper-panel.tsx) di `/mission-control#live-paper` tampil saat portofolio pemilik tersedia. [Klien](../web/lib/api/forward-paper.ts) memakai sesi dan CSRF Asteria. Identitas berasal dari sesi. Header `x-asteria-account` hanya untuk mendeteksi tab dengan akun lama.

| Rute | Fungsi |
| --- | --- |
| `GET /api/v1/m12/status` | Memeriksa kesiapan dan hasil privat. Pembacaan tidak memulai uji. |
| `POST /api/v1/m12/start` | Membuat satu jadwal per akun setelah persetujuan atau mengembalikan jadwal yang sudah ada. |
| `POST /api/v1/m12/stop` | Menghentikan uji yang berjalan. Konfirmasi di panel diperlukan. |

Lihat [protokol](M12_LIVE_PAPER.md) untuk batas penggunaan Gemini, penjadwalan, perlindungan sesi dan cara membaca hasil. Ekuitas kedua jalur adalah saldo virtual uji. Kontrol bot, data portofolio utama dan Telegram tetap independen.
