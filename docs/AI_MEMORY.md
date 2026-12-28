# Jurnal keputusan dan memori AI · M4 dan M6.5

[Roadmap](../ROADMAP.md) · [AI Desk saat ini](../custom/engine/ai_desk.py) · [Worker](AUTONOMOUS_CORE.md)

Tujuannya adalah menelusuri alasan keputusan dan mengevaluasi manfaat AI. Jurnal keputusan otomatis mencakup HOLD dan penolakan, sehingga berbeda dari [catatan transaksi pengguna](../custom/storage/repos/journals.py).

[Kontrak operasional AI dan retensi](OPERATIONS_M65.md#anggaran-ai-opsional) menjelaskan provider, batas biaya, kegagalan dan data yang dikirim. [Jurnal](OPERATIONS_M65.md#risiko-dan-jurnal) membedakan metode evaluasi server dan manual.

## Data minimal

| Rekaman | Isi |
| --- | --- |
| Keputusan | ID akun dan keputusan, candle UTC, simbol, versi strategi, mode, referensi snapshot, sinyal, hasil RiskGate, alasan ringkas dan ID order bila ada |
| Evaluasi | ID keputusan, waktu evaluasi, horizon, status posisi, PnL setelah biaya, funding dan versi metode |
| Pemakaian AI | Model, versi tarif, token masuk dan keluar, estimasi biaya, mata uang, waktu dan status permintaan |

Pertahankan keputusan asli. Tambahkan evaluasi sebagai rekaman terpisah setelah hasil tersedia. Jangan menyimpan secret, cookie, prompt mentah atau penalaran internal model. Gunakan ringkasan faktor terukur. Tentukan retensi serta cara menghapus dan mengekspor data sebelum mengaktifkan fitur.

## Pencarian dan biaya

1. Batasi pencarian dengan pemilik sesi. Ambil keputusan yang evaluasinya sudah tersedia sebelum waktu analisis. Cocokkan simbol, interval, rezim dan versi strategi.
2. Laporkan jumlah sampel, periode dan data yang hilang. Jika sampel tidak cukup, tampilkan keterbatasannya. Jangan menyimpulkan hasil HOLD sebagai transaksi menguntungkan.
3. Mulai dengan kueri SQL lokal. AI berbayar nonaktif secara default untuk worker baru. Sebelum panggilan, pesan anggaran maksimum secara atomik per akun untuk batas harian dan bulanan. Rekonsiliasi biaya aktual setelah respons. Tahan reservasi bila status penagihan belum jelas.
4. Bila tarif tidak tersedia, kuota habis atau provider gagal, catat alasan dan jalankan mode deterministik bila diizinkan. Jika strategi mensyaratkan opini AI, pilih HOLD. Jangan mengubah parameter otomatis dari hasil evaluasi.

Uji dua akun, dua permintaan bersamaan di batas kuota, provider timeout, pergantian bulan dan replay tanpa informasi masa depan. Bandingkan profil dengan dan tanpa AI di [Arena](STRATEGY_ARENA.md).
