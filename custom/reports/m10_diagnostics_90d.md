# M10.5 · Dari pergerakan harga ke hasil bersih

Dataset `m10ds-db5d1102dc11` · simulasi historis · biaya standar M10 v2 · USD

Setiap profil dan periode memakai portofolio tersendiri. Simulasi BTC saja dapat mengulang sinyal portofolio gabungan. Jangan menjumlahkan hasil antarsimulasi.
Harga mengukur hasil pada harga acuan untuk transaksi yang benar-benar disimulasikan. Kurangi slippage dan biaya, lalu tambahkan funding bertanda serta koreksi batas margin. Perhitungan memakai presisi penuh sebelum pembulatan.

## Uji akhir

2026-12-13 17:00 hingga 2026-12-31 17:00 UTC (432 jam, batas akhir eksklusif).

| Portofolio | Profil | Rugi / total | Harga | Slippage | Biaya | Funding | Koreksi | Bersih | Return |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC, ETH, SOL | `baseline_legacy` | 20 / 27 | -802.71 | 171.74 | 171.74 | -3.02 | 0.00 | -1149.21 | -11.49% |
| BTC, ETH, SOL | `regime_filtered` | 10 / 12 | -739.38 | 53.60 | 53.60 | -4.90 | 0.00 | -851.49 | -8.51% |
| BTC, ETH, SOL | `range_mean_reversion` | 9 / 10 | -698.05 | 47.88 | 47.88 | 1.09 | 0.00 | -792.72 | -7.93% |
| BTC, ETH, SOL | `structural_trend_v2` | 2 / 3 | -159.29 | 10.58 | 10.58 | -7.82 | 0.00 | -188.27 | -1.88% |
| BTC | `regime_filtered` | 7 / 9 | -164.03 | 44.77 | 44.77 | -2.00 | 0.00 | -255.57 | -2.56% |

## Validasi

2026-11-25 17:00 hingga 2026-12-13 17:00 UTC (432 jam, batas akhir eksklusif).

| Portofolio | Profil | Rugi / total | Harga | Slippage | Biaya | Funding | Koreksi | Bersih | Return |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BTC, ETH, SOL | `baseline_legacy` | 20 / 27 | -719.84 | 133.35 | 133.35 | 10.88 | 0.00 | -975.66 | -9.76% |
| BTC, ETH, SOL | `regime_filtered` | 7 / 10 | 179.35 | 29.78 | 29.78 | 3.22 | 0.00 | 123.01 | +1.23% |
| BTC, ETH, SOL | `range_mean_reversion` | 6 / 10 | -112.46 | 51.28 | 51.28 | 5.97 | 0.00 | -209.04 | -2.09% |
| BTC, ETH, SOL | `structural_trend_v2` | 0 / 1 | 161.51 | 1.71 | 1.71 | 0.94 | 0.00 | 159.03 | +1.59% |
| BTC | `regime_filtered` | 4 / 5 | -30.92 | 17.05 | 17.05 | 4.03 | 0.00 | -61.00 | -0.61% |

## Rincian transaksi uji akhir

Kolom rugi menunjukkan tahap pertama ketika hasil menjadi negatif untuk transaksi yang berakhir rugi. Eksekusi mencakup slippage dan biaya. Stop yang bergerak bisa mengunci laba. Keluar manual berarti posisi ditutup saat periode berakhir.

Waktu masuk ditulis dalam UTC. Kondisi pasar dan arah tren memakai informasi saat masuk. Arah 4 jam yang sama di semua transaksi tidak dapat dipakai untuk menguji perbedaan antarkelompok.

### BTC, ETH, SOL · `baseline_legacy`

