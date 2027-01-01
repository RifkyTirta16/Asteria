# M10.5 · Dari pergerakan harga ke hasil bersih

Dataset `m10ds-cb6a44205ebe` · simulasi historis · biaya standar M10 v2 · USD

Setiap profil dan periode memakai portofolio tersendiri. Simulasi BTC saja dapat mengulang sinyal portofolio gabungan. Jangan menjumlahkan hasil antarsimulasi.
Harga mengukur hasil pada harga acuan untuk transaksi yang benar-benar disimulasikan. Kurangi slippage dan biaya, lalu tambahkan funding bertanda serta koreksi batas margin. Perhitungan memakai presisi penuh sebelum pembulatan.

## Uji akhir

2026-09-15 17:00 hingga 2026-10-03 17:00 UTC (432 jam, batas akhir eksklusif).

| Portofolio | Profil | Rugi / total | Harga | Slippage | Biaya | Funding | Koreksi | Bersih | Return |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC, ETH, SOL | `baseline_legacy` | 17 / 26 | -56.53 | 249.89 | 249.89 | -21.34 | 0.00 | -577.65 | -5.78% |
| BTC, ETH, SOL | `regime_filtered` | 7 / 10 | 165.81 | 60.75 | 60.75 | -11.32 | 0.00 | 32.99 | +0.33% |
| BTC, ETH, SOL | `range_mean_reversion` | 6 / 7 | -393.72 | 55.39 | 55.39 | -4.52 | 0.00 | -509.02 | -5.09% |
| BTC, ETH, SOL | `structural_trend_v2` | 1 / 2 | 296.20 | 11.29 | 11.29 | -8.55 | 0.00 | 265.07 | +2.65% |
| BTC | `regime_filtered` | 3 / 4 | -86.76 | 28.00 | 28.00 | -5.17 | 0.00 | -147.93 | -1.48% |

## Validasi

2026-08-28 17:00 hingga 2026-09-15 17:00 UTC (432 jam, batas akhir eksklusif).

| Portofolio | Profil | Rugi / total | Harga | Slippage | Biaya | Funding | Koreksi | Bersih | Return |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC, ETH, SOL | `baseline_legacy` | 13 / 18 | -879.44 | 161.44 | 161.44 | -14.06 | 0.00 | -1216.38 | -12.16% |
| BTC, ETH, SOL | `regime_filtered` | 8 / 10 | -579.18 | 66.78 | 66.78 | -2.86 | 0.00 | -715.60 | -7.16% |
| BTC, ETH, SOL | `range_mean_reversion` | 8 / 8 | -849.39 | 72.29 | 72.29 | -11.65 | 0.00 | -1005.63 | -10.06% |
| BTC, ETH, SOL | `structural_trend_v2` | 2 / 2 | -221.08 | 13.57 | 13.57 | 0.23 | 0.00 | -247.99 | -2.48% |
| BTC | `regime_filtered` | 3 / 4 | -133.50 | 35.33 | 35.33 | 1.89 | 0.00 | -202.26 | -2.02% |

## Rincian transaksi uji akhir

Kolom rugi menunjukkan tahap pertama ketika hasil menjadi negatif untuk transaksi yang berakhir rugi. Eksekusi mencakup slippage dan biaya. Stop yang bergerak bisa mengunci laba. Keluar manual berarti posisi ditutup saat periode berakhir.

Waktu masuk ditulis dalam UTC. Kondisi pasar dan arah tren memakai informasi saat masuk. Arah 4 jam yang sama di semua transaksi tidak dapat dipakai untuk menguji perbedaan antarkelompok.

### BTC, ETH, SOL · `baseline_legacy`

