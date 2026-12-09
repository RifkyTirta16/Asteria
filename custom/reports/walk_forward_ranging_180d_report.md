# Laporan Riset & Benchmark Walk-Forward 180+ Hari (`1h+4h`) — Analisis Rezim `ranging`

- **Dibuat (UTC)**: `2026-12-08 22:46:21 UTC` | **Simbol**: `BTC, ETH, SOL` | **Timeframe**: `1h,4h`
- **Rentang Evaluasi Aktual**: `2026-05-20 05:00 UTC` s.d. `2026-12-08 22:00 UTC` (**4865 bar 1h / 202.71 hari**; target >= 180 hari: **TERPENUHI**)
- **Kepatuhan Integritas**: `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`, `strategy_logic_modified=False`, `oos_parameter_tuning_performed=False`, `zero_fabricated_candles=True`

## 1. Ringkasan Eksekutif & Putusan Jujur

**PUTUSAN JUJUR: EDGE BELUM TERBUKTI (NEGATIF OOS — SEKADAR KALAH LEBIH SEDIKIT). TIDAK LAYAK EKSEKUSI LIVE (`PAPER ONLY`).**

- **`regime_filtered` (OOS 40%)**: Net Return **`-5.08%`**, Trades **52** (`16W/36L`, WR `30.8%`), PF **`0.87`**, Expectancy **`$-8.70/trade`**, Sharpe `-0.76`, Sortino `-1.10`, MaxDD **`14.02%`**, Fees `$228.74`, Funding `$+14.40`, Excess vs B&H `+39.71%`.
- **`baseline_legacy` (OOS 40%)**: Net Return **`-19.91%`**, Trades **115** (`39W/76L`, WR `33.9%`), PF **`0.79`**, Expectancy **`$-8.68/trade`**, Sharpe `-2.62`, Sortino `-3.51`, MaxDD **`24.09%`**, Fees `$461.70`, Funding `$+13.34`, Excess vs B&H `+24.88%`.
- **Buy & Hold Equal-Weighted (`BTC, ETH, SOL`)**: IS `+21.42%` | OOS **`-44.79%`** | Overall `-33.48%`.

## 2. Metodologi, Provenance Data & Batas API Hyperliquid

Data ditarik sekali langsung dari Hyperliquid Public `/info` (`candleSnapshot` + `fundingHistory`) dengan `end_time_utc` sejajar jam `2026-12-08 22:00 UTC`, `--days 205`, timeframe **`1h,4h`**, modal awal `$10,000.00`, leverage request `3.0x`, slippage `5.0 bps`/sisi, taker fee `5.0 bps`/sisi, dan trailing stop `regime_filtered=True` vs `baseline_legacy=False`.

- **Mengapa `15m` dikeluarkan**: Hyperliquid membatasi `candleSnapshot` pada ~5.000 bar per interval (untuk `15m` hanya ~52,08 hari). Jika `15m` dimasukkan pada rentang 205 hari, jendela In-Sample awal tidak punya data `15m` sedangkan jendela Out-of-Sample terakhir punya data `15m` — kontaminasi struktural antar-split.
- **Batas gulir `1h` Hyperliquid**: Kapasitas `1h` adalah ~5.000 bar (~208,33 hari). Meminta `--days 205` memberikan ~4.920 bar `1h` (~80 bar di bawah batas gulir) dan setelah dikurangi warmup 55 bar 1h menghasilkan **4865 bar evaluasi** (**202.71 hari**), tanpa memalsukan satu pun candle.

| Simbol | Bar 1h | Awal 1h (UTC) | Akhir 1h (UTC) | Gap 1h | Bar 4h (Warmup) | Titik Funding |
| :--- | ---: | :--- | :--- | ---: | ---: | ---: |
| BTC | 4920 | 2026-05-17 22:00 | 2026-12-08 21:00 | 0 (0h) | 1289 (60 pre) | 4920 |
| ETH | 4920 | 2026-05-17 22:00 | 2026-12-08 21:00 | 0 (0h) | 1289 (60 pre) | 4920 |
| SOL | 4920 | 2026-05-17 22:00 | 2026-12-08 21:00 | 0 (0h) | 1289 (60 pre) | 4920 |

## 3. Benchmark Walk-Forward Utama (Split 60/40: In-Sample vs Out-of-Sample vs Overall)

