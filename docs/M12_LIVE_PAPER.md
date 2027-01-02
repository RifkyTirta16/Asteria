# M12 · Dua simulasi BTC selama 24 jam

Uji ini membandingkan strategi `regime_filtered` dengan versi yang disaring Gemini 3.5 Flash-Lite pada data pasar baru. Setiap jalur mulai dengan USD 10.000 virtual. Tidak ada order bursa, perubahan saldo aplikasi, aktivasi bot produksi, atau pesan Telegram. Panel **Live Paper · BTC 24 jam** berada di Mission Control aplikasi utama.

## Cara menggunakan

1. Buka [Mission Control](https://asteria-psi-nine.vercel.app/mission-control#live-paper) dengan akun Asteria pemilik BYOK Gemini. Panel muncul setelah portofolio akun dimuat. Kunci tetap di server dan tidak perlu disalin.
2. Pilih **Mulai simulasi 24 jam** satu kali. Google dapat membebankan biaya sesuai paket pemilik. Batas keras adalah 24 permintaan baru per akun untuk versi uji ini, termasuk permintaan gagal. Jumlah panggilan bisa nol bila tidak ada peluang.
3. Periksa jam mulai dan akhir. Tunggu **Harga awal** sebagai bukti daemon berhasil mengambil harga publik, biasanya dalam satu menit. Bila belum ada, lihat status sebelum mengambil kesimpulan. Menutup tab tidak membatalkan jadwal. Rotasi otomatis sesi tetap melanjutkan uji. Logout, pencabutan sesi atau penghapusan kunci memblokir evaluasi berikutnya.
4. **Hentikan uji** membekukan hasil sementara. Panggilan yang sudah terkirim mungkin tetap memakai kuota. Penghentian tidak mengirim perintah ke bot lain dan tidak membuka uji kedua.
5. Saat uji selesai, periksa candle terlewat, kegagalan penyedia, transaksi ditutup, laba bersih, penurunan maksimum, dan jumlah panggilan. Win rate kosong jika belum ada transaksi ditutup. Jika tugas penutup tidak diterima, tampilan akan menandai hasil belum lengkap.

## Metode

- Penjadwal memeriksa penutupan jam UTC yang datang setelah aktivasi dan sebelum tenggat. Pemeriksaan dilakukan paling cepat 20 detik setelah batas candle. Pemeriksaan yang tertinggal tiga menit dilewati. Tidak ada entry baru setelah tenggat. Kandidat menjelang akhir dapat dilewati agar model sempat menjawab.
- [Pembaca pasar](../custom/research/m12_market.py) memakai [data publik Hyperliquid](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint). Data yang tidak lengkap tidak diganti data contoh. Candle 1 jam dan 4 jam masih berjalan dibuang. Profil deterministik Asteria mengusulkan sisi, stop dan target.
- [Mesin simulasi](../custom/engine/m12_paper.py) membangun ulang dua ledger terpisah dari jurnal yang telah disimpan. Hanya kandidat yang dapat dieksekusi pada kedua jalur yang memerlukan opini Gemini. Portofolio kontrol menentukan peluang bersama seperti pada [M11](M11_GEMINI_PREVIEW.md). Saat kontrol memiliki posisi, tidak ada peluang tambahan di jalur Gemini.
- Prompt dan fitur pasar mengikuti M11. Model hanya bisa menolak atau menyetujui. Hanya `support` bersama `clear` mengizinkan kelanjutan. Hasil invalid, timeout atau kesalahan Google menahan jalur AI. Setelah inferensi, kedua jalur menggunakan harga acuan baru yang sama dan mengulangi RiskGate. Kegagalan memperbarui harga membatalkan entry.
- PaperTrader memakai fee dan slippage masing-masing 5 bps per eksekusi, permintaan leverage 3×, serta RiskConfig bawaan yang membatasi anggaran risiko per transaksi ke 1% ekuitas. Nilai ini membatasi ukuran posisi simulasi. Kerugian aktual simulasi dapat melebihi anggaran karena biaya dan pergerakan harga.
- Ketika ada posisi, pemeriksaan tambahan dijadwalkan setiap lima menit. Rentang low/high candle 1 menit tertutup dipakai untuk mendeteksi likuidasi, stop loss lalu take profit dalam urutan tersebut. Menit awal parsial hanya menyumbang harga tutup agar pergerakan sebelum entry tidak memicu exit. Trailing stop dan estimasi funding menggunakan pemeriksaan per jam. Jika semua pemeriksaan berkala tersedia, interval terpanjang biasanya sekitar lima menit. Saat data terputus interval bisa lebih lebar. Pergerakan di dalam interval yang sama tidak selalu dapat diurutkan.
- Akhir uji menutup sisa posisi virtual dengan harga penutupan menit terakhir yang tersedia sampai batas waktu. Ekuitas dan drawdown dihitung di titik pemeriksaan. Biaya API Google belum termasuk. Uji 24 jam bisa menghasilkan sangat sedikit transaksi. Laporkan hasil dan cakupan bersama.

## Operasi di Asteria

[API privat](../custom/api/routers/m12.py) hanya menerima aktivasi dari sesi aktif dengan proteksi CSRF dan pemeriksaan origin. Setiap uji mengikat satu sesi pemilik dan satu versi kredensial. [Penjadwal](../custom/workers/m12_dispatch.py) memeriksa jadwal aktif setiap 25 detik dalam daemon yang juga menjalankan pemantauan Telegram. [Worker](../custom/workers/m12_forward.py) memeriksa versi jadwal, sesi dan status kunci sebelum menggunakan BYOK. Tidak ada endpoint HTTP untuk memanggil worker secara langsung.

[Repositori M12](../custom/storage/repos/m12.py) menggunakan tabel `audit_logs` yang sudah tersedia. Kunci baris PostgreSQL melindungi aktivasi dan pemrosesan. Klaim pemakaian Gemini dicatat sebelum panggilan eksternal agar pengiriman ulang tidak memakai kuota lagi. Jika proses berhenti setelah reservasi, laporan menandai kegagalan dan tidak mengarang keputusan. Batas waktu tetap mengacu ke awal aktivasi. Saat daemon dimulai ulang, jadwal dibaca kembali dari database. Hanya paket Preview mandiri yang memakai antrean Vercel.

## Pengujian

```sh
.venv/bin/python -m pytest -q custom/tests/test_m12_paper.py custom/tests/test_m11_gemini_preview.py
node --check custom/research/m12_assets/study.js
```

Tes otomatis menggunakan akun sementara, SQLite, waktu uji, data sintetis, antrean dan Google tiruan. Status **berjalan** di halaman, harga awal, dan hasil akhir 24 jam perlu diverifikasi secara terpisah.