Dari 17 transaksi rugi, 17 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 11 / -765.45 | 23 / -547.02 |
| SHORT | 7 / -450.93 | 3 / -30.63 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-09-15 18:00 | BTC | SHORT | trending | bearish | 1 | TAKE_PROFIT | +220.00 | +200.61 | — |
| 2026-09-15 19:00 | BTC | SHORT | trending | bearish | 42 | STOP_LOSS | -102.01 | -114.39 | Harga |
| 2026-09-17 13:00 | ETH | SHORT | trending | bearish | 17 | STOP_LOSS | -100.86 | -116.85 | Harga |
| 2026-09-18 12:00 | SOL | LONG | trending | bullish | 2 | TAKE_PROFIT | +219.33 | +203.13 | — |
| 2026-09-18 14:00 | SOL | LONG | trending | bullish | 3 | TAKE_PROFIT | +223.79 | +210.01 | — |
| 2026-09-18 17:00 | SOL | LONG | trending | bullish | 33 | STOP_LOSS | -103.83 | -118.17 | Harga |
| 2026-09-20 02:00 | BTC | LONG | ranging | bullish | 1 | STOP_LOSS | -174.83 | -211.73 | Harga |
| 2026-09-20 03:00 | ETH | LONG | trending | bullish | 14 | TAKE_PROFIT | +221.16 | +199.90 | — |
| 2026-09-20 17:00 | BTC | LONG | ranging | bullish | 5 | STOP_LOSS | -102.53 | -136.84 | Harga |
| 2026-09-20 22:00 | ETH | LONG | ranging | bullish | 3 | TAKE_PROFIT | +222.54 | +202.89 | — |
| 2026-09-21 01:00 | ETH | LONG | trending | bullish | 1 | STOP_LOSS | -131.32 | -148.15 | Harga |
| 2026-09-21 02:00 | SOL | LONG | volatile_chop | bullish | 7 | TAKE_PROFIT | +223.75 | +210.23 | — |
| 2026-09-21 09:00 | BTC | LONG | trending | bullish | 5 | TAKE_PROFIT | +228.37 | +206.23 | — |
| 2026-09-21 14:00 | BTC | LONG | trending | bullish | 49 | STOP_LOSS | -105.87 | -129.85 | Harga |
| 2026-09-23 15:00 | ETH | LONG | trending | bullish | 2 | STOP_LOSS | -104.57 | -120.50 | Harga |
| 2026-09-24 08:00 | SOL | LONG | ranging | bullish | 1 | STOP_LOSS | -103.37 | -117.42 | Harga |
| 2026-09-24 16:00 | BTC | LONG | ranging | bullish | 23 | STOP_LOSS | -102.19 | -122.17 | Harga |
| 2026-09-25 15:00 | ETH | LONG | ranging | bullish | 59 | STOP_LOSS | -114.34 | -135.54 | Harga |
| 2026-09-28 02:00 | BTC | LONG | ranging | bullish | 4 | STOP_LOSS | -99.61 | -129.33 | Harga |
| 2026-09-29 00:00 | ETH | LONG | ranging | bullish | 2 | STOP_LOSS | -98.32 | -116.39 | Harga |
| 2026-09-29 08:00 | BTC | LONG | ranging | bullish | 8 | STOP_LOSS | -127.53 | -152.12 | Harga |
| 2026-09-29 20:00 | ETH | LONG | ranging | bullish | 11 | STOP_LOSS | -95.64 | -113.35 | Harga |
| 2026-09-30 12:00 | BTC | LONG | ranging | bullish | 1 | TAKE_PROFIT | +207.90 | +180.96 | — |
| 2026-09-30 13:00 | BTC | LONG | ranging | bullish | 1 | STOP_LOSS | -96.31 | -118.37 | Harga |
| 2026-09-30 14:00 | ETH | LONG | ranging | bullish | 1 | STOP_LOSS | -99.07 | -116.12 | Harga |
| 2026-09-30 15:00 | SOL | LONG | ranging | bullish | 74 | MANUAL | +38.80 | +25.69 | — |

### BTC, ETH, SOL · `regime_filtered`