Batas split kronologis (`train_ratio=0.60`): `2026-09-18 20:00 UTC` (IS `2919` bar, OOS `1946` bar).

| Window | Profil | Trades (W/L) | WR% | PF | Expectancy | Net Return | Sharpe | Sortino | MaxDD | Fees | Funding | B&H | Excess vs B&H |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| In-Sample (60%) | `baseline_legacy` | 190 (58/132) | 30.5% | 0.66 | $-24.83 | -46.50% | -4.78 | -6.21 | 52.19% | $1441.01 | $-44.54 | +21.42% | -67.92% |
| In-Sample (60%) | `regime_filtered` | 77 (26/51) | 33.8% | 0.82 | $-14.24 | -10.97% | -1.20 | -1.72 | 28.15% | $490.29 | $-27.76 | +21.42% | -32.39% |
| Out-of-Sample (40%) | `baseline_legacy` | 115 (39/76) | 33.9% | 0.79 | $-8.68 | -19.91% | -2.62 | -3.51 | 24.09% | $461.70 | $+13.34 | -44.79% | +24.88% |
| Out-of-Sample (40%) | `regime_filtered` | 52 (16/36) | 30.8% | 0.87 | $-8.70 | -5.08% | -0.76 | -1.10 | 14.02% | $228.74 | $+14.40 | -44.79% | +39.71% |
| Overall (100%) | `baseline_legacy` | 305 (97/208) | 31.8% | 0.70 | $-18.74 | -57.15% | -3.94 | -5.19 | 60.85% | $1902.71 | $-31.20 | -33.48% | -23.67% |
| Overall (100%) | `regime_filtered` | 129 (42/87) | 32.6% | 0.84 | $-12.01 | -15.49% | -1.03 | -1.47 | 30.70% | $719.03 | $-13.36 | -33.48% | +17.99% |

- **Trade Lintas Batas Split (`baseline_legacy`)**: `1` trade dibuka di IS dan ditutup di OOS (realized PnL `$-60.13`, masuk ke bucket OOS sesuai aturan `closed_at_utc > split_utc`; IDs: `TRD-SOL-A4F97771`).
- **Trade Lintas Batas Split (`regime_filtered`)**: `0` trade dibuka di IS dan ditutup di OOS (realized PnL `$+0.00`, masuk ke bucket OOS sesuai aturan `closed_at_utc > split_utc`; IDs: `tidak ada`).

## 4. Bedah Mendalam Rezim `ranging` vs Non-Ranging (`trending`, `volatile_chop`)

### 4.1 Distribusi Waktu Pasar (% Bar `1h`)

| Cakupan | Bars | `ranging` | `trending` | `volatile_chop` | `unknown` |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Portofolio Overall | 14595 | 57.27% (8359) | 26.67% (3893) | 16.05% (2343) | 0.00% (0) |
| Portofolio In-Sample | 8757 | 56.64% (4960) | 26.41% (2313) | 16.95% (1484) | 0.00% (0) |
| Portofolio Out-of-Sample | 5838 | 58.22% (3399) | 27.06% (1580) | 14.71% (859) | 0.00% (0) |
| `BTC` Overall | 4865 | 57.76% (2810) | 25.92% (1261) | 16.32% (794) | 0.00% (0) |
| `ETH` Overall | 4865 | 57.49% (2797) | 27.03% (1315) | 15.48% (753) | 0.00% (0) |
| `SOL` Overall | 4865 | 56.57% (2752) | 27.07% (1317) | 16.36% (796) | 0.00% (0) |

### 4.2 Mekanisme Filter & Alasan Blokir/Veto di Rezim `ranging`

Pada `regime_filtered` (`custom/engine/ai_desk.py`), `classify_market_regime` melabeli bar sebagai `ranging` bila `adx_14 < 18.0` atau `efficiency_ratio_20 < 0.20`. Syarat `regime_passes` menuntut `regime_1h == 'trending'` atau (`adx_4h >= 25.0 and adx_1h >= 20.0 and er_1h >= 0.24`). Karena bar `ranging` selalu gagal pada kondisi tersebut, `regime_filtered` menandai flag `Regime filter blocked chop/range` dan memblokir entry (`PASS`), serta Bear Skeptic menambah `skeptic_ranging_veto` bila `adx_1h < 18.0 and er_1h < 0.20`. Perhatikan pula bahwa pengecekan `htf_mtf_non_alignment` dievaluasi sebelum `elif not regime_passes`, sehingga banyak bar `ranging` tercatat `analyst_block_reason='htf_mtf_non_alignment'` sekaligus `regime_filter_blocked=True`.

