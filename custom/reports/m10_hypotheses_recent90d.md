# Hasil Eksperimen Hipotesis Struktural 4H · M10

- **Dataset**: `m10ds-db5d1102dc11` (BTC, ETH, SOL)
- **SHA-256**: `db5d1102dc11f2a3012fa2cec5768084923af25a4a62e373dff0ba6da33f95f2`
- **Validasi**: `2026-11-25 17:00` → `2026-12-13 17:00` UTC (432 bar 1h)
- **Uji akhir**: `2026-12-13 17:00` → `2026-12-31 17:00` UTC (432 bar 1h)
- **Pembanding baseline terbaik (1h)**: `structural_trend_v2` (-1.88%)
- **Anggaran**: **$0** · **`NO_AUTO_PROMOTION = True`** · **Paper-Only**

| Hipotesis (4h) | Validasi | Trx | Uji akhir | Trx | Biaya ganda | Max DD | Win Rate | PF | Gerbang |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `donchian_4h_trend` | +4.13% | 6 | -5.74% | 8 | -6.11% | 8.43% | 0.0% | 0.00 | GAGAL (sufficient_sample, beats_best_deterministic_oos, positive_oos_return) |
| `funding_carry_trend_4h` | -6.73% | 5 | +1.06% | 4 | +0.88% | 4.03% | 50.0% | 1.84 | GAGAL (sufficient_sample) |
| `rel_strength_rotation_4h` | +1.96% | 13 | -6.26% | 13 | -6.85% | 6.90% | 15.4% | 0.11 | GAGAL (sufficient_sample, beats_best_deterministic_oos, positive_oos_return) |

## Catatan Kejujuran Riset

- Semua aturan dan parameter dibekukan sebelum dijalankan pada data nyata (tanpa *tuning* pasca-uji).
- Worker produksi/paper tidak diubah. Bahkan bila ada kandidat lolos gerbang, aktivasi memerlukan tinjauan pemilik dan bukti lintas beberapa periode baru.