Dari 7 transaksi rugi, 7 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 6 / -484.85 | 9 / +157.04 |
| SHORT | 4 / -230.76 | 1 / -124.06 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-09-15 18:00 | BTC | SHORT | trending | bearish | 63 | STOP_LOSS | -115.05 | -124.06 | Harga |
| 2026-09-18 12:00 | SOL | LONG | trending | bullish | 4 | TAKE_PROFIT | +276.53 | +265.32 | — |
| 2026-09-18 23:00 | ETH | LONG | trending | bullish | 28 | STOP_LOSS | -101.41 | -114.03 | Harga |
| 2026-09-20 23:00 | BTC | LONG | trending | bullish | 10 | TAKE_PROFIT | +280.76 | +257.75 | — |
| 2026-09-21 09:00 | ETH | LONG | trending | bullish | 54 | STOP_LOSS | -38.93 | -53.71 | Harga |
| 2026-09-21 21:00 | SOL | LONG | trending | bullish | 8 | STOP_LOSS | -104.45 | -113.22 | Harga |
| 2026-09-22 05:00 | BTC | LONG | volatile_chop | bullish | 34 | STOP_LOSS | -102.26 | -118.62 | Harga |
| 2026-09-25 06:00 | SOL | LONG | trending | bullish | 13 | TAKE_PROFIT | +279.98 | +268.77 | — |
| 2026-09-25 19:00 | SOL | LONG | trending | bullish | 59 | STOP_LOSS | -102.68 | -112.28 | Harga |
| 2026-10-02 06:00 | BTC | LONG | trending | bullish | 12 | STOP_LOSS | -106.68 | -122.93 | Harga |

### BTC, ETH, SOL · `range_mean_reversion`

Dari 6 transaksi rugi, 6 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 5 / -643.68 | 5 / -192.91 |
| SHORT | 3 / -361.95 | 2 / -316.10 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-09-18 04:00 | BTC | SHORT | ranging | neutral | 5 | STOP_LOSS | -120.13 | -140.34 | Harga |
| 2026-09-24 11:00 | ETH | LONG | ranging | neutral | 25 | TAKE_PROFIT | +197.19 | +183.42 | — |
| 2026-09-27 23:00 | ETH | LONG | ranging | neutral | 3 | STOP_LOSS | -100.43 | -123.53 | Harga |
| 2026-09-28 02:00 | BTC | LONG | ranging | bullish | 4 | STOP_LOSS | -99.20 | -121.36 | Harga |
| 2026-09-28 06:00 | SOL | LONG | ranging | neutral | 20 | STOP_LOSS | -97.98 | -108.49 | Harga |
| 2026-10-02 03:00 | SOL | SHORT | ranging | neutral | 2 | STOP_LOSS | -164.11 | -175.76 | Harga |
| 2026-10-02 18:00 | ETH | LONG | ranging | neutral | 23 | MANUAL | -9.06 | -22.95 | Harga |

### BTC, ETH, SOL · `structural_trend_v2`

Dari 1 transaksi rugi, 1 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 1 / -119.96 | 2 / +265.07 |
| SHORT | 1 / -128.02 | — |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-09-19 05:00 | BTC | LONG | trending | bullish | 57 | TAKE_PROFIT | +400.00 | +379.86 | — |
| 2026-09-21 18:00 | ETH | LONG | trending | bullish | 45 | STOP_LOSS | -103.80 | -114.78 | Harga |

### BTC · `regime_filtered`

Dari 3 transaksi rugi, 3 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 2 / -260.12 | 3 / -23.87 |
| SHORT | 2 / +57.86 | 1 / -124.06 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-09-15 18:00 | BTC | SHORT | trending | bearish | 63 | STOP_LOSS | -115.05 | -124.06 | Harga |
| 2026-09-19 00:00 | BTC | LONG | trending | bullish | 57 | TAKE_PROFIT | +276.53 | +255.33 | — |
| 2026-09-21 22:00 | BTC | LONG | trending | bullish | 41 | STOP_LOSS | -143.48 | -158.49 | Harga |
| 2026-10-02 06:00 | BTC | LONG | trending | bullish | 12 | STOP_LOSS | -104.75 | -120.72 | Harga |

## Batas interpretasi

Kelompok di bawah 20 transaksi belum memenuhi jumlah minimum M10. Rincian ini menjelaskan komponen laba rugi pada data yang sudah diperiksa. Uji hipotesis pada periode baru sebelum menarik kesimpulan tentang strategi. Tidak ada promosi ke worker atau pengiriman order.
