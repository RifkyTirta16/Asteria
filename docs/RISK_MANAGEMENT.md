# Risiko simulasi dan pemeriksaan C1

[Roadmap](../ROADMAP.md) · [Worker](AUTONOMOUS_CORE.md) · [Pengujian](TESTING.md)

## Aturan yang harus dipertahankan

- Pertahankan PAPER_TRADING_ONLY, PAPER_COPILOT_ONLY dan LIVE_EXECUTION_HARD_DISABLED. Dilarang menambahkan penandatanganan transaksi, private key exchange atau pengiriman order ke exchange.
- [RiskGate](../custom/engine/risk_gate.py) dan konfigurasi akun di server menentukan kelayakan order. Jangan menyalin angka batas ke UI atau membiarkan opini AI mengubah penolakan.
- [Copilot web](../custom/api/routers/copilot.py) memeriksa kembali tiket saat konfirmasi. Jangan gunakan tiket kedaluwarsa atau lintas akun. Setiap jalur baru memerlukan validasi server tepat sebelum mutasi.
- [Ledger CLI](../custom/engine/paper_trader.py) dan [portofolio web](../custom/storage/repos/portfolio.py) menyimpan data secara terpisah. Verifikasi kesetaraan hasil dengan input terkontrol sebelum berbagi logika.

## Matriks regresi yang harus dibuktikan

| Skenario | Hasil yang diperiksa |
| --- | --- |
| Saldo tunai 800, dua margin 100, PnL dan biaya nol. Tutup satu posisi di harga masuk. | Tunai 900, margin tersisa 100, ekuitas 1.000. Jangan memicu drawdown karena margin masih terkunci. |
| Dua posisi isolated dengan PnL berbeda | Verifikasi setiap kontribusi ekuitas sesuai aturan isolated. Jangan hitung funding atau biaya dua kali. |
| Drawdown di bawah, tepat pada dan di atas batas | Cocokkan operator pembanding dengan kebijakan aktif. Uji pergantian hari UTC dan restart. |
| Stop hilang, leverage berlebih, ukuran tidak valid atau angka nonfinite | Terapkan penolakan atau pembatasan sesuai RiskGate. Order tidak valid tidak mengubah saldo. |
| Harga lama atau data berlubang | Blokir entry otomatis dan catat penyebab. Jangan mengganti harga dengan nol. |
| Konfirmasi ganda atau pengguna berbeda | Paling banyak satu perubahan saldo milik pemilik sah. |
| Emergency stop beradu dengan entry | Setelah stop dikonfirmasi, tidak ada entry baru. Rekonsiliasi posisi yang sudah terbuka. |

Gunakan data sintetis hanya dalam tes. Untuk setiap selisih, simpan kondisi awal, waktu, versi konfigurasi, hasil yang diharapkan dan aktual. Pisahkan perubahan kebijakan yang memerlukan keputusan produk dari perbaikan kesalahan hitung. Selesaikan C1 sebelum mengaktifkan order otomatis.
