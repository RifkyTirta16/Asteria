# M10-4 · Studi Pra-Terdaftar pada Data Belum Pernah Dilihat

[Roadmap](../ROADMAP.md) · [Tugas](DEVELOPMENT_TASKS.md) · [Audit M10](M10_FOUNDATION.md) · [Diagnosis M10.5](M10_5_TRADE_DIAGNOSTICS.md)

**Status per 1 Januari 2027 — eksperimen selesai, 0/4 kandidat lulus gerbang promosi.** Seluruh logika, ambang batas, parameter, dan kriteria gerbang dikunci di [m10_study_m104.py](../custom/research/m10_study_m104.py) dan lulus tes sintetis [test_m10_study_m104.py](../custom/tests/test_m10_study_m104.py) **sebelum** satu pun data unseen Hyperliquid ditarik. Tidak ada parameter yang diubah setelah hasil terlihat.

## Dataset beku (`0` gap, `complete=True`)

| Studi | Dataset | Simbol | Rentang UTC | Cakupan | SHA-256 (awalan) |
| --- | --- | --- | --- | --- | --- |
| Study 1 (`U1`) | [manifest](../custom/reports/m10_4_dataset_u1.manifest.json) `m10ds-9582f48121ef` | BTC | 2026-06-07 → 2026-08-28 | 1.968 bar 1j, 551 bar 4j, 1.968 funding (eval mulai 2026-07-02 17:00) | `9582f48121ef` |
| Study 1 (`U2`) | [manifest](../custom/reports/m10_4_dataset_u2.manifest.json) `m10ds-958154c01b39` | BTC | 2026-08-28 → 2026-11-25 | 2.136 bar 1j, 593 bar 4j, 2.136 funding (eval mulai 2026-10-03 17:00) | `958154c01b39` |
| Study 2 (`550d 4H`) | [manifest](../custom/reports/m10_4_dataset_4h_550d.manifest.json) `m10ds-fbb88a10b509` | BTC, ETH, SOL | 2025-01-01 → 2026-07-05 | 3.305 bar 4j × 3, 13.220 funding × 3 (disjoint sebelum Window B) | `fbb88a10b509` |

*Catatan transparansi:* jendela evaluasi `U1` (`1.368` jam) dan `U2` (`1.272` jam) tidak tumpang tindih dengan periode uji akhir yang pernah diamati di M10.5 (`2026-09-15 → 2026-10-03` dan `2026-12-13 → 2026-12-31`), sementara riwayat awal sebelum `eval_start` dipakai hanya untuk pemanasan indikator. Dataset `550d 4H` (`m10ds-fbb88a10b509`) 100% disjoint dan berakhir tepat sebelum `m10ds-cb6a44205ebe` dimulai.

---

## Study 1 · Uji Arah `LONG` vs `SHORT` (`BTC` 1 jam `regime_filtered`)

[Laporan Markdown](../custom/reports/m10_4_directional_1h.md) · [JSON](../custom/reports/m10_4_directional_1h.json)

- **U1** (pasar naik `+26,08%` Buy & Hold): `13` transaksi, return `-4,87%` (stres 2× `-7,97%`, DD `11,51%`). Di rezim `trending`: `LONG` `9` trx (`-98,74 USD`, avg `-10,97`) vs `SHORT` `2` trx (`-109,19 USD`, avg `-54,60`).
- **U2** (pasar turun `-31,05%` Buy & Hold): `18` transaksi, return `+1,56%` (stres 2× `-1,46%`, DD `9,25%`). Di rezim `trending`: `LONG` `2` trx (`-298,70 USD`, avg `-149,35`) vs `SHORT` **`12` trx (`+842,93 USD`, avg `+70,24`, win rate `58,3%`)**.
- **Gabungan (U1 + U2):** `31` transaksi (`20` rugi, `11` menang) — **`18` sudah rugi sejak harga acuan**, `2` berbalik rugi setelah eksekusi, `0` setelah funding. Di rezim `trending`: `SHORT` `+733,74 USD` (`14` trx) vs `LONG` `-397,44 USD` (`11` trx).
- **Keputusan pra-terdaftar:** `INSUFFICIENT_SAMPLE` (masing-masing arah di rezim `trending` masih `< 20`). Temuan ini membuktikan `SHORT` **tidak boleh dihapus** karena justru menopang strategi saat pasar turun.

