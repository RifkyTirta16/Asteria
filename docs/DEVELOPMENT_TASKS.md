# Pembagian tugas Gemini dan Codex

[Roadmap](../ROADMAP.md) · [Kontrak integrasi](MISSION_CONTROL.md) · [Tes](TESTING.md)

Rencana per 27 Desember 2026. Dokumentasi siap. Belum ada pekerjaan implementasi yang diklaim di daftar ini.

## Mulai paralel

| ID | Penanggung jawab | Status | Hasil dan bukti yang diminta |
| --- | --- | --- | --- |
| C1 | Codex | Planned | Tambah tes [risiko](RISK_MANAGEMENT.md) sebelum mengubah mesin. Catat perbedaan CLI dan web, perbaiki kasus yang terkonfirmasi, jalankan regresi. |
| G1 | Gemini | Completed | Branch `tirta/mission-control` (2026-12-27, base `febc9d6`). Halaman `/mission-control`, tautan navigasi, telemetri `/healthz`, `/readyz`, `/api/v1/markets/latest`, `/api/v1/portfolio`, panel bot nonaktif, aktivitas, performa, anggaran AI, dan jeda polling saat tab tersembunyi selesai. Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 10/10 lulus (`mission-control.spec.ts` 8/8 + regresi `terminal-offline.spec.ts` 2/2), verifikasi proxy lokal `/healthz` & `/readyz` HTTP 200. |
| C2 | Codex | Planned | Setelah C1, buat migrasi, worker observasi dan API status per akun. Buktikan pemulihan dan isolasi dua akun. |
| G2 | Gemini | Completed | Branch `tirta/mission-control` (2026-12-27, setelah G1 `bb2f365`). Klien kontrak C2 (`GET /api/v1/automation/status` & `/events`), deteksi staleness heartbeat berbasis ambang server tanpa menimpa `state`, timeline terbaru-dahulu dedup ID dengan paginasi cursor & filter, meter biaya/kuota AI satu mata uang, fallback pre-C2 `404`, isolasi sesi/akun, dan tombol bot tetap nonaktif hingga G3/C3 selesai (tersambung otomatis saat C2 Codex rilis). Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 12/12 lulus (`mission-control.spec.ts` 10/10 + regresi `terminal-offline.spec.ts` 2/2). |
| C3 | Codex | Planned | Setelah C2, uji idempotensi, penguncian, kontrol dan order simulasi pada database sementara. Pertahankan default nonaktif. |
| G3 | Gemini | Completed | Branch `tirta/mission-control` (2026-12-27, setelah G2 `f8a338e`). Mengaktifkan kontrol server-terkonfirmasi (`POST /api/v1/automation/actions`) dengan `request_id` idempoten, retry ID sama saat timeout/5xx, `expected_version` (`409` reload), `403` nonaktif, `401` hapus data akun, dialog konfirmasi `emergency_stop` dengan dampak posisi terbuka, dan gerbang ack restart. Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 15/15 lulus (`mission-control.spec.ts` 13/13 termasuk klik ganda & 2-tab `409` + regresi `terminal-offline.spec.ts` 2/2). |
| I1 | Codex dan Gemini | Planned | Uji integrasi G3 + C3. Cocokkan jurnal dengan ledger, simulasi restart dan catat run CI sebelum rilis. |

Status yang digunakan adalah Planned (antrean), In Progress (sedang dikerjakan), Blocked (tulis penyebab), Experimental (riset terpisah), Completed (sertakan bukti). Saat mulai, tambahkan branch dan tanggal ke baris tugas. Saat selesai, tautkan commit atau PR beserta hasil tes. Perbarui hanya baris sendiri untuk mengurangi konflik.

## Batas perubahan

- **Gemini** bekerja pada branch `tirta/mission-control` di `web/app`, `web/components`, `web/lib` dan `web/tests`. Baca [panduan web](../web/AGENTS.md). Pertahankan gaya visual, navigasi dan aksesibilitas keyboard. Jangan mengubah backend, CI atau aturan risiko.
- **Codex** bekerja pada branch `tirta/autonomous-core` di `custom/engine`, `custom/storage`, `custom/workers`, `custom/api` dan `custom/tests`. Jaga kompatibilitas CLI dan rute lama. Koordinasikan perubahan kontrak dengan Gemini sebelum mengubah tipe respons.
- Gunakan checkout terpisah saat bekerja bersamaan. Mulai dari main terbaru, cek perubahan lokal, dan jangan berganti branch di checkout yang sedang digunakan pihak lain. Gunakan draft PR per bagian. Tinjau perubahan dependensi dan migrasi secara terpisah.
- Codex memelihara kontrak HTTP di [Mission Control](MISSION_CONTROL.md). Gemini mencatat kebutuhan field tambahan di PR. Sepakati contoh respons dan tes sebelum kedua sisi mengandalkannya.
- Saat serah terima, tulis ID tugas, commit, file penting, perintah tes dan hasil, keterbatasan serta langkah berikutnya. Pastikan perubahan bisa dibatalkan tanpa menghapus data pengguna.

## Setelah integrasi

| Area | Codex | Gemini |
| --- | --- | --- |
| Jurnal dan AI | Penyimpanan, redaksi, batas biaya | Riwayat, filter dan detail alasan |
| Arena, rezim dan replay | Dataset, simulasi dan metrik | Perbandingan, grafik dan kontrol waktu |
| Operasi | Pemulihan, notifikasi dan pemantauan | PWA, status koneksi dan tampilan seluler |
