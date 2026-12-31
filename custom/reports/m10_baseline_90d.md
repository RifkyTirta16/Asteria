# Scorecard Baseline Deterministik · M10

- **Dataset ID**: `m10ds-db5d1102dc11`
- **SHA-256 Hash**: `db5d1102dc11f2a3012fa2cec5768084923af25a4a62e373dff0ba6da33f95f2`
- **Integritas dataset**: **LENGKAP (0 celah)**
- **Anggaran model/pelatihan**: **$0 (belum disetujui)**
- **NO_AUTO_PROMOTION**: **YA** (aktivasi ke worker dilarang)
- **Tolok ukur OOS terbaik**: `structural_trend_v2` (-0.3223%)

## Hasil Out-of-Sample (OOS)

| Profil | Return OOS | B&H OOS | Max DD OOS | Transaksi | Win Rate | Profit Factor |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | -20.10% | -13.83% | 20.52% | 52 | 25.0% | 0.56 |
| `regime_filtered` | -7.97% | -13.83% | 12.35% | 22 | 22.7% | 0.58 |
| `range_mean_reversion` | -8.64% | -13.83% | 9.31% | 20 | 25.0% | 0.50 |
| `structural_trend_v2` | -0.32% | -13.83% | 4.59% | 4 | 50.0% | 0.85 |

## Catatan

- Mode 100% paper-only. Kandidat model lokal di masa depan wajib mengalahkan baris terbaik di atas secara OOS pada `dataset_hash` identik.