Dari 20 transaksi rugi, 20 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 4 / -436.72 | 16 / -1025.50 |
| SHORT | 23 / -538.95 | 11 / -123.71 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-12-13 18:00 | SOL | SHORT | ranging | bearish | 28 | TAKE_PROFIT | +295.79 | +279.81 | — |
| 2026-12-14 22:00 | BTC | SHORT | volatile_chop | bearish | 1 | TAKE_PROFIT | +226.16 | +209.89 | — |
| 2026-12-14 23:00 | BTC | SHORT | trending | bearish | 8 | TAKE_PROFIT | +230.77 | +217.35 | — |
| 2026-12-15 07:00 | BTC | SHORT | trending | bearish | 2 | STOP_LOSS | -127.62 | -140.44 | Harga |
| 2026-12-15 09:00 | ETH | SHORT | trending | bearish | 4 | STOP_LOSS | -144.14 | -156.00 | Harga |
| 2026-12-15 13:00 | SOL | SHORT | ranging | bearish | 26 | TAKE_PROFIT | +229.03 | +217.49 | — |
| 2026-12-16 15:00 | BTC | SHORT | trending | bearish | 8 | STOP_LOSS | -106.28 | -117.46 | Harga |
| 2026-12-16 23:00 | ETH | SHORT | volatile_chop | bearish | 3 | STOP_LOSS | -158.41 | -169.84 | Harga |
| 2026-12-17 02:00 | SOL | SHORT | ranging | bearish | 6 | STOP_LOSS | -103.41 | -114.97 | Harga |
| 2026-12-18 00:00 | BTC | SHORT | ranging | bearish | 17 | STOP_LOSS | -102.26 | -112.27 | Harga |
| 2026-12-19 00:00 | ETH | LONG | trending | bullish | 9 | TAKE_PROFIT | +222.50 | +211.71 | — |
| 2026-12-19 09:00 | ETH | LONG | trending | bullish | 9 | STOP_LOSS | -103.25 | -113.88 | Harga |
| 2026-12-19 20:00 | SOL | LONG | trending | bullish | 8 | STOP_LOSS | -102.11 | -116.56 | Harga |
| 2026-12-20 04:00 | ETH | LONG | trending | bullish | 11 | STOP_LOSS | -110.77 | -126.00 | Harga |
| 2026-12-20 15:00 | SOL | LONG | ranging | bullish | 8 | STOP_LOSS | -144.57 | -157.82 | Harga |
| 2026-12-20 23:00 | ETH | LONG | ranging | bullish | 4 | STOP_LOSS | -113.58 | -126.38 | Harga |
| 2026-12-21 04:00 | BTC | SHORT | ranging | bearish | 41 | STOP_LOSS | -225.21 | -237.26 | Harga |
| 2026-12-21 05:00 | SOL | LONG | ranging | bullish | 4 | STOP_LOSS | -143.32 | -155.77 | Harga |
| 2026-12-22 04:00 | ETH | LONG | ranging | bullish | 2 | STOP_LOSS | -214.25 | -227.77 | Harga |
| 2026-12-23 00:00 | ETH | LONG | ranging | bullish | 3 | STOP_LOSS | -90.64 | -99.83 | Harga |
| 2026-12-23 03:00 | SOL | LONG | volatile_chop | bullish | 56 | TAKE_PROFIT | +234.33 | +224.56 | — |
| 2026-12-25 09:00 | BTC | LONG | trending | bullish | 6 | STOP_LOSS | -91.63 | -105.53 | Harga |
| 2026-12-25 15:00 | ETH | LONG | volatile_chop | bullish | 64 | STOP_LOSS | -99.35 | -112.43 | Harga |
| 2026-12-29 00:00 | BTC | LONG | ranging | bullish | 8 | STOP_LOSS | -89.71 | -106.24 | Harga |
| 2026-12-30 08:00 | BTC | LONG | ranging | bullish | 17 | TAKE_PROFIT | +286.40 | +268.84 | — |
| 2026-12-31 01:00 | BTC | LONG | trending | bullish | 15 | STOP_LOSS | -167.69 | -180.89 | Harga |
| 2026-12-31 16:00 | ETH | LONG | volatile_chop | bullish | 1 | STOP_LOSS | -89.52 | -101.51 | Harga |

### BTC, ETH, SOL · `regime_filtered`

Dari 10 transaksi rugi, 9 sudah rugi pada harga acuan, 1 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 1 / -108.16 | 7 / -646.59 |
| SHORT | 9 / +231.17 | 5 / -204.90 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-12-14 14:00 | BTC | SHORT | trending | bearish | 15 | TAKE_PROFIT | +280.00 | +268.87 | — |
| 2026-12-15 00:00 | SOL | SHORT | trending | bearish | 54 | STOP_LOSS | +7.44 | +0.63 | — |
| 2026-12-16 15:00 | BTC | SHORT | trending | bearish | 11 | STOP_LOSS | -141.15 | -148.50 | Harga |
| 2026-12-18 11:00 | SOL | SHORT | trending | bearish | 6 | STOP_LOSS | -115.13 | -123.72 | Harga |
| 2026-12-19 00:00 | ETH | LONG | trending | bullish | 63 | STOP_LOSS | -99.97 | -109.03 | Harga |
| 2026-12-21 10:00 | BTC | SHORT | trending | bearish | 35 | STOP_LOSS | -193.26 | -202.17 | Harga |
| 2026-12-23 03:00 | ETH | LONG | trending | bullish | 13 | STOP_LOSS | -96.86 | -103.48 | Harga |
| 2026-12-24 09:00 | ETH | LONG | trending | bullish | 11 | STOP_LOSS | -106.41 | -116.73 | Harga |
| 2026-12-24 20:00 | BTC | LONG | trending | bullish | 79 | STOP_LOSS | +8.40 | -3.69 | Eksekusi |
| 2026-12-25 10:00 | SOL | LONG | trending | bullish | 6 | STOP_LOSS | -96.35 | -106.20 | Harga |
| 2026-12-30 12:00 | ETH | LONG | trending | bullish | 7 | STOP_LOSS | -93.56 | -104.70 | Harga |
| 2026-12-31 00:00 | BTC | LONG | trending | bullish | 17 | STOP_LOSS | -92.51 | -102.75 | Harga |

