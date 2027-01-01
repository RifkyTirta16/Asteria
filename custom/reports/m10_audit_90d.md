# Scorecard Baseline Deterministik · M10

Dataset `m10ds-db5d1102dc11` (BTC, ETH, SOL) · `m10_baseline_v2`
SHA-256 `db5d1102dc11f2a3012fa2cec5768084923af25a4a62e373dff0ba6da33f95f2`

## Periode pengukuran

- Validasi dari 2026-11-25 17:00 sampai 2026-12-13 17:00 UTC (432 candle 1 jam, batas akhir eksklusif).
- Uji akhir dari 2026-12-13 17:00 sampai 2026-12-31 17:00 UTC (432 candle 1 jam, batas akhir eksklusif).

Tiap periode dimulai tanpa posisi dengan saldo simulasi USD 10000 dan permintaan leverage 3×. Riwayat sebelumnya hanya untuk indikator. Posisi terbuka ditutup di akhir periode.
Biaya taker 5 bps dan slippage 5 bps per eksekusi. Uji biaya ganda menjalankan ulang periode akhir dengan kedua nilai tersebut dikalikan dua. Funding mengikuti riwayat pasar.

| Profil | Validasi | Transaksi | Uji akhir | Transaksi | Biaya ganda | Transaksi |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | -9.76% | 27 | -11.49% | 27 | -16.88% | 29 |
| `regime_filtered` | +1.23% | 10 | -8.51% | 12 | -9.16% | 12 |
| `range_mean_reversion` | -2.09% | 10 | -7.93% | 10 | -8.86% | 10 |
| `structural_trend_v2` | +1.59% | 1 | -1.88% | 3 | -2.09% | 3 |

## Rincian uji akhir dengan biaya standar

| Profil | Beli dan tahan | Penurunan maks. | Menang | Profit factor | Biaya (USD) | Funding (USD) | Rata-rata per transaksi (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | +4.13% | 17.89% | 25.9% | 0.59 | 171.74 | -3.02 | -42.56 |
| `regime_filtered` | +4.13% | 12.99% | 16.7% | 0.24 | 53.60 | -4.90 | -70.96 |
| `range_mean_reversion` | +4.13% | 8.75% | 10.0% | 0.18 | 47.88 | +1.09 | -79.27 |
| `structural_trend_v2` | +4.13% | 4.04% | 33.3% | 0.12 | 10.58 | -7.82 | -62.76 |

Beli dan tahan memakai rata-rata perubahan harga tiap aset. Risiko dan biaya dapat berbeda dari strategi.
Hasil tertinggi hanya pembanding historis. Setelah hasil dibaca, gunakan periode baru untuk menguji perubahan strategi.
Simulasi saja. Anggaran pelatihan $0 (belum disetujui). `NO_AUTO_PROMOTION` aktif.
