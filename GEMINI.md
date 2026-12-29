# Prompt Gemini · Implementasi UI M8 Asteria

Kerjakan UI pemantauan seluler, pengaturan Telegram dan PWA Asteria secara bertahap. Uji setiap tahap sebelum lanjut. Pertahankan gaya terminal gelap, bahasa Indonesia, aksesibilitas keyboard, keterbacaan ponsel dan seluruh fitur M1–M7. Semua aktivitas trading tetap paper-only.

## Mulai dari kontrak yang benar

Baca [AGENTS.md](AGENTS.md), aturan lokal `web/AGENTS.md`, [roadmap](ROADMAP.md), [tugas M8](docs/DEVELOPMENT_TASKS.md), [kontrak HTTP M8](docs/M8_MONITORING.md), [Mission Control](docs/MISSION_CONTROL.md) dan panduan versi Next.js terpasang di `web/node_modules/next/dist/docs/app/guides/progressive-web-apps.md`. Periksa `git status -sb` dan basis checkout sebelum menyentuh file.

Backend disiapkan di `tirta/m8-monitoring`, berawal dari `main` di `471dc85`. Pastikan checkout benar-benar memuat `custom/api/routers/monitoring.py`, migrasi `fb07` dan panduan M8. Branch yang baru dibuat dapat belum memuat perubahan lokal yang belum di-commit. Jika bekerja paralel, gunakan checkout terpisah dari commit yang berisi backend M8. Jangan reset, stash atau menimpa pekerjaan pihak lain. Batasi perubahan pada web, tes UI, dan catatan tugas. Catat kekurangan kontrak untuk Codex. Jangan membuat API pengganti.

## M8-UI-1 · Pemantauan mobile baca-saja

1. Tambahkan klien bertipe di `web/lib/api/monitoring.ts` dan ekspor dari `web/lib/api.ts`. Gunakan `apiRequest` dengan sesi cookie, CSRF, satu refresh sesi dan AbortSignal. Hindari fetch duplikat. Periksa `web/lib/use-data-refresh.ts`, `web/lib/mission-control.ts`, `web/lib/formatters.ts` dan komponen di `web/components/mission-control`.
2. Integrasikan ringkasan `GET /api/v1/monitoring/status` ke Mission Control dengan prioritas layar kecil. Tampilkan PAPER ONLY, mode, state, heartbeat, waktu pembaruan, kill switch, Emergency Stop dan jumlah posisi. Pisahkan status worker Telegram dari worker otomasi. Bedakan angka nol, data kosong, menunggu, stale, degraded, sesi tamu dan koneksi putus. Tidak ada data contoh di aplikasi.
3. Gunakan polling terukur hanya saat halaman terlihat dan sesi aktif, segarkan saat online atau kembali ke tab. Batalkan permintaan lama, abaikan respons dari sesi sebelumnya dan kosongkan data privat ketika logout, sesi berakhir atau akun berganti. Jangan tampilkan status sehat dari data lama. Jangan tambahkan jalur kontrol baru. Pertahankan semua kontrol C3, konfirmasi, pemeriksaan versi dan idempotensi di panel lama.

## M8-UI-2 · Hubungkan Telegram di Pengaturan

- Buat panel Telegram pada `/settings` dan tautan dari Mission Control. Tampilkan state server dan instruksi singkat. Saat `available=false`, terangkan bahwa worker belum siap. Pertahankan opsi mematikan notifikasi atau mencabut akses jika sudah linked. Jangan meminta token bot, chat ID, ID pengguna atau kunci BYOK.
- Setelah klik pengguna, lakukan `POST /api/v1/monitoring/telegram/pair` tanpa body. Tampilkan batas waktu lima menit berdasarkan `expires_at` dan tautan eksplisit ke `start_url`. Validasi origin persis `https://t.me`, gunakan `rel="noreferrer noopener"` dan hindari prefetch. Simpan URL hanya di memori komponen. Jangan menempelkan URL atau kode ke alamat halaman, analytics, clipboard otomatis atau log.
- Minta pemilik membuka chat pribadi dan menekan Start. Tampilkan input kode 16 karakter heksadesimal saat `awaiting_confirmation`. Kirim `POST /api/v1/monitoring/telegram/confirm` dengan `{code}`. Lindungi input dari penyimpanan otomatis. Jangan mengirim kode tanpa klik. Bersihkan rahasia ketika sukses, kedaluwarsa, putus sesi atau pindah akun. Jika tab dimuat ulang sebelum selesai, tawarkan buat ulang atau batalkan.
- Notifikasi default mati. Lakukan `PUT /api/v1/monitoring/telegram/preferences` dengan `{notifications: boolean}` setelah tindakan eksplisit. Tampilkan `delivery_failed` sebagai gangguan pengiriman, sertakan cara meminta `/status` dan mencabut lewat `/unlink`. Minta konfirmasi sebelum pemutusan dari web lewat `DELETE /api/v1/monitoring/telegram`. Gunakan DELETE juga untuk membatalkan pairing tertunda.
- Cegah klik ganda. Setelah operasi sukses atau hasil jaringan meragukan, baca ulang status. Tangani 401, 403, 409, 422, 429, 503, timeout dan offline. Jangan ulangi mutasi secara diam-diam atau antrekan perintah untuk dikirim nanti.

