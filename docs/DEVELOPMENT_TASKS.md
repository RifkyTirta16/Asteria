# Pembagian tugas Gemini dan Codex

[Roadmap](../ROADMAP.md) · [Kontrak integrasi](MISSION_CONTROL.md) · [Tes](TESTING.md)

Rencana per 27 Desember 2026. Dokumentasi siap. Belum ada pekerjaan implementasi yang diklaim di daftar ini.

## Mulai paralel

| ID | Penanggung jawab | Status | Hasil dan bukti yang diminta |
| --- | --- | --- | --- |
| C1 | Codex | Completed | Branch `tirta/autonomous-core` (2026-12-27). Menambah `test_c1_risk_ledger_matrix.py` (8 skenario matriks risiko CLI & web) sebelum perbaikan; memperbaiki bug false drawdown saat margin terkunci, lantai ekuitas isolated & bankruptcy cap pada web ledger, `orm_positions_to_domain`, validasi non-finite, dan klaim atomik tiket Copilot. Bukti: `ruff check custom` bersih, 50/50 tes terarah lulus. |
| G1 | Gemini | Planned | Buat halaman /mission-control, navigasi, status API dan kesiapan DB. Tampilkan kondisi kosong untuk bot. Uji layar ponsel, desktop dan kegagalan jaringan. |
| C2 | Codex | Completed | Branch `tirta/autonomous-core` (2026-12-27). Migrasi Alembic `fb03` (SQLite & PostgreSQL), 5 tabel otomasi, `AutomationRepository`, worker observasi `custom/workers/autonomous_core.py`, serta endpoint `GET /api/v1/automation/status` & `/events` dengan paginasi cursor dan isolasi `user_id`. Bukti: `ruff` bersih, `test_c2_autonomous_core.py` 4/4 lulus (upgrade/downgrade `fb03`, perebutan 2 worker, crash/lease takeover, rekonsiliasi restart, isolasi 2 akun). |
| G2 | Gemini | Planned | Setelah G1, gunakan tipe kontrak untuk timeline, biaya dan status kedaluwarsa. Uji fixture di Playwright. Hubungkan API saat C2 tersedia. |
| C3 | Codex | Completed | Branch `tirta/autonomous-core` (2026-12-27). Menambah `POST /api/v1/automation/actions` dengan CSRF, idempotensi `request_id`, penguncian versi optimis (`409`), validasi transisi & ack `emergency_stop` (`403`), verifikasi data segar untuk `resume`, serta jalur order simulasi paper opt-in (default tetap `stopped`/`observe`). Bukti: `ruff` bersih, AST & paper-only safety audit lulus, 205/205 tes offline pytest lulus (`test_c3_automation_actions_and_paper.py` 2/2 + regresi penuh). |
| G3 | Gemini | Planned | Setelah C3, aktifkan kontrol yang didukung server. Uji klik ganda, konflik versi, sesi kedaluwarsa dan konfirmasi berhenti. |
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