- **`regime_filtered` di bar `ranging`** (8359 bar-simbol, 1612 skip krn posisi masih terbuka): Analyst `PASS`=6747, `regime_filter_blocked`=6747, Approved entries=**0**. Rincian alasan Analyst `PASS` saat `ranging`: `{'htf_mtf_non_alignment': 4508, 'regime_filter_chop_range': 2239}`.
- **`baseline_legacy` di bar `ranging`** (8359 bar-simbol, 2674 skip krn posisi masih terbuka): Analyst LONG=1293, SHORT=2227, PASS=2165, Skeptic VETO=0, RiskGate reject=3374, Approved entries=**146**.
- **Penolakan RiskGate keseluruhan (`regime_filtered` / `baseline_legacy`)**: `{'correlated_cluster_count': 207, 'correlated_cluster_risk': 958, 'post_stop_cooldown': 27}` / `{'correlated_cluster_count': 38, 'correlated_cluster_risk': 5460, 'daily_dd_kill_switch': 38, 'margin_fee_capacity': 564, 'max_total_exposure': 12, 'post_stop_cooldown': 672}`.

### 4.3 Performa Trade Berdasarkan Rezim Entry (`ranging` vs `trending` vs `volatile_chop` vs `non_ranging`)

**Overall (100%)**

| Profil | Rezim Entry | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Fees | Avg Hold | Realized DD$ | Share Gross Loss |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | `ranging` | 146 (44/102) | 30.1% | 0.68 | $-19.70 | $-2876.78 | $951.33 | 16.2h | $2924.17 | 47.9% |
| `baseline_legacy` | `trending` | 105 (40/65) | 38.1% | 0.89 | $-5.68 | $-596.17 | $609.52 | 12.4h | $1270.70 | 29.8% |
| `baseline_legacy` | `volatile_chop` | 54 (13/41) | 24.1% | 0.47 | $-41.53 | $-2242.39 | $341.86 | 19.1h | $3180.32 | 22.3% |
| `baseline_legacy` | `non_ranging` | 159 (53/106) | 33.3% | 0.71 | $-17.85 | $-2838.56 | $951.38 | 14.6h | $4057.20 | 52.1% |
| `regime_filtered` | `ranging` | 0 (0/0) | 0.0% | N/A (no_closed_trades) | $+0.00 | $+0.00 | $0.00 | 0.0h | $0.00 | 0.0% |
| `regime_filtered` | `trending` | 109 (38/71) | 34.9% | 0.94 | $-4.25 | $-463.06 | $601.07 | 27.7h | $2400.48 | 81.1% |
| `regime_filtered` | `volatile_chop` | 20 (4/16) | 20.0% | 0.41 | $-54.31 | $-1086.17 | $117.96 | 24.2h | $1569.94 | 18.9% |
| `regime_filtered` | `non_ranging` | 129 (42/87) | 32.6% | 0.84 | $-12.01 | $-1549.23 | $719.03 | 27.1h | $3333.62 | 100.0% |

**In-Sample (60%)**

| Profil | Rezim Entry | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Fees | Avg Hold | Realized DD$ | Share Gross Loss |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | `ranging` | 97 (29/68) | 29.9% | 0.67 | $-23.51 | $-2280.16 | $743.04 | 16.0h | $2421.32 | 49.6% |
| `baseline_legacy` | `trending` | 59 (22/37) | 37.3% | 0.86 | $-8.94 | $-527.23 | $440.52 | 11.8h | $1270.70 | 27.3% |
| `baseline_legacy` | `volatile_chop` | 34 (7/27) | 20.6% | 0.41 | $-56.17 | $-1909.83 | $257.45 | 19.8h | $2597.22 | 23.1% |
| `baseline_legacy` | `non_ranging` | 93 (29/64) | 31.2% | 0.66 | $-26.21 | $-2437.07 | $697.97 | 14.8h | $3458.72 | 50.4% |
| `regime_filtered` | `ranging` | 0 (0/0) | 0.0% | N/A (no_closed_trades) | $+0.00 | $+0.00 | $0.00 | 0.0h | $0.00 | 0.0% |
| `regime_filtered` | `trending` | 66 (24/42) | 36.4% | 0.94 | $-4.38 | $-289.36 | $410.43 | 27.7h | $2400.48 | 82.2% |
| `regime_filtered` | `volatile_chop` | 11 (2/9) | 18.2% | 0.28 | $-73.40 | $-807.36 | $79.85 | 19.5h | $1066.29 | 17.9% |
| `regime_filtered` | `non_ranging` | 77 (26/51) | 33.8% | 0.82 | $-14.24 | $-1096.72 | $490.29 | 26.5h | $3003.47 | 100.0% |