### BTC, ETH, SOL · `range_mean_reversion`

Dari 9 transaksi rugi, 9 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | 3 / -210.49 | 5 / -196.39 |
| SHORT | 7 / +1.46 | 5 / -596.33 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-12-17 02:00 | BTC | SHORT | ranging | bearish | 13 | STOP_LOSS | -100.00 | -107.22 | Harga |
| 2026-12-18 16:00 | ETH | SHORT | ranging | neutral | 6 | STOP_LOSS | -98.93 | -106.03 | Harga |
| 2026-12-20 15:00 | ETH | LONG | ranging | bullish | 12 | STOP_LOSS | -97.87 | -108.11 | Harga |
| 2026-12-21 03:00 | BTC | LONG | ranging | neutral | 12 | STOP_LOSS | -96.79 | -107.09 | Harga |
| 2026-12-22 04:00 | BTC | SHORT | ranging | neutral | 17 | STOP_LOSS | -154.41 | -165.52 | Harga |
| 2026-12-22 21:00 | ETH | SHORT | ranging | neutral | 2 | STOP_LOSS | -107.40 | -115.55 | Harga |
| 2026-12-26 04:00 | SOL | LONG | ranging | neutral | 49 | STOP_LOSS | -92.90 | -103.54 | Harga |
| 2026-12-30 06:00 | ETH | SHORT | ranging | neutral | 18 | STOP_LOSS | -91.87 | -102.01 | Harga |
| 2026-12-30 18:00 | SOL | LONG | ranging | bullish | 7 | TAKE_PROFIT | +184.83 | +174.13 | — |
| 2026-12-31 16:00 | BTC | LONG | ranging | bullish | 1 | MANUAL | -42.72 | -51.78 | Harga |

### BTC, ETH, SOL · `structural_trend_v2`

Dari 2 transaksi rugi, 2 sudah rugi pada harga acuan, 0 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | — | 2 / -82.06 |
| SHORT | 1 / +159.03 | 1 / -106.22 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-12-16 09:00 | BTC | SHORT | trending | bearish | 26 | STOP_LOSS | -100.00 | -106.22 | Harga |
| 2026-12-19 12:00 | ETH | LONG | trending | bullish | 35 | STOP_LOSS | -98.94 | -106.72 | Harga |
| 2026-12-24 19:00 | BTC | LONG | trending | bullish | 166 | STOP_LOSS | +39.65 | +24.66 | — |

### BTC · `regime_filtered`

Dari 7 transaksi rugi, 6 sudah rugi pada harga acuan, 1 berbalik rugi setelah eksekusi dan 0 setelah funding.

| Arah | Validasi (jumlah / bersih) | Uji akhir (jumlah / bersih) |
| --- | ---: | ---: |
| LONG | — | 4 / +18.95 |
| SHORT | 5 / -61.00 | 5 / -274.52 |

| Masuk UTC | Aset | Arah | Rezim 1j | Tren 4j | Jam | Keluar | Harga | Bersih | Rugi sejak |
| --- | --- | --- | --- | --- | ---: | --- | ---: | ---: | --- |
| 2026-12-14 14:00 | BTC | SHORT | trending | bearish | 15 | TAKE_PROFIT | +280.00 | +268.87 | — |
| 2026-12-15 05:00 | BTC | SHORT | trending | bearish | 8 | STOP_LOSS | -111.87 | -120.84 | Harga |
| 2026-12-16 09:00 | BTC | SHORT | trending | bearish | 26 | STOP_LOSS | -104.34 | -111.50 | Harga |
| 2026-12-18 13:00 | BTC | SHORT | trending | bearish | 2 | STOP_LOSS | -100.37 | -109.30 | Harga |
| 2026-12-21 10:00 | BTC | SHORT | trending | bearish | 35 | STOP_LOSS | -192.85 | -201.74 | Harga |
| 2026-12-24 10:00 | BTC | LONG | trending | bullish | 10 | STOP_LOSS | +11.23 | -0.65 | Eksekusi |
| 2026-12-25 02:00 | BTC | LONG | trending | bullish | 73 | STOP_LOSS | -97.40 | -110.26 | Harga |
| 2026-12-30 16:00 | BTC | LONG | trending | bullish | 9 | TAKE_PROFIT | +269.21 | +256.93 | — |
| 2026-12-31 07:00 | BTC | LONG | trending | bullish | 9 | STOP_LOSS | -117.64 | -127.08 | Harga |

## Batas interpretasi

Kelompok di bawah 20 transaksi belum memenuhi jumlah minimum M10. Rincian ini menjelaskan komponen laba rugi pada data yang sudah diperiksa. Uji hipotesis pada periode baru sebelum menarik kesimpulan tentang strategi. Tidak ada promosi ke worker atau pengiriman order.
