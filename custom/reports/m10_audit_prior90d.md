# Scorecard Baseline Deterministik · M10

Dataset `m10ds-cb6a44205ebe` (BTC, ETH, SOL) · `m10_baseline_v2`
SHA-256 `cb6a44205ebe30663a20c384b44935f3368011db5e544f0fedfa79583b398e8c`

## Periode pengukuran

- Validasi dari 2026-08-28 17:00 sampai 2026-09-15 17:00 UTC (432 candle 1 jam, batas akhir eksklusif).
- Uji akhir dari 2026-09-15 17:00 sampai 2026-10-03 17:00 UTC (432 candle 1 jam, batas akhir eksklusif).

Tiap periode dimulai tanpa posisi dengan saldo simulasi USD 10000 dan permintaan leverage 3×. Riwayat sebelumnya hanya untuk indikator. Posisi terbuka ditutup di akhir periode.
Biaya taker 5 bps dan slippage 5 bps per eksekusi. Uji biaya ganda menjalankan ulang periode akhir dengan kedua nilai tersebut dikalikan dua. Funding mengikuti riwayat pasar.

| Profil | Validasi | Transaksi | Uji akhir | Transaksi | Biaya ganda | Transaksi |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | -12.16% | 18 | -5.78% | 26 | -10.38% | 26 |
| `regime_filtered` | -7.16% | 10 | +0.33% | 10 | +1.01% | 8 |
| `range_mean_reversion` | -10.06% | 8 | -5.09% | 7 | -6.16% | 7 |
| `structural_trend_v2` | -2.48% | 2 | +2.65% | 2 | +2.43% | 2 |

## Rincian uji akhir dengan biaya standar

| Profil | Beli dan tahan | Penurunan maks. | Menang | Profit factor | Biaya (USD) | Funding (USD) | Rata-rata per transaksi (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | +13.20% | 13.32% | 34.6% | 0.74 | 249.89 | -21.34 | -22.22 |
| `regime_filtered` | +13.20% | 4.39% | 30.0% | 1.04 | 60.75 | -11.32 | +3.30 |
| `range_mean_reversion` | +13.20% | 6.29% | 14.3% | 0.26 | 55.39 | -4.52 | -72.72 |
| `structural_trend_v2` | +13.20% | 1.66% | 50.0% | 3.31 | 11.29 | -8.55 | +132.54 |

Beli dan tahan memakai rata-rata perubahan harga tiap aset. Risiko dan biaya dapat berbeda dari strategi.
Hasil tertinggi hanya pembanding historis. Setelah hasil dibaca, gunakan periode baru untuk menguji perubahan strategi.
Simulasi saja. Anggaran pelatihan $0 (belum disetujui). `NO_AUTO_PROMOTION` aktif.