**Out-of-Sample (40%)**

| Profil | Rezim Entry | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Fees | Avg Hold | Realized DD$ | Share Gross Loss |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | `ranging` | 49 (15/34) | 30.6% | 0.71 | $-12.18 | $-596.61 | $208.28 | 16.7h | $643.09 | 42.8% |
| `baseline_legacy` | `trending` | 46 (18/28) | 39.1% | 0.96 | $-1.50 | $-68.93 | $169.01 | 13.0h | $547.01 | 37.3% |
| `baseline_legacy` | `volatile_chop` | 20 (6/14) | 30.0% | 0.65 | $-16.63 | $-332.56 | $84.40 | 17.9h | $791.28 | 19.9% |
| `baseline_legacy` | `non_ranging` | 66 (24/42) | 36.4% | 0.85 | $-6.08 | $-401.49 | $253.41 | 14.5h | $1146.15 | 57.2% |
| `regime_filtered` | `ranging` | 0 (0/0) | 0.0% | N/A (no_closed_trades) | $+0.00 | $+0.00 | $0.00 | 0.0h | $0.00 | 0.0% |
| `regime_filtered` | `trending` | 43 (14/29) | 32.6% | 0.94 | $-4.04 | $-173.70 | $190.63 | 27.6h | $907.97 | 79.3% |
| `regime_filtered` | `volatile_chop` | 9 (2/7) | 22.2% | 0.62 | $-30.98 | $-278.80 | $38.11 | 29.9h | $503.65 | 20.7% |
| `regime_filtered` | `non_ranging` | 52 (16/36) | 30.8% | 0.87 | $-8.70 | $-452.50 | $228.74 | 28.0h | $1155.65 | 100.0% |

## 5. Atribusi Per-Simbol (`BTC`, `ETH`, `SOL`)

_Catatan: modal awal `$10,000` dipakai bersama lintas 3 simbol oleh PaperTrader; `Ret on Init Cap%` adalah `Net PnL simbol / $10,000` untuk melihat kontribusi dolar aktual tiap simbol terhadap portofolio._

**Out-of-Sample (40%)**

| Profil | Simbol | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Ret on Init Cap | Sym B&H | `ranging` PnL (Trades) | `non_ranging` PnL (Trades) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | BTC | 56 (17/39) | 30.4% | 0.61 | $-18.64 | $-1043.77 | -10.44% | -41.54% | $-658.16 (18) | $-385.60 (38) |
| `baseline_legacy` | ETH | 38 (12/26) | 31.6% | 0.78 | $-8.79 | $-333.95 | -3.34% | -45.56% | $-371.28 (17) | $+37.33 (21) |
| `baseline_legacy` | SOL | 21 (10/11) | 47.6% | 1.64 | $+18.08 | $+379.61 | +3.80% | -47.26% | $+432.83 (14) | $-53.23 (7) |
| `regime_filtered` | BTC | 22 (7/15) | 31.8% | 0.93 | $-4.44 | $-97.78 | -0.98% | -41.54% | $+0.00 (0) | $-97.78 (22) |
| `regime_filtered` | ETH | 16 (4/12) | 25.0% | 0.64 | $-25.89 | $-414.21 | -4.14% | -45.56% | $+0.00 (0) | $-414.21 (16) |
| `regime_filtered` | SOL | 14 (5/9) | 35.7% | 1.07 | $+4.25 | $+59.48 | +0.59% | -47.26% | $+0.00 (0) | $+59.48 (14) |

