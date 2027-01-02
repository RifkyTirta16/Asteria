# M11 · Gemini publik melalui BYOK Vercel

Preview mengukur keputusan Gemini 3.5 Flash-Lite sebagai penyaring 24 sinyal historis pada [empat periode M11](M11_LOCAL_AI_LAB.md). Tidak ada order bursa, perubahan akun simulasi, worker, notifikasi atau perubahan skema. Halaman produksi dan AI Desk tetap terpisah. Ini adalah uji protokol M11, sehingga hasilnya tidak mengukur seluruh sistem AI Desk yang memakai prompt berbeda.

## Menjalankan pengujian

1. Buka URL Preview yang terverifikasi di proyek Vercel Asteria. Jika Vercel meminta autentikasi, masuk ke tim yang memiliki proyek tersebut.
2. Masuk dengan akun Asteria pemilik BYOK Gemini. Tidak perlu memasukkan kunci di halaman ini. Kunci hanya dibuka dalam proses server ketika sinyal akan dinilai.
3. Pilih **Uji 24 sinyal** dan biarkan halaman aktif. Ada jeda minimal 13,5 detik antarpermintaan di halaman. Jika sesi berakhir, login lagi untuk memeriksa status. Halaman akan menawarkan kelanjutan jika tidak ada kegagalan atau klaim yang belum selesai.
4. Baca jumlah menang, rugi, transaksi ditutup, win rate, hasil bersih simulasi dan penurunan maksimum. Jika tidak ada posisi, win rate tidak terdefinisi. Apabila proses terhenti, hanya periode lengkap sebelum kegagalan yang dibandingkan dan diberi label parsial. Hasil parsial tidak mewakili semua 24 sinyal.

Win rate dihitung dari transaksi untung dibagi seluruh transaksi ditutup. Sinyal HOLD tidak masuk penyebut. Setiap periode dimulai dengan saldo USD 10.000. Hasil bersih memperhitungkan pergerakan harga, fee, slippage dan funding. Kuota dan biaya panggilan Google terpisah. Berdasarkan [arsip lokal](../custom/reports/m11_local_ai.md), acuan tanpa AI menghasilkan 11 kemenangan dari 24 transaksi dan Qwen 2.5 Coder menghasilkan 4 kemenangan dari 10 transaksi. Belum ada hasil Gemini sampai evaluasi terautentikasi dijalankan.

## Batas teknis

- Backend memeriksa sesi, asal permintaan, CSRF, urutan dan status klaim di `audit_logs`. Klaim disimpan sebelum inferensi agar permintaan ulang tidak menghabiskan kuota dua kali. Hanya pemilik dapat menggunakan BYOK-nya. Satu pengujian per akun untuk versi ini dengan maksimum 24 panggilan, satu per sinyal.
- Payload hanya berisi instruksi M11 dan fitur pasar yang dibekukan. Label `analyst` dan `skeptic` harus lolos validasi. Hanya `support` dan `clear` yang diteruskan ke simulator. Tidak ada fallback. Error provider menghentikan rangkaian. Riwayat hanya menyimpan kategori, hitungan token, waktu atau kode kegagalan untuk setiap nomor sinyal.
- [Mode keluaran JSON Gemini](https://ai.google.dev/api/generate-content) menggunakan maksimal 192 token keluaran per sinyal dan tingkat pemikiran minimal. Laporkan hasil hanya saat seluruh jawaban yang dinilai valid.
- Uji otomatis memakai database sementara, akun sintetis, dan tiruan jaringan. Pemutaran ulang arsip Qwen memverifikasi jalur perhitungan. Keduanya tidak menggunakan kuota pengguna.

## Menyiapkan paket dari checkout ini

Gunakan folder keluaran baru. Lokasi sumber harus berisi keempat bundle M10 asli. Skrip memverifikasi sidik data, menyalin data pasar publik serta modul yang dibutuhkan, dan berhenti sebelum deployment.

```sh
python -m custom.scripts.package_m11_preview --datasets /path/to/m10_datasets --out runtime/m11-preview
```

Entrypoint paket adalah `custom.api.m11_preview:app`. Gunakan hanya target Preview terproteksi dengan konfigurasi Preview proyek yang sudah ada. Jangan mengambil nilai konfigurasi ke laptop. Jangan mengganti domain produksi. Status 200 pada `/healthz` membuktikan bundle dan skema tersedia. Akses BYOK baru terverifikasi setelah pemilik masuk dan model menjawab.
