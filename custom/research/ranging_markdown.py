"""Indonesian Markdown renderer for the validated research report."""

from __future__ import annotations

from typing import Optional

from custom.research.ranging_models import RangingResearchReport


def _fmt_pf(pf: Optional[float], note: str) -> str:
    if pf is None:
        return f"N/A ({note})"
    return f"{pf:.2f}"


def _fmt_ratio(val: Optional[float]) -> str:
    if val is None:
        return "N/A"
    return f"{val:+.2f}"


def render_indonesian_report_markdown(report: RangingResearchReport) -> str:
    """Render a crisp, critical, honest Bahasa Indonesia technical report."""
    meta = report.metadata
    prov = report.dataset_provenance
    pwf = report.primary_walk_forward_60_40
    reg_rep = pwf.profiles["regime_filtered"]
    base_rep = pwf.profiles["baseline_legacy"]
    bh = pwf.buy_and_hold

    reg_oos = reg_rep.out_of_sample
    base_oos = base_rep.out_of_sample
    reg_is = reg_rep.in_sample
    base_is = base_rep.in_sample
    reg_all = reg_rep.overall
    base_all = base_rep.overall

    lines: list[str] = []
    lines.append("# Laporan Riset & Benchmark Walk-Forward 180+ Hari (`1h+4h`) — Analisis Rezim `ranging`")
    lines.append("")
    lines.append(
        f"- **Dibuat (UTC)**: `{meta.generated_at_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}` | "
        f"**Simbol**: `{', '.join(meta.symbols)}` | **Timeframe**: `{','.join(meta.timeframes)}`"
    )
    lines.append(
        f"- **Rentang Evaluasi Aktual**: `{prov.eval_start_utc.strftime('%Y-%m-%d %H:%M UTC')}` s.d. "
        f"`{prov.eval_end_utc.strftime('%Y-%m-%d %H:%M UTC')}` "
        f"(**{prov.eval_bars_union} bar 1h / {prov.eval_days_span:.2f} hari**; target >= 180 hari: "
        f"**{'TERPENUHI' if prov.meets_180d_requirement else 'TIDAK TERPENUHI'}**)"
    )
    lines.append(
        f"- **Kepatuhan Integritas**: `PAPER_TRADING_ONLY={meta.paper_trading_only}`, "
        f"`LIVE_EXECUTION_HARD_DISABLED={meta.live_execution_hard_disabled}`, "
        f"`strategy_logic_modified={meta.strategy_logic_modified}`, "
        f"`oos_parameter_tuning_performed={meta.oos_parameter_tuning_performed}`, "
        f"`zero_fabricated_candles={prov.zero_fabricated_candles}`"
    )
    lines.append("")

    # 1. Ringkasan Eksekutif & Putusan Jujur
    lines.append("## 1. Ringkasan Eksekutif & Putusan Jujur")
    lines.append("")

    oos_profitable_reg = reg_oos.net_return_pct > 0.0 and reg_oos.expectancy_usd > 0.0
    if not oos_profitable_reg:
        if (
            reg_oos.net_return_pct > base_oos.net_return_pct
            and reg_oos.net_return_pct > bh.portfolio_out_of_sample_pct
        ):
            verdict_head = (
                "**PUTUSAN JUJUR: EDGE BELUM TERBUKTI (NEGATIF OOS — SEKADAR KALAH LEBIH SEDIKIT). "
                "TIDAK LAYAK EKSEKUSI LIVE (`PAPER ONLY`).**"
            )
        else:
            verdict_head = (
                "**PUTUSAN JUJUR: GAGAL / EXPECTANCY OOS NEGATIF. TIDAK LAYAK EKSEKUSI LIVE (`PAPER ONLY`).**"
            )
    else:
        verdict_head = (
            "**PUTUSAN JUJUR: OOS POSITIF, NAMUN WAJIB CEK STABILITAS MULTI-FOLD, SAMPLE SIZE, "
            "DAN KETERBATASAN DATA L2/WHALE (`PAPER ONLY`).**"
        )
    lines.append(verdict_head)
    lines.append("")
    lines.append(
        f"- **`regime_filtered` (OOS 40%)**: Net Return **`{reg_oos.net_return_pct:+.2f}%`**, "
        f"Trades **{reg_oos.total_trades}** (`{reg_oos.wins}W/{reg_oos.losses}L`, WR `{reg_oos.win_rate_pct:.1f}%`), "
        f"PF **`{_fmt_pf(reg_oos.profit_factor, reg_oos.profit_factor_note)}`**, "
        f"Expectancy **`${reg_oos.expectancy_usd:+.2f}/trade`**, "
        f"Sharpe `{_fmt_ratio(reg_oos.sharpe_ratio)}`, Sortino `{_fmt_ratio(reg_oos.sortino_ratio)}`, "
        f"MaxDD **`{reg_oos.max_drawdown_pct:.2f}%`**, Fees `${reg_oos.total_fees_usd:.2f}`, "
        f"Funding `${reg_oos.total_funding_usd:+.2f}`, Excess vs B&H `{reg_oos.excess_return_vs_bh_pct:+.2f}%`."
    )
    lines.append(
        f"- **`baseline_legacy` (OOS 40%)**: Net Return **`{base_oos.net_return_pct:+.2f}%`**, "
        f"Trades **{base_oos.total_trades}** (`{base_oos.wins}W/{base_oos.losses}L`, WR `{base_oos.win_rate_pct:.1f}%`), "
        f"PF **`{_fmt_pf(base_oos.profit_factor, base_oos.profit_factor_note)}`**, "
        f"Expectancy **`${base_oos.expectancy_usd:+.2f}/trade`**, "
        f"Sharpe `{_fmt_ratio(base_oos.sharpe_ratio)}`, Sortino `{_fmt_ratio(base_oos.sortino_ratio)}`, "
        f"MaxDD **`{base_oos.max_drawdown_pct:.2f}%`**, Fees `${base_oos.total_fees_usd:.2f}`, "
        f"Funding `${base_oos.total_funding_usd:+.2f}`, Excess vs B&H `{base_oos.excess_return_vs_bh_pct:+.2f}%`."
    )
    lines.append(
        f"- **Buy & Hold Equal-Weighted (`{', '.join(meta.symbols)}`)**: "
        f"IS `{bh.portfolio_in_sample_pct:+.2f}%` | OOS **`{bh.portfolio_out_of_sample_pct:+.2f}%`** | "
        f"Overall `{bh.portfolio_overall_pct:+.2f}%`."
    )
    if reg_oos.warnings:
        lines.append(f"- **Peringatan Sampel OOS (`regime_filtered`)**: `{'; '.join(reg_oos.warnings)}`")
    if base_oos.warnings:
        lines.append(f"- **Peringatan Sampel OOS (`baseline_legacy`)**: `{'; '.join(base_oos.warnings)}`")
    lines.append("")

    # 2. Metodologi & Provenance Data
    lines.append("## 2. Metodologi, Provenance Data & Batas API Hyperliquid")
    lines.append("")
    lines.append(
        f"Data ditarik sekali langsung dari Hyperliquid Public `/info` (`candleSnapshot` + `fundingHistory`) "
        f"dengan `end_time_utc` sejajar jam `{prov.end_time_utc_aligned.strftime('%Y-%m-%d %H:%M UTC')}`, "
        f"`--days {prov.requested_days}`, timeframe **`1h,4h`**, modal awal `${meta.initial_balance_usd:,.2f}`, "
        f"leverage request `{meta.requested_leverage:.1f}x`, slippage `{meta.slippage_bps:.1f} bps`/sisi, "
        f"taker fee `{meta.taker_fee_bps:.1f} bps`/sisi, dan trailing stop `regime_filtered=True` vs `baseline_legacy=False`."
    )
    lines.append("")
    lines.append(
        "- **Mengapa `15m` dikeluarkan**: Hyperliquid membatasi `candleSnapshot` pada ~5.000 bar per interval "
        "(untuk `15m` hanya ~52,08 hari). Jika `15m` dimasukkan pada rentang 205 hari, jendela In-Sample awal tidak "
        "punya data `15m` sedangkan jendela Out-of-Sample terakhir punya data `15m` — kontaminasi struktural antar-split."
    )
    lines.append(
        "- **Batas gulir `1h` Hyperliquid**: Kapasitas `1h` adalah ~5.000 bar (~208,33 hari). Meminta `--days 205` "
        "memberikan ~4.920 bar `1h` (~80 bar di bawah batas gulir) dan setelah dikurangi warmup 55 bar 1h menghasilkan "
        f"**{prov.eval_bars_union} bar evaluasi** (**{prov.eval_days_span:.2f} hari**), tanpa memalsukan satu pun candle."
    )
    lines.append("")
    lines.append(
        "| Simbol | Bar 1h | Awal 1h (UTC) | Akhir 1h (UTC) | Gap 1h | Bar 4h (Warmup) | Titik Funding |"
    )
    lines.append("| :--- | ---: | :--- | :--- | ---: | ---: | ---: |")
    for sym in meta.symbols:
        cov = prov.per_symbol[sym]
        f1 = cov.candles_1h_first_utc.strftime("%Y-%m-%d %H:%M") if cov.candles_1h_first_utc else "N/A"
        l1 = cov.candles_1h_last_utc.strftime("%Y-%m-%d %H:%M") if cov.candles_1h_last_utc else "N/A"
        lines.append(
            f"| {sym} | {cov.candles_1h_count} | {f1} | {l1} | "
            f"{cov.candles_1h_missing_hour_gaps} ({cov.candles_1h_missing_hours_total}h) | "
            f"{cov.candles_4h_count} ({cov.candles_4h_warmup_count} pre) | {cov.funding_count} |"
        )
    lines.append("")

    # 3. Benchmark Walk-Forward Utama (60/40)
    lines.append("## 3. Benchmark Walk-Forward Utama (Split 60/40: In-Sample vs Out-of-Sample vs Overall)")
    lines.append("")
    lines.append(
        f"Batas split kronologis (`train_ratio={meta.train_ratio:.2f}`): "
        f"`{pwf.split_timestamp_utc.strftime('%Y-%m-%d %H:%M UTC')}` "
        f"(IS `{reg_is.bars_evaluated}` bar, OOS `{reg_oos.bars_evaluated}` bar)."
    )
    lines.append("")
    lines.append(
        "| Window | Profil | Trades (W/L) | WR% | PF | Expectancy | Net Return | Sharpe | Sortino | MaxDD | Fees | Funding | B&H | Excess vs B&H |"
    )
    lines.append(
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"
    )
    rows_60_40 = [
        ("In-Sample (60%)", "baseline_legacy", base_is),
        ("In-Sample (60%)", "regime_filtered", reg_is),
        ("Out-of-Sample (40%)", "baseline_legacy", base_oos),
        ("Out-of-Sample (40%)", "regime_filtered", reg_oos),
        ("Overall (100%)", "baseline_legacy", base_all),
        ("Overall (100%)", "regime_filtered", reg_all),
    ]
    for w_label, p_label, m in rows_60_40:
        lines.append(
            f"| {w_label} | `{p_label}` | {m.total_trades} ({m.wins}/{m.losses}) | "
            f"{m.win_rate_pct:.1f}% | {_fmt_pf(m.profit_factor, m.profit_factor_note)} | "
            f"${m.expectancy_usd:+.2f} | {m.net_return_pct:+.2f}% | "
            f"{_fmt_ratio(m.sharpe_ratio)} | {_fmt_ratio(m.sortino_ratio)} | "
            f"{m.max_drawdown_pct:.2f}% | ${m.total_fees_usd:.2f} | ${m.total_funding_usd:+.2f} | "
            f"{m.buy_and_hold_return_pct:+.2f}% | {m.excess_return_vs_bh_pct:+.2f}% |"
        )
    lines.append("")
    for p_label in ("baseline_legacy", "regime_filtered"):
        bd = pwf.boundary_disclosure[p_label]
        lines.append(
            f"- **Trade Lintas Batas Split (`{p_label}`)**: `{bd.crossed_trade_count}` trade dibuka di IS dan "
            f"ditutup di OOS (realized PnL `${bd.crossed_realized_pnl_usd:+.2f}`, masuk ke bucket OOS sesuai aturan `closed_at_utc > split_utc`; "
            f"IDs: `{', '.join(bd.crossed_trade_ids) if bd.crossed_trade_ids else 'tidak ada'}`)."
        )
    lines.append("")

    # 4. Bedah Mendalam Rezim `ranging` vs Non-Ranging
    lines.append("## 4. Bedah Mendalam Rezim `ranging` vs Non-Ranging (`trending`, `volatile_chop`)")
    lines.append("")
    exp = report.regime_exposure_and_blocks
    lines.append("### 4.1 Distribusi Waktu Pasar (% Bar `1h`)")
    lines.append("")
    lines.append("| Cakupan | Bars | `ranging` | `trending` | `volatile_chop` | `unknown` |")
    lines.append("| :--- | ---: | ---: | ---: | ---: | ---: |")
    for label, br in [
        ("Portofolio Overall", exp.portfolio_overall),
        ("Portofolio In-Sample", exp.portfolio_in_sample),
        ("Portofolio Out-of-Sample", exp.portfolio_out_of_sample),
    ]:
        lines.append(
            f"| {label} | {br.bars_evaluated} | {br.bar_regime_pct.get('ranging', 0.0):.2f}% ({br.bar_regime_counts.get('ranging', 0)}) | "
            f"{br.bar_regime_pct.get('trending', 0.0):.2f}% ({br.bar_regime_counts.get('trending', 0)}) | "
            f"{br.bar_regime_pct.get('volatile_chop', 0.0):.2f}% ({br.bar_regime_counts.get('volatile_chop', 0)}) | "
            f"{br.bar_regime_pct.get('unknown', 0.0):.2f}% ({br.bar_regime_counts.get('unknown', 0)}) |"
        )
    for sym in meta.symbols:
        br = exp.per_symbol[sym].overall
        lines.append(
            f"| `{sym}` Overall | {br.bars_evaluated} | {br.bar_regime_pct.get('ranging', 0.0):.2f}% ({br.bar_regime_counts.get('ranging', 0)}) | "
            f"{br.bar_regime_pct.get('trending', 0.0):.2f}% ({br.bar_regime_counts.get('trending', 0)}) | "
            f"{br.bar_regime_pct.get('volatile_chop', 0.0):.2f}% ({br.bar_regime_counts.get('volatile_chop', 0)}) | "
            f"{br.bar_regime_pct.get('unknown', 0.0):.2f}% ({br.bar_regime_counts.get('unknown', 0)}) |"
        )
    lines.append("")

    lines.append("### 4.2 Mekanisme Filter & Alasan Blokir/Veto di Rezim `ranging`")
    lines.append("")
    lines.append(
        "Pada `regime_filtered` (`custom/engine/ai_desk.py`), `classify_market_regime` melabeli bar sebagai `ranging` "
        "bila `adx_14 < 18.0` atau `efficiency_ratio_20 < 0.20`. Syarat `regime_passes` menuntut `regime_1h == 'trending'` "
        "atau (`adx_4h >= 25.0 and adx_1h >= 20.0 and er_1h >= 0.24`). Karena bar `ranging` selalu gagal pada kondisi "
        "tersebut, `regime_filtered` menandai flag `Regime filter blocked chop/range` dan memblokir entry (`PASS`), "
        "serta Bear Skeptic menambah `skeptic_ranging_veto` bila `adx_1h < 18.0 and er_1h < 0.20`. "
        "Perhatikan pula bahwa pengecekan `htf_mtf_non_alignment` dievaluasi sebelum `elif not regime_passes`, "
        "sehingga banyak bar `ranging` tercatat `analyst_block_reason='htf_mtf_non_alignment'` sekaligus `regime_filter_blocked=True`."
    )
    lines.append("")
    p_reg_sig = exp.portfolio_profiles["regime_filtered"]
    p_base_sig = exp.portfolio_profiles["baseline_legacy"]
    lines.append(
        f"- **`regime_filtered` di bar `ranging`** ({p_reg_sig.in_ranging_bars_evaluated} bar-simbol, "
        f"{p_reg_sig.in_ranging_skipped_open_position} skip krn posisi masih terbuka): "
        f"Analyst `PASS`={p_reg_sig.in_ranging_signals_pass}, `regime_filter_blocked`={p_reg_sig.in_ranging_regime_filter_blocked}, "
        f"Approved entries=**{p_reg_sig.in_ranging_approved_entries}**. "
        f"Rincian alasan Analyst `PASS` saat `ranging`: `{p_reg_sig.in_ranging_analyst_block_reasons}`."
    )
    lines.append(
        f"- **`baseline_legacy` di bar `ranging`** ({p_base_sig.in_ranging_bars_evaluated} bar-simbol, "
        f"{p_base_sig.in_ranging_skipped_open_position} skip krn posisi masih terbuka): "
        f"Analyst LONG={p_base_sig.in_ranging_signals_long}, SHORT={p_base_sig.in_ranging_signals_short}, "
        f"PASS={p_base_sig.in_ranging_signals_pass}, Skeptic VETO={p_base_sig.in_ranging_skeptic_vetoes}, "
        f"RiskGate reject={p_base_sig.in_ranging_risk_gate_rejections}, "
        f"Approved entries=**{p_base_sig.in_ranging_approved_entries}**."
    )
    lines.append(
        f"- **Penolakan RiskGate keseluruhan (`regime_filtered` / `baseline_legacy`)**: "
        f"`{p_reg_sig.risk_gate_rejection_categories}` / `{p_base_sig.risk_gate_rejection_categories}`."
    )
    lines.append("")

    lines.append(
        "### 4.3 Performa Trade Berdasarkan Rezim Entry (`ranging` vs `trending` vs `volatile_chop` vs `non_ranging`)"
    )
    lines.append("")
    for window_key, window_title in (
        ("overall", "Overall (100%)"),
        ("in_sample", "In-Sample (60%)"),
        ("out_of_sample", "Out-of-Sample (40%)"),
    ):
        lines.append(f"**{window_title}**")
        lines.append("")
        lines.append(
            "| Profil | Rezim Entry | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Fees | Avg Hold | Realized DD$ | Share Gross Loss |"
        )
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for p_label in ("baseline_legacy", "regime_filtered"):
            b_map = report.trade_regime_breakdown[p_label][window_key]
            for b_key in ("ranging", "trending", "volatile_chop", "non_ranging"):
                b = b_map[b_key]
                gls = f"{b.gross_loss_share_pct:.1f}%" if b.gross_loss_share_pct is not None else "N/A"
                lines.append(
                    f"| `{p_label}` | `{b_key}` | {b.total_trades} ({b.wins}/{b.losses}) | "
                    f"{b.win_rate_pct:.1f}% | {_fmt_pf(b.profit_factor, b.profit_factor_note)} | "
                    f"${b.expectancy_usd:+.2f} | ${b.net_pnl_usd:+.2f} | ${b.total_fees_usd:.2f} | "
                    f"{b.avg_holding_hours:.1f}h | ${b.realized_curve_max_dd_usd:.2f} | {gls} |"
                )
        lines.append("")

    # 5. Atribusi Per-Simbol
    lines.append("## 5. Atribusi Per-Simbol (`BTC`, `ETH`, `SOL`)")
    lines.append("")
    lines.append(
        "_Catatan: modal awal `$10,000` dipakai bersama lintas 3 simbol oleh PaperTrader; "
        "`Ret on Init Cap%` adalah `Net PnL simbol / $10,000` untuk melihat kontribusi dolar aktual tiap simbol terhadap portofolio._"
    )
    lines.append("")
    for window_key, window_title in (
        ("out_of_sample", "Out-of-Sample (40%)"),
        ("in_sample", "In-Sample (60%)"),
        ("overall", "Overall (100%)"),
    ):
        lines.append(f"**{window_title}**")
        lines.append("")
        lines.append(
            "| Profil | Simbol | Trades (W/L) | WR% | PF | Expectancy | Net PnL | Ret on Init Cap | Sym B&H | `ranging` PnL (Trades) | `non_ranging` PnL (Trades) |"
        )
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
        for p_label in ("baseline_legacy", "regime_filtered"):
            s_map = report.per_symbol_attribution[p_label][window_key]
            for sym in meta.symbols:
                sp = s_map[sym]
                rng_b = sp.by_entry_regime["ranging"]
                nrng_b = sp.by_entry_regime["non_ranging"]
                lines.append(
                    f"| `{p_label}` | {sym} | {sp.total_trades} ({sp.wins}/{sp.losses}) | "
                    f"{sp.win_rate_pct:.1f}% | {_fmt_pf(sp.profit_factor, sp.profit_factor_note)} | "
                    f"${sp.expectancy_usd:+.2f} | ${sp.net_pnl_usd:+.2f} | {sp.return_on_initial_balance_pct:+.2f}% | "
                    f"{sp.buy_and_hold_return_pct:+.2f}% | ${rng_b.net_pnl_usd:+.2f} ({rng_b.total_trades}) | "
                    f"${nrng_b.net_pnl_usd:+.2f} ({nrng_b.total_trades}) |"
                )
        lines.append("")

    # 6. Multi-Fold Walk-Forward
    lines.append("## 6. Uji Stabilitas Multi-Fold Walk-Forward (Anchored Expanding & Rolling Window)")
    lines.append("")
    for suite_key, suite_title in (
        ("anchored_expanding", "6.1 Anchored Expanding Folds"),
        ("rolling_window", "6.2 Rolling Window Folds"),
    ):
        suite = getattr(report.multi_fold_walk_forward, suite_key)
        sm = suite.summary
        lines.append(f"### {suite_title}")
        lines.append("")
        lines.append(
            f"- **Ringkasan (`{sm.total_folds}` fold)**: "
            f"`regime_filtered` OOS positif **{sm.regime_filtered_positive_oos_folds}/{sm.total_folds}** "
            f"(mean `{sm.regime_filtered_mean_oos_return_pct:+.2f}%`, median `{sm.regime_filtered_median_oos_return_pct:+.2f}%`, "
            f"worst MaxDD `{sm.regime_filtered_worst_oos_dd_pct:.2f}%`, total OOS trades `{sm.regime_filtered_total_oos_trades}`) vs "
            f"`baseline_legacy` OOS positif **{sm.baseline_legacy_positive_oos_folds}/{sm.total_folds}** "
            f"(mean `{sm.baseline_legacy_mean_oos_return_pct:+.2f}%`, median `{sm.baseline_legacy_median_oos_return_pct:+.2f}%`, "
            f"worst MaxDD `{sm.baseline_legacy_worst_oos_dd_pct:.2f}%`, total OOS trades `{sm.baseline_legacy_total_oos_trades}`)."
        )
        lines.append("")
        lines.append(
            "| Fold | OOS Range (UTC) | Bars (IS/OOS) | OOS `ranging%` | B&H OOS | "
            "`regime_filtered` OOS (Ret / PF / Sharpe / DD / Trades) | "
            "`baseline_legacy` OOS (Ret / PF / Sharpe / DD / Trades [rng]) |"
        )
        lines.append("| ---: | :--- | ---: | ---: | ---: | :--- | :--- |")
        for f in suite.folds:
            ro = f.regime_filtered_oos
            bo = f.baseline_legacy_oos
            lines.append(
                f"| {f.fold_index} | `{f.oos_start_utc.strftime('%Y-%m-%d')}..{f.oos_end_utc.strftime('%Y-%m-%d')}` | "
                f"{f.is_bars}/{f.oos_bars} | {f.oos_ranging_bar_pct:.1f}% | {f.buy_and_hold_oos_pct:+.2f}% | "
                f"{ro.net_return_pct:+.2f}% / {_fmt_pf(ro.profit_factor, ro.profit_factor_note)} / "
                f"{_fmt_ratio(ro.sharpe_ratio)} / {ro.max_drawdown_pct:.2f}% / {ro.total_trades} | "
                f"{bo.net_return_pct:+.2f}% / {_fmt_pf(bo.profit_factor, bo.profit_factor_note)} / "
                f"{_fmt_ratio(bo.sharpe_ratio)} / {bo.max_drawdown_pct:.2f}% / {bo.total_trades} "
                f"[{f.baseline_legacy_oos_ranging_trades} rng: ${f.baseline_legacy_oos_ranging_pnl_usd:+.2f}] |"
            )
        lines.append("")

    # 7. Keterbatasan Struktural & Langkah Riset Selanjutnya
    lines.append("## 7. Keterbatasan Struktural & Langkah Riset Selanjutnya")
    lines.append("")
    for item in report.limitations_and_disclosures:
        lines.append(f"- {item}")
    lines.append(
        "- **Langkah Riset Berikutnya**: "
        "(1) Bangun jalur perekaman snapshot L2 & whale persisten ke SQLite lewat `--watch --ws` (Milestone R2) "
        "agar fitur whale & orderbook AI Desk dapat diuji secara historis tanpa bias; "
        "(2) Jika ingin mengeksploitasi rezim `ranging` yang mendominasi sebagian besar bar `1h`, rancang hipotesis "
        "*mean-reversion* terpisah dengan uji walk-forward baru (bukan men-tuning parameter di atas data OOS ini)."
    )
    lines.append("")
    return "\n".join(lines)
