# Autonomous Core · M2 dan M6.5

[Penugasan](DEVELOPMENT_TASKS.md) · [Risiko](RISK_MANAGEMENT.md) · [Status dan kontrol](MISSION_CONTROL.md)

[Worker otomasi](../custom/workers/automation_runner.py) berjalan terpisah dari [pengumpul pasar](../custom/workers/market_ingestor.py). Mulai dalam keadaan stopped. Mode observe menghasilkan jurnal tanpa mengubah saldo. Mode paper memerlukan aktivasi eksplisit setelah C1–C3 lulus.

Ikuti [panduan operasional](OPERATIONS_M65.md) untuk launcher, kesegaran, backup dan AI. Selama gangguan snapshot sementara, status running mempertahankan intent pengguna. Alasan dan event menjelaskan pemblokiran entry. Status degraded yang tersimpan memerlukan pemulihan lewat Pause dan Resume.

## Satu siklus

1. Ambil konfigurasi akun uji dan candle BTC 1h terakhir yang sudah tertutup. Validasi urutan waktu, kelengkapan dan kesegaran. Catat alasan jika data tidak valid.
2. Klaim satu kesempatan evaluasi dengan kunci unik akun, identitas bot, simbol, interval dan waktu tutup UTC. Simpan versi strategi bersama keputusan. Mengganti konfigurasi tidak membuka kesempatan kedua pada candle yang sama.
3. Ingestor menangani pembaruan posisi dan funding menggunakan harga valid. Hitung sinyal deterministik dan simpan HOLD bila tidak ada peluang. AI opsional tidak memiliki izin eksekusi.
4. Kunci status akun, baca ulang saldo, status berhenti dan batas risiko sebelum entry. Jalankan RiskGate. Catat hasil ditolak, observasi atau order paper beserta alasannya.
5. Simpan keputusan akhir, perubahan ledger dan referensi order dalam satu transaksi. Setelah commit, publikasikan aktivitas dan jadwalkan evaluasi berikutnya.

## Transisi dan pemulihan

| State | Perilaku |
| --- | --- |
| stopped | Menunggu start eksplisit. Setelah emergency_stop, periksa penyebab dan minta pengakuan pengguna sebelum start. |
| running | Evaluasi hanya candle tertutup. Periksa mode sebelum order. |
| paused | Hentikan entry, lanjutkan pemantauan risiko posisi terbuka. Resume memerlukan data segar. |
| degraded | Blokir entry ketika data, penyimpanan atau konfigurasi tidak valid. Pulihkan setelah verifikasi dan catat transisi. |

Emergency stop memblokir entry baru di semua state dan tidak melikuidasi posisi otomatis. Sinkronkan dengan transaksi entry melalui kunci akun yang sama. Simpan status melintasi restart. Bila database tidak tersedia, jangan melakukan mutasi saldo.

Gunakan klaim berbatas waktu dan token kepemilikan agar worker lama tidak dapat menyelesaikan klaim yang diambil alih. Saat restart, rekonsiliasi klaim tertunda dengan jurnal dan ledger. Jangan mengeksekusi sinyal lama untuk mengejar candle terlewat. Laporkan celah data untuk replay terpisah.

## Bukti penerimaan

Dua worker berebut satu candle hanya menghasilkan satu keputusan final dan paling banyak satu order. Uji crash sebelum dan sesudah commit, perubahan konfigurasi, stop bersamaan dengan entry, pergantian akun serta operasi tanpa kunci AI. Simpan bukti di [daftar tugas](DEVELOPMENT_TASKS.md).