## M8-UI-3 · PWA dengan halaman offline privat

- Gunakan manifest Next.js, ikon Asteria orisinal 192 dan 512 px serta varian maskable, nama singkat, theme color, display standalone dan start URL yang sesuai. Pastikan rute awal aman bagi tamu. Tawarkan instalasi hanya jika didukung dan beri petunjuk manual ketika relevan. Hindari notifikasi Web Push dan permintaan izin browser karena notifikasi M8 menggunakan Telegram.
- Daftarkan service worker pada build produksi di secure context. Beri versi cache khusus Asteria dan hapus hanya cache Asteria yang sudah usang. Hindari caching menyeluruh. Izinkan hanya aset publik statis yang dipilih, misalnya ikon dan halaman offline generik. Navigasi online harus selalu ke jaringan. Saat gagal, tampilkan halaman offline generik tanpa status akun, harga, posisi, tombol trading atau informasi sebelumnya.
- Jangan simpan atau layani ulang API apa pun, health, readiness, RSC, HTML privat, WebSocket, request berparameter, origin asing, non-GET, cookie, BYOK, kode, link pemasangan atau data akun dari cache. Header no-store saja tidak cukup untuk Cache Storage. Jangan gunakan localStorage, IndexedDB atau sessionStorage untuk data privat. Uji juga restore dari Back/Forward, pergantian akun, logout antar-tab dan berakhirnya sesi saat halaman tersembunyi. Cegah pengiriman aksi apa pun saat offline.
- Pertahankan rewrite Next.js, rute Vercel, WebSocket dan pemuatan history Terminal. Pastikan pembaruan service worker tidak mengganggu transaksi yang sedang menunggu konfirmasi.

## M8-UI-4 · Bukti sebelum serah terima

1. Tambahkan Playwright untuk desktop dan lebar 360–390 px. Uji keyboard, fokus dialog, overflow, data kosong, polling, kegagalan, kode salah dan kedaluwarsa, klik ganda, penggantian akun, respons lambat, pencabutan ketika worker mati, serta kemampuan membaca laporan ketika notifikasi mati. Fixture hanya di tes.
2. Uji build produksi dengan service worker aktif. Periksa manifest, cakupan worker, isi seluruh cache Asteria, logout, reload offline, Back, dan online kembali. Buktikan tidak ada data akun A setelah login akun B dan tidak ada operasi tulis yang dikirim ulang. Pisahkan tes intersepsi API dari tes service worker nyata. Masukkan suite baru ke pemeriksaan CI web atau laporkan penyesuaian yang diperlukan.
3. Jalankan `npm run typecheck`, `npm run lint`, `npm run format:check`, `npm run build` dan semua tes browser dari `web/` sesuai [README](README.md#pengujian). Uji dengan API asli dan database sementara. Jangan memakai akun utama, token asli, layanan berbayar atau mengirim Telegram sungguhan. Ulangi regresi Terminal, Mission Control, Arena dan replay M7.
4. Perbarui tugas M8 dan laporkan file, bukti, jumlah tes, batasan serta cara menguji. Tandai langkah yang masih tertunda. Serahkan hasil di branch UI tanpa merge atau deploy otomatis.

[Arsip prompt M6.5](https://github.com/RifkyTirta16/Asteria/blob/471dc85aee0752a9b0e9e336c2cb2ad8cf27fa00/GEMINI.md)
