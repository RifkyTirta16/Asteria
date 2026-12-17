# Asteria Quantitative Strategy Research Lab v2 (180+ Day Walk-Forward)

- **Generated (UTC)**: `2026-12-17T16:15:53.120062+00:00`
- **Symbols**: `BTC, ETH, SOL` | **Timeframes**: `1h, 4h`
- **Evaluation Span**: `202.71 days` (`4865` common aligned 1h bars; `2026-05-28T22:00:00+00:00` → `2026-12-17T15:00:00+00:00`)
- **Execution Safety**: `PAPER_TRADING_ONLY=True`, `LIVE_EXECUTION_HARD_DISABLED=True`
- **Scientific Integrity**: `zero_fabricated_candles=True`, `oos_parameter_tuning_performed=False`
- **Friction**: `5.0 bps` slippage + `5.0 bps` taker fee each way + real hourly historical funding + conservative wick precedence (`LIQUIDATION → STOP_LOSS → TAKE_PROFIT`)

## 1. Honest Executive Verdict

> **ID**: BELUM ADA PROFIL LULUS 6/6 GRADUATION GATE OOS (baseline_legacy=2/6, regime_filtered=2/6, range_mean_reversion=2/6, structural_trend_v2=3/6). Hasil dilaporkan jujur tanpa tuning OOS; sistem WAJIB tetap PAPER ONLY.
> **EN**: NO PROFILE PASSED 6/6 OOS GRADUATION GATE (baseline_legacy=2/6, regime_filtered=2/6, range_mean_reversion=2/6, structural_trend_v2=3/6). Reported candidly with zero OOS tuning; system remains strictly PAPER ONLY.

- **Pre-committed Hypothesis**: structural_trend_v2 was pre-committed strictly from first-principles crypto perp microstructure and IS (60%) diagnostics (closing volatile_chop loophole, requiring 4h ADX>=20 & ER>=0.22, ATR expansion <= 1.45x, 1h EMA-20 pullback corridor <= 1.5x ATR, ATR% >= 0.45% friction floor, 2.5x ATR stop & 4.0R asymmetric TP, DI spread >= 4.0, adverse funding block >= 0.02%/hr) and evaluated ONCE on OOS with zero parameter re-tuning.
- **Market Regime Distribution (Overall)**: Ranging `57.28%`, Trending `26.59%`, Volatile Chop `16.13%`
- **Equal-Weight Buy & Hold**: IS `+33.61%` | OOS `-48.14%` | Overall `-31.07%`
- **`structural_trend_v2` vs `regime_filtered` Delta**: IS `+8.85%` | OOS `+4.25%` | `volatile_chop` trades reduced `19 → 0`

## 2. Primary 60/40 Walk-Forward Comparison (All 4 Profiles)

### Out-of-Sample (OOS 40% — Unseen Data)

| Profile | Trail | OOS Return | Excess vs B&H | PF | Expectancy | Win Rate | Max DD | Trades | Fees | Funding | Gate |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `baseline_legacy` | `OFF` | **-16.33%** | +31.82% | 0.82 | $-8.00 | 34.2% | 19.62% | 114 | $472.89 | $+26.61 | **2/6** |
| `regime_filtered` | `ON` | **-6.12%** | +42.02% | 0.84 | $-10.46 | 32.0% | 12.82% | 50 | $208.12 | $+27.69 | **2/6** |
| `range_mean_reversion` | `OFF` | **-13.67%** | +34.47% | 0.57 | $-28.38 | 30.6% | 17.20% | 36 | $184.92 | $+4.65 | **2/6** |
| `structural_trend_v2` | `ON` | **-1.88%** | +46.26% | 0.87 | $-9.80 | 36.8% | 11.48% | 19 | $89.65 | $+15.41 | **3/6** |

### In-Sample (IS 60%) & Overall (100%)

| Profile | IS Return | IS PF | IS Expectancy | IS Trades | Overall Return | Overall PF | Overall Max DD | Overall Trades | Overall Fees |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `baseline_legacy` | -43.40% | 0.70 | $-23.15 | 188 | -52.64% | 0.73 | 60.85% | 302 | $1945.96 |
| `regime_filtered` | -9.72% | 0.84 | $-12.85 | 78 | -15.25% | 0.84 | 30.70% | 128 | $692.26 |
| `range_mean_reversion` | -25.24% | 0.44 | $-51.50 | 49 | -35.46% | 0.48 | 38.86% | 85 | $567.01 |
| `structural_trend_v2` | -0.87% | 0.95 | $-3.63 | 24 | -2.73% | 0.92 | 16.60% | 43 | $217.79 |

