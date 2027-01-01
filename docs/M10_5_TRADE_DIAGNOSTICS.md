# M10.5 · Mengapa transaksi simulasi merugi?

[Roadmap](../ROADMAP.md) · [Aturan pembanding M10](M10_FOUNDATION.md) · [Implementasi](../custom/research/m10_diagnostics.py)

**Hasil utama per 1 Januari 2027.** Profil `regime_filtered` untuk BTC merugi dalam dua periode uji akhir. Dari 10 transaksi rugi di kedua periode itu, 9 sudah negatif pada harga acuan. Satu transaksi berubah dari untung menjadi rugi setelah slippage dan biaya. Perhitungan ini mempertahankan ukuran, waktu, titik masuk dan titik keluar yang sama. Mengulang simulasi dengan biaya nol dapat menghasilkan rangkaian posisi berbeda.

## Perbandingan BTC 1 jam

| Uji akhir dalam WIB, batas akhir eksklusif | Transaksi | Long bersih | Short bersih | Harga sudah rugi | Berbalik rugi setelah eksekusi | Return |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [16 September – 4 Oktober 2026](../custom/reports/m10_diagnostics_prior90d.md) | 4 | 3 posisi, −23,87 USD | 1 posisi, −124,06 USD | 3 | 0 | −1,48% |
| [14 Desember 2026 – 1 Januari 2027](../custom/reports/m10_diagnostics_90d.md) | 9 | 4 posisi, +18,95 USD | 5 posisi, −274,52 USD | 6 | 1 | −2,56% |

Kedua uji akhir berlangsung masing-masing 432 jam tanpa tumpang tindih. Dua sumber data 90 hari memiliki irisan 24 jam pada 3 Oktober WIB. Bagian ini menjadi riwayat awal pada dataset kedua. Kedua uji telah dilihat, sehingga perubahan aturan perlu diuji pada data baru.

- Pada 24 Desember pukul 17.00 WIB, posisi long BTC menghasilkan +11,23 USD pada harga acuan. Slippage 5,62 USD dan biaya 5,62 USD menghabiskan keuntungan. Funding −0,64 USD membawa hasil ke −0,65 USD setelah pembulatan.
- Keenam short di dua uji akhir belum cukup untuk menetapkan bahwa short selalu buruk. Semua 13 posisi BTC mengikuti tren 4 jam ketika dibuka. Tidak ada posisi pembanding yang melawan tren untuk mengukur efek filter tersebut.
- Portofolio gabungan BTC, ETH dan SOL memakai modal bersama sehingga hasilnya tidak sama dengan penjumlahan simulasi satu aset. `structural_trend_v2` dalam portofolio ini menghasilkan +2,65% dari dua transaksi pada uji lebih awal dan −1,88% dari tiga transaksi pada uji berikutnya. Kedua sampel berada di bawah batas 20 transaksi M10.
- **Hipotesis untuk data baru** — ukur apakah rata-rata hasil bersih short BTC tetap lebih rendah daripada long saat rezim 1 jam sama. Bekukan profil, biaya, periode, batas risiko dan kriteria sampel sebelum menghitung. Laporkan kedua arah, termasuk saat salah satunya tidak memiliki sampel. Jangan menghapus salah satu arah berdasarkan temuan ini.

## Cara membaca rincian

Setiap laporan berisi validasi dan uji akhir dari empat profil M10, ditambah simulasi BTC tersendiri jika dataset berisi BTC dan aset lain. Markdown memuat transaksi uji akhir. JSON lokal juga memuat tiap transaksi validasi beserta ringkasan per aset, arah, rezim saat masuk, keselarasan dengan tren 4 jam dan jenis penutupan.

1. Hitung perubahan harga acuan sesuai arah dan ukuran posisi.
2. Kurangi selisih antara harga acuan dan harga eksekusi pada kedua sisi, lalu biaya buka dan tutup. Slippage sudah termasuk dalam laba kotor mesin, sehingga tidak dipotong dua kali.
3. Terapkan batas bawah pembayaran margin isolated dan jumlahkan funding bertanda. Angka positif berarti menerima funding.
4. Cocokkan setiap baris dengan laba rugi yang dibukukan mesin. Jumlah bersih semua baris harus sama dengan perubahan ekuitas. Label `price_loss`, `execution_flip` dan `funding_flip` menunjukkan tahap pertama hasil menjadi negatif pada transaksi yang berakhir rugi. Stop yang bergeser bisa menutup posisi untung.

CLI memeriksa hash, batas waktu, simbol, asumsi biaya, metrik pembanding, kelengkapan catatan masuk dan keseimbangan pembukuan. Simulasi memakai SQLite di memori dan data pasar lokal. Tidak ada akses ke sesi pengguna, Neon, Telegram, AI, worker atau exchange dari perintah diagnosis. Biaya dan hasil hipotetis ini tidak mengubah RiskGate atau profil aktif.

## Reproduksi

Jalankan dari root repo dengan bundle asli. Data mentah berada di `runtime/m10_datasets` dan tidak disertakan dalam Git. Jika memakai hasil penarikan ulang, bandingkan hash dahulu. Jangan menyamakan periode atau hash yang berbeda.

```sh
.venv/bin/python -m custom.research.m10_diagnostics \
  --dataset runtime/m10_datasets/m10ds-db5d1102dc11.json \
  --baseline custom/reports/m10_audit_90d.json \
  --out-json runtime/m10_diagnostics_90d.json \
  --out-md runtime/m10_diagnostics_90d.md
cmp runtime/m10_diagnostics_90d.md custom/reports/m10_diagnostics_90d.md

.venv/bin/python -m custom.research.m10_benchmark \
  --dataset runtime/m10_datasets/m10ds-cb6a44205ebe.json \
  --out-json runtime/m10_audit_prior90d.json --out-md runtime/m10_audit_prior90d.md
.venv/bin/python -m custom.research.m10_diagnostics \
  --dataset runtime/m10_datasets/m10ds-cb6a44205ebe.json \
  --baseline runtime/m10_audit_prior90d.json \
  --out-json runtime/m10_diagnostics_prior90d.json \
  --out-md runtime/m10_diagnostics_prior90d.md
cmp runtime/m10_diagnostics_prior90d.md custom/reports/m10_diagnostics_prior90d.md
```
