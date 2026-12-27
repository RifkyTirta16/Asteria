# Panduan perubahan Asteria

## Batas aplikasi

- Pertahankan mode paper-only dan keputusan risiko deterministik. Semua order simulasi harus melalui aturan risiko yang berlaku. Jangan menaruh kredensial, kunci lokal, database, atau data pribadi di source dan log.
- `FinceptTerminal/` adalah source upstream untuk integrasi desktop. Untuk perubahan Asteria, gunakan `custom/integration/` dan jalur di `upstream.py`. Jika pekerjaan memang menyasar upstream, pisahkan perubahan itu agar bisa ditinjau sendiri.
- Jaga entry point `custom.api.main:app`, `python -m custom.cli` dan import `@/lib/api`. Jika kontrak perlu berubah, perbarui pemanggil, tes, dan dokumentasinya bersama.
- Pertahankan pemisahan data publik dan data per pengguna. Gunakan identitas dari sesi untuk operasi akun. Simpan fixture pasar sintetis di tes. Pada aplikasi, tampilkan kondisi kosong atau data kedaluwarsa secara eksplisit.

## Lokasi kode

- HTTP ada di `custom/api/routers`. Model permintaan ada di `schemas.py`, logika bersama di `services` dan siklus hidup koneksi di `runtime.py`.
- Letakkan logika domain di `custom/engine` dan query di `custom/storage/repos`. Pertahankan ekspor publik `custom/storage/repositories.py`. Gunakan migrasi Alembic yang kompatibel dengan SQLite dan PostgreSQL.
- Komposisi halaman ada di `web/app`. Gunakan komponen per fitur di `web/components`. Periksa `web/lib/formatters.ts`, `use-data-refresh.ts` dan `web/lib/api/` sebelum membuat implementasi baru.
- Untuk perubahan Next.js, baca panduan yang relevan di `web/node_modules/next/dist/docs` sesuai versi terpasang.

## Pemeriksaan

- Lihat `git status` sebelum mengedit agar perubahan paralel tetap utuh.
- Jalankan tes yang menyentuh perubahan terlebih dahulu. Untuk refactor lintas modul, ikuti [pengujian README](README.md#pengujian) dan bandingkan kontrak serta hasil strategi sebelum dan sesudah.
- Gunakan database sementara untuk tes browser. Tes publik bertanda `live` memerlukan internet. Laporkan tes yang dilewati atau gagal beserta penyebabnya.
- Perbarui README dan DEPLOY bila mengganti command, konfigurasi, port atau entry point.

## Koordinasi Gemini dan Codex

Baca [roadmap](ROADMAP.md) dan [daftar tugas](docs/DEVELOPMENT_TASKS.md) sebelum memilih pekerjaan. Gemini menangani web dan Codex menangani backend serta pengujian mesin. Gunakan checkout terpisah untuk pekerjaan paralel. Catat dependensi, perubahan kontrak dan hasil tes pada tugas terkait. [Kontrak Mission Control](docs/MISSION_CONTROL.md) membedakan API tersedia dan usulan. Jangan mengaktifkan kontrol simulasi dari data contoh.