## 3. Objective 6-Check Graduation Gate Breakdown (OOS)

### `baseline_legacy` — 2/6 Passed

| Check | Status | Actual | Threshold |
|---|---|---|---|
| `oos_positive_expectancy` | **FAIL** | $-8.00/trade | > $0.00/trade |
| `oos_profit_factor` | **FAIL** | 0.82 | >= 1.15 |
| `oos_sample_size` | **PASS** | 114 trades | >= 15 trades |
| `oos_max_drawdown` | **FAIL** | 19.62% | <= 12.00% |
| `oos_beats_or_protects_vs_bh` | **FAIL** | -16.33% (B&H -48.14%) | > +0.00% OOS net return |
| `paper_kill_switch_clean` | **PASS** | N/A (no paper stats) | < 5.00% daily DD |

### `regime_filtered` — 2/6 Passed

| Check | Status | Actual | Threshold |
|---|---|---|---|
| `oos_positive_expectancy` | **FAIL** | $-10.46/trade | > $0.00/trade |
| `oos_profit_factor` | **FAIL** | 0.84 | >= 1.15 |
| `oos_sample_size` | **PASS** | 50 trades | >= 15 trades |
| `oos_max_drawdown` | **FAIL** | 12.82% | <= 12.00% |
| `oos_beats_or_protects_vs_bh` | **FAIL** | -6.12% (B&H -48.14%) | > +0.00% OOS net return |
| `paper_kill_switch_clean` | **PASS** | N/A (no paper stats) | < 5.00% daily DD |

### `range_mean_reversion` — 2/6 Passed

| Check | Status | Actual | Threshold |
|---|---|---|---|
| `oos_positive_expectancy` | **FAIL** | $-28.38/trade | > $0.00/trade |
| `oos_profit_factor` | **FAIL** | 0.57 | >= 1.15 |
| `oos_sample_size` | **PASS** | 36 trades | >= 15 trades |
| `oos_max_drawdown` | **FAIL** | 17.20% | <= 12.00% |
| `oos_beats_or_protects_vs_bh` | **FAIL** | -13.67% (B&H -48.14%) | > +0.00% OOS net return |
| `paper_kill_switch_clean` | **PASS** | N/A (no paper stats) | < 5.00% daily DD |

### `structural_trend_v2` — 3/6 Passed

| Check | Status | Actual | Threshold |
|---|---|---|---|
| `oos_positive_expectancy` | **FAIL** | $-9.80/trade | > $0.00/trade |
| `oos_profit_factor` | **FAIL** | 0.87 | >= 1.15 |
| `oos_sample_size` | **PASS** | 19 trades | >= 15 trades |
| `oos_max_drawdown` | **PASS** | 11.48% | <= 12.00% |
| `oos_beats_or_protects_vs_bh` | **FAIL** | -1.88% (B&H -48.14%) | > +0.00% OOS net return |
| `paper_kill_switch_clean` | **PASS** | N/A (no paper stats) | < 5.00% daily DD |

## 4. Trade Attribution by Entry Regime (Overall)

