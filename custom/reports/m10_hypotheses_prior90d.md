# Hasil Eksperimen Hipotesis Struktural 4H · M10

- **Dataset**: `m10ds-cb6a44205ebe` (BTC, ETH, SOL)
- **SHA-256**: `cb6a44205ebe30663a20c384b44935f3368011db5e544f0fedfa79583b398e8c`
- **Validasi**: `2026-08-28 17:00` → `2026-09-15 17:00` UTC (432 bar 1h)
- **Uji akhir**: `2026-09-15 17:00` → `2026-10-03 17:00` UTC (432 bar 1h)
- **Pembanding baseline terbaik (1h)**: `structural_trend_v2` (+2.65%)
- **Anggaran**: **$0** · **`NO_AUTO_PROMOTION = True`** · **Paper-Only**

| Hipotesis (4h) | Validasi | Trx | Uji akhir | Trx | Biaya ganda | Max DD | Win Rate | PF | Gerbang |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `donchian_4h_trend` | -5.62% | 6 | +0.60% | 7 | +0.13% | 4.91% | 42.9% | 1.21 | GAGAL (sufficient_sample, beats_best_deterministic_oos) |
| `funding_carry_trend_4h` | -12.19% | 8 | +5.56% | 7 | +5.03% | 6.45% | 57.1% | 2.75 | GAGAL (sufficient_sample) |
| `rel_strength_rotation_4h` | -5.05% | 14 | -0.16% | 11 | -1.01% | 4.58% | 27.3% | 0.96 | GAGAL (sufficient_sample, beats_best_deterministic_oos, positive_oos_return) |

## Catatan Kejujuran Riset

- Semua aturan dan parameter dibekukan sebelum dijalankan pada data nyata (tanpa *tuning* pasca-uji).
- Worker produksi/paper tidak diubah. Bahkan bila ada kandidat lolos gerbang, aktivasi memerlukan tinjauan pemilik dan bukti lintas beberapa periode baru.