**In-Sample (60%)**

| Profil | Simbol | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Ret on Init Cap | Sym B&H | `ranging` PnL (Trades) | `non_ranging` PnL (Trades) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | BTC | 83 (32/51) | 38.6% | 0.98 | $-1.42 | $-118.11 | -1.18% | +5.25% | $+886.95 (33) | $-1005.06 (50) |
| `baseline_legacy` | ETH | 58 (13/45) | 22.4% | 0.39 | $-53.14 | $-3082.09 | -30.82% | +24.14% | $-1905.63 (34) | $-1176.47 (24) |
| `baseline_legacy` | SOL | 49 (13/36) | 26.5% | 0.59 | $-30.96 | $-1517.03 | -15.17% | +34.87% | $-1261.49 (30) | $-255.54 (19) |
| `regime_filtered` | BTC | 26 (10/16) | 38.5% | 1.08 | $+5.15 | $+133.80 | +1.34% | +5.25% | $+0.00 (0) | $+133.80 (26) |
| `regime_filtered` | ETH | 26 (6/20) | 23.1% | 0.57 | $-44.72 | $-1162.66 | -11.63% | +24.14% | $+0.00 (0) | $-1162.66 (26) |
| `regime_filtered` | SOL | 25 (10/15) | 40.0% | 0.96 | $-2.71 | $-67.86 | -0.68% | +34.87% | $+0.00 (0) | $-67.86 (25) |

**Overall (100%)**

