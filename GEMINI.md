# Gemini · Asteria

Baca [AGENTS.md](AGENTS.md), [aturan web](web/AGENTS.md), [roadmap](ROADMAP.md) dan [pembagian tugas](docs/DEVELOPMENT_TASKS.md). Ikuti tugas yang diminta pengguna. Panduan berikut berlaku untuk G1.

## G1 · Mission Control tahap pertama

1. Periksa branch, HEAD dan status lokal. Gunakan checkout sendiri dari main terbaru pada branch `tirta/mission-control`. Pertahankan pekerjaan pihak lain. Catat status G1 di daftar tugas.
2. Baca [spesifikasi](docs/MISSION_CONTROL.md) dan pelajari pola navigasi, sesi, klien API serta pemutakhiran data yang sudah ada. Periksa panduan Next.js lokal sesuai [aturan web](web/AGENTS.md).
3. Tambahkan halaman `/mission-control` dan tautan navigasi. Tampilkan status API, kesiapan database, waktu pemeriksaan dan kondisi koneksi. Gunakan hanya sumber yang tersedia. Bila proxy web tidak menyediakan rute kesehatan, catat hambatan bagi Codex dan tampilkan status tidak tersedia.
4. Siapkan panel aktivitas, bot, performa dan anggaran AI. Sembunyikan data pribadi saat sesi tidak ada. Tampilkan penjelasan singkat untuk data yang belum tersedia. Nonaktifkan seluruh perintah bot. Jangan panggil endpoint usulan.
5. Gunakan komponen kecil, tipe ketat dan tampilan konsisten dengan Asteria. Hindari paket baru. Batasi perubahan pada web dan baris G1. Jangan sentuh mesin, API backend, database, CI atau aturan risiko.
6. Tambahkan tes Playwright untuk status sehat, gagal, sesi berakhir, data kosong, kontrol nonaktif dan layar ponsel. Fixture hanya di tes. Jalankan pemeriksaan frontend di [panduan tes](docs/TESTING.md).
7. Laporkan perubahan, hasil tes, kendala, field API yang diperlukan dan tangkapan layar bila tersedia. Tunggu instruksi sebelum memublikasikan perubahan. Jangan merge ke main atau deploy.

G2 dan G3 menunggu penugasan berikutnya. Asteria selalu paper-only.
