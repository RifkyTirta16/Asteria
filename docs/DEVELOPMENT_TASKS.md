# Pembagian tugas Gemini dan Codex

[Roadmap](../ROADMAP.md) · [Kontrak integrasi](MISSION_CONTROL.md) · [Tes](TESTING.md)

Rencana per 27 Desember 2026. Gelombang paralel pertama (C1–C3, G1–G3, dan integrasi I1) selesai dan terverifikasi pada branch `main`.

## Mulai paralel

| ID | Penanggung jawab | Status | Hasil dan bukti yang diminta |
| --- | --- | --- | --- |
| C1 | Codex | Completed | Branch `tirta/autonomous-core` (`3df908a`, 2026-12-27). Menambah `test_c1_risk_ledger_matrix.py` (8 skenario matriks risiko CLI & web) sebelum perbaikan; memperbaiki bug false drawdown saat margin terkunci, lantai ekuitas isolated & bankruptcy cap pada web ledger, `orm_positions_to_domain`, validasi non-finite, dan klaim atomik tiket Copilot. Bukti: `ruff check custom` bersih, 50/50 tes terarah lulus. |
| G1 | Gemini | Completed | Branch `tirta/mission-control` (`bb2f365`, 2026-12-27, base `febc9d6`). Halaman `/mission-control`, tautan navigasi, telemetri `/healthz`, `/readyz`, `/api/v1/markets/latest`, `/api/v1/portfolio`, panel bot nonaktif, aktivitas, performa, anggaran AI, dan jeda polling saat tab tersembunyi selesai. Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 10/10 lulus (`mission-control.spec.ts` 8/8 + regresi `terminal-offline.spec.ts` 2/2), verifikasi proxy lokal `/healthz` & `/readyz` HTTP 200. |
| C2 | Codex | Completed | Branch `tirta/autonomous-core` (`4f20a8b`, 2026-12-27). Migrasi Alembic `fb03` (SQLite & PostgreSQL), 5 tabel otomasi, `AutomationRepository`, worker observasi `custom/workers/autonomous_core.py`, serta endpoint `GET /api/v1/automation/status` & `/events` dengan paginasi cursor dan isolasi `user_id`. Bukti: `ruff` bersih, `test_c2_autonomous_core.py` 4/4 lulus (upgrade/downgrade `fb03`, perebutan 2 worker, crash/lease takeover, rekonsiliasi restart, isolasi 2 akun). |
| G2 | Gemini | Completed | Branch `tirta/mission-control` (`f8a338e`, 2026-12-27, setelah G1 `bb2f365`). Klien kontrak C2 (`GET /api/v1/automation/status` & `/events`), deteksi staleness heartbeat berbasis ambang server tanpa menimpa `state`, timeline terbaru-dahulu dedup ID dengan paginasi cursor & filter, meter biaya/kuota AI satu mata uang, fallback pre-C2 `404`, isolasi sesi/akun, dan tombol bot tetap nonaktif hingga G3/C3 selesai (tersambung otomatis saat C2 Codex rilis). Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 12/12 lulus (`mission-control.spec.ts` 10/10 + regresi `terminal-offline.spec.ts` 2/2). |
| C3 | Codex | Completed | Branch `tirta/autonomous-core` (`6dc8673`, 2026-12-27). Menambah `POST /api/v1/automation/actions` dengan CSRF, idempotensi `request_id`, penguncian versi optimis (`409`), validasi transisi & ack `emergency_stop` (`403`), verifikasi data segar untuk `resume`, serta jalur order simulasi paper opt-in (default tetap `stopped`/`observe`). Bukti: `ruff` bersih, AST & paper-only safety audit lulus, 205/205 tes offline pytest lulus (`test_c3_automation_actions_and_paper.py` 2/2 + regresi penuh). |
| G3 | Gemini | Completed | Branch `tirta/mission-control` (`cbab599`, 2026-12-27, setelah G2 `f8a338e`). Mengaktifkan kontrol server-terkonfirmasi (`POST /api/v1/automation/actions`) dengan `request_id` idempoten, retry ID sama saat timeout/5xx, `expected_version` (`409` reload), `403` nonaktif, `401` hapus data akun, dialog konfirmasi `emergency_stop` dengan dampak posisi terbuka, dan gerbang ack restart. Bukti: `typecheck`, `lint`, `format:check`, `build` (18/18 rute), Playwright 15/15 lulus (`mission-control.spec.ts` 13/13 termasuk klik ganda & 2-tab `409` + regresi `terminal-offline.spec.ts` 2/2). |
| I1 | Codex dan Gemini | Completed | Branch `main` (2026-12-27, merge PR #2 `d4d2b99` + `839972e`). Integrasi live G3 + C3 tanpa mock (FastAPI + Alembic `fb03` + Next.js production + Chromium): verifikasi register/login, `/healthz`, `/readyz`, `/api/v1/markets/latest`, `/api/v1/portfolio`, `START BOT`, siklus worker closed-candle (`CYCLE:completed:OBSERVED`, kecocokan UI & kas `$10,000.00`), konflik 2-tab `HTTP 409` + reload sync, restart FastAPI persisten, `RESUME BOT`, dan modal `EMERGENCY STOP` + ack gate. Bukti suite penuh di `main`: `ruff` bersih, AST & paper-only audit (termasuk `PAPER_AUTOMATION_ONLY`), migrasi `fb03` upgrade/downgrade/upgrade, CLI `--help` OK, `pytest -m 'not live'` 205/205 lulus (4 live dilewati), `typecheck`/`lint`/`format:check`/`build` (18/18 rute) bersih, Playwright 15/15 lulus (`terminal-offline.spec.ts` + `mission-control.spec.ts` ditambahkan ke CI). Catatan: migrasi `fb03` pada PostgreSQL diverifikasi otomatis oleh job CI GitHub Actions. |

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