| Profil | Simbol | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Ret on Init Cap | Sym B&H | `ranging` PnL (Trades) | `non_ranging` PnL (Trades) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline_legacy` | BTC | 139 (49/90) | 35.3% | 0.85 | $-8.36 | $-1161.87 | -11.62% | -38.54% | $+228.79 (51) | $-1390.66 (88) |
| `baseline_legacy` | ETH | 96 (25/71) | 26.0% | 0.48 | $-35.58 | $-3416.04 | -34.16% | -32.56% | $-2276.91 (51) | $-1139.13 (45) |
| `baseline_legacy` | SOL | 70 (23/47) | 32.9% | 0.73 | $-16.25 | $-1137.42 | -11.37% | -29.34% | $-828.66 (44) | $-308.77 (26) |
| `regime_filtered` | BTC | 48 (17/31) | 35.4% | 1.01 | $+0.75 | $+36.02 | +0.36% | -38.54% | $+0.00 (0) | $+36.02 (48) |
| `regime_filtered` | ETH | 42 (10/32) | 23.8% | 0.59 | $-37.54 | $-1576.87 | -15.77% | -32.56% | $+0.00 (0) | $-1576.87 (42) |
| `regime_filtered` | SOL | 39 (15/24) | 38.5% | 1.00 | $-0.21 | $-8.38 | -0.08% | -29.34% | $+0.00 (0) | $-8.38 (39) |

## 6. Uji Stabilitas Multi-Fold Walk-Forward (Anchored Expanding & Rolling Window)

### 6.1 Anchored Expanding Folds

- **Ringkasan (`4` fold)**: `regime_filtered` OOS positif **2/4** (mean `+0.36%`, median `+0.12%`, worst MaxDD `11.45%`, total OOS trades `78`) vs `baseline_legacy` OOS positif **0/4** (mean `-8.88%`, median `-9.40%`, worst MaxDD `17.66%`, total OOS trades `174`).

| Fold | OOS Range (UTC) | Bars (IS/OOS) | OOS `ranging%` | B&H OOS | `regime_filtered` OOS (Ret / PF / Sharpe / DD / Trades) | `baseline_legacy` OOS (Ret / PF / Sharpe / DD / Trades [rng]) |
| ---: | :--- | ---: | ---: | ---: | :--- | :--- |
| 1 | `2026-08-10..2026-09-09` | 1985/720 | 58.1% | +29.03% | +9.83% / 1.94 / +4.82 / 4.78% / 16 | -8.38% / 0.75 / -2.96 / 15.77% / 39 [23 rng: $-724.79] |
| 2 | `2026-09-09..2026-10-09` | 2705/720 | 59.0% | +5.18% | -4.40% / 0.70 / -1.98 / 7.66% / 20 | -13.47% / 0.66 / -4.42 / 17.66% / 45 [22 rng: $-659.21] |
| 3 | `2026-10-09..2026-11-08` | 3425/720 | 62.2% | -15.38% | -8.63% / 0.43 / -4.39 / 11.45% / 17 | -10.41% / 0.76 / -3.49 / 16.14% / 43 [21 rng: $+368.73] |
| 4 | `2026-11-08..2026-12-08` | 4145/720 | 52.9% | -33.18% | +4.63% / 1.35 / +2.01 / 9.20% / 25 | -3.26% / 0.91 / -0.91 / 15.04% / 47 [14 rng: $-350.19] |

### 6.2 Rolling Window Folds

- **Ringkasan (`4` fold)**: `regime_filtered` OOS positif **2/4** (mean `+0.36%`, median `+0.12%`, worst MaxDD `11.45%`, total OOS trades `78`) vs `baseline_legacy` OOS positif **0/4** (mean `-8.88%`, median `-9.40%`, worst MaxDD `17.66%`, total OOS trades `174`).

| Fold | OOS Range (UTC) | Bars (IS/OOS) | OOS `ranging%` | B&H OOS | `regime_filtered` OOS (Ret / PF / Sharpe / DD / Trades) | `baseline_legacy` OOS (Ret / PF / Sharpe / DD / Trades [rng]) |
| ---: | :--- | ---: | ---: | ---: | :--- | :--- |
| 1 | `2026-08-10..2026-09-09` | 1985/720 | 58.1% | +29.03% | +9.83% / 1.94 / +4.82 / 4.78% / 16 | -8.38% / 0.75 / -2.96 / 15.77% / 39 [23 rng: $-724.79] |
| 2 | `2026-09-09..2026-10-09` | 1985/720 | 59.0% | +5.18% | -4.40% / 0.70 / -1.98 / 7.66% / 20 | -13.47% / 0.66 / -4.42 / 17.66% / 45 [22 rng: $-739.53] |
| 3 | `2026-10-09..2026-11-08` | 1985/720 | 62.2% | -15.38% | -8.63% / 0.43 / -4.39 / 11.45% / 17 | -10.41% / 0.76 / -3.49 / 16.14% / 43 [21 rng: $+468.23] |
| 4 | `2026-11-08..2026-12-08` | 1985/720 | 52.9% | -33.18% | +4.63% / 1.35 / +2.01 / 9.20% / 25 | -3.26% / 0.91 / -0.91 / 15.04% / 47 [14 rng: $-667.98] |

## 7. Keterbatasan Struktural & Langkah Riset Selanjutnya

- Hyperliquid public /info API tidak menyediakan histori L2 orderbook maupun snapshot posisi whale historis; backtest memakai synthetic neutral orderbook (imbalance_ratio=0.0, spread_bps=1.0) dan whales=[]. Modul sinyal whale dan AI Desk belum teruji historis sampai R2 (--watch --ws SQLite) mengumpulkan data live.
- Hyperliquid membatasi candleSnapshot hingga ~5.000 bar per interval (15m ~= 52,08 hari, 1h ~= 208,33 hari). Timeframe 15m dikeluarkan secara sadar pada riset 180+ hari agar tidak mengkontaminasi OOS saja.
- Likuidasi isolated memakai Maintenance Margin Rate statis 0.5%; bursa nyata memakai tiered MMR dan biaya likuidasi tambahan.
- Atribusi trade In-Sample vs Out-of-Sample di WalkForwardBacktester memakai closed_at_utc <= split_utc, sementara kurva ekuitas bar-by-bar mencatat unrealized MTM sebelum dan sesudah split secara berkelanjutan.
- Nol perubahan logika strategi/RiskGate dan nol tuning parameter pada data Out-of-Sample dilakukan dalam riset ini.
- **Langkah Riset Berikutnya**: (1) Bangun jalur perekaman snapshot L2 & whale persisten ke SQLite lewat `--watch --ws` (Milestone R2) agar fitur whale & orderbook AI Desk dapat diuji secara historis tanpa bias; (2) Jika ingin mengeksploitasi rezim `ranging` yang mendominasi sebagian besar bar `1h`, rancang hipotesis *mean-reversion* terpisah dengan uji walk-forward baru (bukan men-tuning parameter di atas data OOS ini).