---

## Study 2 · 4 Hipotesis Struktural 4H (550 Hari Disjoint)

[Laporan Markdown](../custom/reports/m10_4_hypotheses_4h_550d.md) · [JSON](../custom/reports/m10_4_hypotheses_4h_550d.json)

Pembagian kronologis: **Warmup** `1.322` bar 4j (`2025-01-01 → 2025-08-09`), **Validasi** `991` bar 4j (`2025-08-09 → 2026-01-21`, Buy & Hold `-27,76%`), **Uji Akhir OOS** `992` bar 4j (`2026-01-21 → 2026-07-05`, Buy & Hold `-34,95%`). Seluruh hipotesis melewati batas minimum `>= 20` transaksi di validasi maupun uji akhir.

| Hipotesis (4j) | Validasi | Trx | Uji Akhir OOS | Trx | Biaya 2× | PF | DD Maks. | Gerbang M10-4 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `donchian_4h_trend` | -2.24% | 75 | +1.49% | 72 | -3.06% | 1.03 | 28.32% | GAGAL |
| `funding_carry_trend_4h` | -23.16% | 46 | -14.30% | 37 | -15.85% | 0.59 | 19.38% | GAGAL |
| `rel_strength_rotation_4h` | -4.01% | 112 | -9.49% | 93 | -14.27% | 0.74 | 17.09% | GAGAL |
| `vol_carry_breakout_4h` | -3.35% | 42 | +6.55% | 40 | -1.54% | 1.17 | 24.09% | GAGAL |

### Pelajaran penting (anti-overfit)
1. **`funding_carry_trend_4h` gagal di sampel besar:** hipotesis yang sempat tampak unggul di dua jendela 18 hari (`M10-H1`, 4–7 trx) ternyata merugi `-23,16%` di validasi dan `-14,30%` di uji akhir 550 hari. Penyebab mekanisnya terlihat jelas: ambang `avg_f >= 0.00005` menyebabkan **`0` posisi SHORT** dibuka sepanjang pasar turun 2026.
2. **Sinyal struktural simetris 4H jauh lebih tahan banting dibanding strategi 1H, tetapi belum lolos stres biaya 2× & batas risiko DD ≤ 15%:** `vol_carry_breakout_4h` mencatat `+6,55%` (OOS vs Buy & Hold `-34,95%`, funding `+$9,00`, PF `1,17`), namun masih `-3,35%` di validasi, `-1,54%` pada biaya 2×, dan drawdown maksimum `24,09%`.
3. **Arah riset berikutnya (bukan tuning membabi buta):** risiko/ukuran posisi (saat ini `1,5%`/posisi pada leverage `3×` menghasilkan DD `17%–28%`) dan simetri filter funding perlu dirancang ulang sebagai hipotesis baru sebelum diuji di periode masa depan (*forward paper*) — tetap `$0` AI dan tanpa promosi otomatis.

---

## Reproduksi byte-exact

```sh
.venv/bin/python -m custom.research.m10_study_m104 run-study1 \
  --dataset-u1 runtime/m10_datasets/m10ds-9582f48121ef.json \
  --u1-eval-start-utc 2026-07-02T17:00:00Z \
  --dataset-u2 runtime/m10_datasets/m10ds-958154c01b39.json \
  --u2-eval-start-utc 2026-10-03T17:00:00Z \
  --out-json runtime/check_s1.json --out-md runtime/check_s1.md
cmp runtime/check_s1.json custom/reports/m10_4_directional_1h.json
cmp runtime/check_s1.md custom/reports/m10_4_directional_1h.md

.venv/bin/python -m custom.research.m10_study_m104 run-study2 \
  --dataset runtime/m10_datasets/m10ds-fbb88a10b509.json \
  --out-json runtime/check_s2.json --out-md runtime/check_s2.md
cmp runtime/check_s2.json custom/reports/m10_4_hypotheses_4h_550d.json
cmp runtime/check_s2.md custom/reports/m10_4_hypotheses_4h_550d.md
```

`PAPER_ONLY=True` · `NO_AUTO_PROMOTION=True` · `worker_activation_allowed=False` · `budget_approved_usd=0.0`.
