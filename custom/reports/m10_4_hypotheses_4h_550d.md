# M10-4 · Study 2 — Evaluasi 4 Hipotesis Struktural 4H (550 Hari Disjoint)

Dataset `m10ds-fbb88a10b509` (`BTC, ETH, SOL`) · SHA-256 `fbb88a10b509b0cae23dd13465799f1acffd6928954fedc67dcd2fa28f4f9a0f`

- **Warmup (indikator saja):** 2025-01-01 00:00 → 2025-08-09 08:00 UTC (1322 bar 4j)
- **Validasi (saldo reset):** 2025-08-09 08:00 → 2026-01-21 12:00 UTC (991 bar 4j)
- **Uji Akhir OOS (saldo reset):** 2026-01-21 12:00 → 2026-07-05 20:00 UTC (992 bar 4j)

Protokol biaya: saldo awal USD 10.000, leverage maks. 3×, taker 5 bps, slippage 5 bps, stres 2× (10 bps/10 bps), funding historis per jam.

## Hasil utama

| Hipotesis (4j) | Validasi | Trx | Uji Akhir | Trx | Biaya 2× | Beli & Tahan | PF | DD Maks. | Gerbang |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `donchian_4h_trend` | -2.24% | 75 | +1.49% | 72 | -3.06% | -34.95% | 1.03 | 28.32% | GAGAL (positive_validation, positive_stress_2x, max_drawdown_within_limit) |
| `funding_carry_trend_4h` | -23.16% | 46 | -14.30% | 37 | -15.85% | -34.95% | 0.59 | 19.38% | GAGAL (positive_validation, positive_oos, positive_stress_2x, max_drawdown_within_limit) |
| `rel_strength_rotation_4h` | -4.01% | 112 | -9.49% | 93 | -14.27% | -34.95% | 0.74 | 17.09% | GAGAL (positive_validation, positive_oos, positive_stress_2x, max_drawdown_within_limit) |
| `vol_carry_breakout_4h` | -3.35% | 42 | +6.55% | 40 | -1.54% | -34.95% | 1.17 | 24.09% | GAGAL (positive_validation, positive_stress_2x, max_drawdown_within_limit) |

## Rincian arah & biaya (Uji Akhir OOS)

| Hipotesis (4j) | LONG (trx / USD) | SHORT (trx / USD) | Win rate | Biaya USD | Funding USD | Expectancy USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `donchian_4h_trend` | 34 / -1174.41 | 38 / +1323.76 | 29.2% | 227.35 | -29.75 | +2.07 |
| `funding_carry_trend_4h` | 37 / -1430.38 | 0 / +0.00 | 32.4% | 97.03 | -36.64 | -38.66 |
| `rel_strength_rotation_4h` | 41 / -1068.63 | 52 / +119.24 | 31.2% | 251.37 | -12.22 | -10.21 |
| `vol_carry_breakout_4h` | 18 / -565.00 | 22 / +1220.23 | 35.0% | 146.90 | +9.00 | +16.38 |

**Ringkasan gerbang M10-4:** **0/4** hipotesis lulus keenam kriteria.
Simulasi saja (`PAPER ONLY`, `NO_AUTO_PROMOTION=True`, `worker_activation_allowed=False`, anggaran USD 0).
