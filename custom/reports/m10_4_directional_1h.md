# M10-4 · Study 1 — Uji Arah LONG vs SHORT (BTC 1 jam `regime_filtered`)

Hipotesis pra-terdaftar dari M10.5: apakah rata-rata hasil bersih `SHORT` BTC tetap lebih rendah daripada `LONG` di dalam rezim 1 jam yang sama (`trending`). Kedua arah selalu dilaporkan.

## Ringkasan per jendela (belum pernah dilihat)

| Jendela | Dataset | Periode evaluasi UTC | Jam | Trx | Return | Biaya 2× | DD maks. | Harga | Slippage | Biaya | Funding | Bersih |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| U1 | `m10ds-9582f48121ef` | 2026-07-02 17:00 → 2026-08-28 17:00 | 1368 | 13 | -4.87% | -7.97% | 11.51% | -257.16 | 103.92 | 103.92 | -22.33 | -487.32 |
| U2 | `m10ds-958154c01b39` | 2026-10-03 17:00 → 2026-11-25 17:00 | 1272 | 18 | +1.56% | -1.46% | 9.25% | +371.22 | 126.01 | 126.01 | +36.98 | +156.18 |

## Perbandingan LONG vs SHORT pada rezim `trending`

| Cakupan | LONG (trx / bersih / avg USD) | SHORT (trx / bersih / avg USD) | Selisih SHORT−LONG | Verdict |
| --- | ---: | ---: | ---: | --- |
| U1 | 9 / -98.74 / -10.97 | 2 / -109.19 / -54.60 | -43.63 | `INSUFFICIENT_SAMPLE` |
| U2 | 2 / -298.70 / -149.35 | 12 / +842.93 / +70.24 | +219.60 | `INSUFFICIENT_SAMPLE` |
| Gabungan (U1 + U2) | 11 / -397.44 / -36.13 | 14 / +733.74 / +52.41 | +88.54 | `INSUFFICIENT_SAMPLE` |

## Gabungan tahap rugi pertama (U1 + U2)

- Total transaksi: **31** (20 rugi, 11 menang) · Rugi sejak harga: **18** · Berbalik rugi setelah eksekusi: **2** · Berbalik rugi karena funding: **0**.
- `PAPER ONLY` · `NO_AUTO_PROMOTION=True` · `delete_short_allowed=False` · Anggaran USD 0.
