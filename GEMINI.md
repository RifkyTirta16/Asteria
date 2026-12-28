# Prompt Gemini · UI Asteria M6.5

Kerjakan UI Mission Control dan Arena untuk M6.5 secara bertahap sampai teruji. Pertahankan alur yang sudah berjalan dan desain terminal Asteria. Pengguna memilih Gemini untuk UI. Codex menangani backend, ledger dan pengujian mesin. Seluruh aktivitas trading tetap simulasi.

## Sebelum mengedit

Baca [AGENTS.md](AGENTS.md), [aturan web](web/AGENTS.md), panduan Next.js yang terpasang di `web/node_modules/next/dist/docs`, [roadmap](ROADMAP.md), [tugas](docs/DEVELOPMENT_TASKS.md), [operasi M6.5](docs/OPERATIONS_M65.md), [Mission Control](docs/MISSION_CONTROL.md) dan [kontrak Arena M6](docs/REGIME_STUDY.md).

Periksa `git status -sb` dan basis checkout. Gunakan branch `tirta/regime-study-m6` dari GitHub sebagai basis UI selama perubahan belum masuk ke `main`. Pastikan checkout memuat `custom/workers/automation_runner.py`, migrasi `fb06` dan rute studi rezim. Saat bekerja paralel, gunakan checkout terpisah untuk branch UI. Pertahankan perubahan UI yang sudah ada. Jangan reset, stash, menimpa atau memasukkan perubahan pihak lain ke commit. Batasi perubahan pada web dan catatan tugas Gemini. Koordinasikan kebutuhan perubahan API dengan Codex.

## Tahap 1 · Status bot di Mission Control

- Pertahankan klien `@/lib/api`, sesi, CSRF, polling saat tab aktif, deduplikasi event, `allowed_actions`, versi dan idempotensi request yang sudah ada.
- Bedakan perintah Start diterima, worker belum memberi heartbeat, heartbeat kedaluwarsa, data pasar belum siap, keputusan HOLD dan jeda. Baca `state`, `reason`, `heartbeat_at`, `stale_after_seconds`, `next_evaluation_at` dan `last_decision`. Jangan menyatakan bot sehat hanya karena `running`. Gunakan terjemahan alasan dari tabel panduan operasi. Pastikan Emergency Stop tetap tersedia ketika diizinkan server.
- Pertahankan observe sebagai pilihan aman. Tampilkan mode sebelum Start dan minta konfirmasi eksplisit untuk paper. Emergency Stop memblokir entry dan tidak melikuidasi posisi. Jangan mengirim pengakuan restart otomatis.
- Pada jurnal, tandai evaluasi `ledger_v1` saat posisi ditutup dan `horizon_v1` tanpa transaksi. PnL null tetap kosong. Hindari penghitungan ganda jika ada evaluasi manual. Tampilkan funding bertanda dan penanda harga kedaluwarsa bila respons posisi memuatnya.

## Tahap 2 · FIX-10, anggaran advisor

1. Tambahkan formulir pada Mission Control menggunakan `GET /api/v1/automation/ai-usage` dan `PUT /api/v1/automation/ai-policy`. Gunakan klien bertipe dan header CSRF. Ambil nilai awal dari server dan perbarui sesudah respons sukses. Jangan menyalakan atau menyimpan pengaturan otomatis saat halaman dibuka.
2. Dukung `ai_enabled`, `ai_requires_opinion`, `advisor_provider` (gemini, openai, deepseek atau null), limit harian dan bulanan USD serta retensi 7–365 hari. Bedakan nol, nilai kosong, limit positif serta `clear_daily_limit` dan `clear_monthly_limit`. Harian tidak boleh melebihi bulanan. Tautkan ke pengaturan BYOK yang ada. Jangan meminta atau menyimpan kunci baru di komponen ini.
3. Terangkan bahwa panggilan berbayar butuh provider eksplisit, kunci aktif, kedua limit positif dan persetujuan pengguna. Mode observe juga bisa memakai AI. Saat AI wajib tidak tersedia, bot HOLD. Bila opsional, evaluasi deterministik bisa lanjut. Tampilkan estimasi biaya dan reservasi tertahan secara terpisah tanpa menjumlahkan dua kali. Jelaskan cakupan biaya hanya untuk advisor worker.
4. Periksa status menyimpan, validasi, kuota habis, timeout, 400/401/403/422, offline dan sesi berganti. Jangan izinkan klik ganda atau menampilkan data akun sebelumnya. Pertahankan fitur ekspor dan hapus memori.

## Tahap 3 · FIX-11, studi rezim M6

- Di `/arena`, tambahkan aksi untuk run tersimpan yang dipilih. Panggil `POST /api/v1/arena/runs/{run_id}/regime-study` tanpa body hanya setelah klik, dengan sesi dan CSRF. Hindari polling. Abaikan respons lama saat sesi atau run berubah.
- Mulai dari `out_of_sample`. Bandingkan baseline dan kandidat untuk return neto, drawdown, jumlah transaksi, biaya dan funding. Tampilkan periode UTC dan perubahan dalam poin persentase. Sediakan `in_sample` terpisah.
- Bedakan `market_counts` dari `veto_counts`. Tampilkan alasan, simbol, arah dan waktu pada `blocked_entries`. Tangani hasil tanpa veto, sampel kecil, data tidak lengkap, 409, 429, sesi berakhir dan gangguan jaringan. [Contoh respons](custom/reports/regime_study_30d.json) hanya untuk memahami kontrak atau membuat fixture tes. Jangan memasukkan data contoh ke aplikasi.
- Tegaskan status eksperimen. Jangan membuat tombol promosi strategi, kontrol live atau klaim profit. Pertahankan pemilihan run, grafik, perbandingan dan verifikasi replay M5.

## Syarat selesai

Tambahkan Playwright desktop dan ponsel untuk semua tahap. Periksa fokus keyboard, label teks, perubahan akun, respons lambat, klik ganda dan overflow. Jalankan typecheck, lint, format:check, build dan seluruh tes browser sesuai [README](README.md#pengujian). Uji integrasi dengan API asli, database sementara dan mode observe. Gunakan mock HTTP di tes provider berbayar. Jangan memakai kunci pribadi atau database utama. Periksa bahwa simulasi putus WebSocket hanya menutup koneksi bursa.

Laporkan file yang berubah, hasil tes termasuk yang gagal atau dilewati, bukti desktop dan ponsel, serta kekurangan kontrak. Perbarui hanya baris Gemini di [daftar tugas](docs/DEVELOPMENT_TASKS.md). Tunggu instruksi sebelum commit, push, merge, atau deploy.