| Profile | Regime | Trades | Win Rate | PF | Expectancy | Net PnL | Fees |
|---|---|---:|---:|---:|---:|---:|---:|
| `baseline_legacy` | `trending` | 105 | 39.0% | 0.98 | $-1.11 | $-116.06 | $612.81 |
| `baseline_legacy` | `ranging` | 142 | 31.0% | 0.73 | $-17.01 | $-2415.00 | $962.56 |
| `baseline_legacy` | `volatile_chop` | 55 | 23.6% | 0.42 | $-49.70 | $-2733.41 | $370.59 |
| `regime_filtered` | `trending` | 109 | 35.8% | 0.98 | $-1.67 | $-182.40 | $585.55 |
| `regime_filtered` | `ranging` | 0 | 0.0% | no_closed_trades | $+0.00 | $+0.00 | $0.00 |
| `regime_filtered` | `volatile_chop` | 19 | 15.8% | 0.27 | $-70.66 | $-1342.57 | $106.71 |
| `range_mean_reversion` | `trending` | 0 | 0.0% | no_closed_trades | $+0.00 | $+0.00 | $0.00 |
| `range_mean_reversion` | `ranging` | 85 | 27.1% | 0.48 | $-41.71 | $-3545.60 | $567.01 |
| `range_mean_reversion` | `volatile_chop` | 0 | 0.0% | no_closed_trades | $+0.00 | $+0.00 | $0.00 |
| `structural_trend_v2` | `trending` | 43 | 30.2% | 0.92 | $-6.36 | $-273.39 | $217.79 |
| `structural_trend_v2` | `ranging` | 0 | 0.0% | no_closed_trades | $+0.00 | $+0.00 | $0.00 |
| `structural_trend_v2` | `volatile_chop` | 0 | 0.0% | no_closed_trades | $+0.00 | $+0.00 | $0.00 |

## 5. Multi-Fold Walk-Forward Stability (OOS Folds)

### Scheme: `anchored_expanding` (4 folds)

| Profile | Positive OOS Folds | Mean OOS Return | Median OOS Return | Worst OOS MaxDD | Total OOS Trades | Mean OOS Expectancy |
|---|---:|---:|---:|---:|---:|---:|
| `baseline_legacy` | 0/4 | -5.72% | -5.63% | 18.23% | 170 | $-6.33 |
| `regime_filtered` | 2/4 | -0.25% | -0.91% | 10.58% | 79 | $+2.43 |
| `range_mean_reversion` | 1/4 | -5.58% | -6.33% | 11.75% | 50 | $-36.58 |
| `structural_trend_v2` | 2/4 | +0.01% | +0.20% | 8.75% | 26 | $+7.58 |

### Scheme: `rolling_window` (4 folds)

| Profile | Positive OOS Folds | Mean OOS Return | Median OOS Return | Worst OOS MaxDD | Total OOS Trades | Mean OOS Expectancy |
|---|---:|---:|---:|---:|---:|---:|
| `baseline_legacy` | 0/4 | -5.72% | -5.63% | 18.23% | 170 | $-8.01 |
| `regime_filtered` | 2/4 | -0.25% | -0.91% | 10.58% | 79 | $+2.18 |
| `range_mean_reversion` | 1/4 | -5.58% | -6.33% | 11.75% | 50 | $-38.55 |
| `structural_trend_v2` | 2/4 | +0.01% | +0.20% | 8.75% | 26 | $+7.09 |

## 6. Scientific Recommendations & Limitations

- **Next**: Pertahankan PAPER_TRADING_ONLY=True dan LIVE_EXECUTION_HARD_DISABLED=True hingga suatu strategi berbasis first-principles lulus 6/6 Graduation Gate OOS tanpa peeking.
- **Next**: Kumpulkan rekaman histori L2 Orderbook & directional whale delta nyata lewat market_ingestor SQLite/Postgres minimal 30-60 hari agar backtest tidak lagi bergantung pada OHLCV+funding semata.
- **Next**: Uji fitur mikrostruktur lintas-aset (funding-rate carry/basis term structure, cross-sectional momentum/relative strength BTC vs altcoins, dan liquidation cascade absorption) alih-alih menambah indikator lag OHLCV.
- **Disclosure**: Hyperliquid public REST API does not provide historical L2 orderbook snapshots or historical whale wallet states; backtest replays neutral 1.0 bps L2 orderbook and empty whales list (OHLCV + hourly historical funding only).
- **Disclosure**: 15m candles are excluded from 180+ day walk-forward runs because Hyperliquid caps candleSnapshot at ~5,000 bars (~52 days for 15m), which would create asymmetric OOS-only timeframe availability.
- **Disclosure**: Friction model applies 5 bps adverse entry/exit slippage + 5 bps taker fee each way (~20 bps round-trip) + real hourly historical funding + conservative wick precedence (LIQUIDATION -> STOP_LOSS -> TAKE_PROFIT).
- **Disclosure**: PAPER_TRADING_ONLY=True and LIVE_EXECUTION_HARD_DISABLED=True remain strictly enforced regardless of backtest outcome.
