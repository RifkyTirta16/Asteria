"use client";

import { useEffect, useState } from "react";
import { BacktestRunner } from "@/components/backtest-runner";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiErrorDetail, apiResearchReports, type ResearchReport } from "@/lib/api";

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function fmtNum(v: number | null | undefined, d = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return v.toFixed(d);
}

export default function ResearchPage() {
  const [report, setReport] = useState<ResearchReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [foldScheme, setFoldScheme] = useState<"anchored_expanding" | "rolling_window">(
    "anchored_expanding"
  );
  const [selectedLabProfile, setSelectedLabProfile] = useState<string>("structural_trend_v2");

  useEffect(() => {
    let mounted = true;
    apiResearchReports()
      .then((data) => {
        if (mounted) {
          setReport(data);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (mounted) {
          setError(apiErrorDetail(err) || "Tidak dapat memuat laporan riset dari backend.");
          setLoading(false);
        }
      });
    return () => {
      mounted = false;
    };
  }, []);

  const gate = report?.graduation_gate;
  const checks = gate?.checks || [];
  const summary = report?.summary;
  const trb = report?.trade_regime_breakdown || {};
  const multiFold = report?.multi_fold?.[foldScheme]?.folds || [];
  const labV2 = report?.strategy_lab_v2 || null;
  const activeLabCard =
    labV2?.profiles?.find((p) => p.profile === selectedLabProfile) ||
    labV2?.profiles?.[labV2.profiles.length - 1] ||
    null;

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        <BacktestRunner />
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              QUANTITATIVE BACKTEST &amp; GRADUATION GATE LAB
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Walk-forward 202.71 hari (1h+4h, BTC/ETH/SOL) — hasil Out-of-Sample negatif dilaporkan objektif tanpa polesan.
            </div>
          </div>
          <span className="px-2 py-0.5 bg-red-950/70 border border-red-500/50 text-red-300 text-[10px] font-bold">
            {gate ? `GATE: ${gate.passed}/${gate.total} — PAPER ONLY` : "PAPER ONLY"}
          </span>
        </div>

        {loading ? (
          <div className="terminal-panel p-10 text-center font-mono text-xs text-[#7c8da6]">
            Memuat laporan walk-forward &amp; Graduation Gate…
          </div>
        ) : error || !report ? (
          <div className="terminal-panel p-6 font-mono text-xs space-y-3">
            <div className="text-red-400 font-bold">Laporan Riset Tidak Tersedia</div>
            <div className="text-[#9fb0c7]">{error}</div>
            <Button size="sm" onClick={() => window.location.reload()}>
              COBA LAGI
            </Button>
          </div>
        ) : (
          <>
            {/* Verdict Banner */}
            <div className="p-3 border border-amber-500/45 bg-amber-950/25 font-mono text-xs">
              <div className="font-bold text-amber-300">{gate?.verdict || "PAPER ONLY"}</div>
              <div className="text-[11px] text-[#cbd5e1] mt-1">{report.note}</div>
            </div>

            {/* KPI Summary Row */}
            {summary && (
              <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 font-mono tabular-nums">
                <div className="terminal-panel p-3">
                  <div className="text-[10px] text-[#7c8da6]">EVALUATION SPAN</div>
                  <div className="text-lg font-bold text-cyan-300 mt-1">
                    {summary.evaluation_days ?? "—"} DAYS
                  </div>
                  <div className="text-[10px] text-[#697991] mt-0.5">
                    {summary.evaluation_bars_1h ?? "—"} aligned 1h bars ({summary.symbols.join("/")})
                  </div>
                </div>
                <div className="terminal-panel p-3">
                  <div className="text-[10px] text-[#7c8da6]">REGIME DISTRIBUTION</div>
                  <div className="text-xs font-bold text-[#e6edf3] mt-1.5 space-y-0.5">
                    <div className="flex justify-between">
                      <span className="text-cyan-300">RANGING</span>
                      <span>{fmtNum(summary.ranging_share_pct, 1)}%</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-emerald-400">TRENDING</span>
                      <span>{fmtNum(summary.trending_share_pct, 1)}%</span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-amber-400">CHOP</span>
                      <span>{fmtNum(summary.volatile_chop_share_pct, 1)}%</span>
                    </div>
                  </div>
                </div>
                <div className="terminal-panel p-3">
                  <div className="text-[10px] text-[#7c8da6]">OOS REGIME_FILTERED</div>
                  <div
                    className={`text-lg font-bold mt-1 ${
                      (summary.regime_filtered_oos?.net_return_pct ?? 0) >= 0
                        ? "text-emerald-400"
                        : "text-red-400"
                    }`}
                  >
                    {fmtPct(summary.regime_filtered_oos?.net_return_pct)}
                  </div>
                  <div className="text-[10px] text-[#8b9bb4] mt-0.5">
                    PF {fmtNum(summary.regime_filtered_oos?.profit_factor)} · DD{" "}
                    {fmtNum(summary.regime_filtered_oos?.max_drawdown_pct)}% ({summary.regime_filtered_oos?.total_trades ?? 0}T)
                  </div>
                </div>
                <div className="terminal-panel p-3">
                  <div className="text-[10px] text-[#7c8da6]">OOS BASELINE_LEGACY</div>
                  <div
                    className={`text-lg font-bold mt-1 ${
                      (summary.baseline_legacy_oos?.net_return_pct ?? 0) >= 0
                        ? "text-emerald-400"
                        : "text-red-400"
                    }`}
                  >
                    {fmtPct(summary.baseline_legacy_oos?.net_return_pct)}
                  </div>
                  <div className="text-[10px] text-[#8b9bb4] mt-0.5">
                    PF {fmtNum(summary.baseline_legacy_oos?.profit_factor)} · DD{" "}
                    {fmtNum(summary.baseline_legacy_oos?.max_drawdown_pct)}% ({summary.baseline_legacy_oos?.total_trades ?? 0}T)
                  </div>
                </div>
                <div className="terminal-panel p-3">
                  <div className="text-[10px] text-[#7c8da6]">OOS BUY &amp; HOLD</div>
                  <div
                    className={`text-lg font-bold mt-1 ${
                      (summary.regime_filtered_oos?.buy_and_hold_return_pct ?? 0) >= 0
                        ? "text-emerald-400"
                        : "text-red-400"
                    }`}
                  >
                    {fmtPct(summary.regime_filtered_oos?.buy_and_hold_return_pct)}
                  </div>
                  <div className="text-[10px] text-[#8b9bb4] mt-0.5">Equal-weight BTC/ETH/SOL</div>
                </div>
              </div>
            )}

            {/* Strategy Lab v2 — 4-Profile Comparative Walk-Forward & Graduation Gate */}
            {labV2 && labV2.profiles && labV2.profiles.length > 0 && (
              <section className="terminal-panel border-cyan-500/40">
                <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                  <span className="text-cyan-300">
                    STRATEGY LAB V2 — 4-PROFILE WALK-FORWARD BENCHMARK ({labV2.evaluation_days ?? "—"} DAYS · ZERO OOS TUNING)
                  </span>
                  <span className="text-[10px] text-amber-300">
                    CHOP LEAK: {labV2.verdict?.regime_filtered_chop_trades_overall ?? 0} →{" "}
                    {labV2.verdict?.structural_v2_chop_trades_overall ?? 0} TRADES
                  </span>
                </div>

                <div className="p-3 space-y-3 font-mono text-xs">
                  {labV2.verdict?.honest_verdict_id && (
                    <div className="p-2.5 border border-cyan-500/35 bg-cyan-950/20 text-[11px] space-y-1">
                      <div className="font-bold text-cyan-300">
                        {labV2.verdict.honest_verdict_id}
                      </div>
                      {labV2.hypothesis_pre_commitment && (
                        <div className="text-[10px] text-[#9fb0c7] leading-relaxed">
                          {labV2.hypothesis_pre_commitment}
                        </div>
                      )}
                    </div>
                  )}

                  {/* 4-Profile Side-by-Side OOS / IS / Overall Comparison Table */}
                  <div className="overflow-x-auto tabular-nums">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                          <th className="text-left px-3 py-2">STRATEGY PROFILE</th>
                          <th className="text-right px-2 py-2">IS RET (60%)</th>
                          <th className="text-right px-2 py-2">OOS RET (40%)</th>
                          <th className="text-right px-2 py-2">OOS PF</th>
                          <th className="text-right px-2 py-2">OOS EXP</th>
                          <th className="text-right px-2 py-2">OOS DD</th>
                          <th className="text-right px-2 py-2">OOS TRADES</th>
                          <th className="text-right px-2 py-2">CHOP TRADES</th>
                          <th className="text-right px-2 py-2">OOS FEES</th>
                          <th className="text-right px-3 py-2">GATE</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#141a24]">
                        {labV2.profiles.map((p) => {
                          const isRet = p.in_sample?.net_return_pct;
                          const oosRet = p.out_of_sample?.net_return_pct;
                          const chopTrades = p.trade_regime_overall?.volatile_chop?.total_trades ?? 0;
                          const isSelected = activeLabCard?.profile === p.profile;
                          return (
                            <tr
                              key={p.profile}
                              onClick={() => setSelectedLabProfile(p.profile)}
                              className={`cursor-pointer transition-colors ${
                                isSelected
                                  ? "bg-cyan-950/30 border-l-2 border-l-cyan-400"
                                  : "hover:bg-[#111722]"
                              }`}
                            >
                              <td className="px-3 py-2 font-bold text-[#e6edf3]">
                                <span>{p.profile}</span>
                                {p.profile === "structural_trend_v2" && (
                                  <span className="ml-1.5 px-1 py-0.5 text-[9px] bg-cyan-950/80 border border-cyan-500/40 text-cyan-300">
                                    NEW V2
                                  </span>
                                )}
                              </td>
                              <td
                                className={`px-2 py-2 text-right ${
                                  (isRet ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {fmtPct(isRet)}
                              </td>
                              <td
                                className={`px-2 py-2 text-right font-bold ${
                                  (oosRet ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {fmtPct(oosRet)}
                              </td>
                              <td className="px-2 py-2 text-right">
                                {fmtNum(p.out_of_sample?.profit_factor)}
                              </td>
                              <td
                                className={`px-2 py-2 text-right ${
                                  (p.out_of_sample?.expectancy_usd ?? 0) >= 0
                                    ? "text-emerald-400"
                                    : "text-red-400"
                                }`}
                              >
                                {(p.out_of_sample?.expectancy_usd ?? 0) >= 0 ? "+" : ""}$
                                {fmtNum(p.out_of_sample?.expectancy_usd)}
                              </td>
                              <td className="px-2 py-2 text-right text-amber-300">
                                {fmtNum(p.out_of_sample?.max_drawdown_pct)}%
                              </td>
                              <td className="px-2 py-2 text-right">
                                {p.out_of_sample?.total_trades ?? 0}
                              </td>
                              <td className="px-2 py-2 text-right text-cyan-300">{chopTrades}</td>
                              <td className="px-2 py-2 text-right text-[#8b9bb4]">
                                -${fmtNum(p.out_of_sample?.total_fees_usd)}
                              </td>
                              <td className="px-3 py-2 text-right">
                                <span
                                  className={`px-1.5 py-0.5 text-[10px] font-bold border ${
                                    p.ready_for_controlled_auto
                                      ? "bg-emerald-950/70 text-emerald-300 border-emerald-500/40"
                                      : "bg-red-950/60 text-red-300 border-red-500/40"
                                  }`}
                                >
                                  {p.graduation_passed_count}/{p.graduation_total_checks}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>

                  {/* Active Selected Profile Gate Checks + Multi-Fold Summary */}
                  {activeLabCard && (
                    <div className="grid grid-cols-1 lg:grid-cols-2 gap-3 pt-1">
                      <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2">
                        <div className="flex items-center justify-between text-[11px]">
                          <span className="font-bold text-amber-400">
                            GATE INSPECTOR: {activeLabCard.profile}
                          </span>
                          <span className="text-[#8b9bb4]">
                            {activeLabCard.graduation_passed_count}/{activeLabCard.graduation_total_checks} PASSED · LIVE LOCKED
                          </span>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                          {(activeLabCard.graduation_checks || []).map((c) => (
                            <div
                              key={c.name}
                              className="p-2 bg-[#05070a] border border-[#18202c] text-[10px] space-y-0.5"
                            >
                              <div className="flex items-center justify-between">
                                <span className="font-semibold text-[#e6edf3]">{c.name}</span>
                                <span
                                  className={
                                    c.passed ? "text-emerald-400 font-bold" : "text-red-400 font-bold"
                                  }
                                >
                                  {c.passed ? "LULUS" : "GAGAL"}
                                </span>
                              </div>
                              <div className="text-cyan-300">{c.actual}</div>
                              <div className="text-[#697991]">REQ: {c.threshold}</div>
                            </div>
                          ))}
                        </div>
                      </div>

                      <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2">
                        <div className="text-[11px] font-bold text-amber-400">
                          MULTI-FOLD OOS STABILITY ({foldScheme.replace("_", " ").toUpperCase()})
                        </div>
                        <table className="w-full text-[11px] tabular-nums">
                          <thead>
                            <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6]">
                              <th className="text-left py-1">PROFILE</th>
                              <th className="text-right py-1">POS FOLDS</th>
                              <th className="text-right py-1">MEAN OOS</th>
                              <th className="text-right py-1">WORST DD</th>
                              <th className="text-right py-1">TRADES</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#141a24]">
                            {labV2.profiles.map((p) => {
                              const ms =
                                labV2.multi_fold_summaries?.[foldScheme]?.profile_summaries?.[
                                  p.profile
                                ];
                              if (!ms) return null;
                              return (
                                <tr key={p.profile}>
                                  <td className="py-1 font-semibold text-[#e6edf3]">
                                    {p.profile}
                                  </td>
                                  <td className="py-1 text-right text-cyan-300">
                                    {ms.positive_oos_folds}/{ms.total_folds}
                                  </td>
                                  <td
                                    className={`py-1 text-right font-bold ${
                                      (ms.mean_oos_return_pct ?? 0) >= 0
                                        ? "text-emerald-400"
                                        : "text-red-400"
                                    }`}
                                  >
                                    {fmtPct(ms.mean_oos_return_pct)}
                                  </td>
                                  <td className="py-1 text-right text-amber-300">
                                    {fmtNum(ms.worst_oos_dd_pct)}%
                                  </td>
                                  <td className="py-1 text-right">{ms.total_oos_trades}</td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              </section>
            )}

            {/* Primary 60/40 Walk-Forward Table + 6-Check Graduation Gate */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
              {/* Left 7 cols: Walk-Forward Matrix + Trade Regime Breakdown */}
              <div className="xl:col-span-7 space-y-3">
                {summary && (
                  <section className="terminal-panel">
                    <div className="terminal-panel-header px-3 py-1.5">
                      PRIMARY 60/40 WALK-FORWARD MATRIX (IN-SAMPLE / OUT-OF-SAMPLE / OVERALL)
                    </div>
                    <div className="overflow-x-auto font-mono text-xs tabular-nums">
                      <table className="w-full">
                        <thead>
                          <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                            <th className="text-left px-3 py-2">PROFILE / WINDOW</th>
                            <th className="text-right px-2 py-2">NET RETURN</th>
                            <th className="text-right px-2 py-2">PROFIT FACTOR</th>
                            <th className="text-right px-2 py-2">MAX DD</th>
                            <th className="text-right px-2 py-2">TRADES</th>
                            <th className="text-right px-3 py-2">BUY &amp; HOLD</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#141a24]">
                          {[
                            { name: "regime_filtered — IS (60%)", row: summary.regime_filtered_is },
                            { name: "regime_filtered — OOS (40%)", row: summary.regime_filtered_oos },
                            { name: "regime_filtered — OVERALL", row: summary.regime_filtered_overall },
                            { name: "baseline_legacy — IS (60%)", row: summary.baseline_legacy_is },
                            { name: "baseline_legacy — OOS (40%)", row: summary.baseline_legacy_oos },
                            { name: "baseline_legacy — OVERALL", row: summary.baseline_legacy_overall },
                          ].map((item) => {
                            const ret = item.row?.net_return_pct;
                            return (
                              <tr key={item.name} className="hover:bg-[#111722]">
                                <td className="px-3 py-2 font-semibold text-[#e6edf3]">{item.name}</td>
                                <td
                                  className={`px-2 py-2 text-right font-bold ${
                                    (ret ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                                  }`}
                                >
                                  {fmtPct(ret)}
                                </td>
                                <td className="px-2 py-2 text-right">{fmtNum(item.row?.profit_factor)}</td>
                                <td className="px-2 py-2 text-right text-amber-300">
                                  {fmtNum(item.row?.max_drawdown_pct)}%
                                </td>
                                <td className="px-2 py-2 text-right">{item.row?.total_trades ?? "—"}</td>
                                <td className="px-3 py-2 text-right text-[#8b9bb4]">
                                  {fmtPct(item.row?.buy_and_hold_return_pct)}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </section>
                )}

                {/* Trade Regime Breakdown Table */}
                <section className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5">
                    TRADE ATTRIBUTION BY MARKET REGIME (OVERALL)
                  </div>
                  <div className="overflow-x-auto font-mono text-xs tabular-nums">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                          <th className="text-left px-3 py-2">PROFILE / REGIME</th>
                          <th className="text-right px-2 py-2">TRADES</th>
                          <th className="text-right px-2 py-2">WIN RATE</th>
                          <th className="text-right px-2 py-2">PF</th>
                          <th className="text-right px-2 py-2">NET PNL</th>
                          <th className="text-right px-3 py-2">FEES</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#141a24]">
                        {(["regime_filtered", "baseline_legacy"] as const).flatMap((prof) =>
                          (["ranging", "trending", "volatile_chop"] as const).map((bucket) => {
                            const b = trb?.[prof]?.overall?.[bucket];
                            if (!b) return null;
                            return (
                              <tr key={`${prof}-${bucket}`} className="hover:bg-[#111722]">
                                <td className="px-3 py-1.5">
                                  <span className="text-[#8b9bb4]">{prof}</span>{" "}
                                  <span className="text-amber-400 font-bold uppercase">{bucket}</span>
                                </td>
                                <td className="px-2 py-1.5 text-right">{b.total_trades ?? 0}</td>
                                <td className="px-2 py-1.5 text-right">{fmtNum(b.win_rate_pct, 1)}%</td>
                                <td className="px-2 py-1.5 text-right">
                                  {b.profit_factor !== null && b.profit_factor !== undefined
                                    ? fmtNum(b.profit_factor, 2)
                                    : "—"}
                                </td>
                                <td
                                  className={`px-2 py-1.5 text-right font-bold ${
                                    (b.net_pnl_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                                  }`}
                                >
                                  {(b.net_pnl_usd ?? 0) >= 0 ? "+" : ""}$
                                  {fmtNum(b.net_pnl_usd, 2)}
                                </td>
                                <td className="px-3 py-1.5 text-right text-[#8b9bb4]">
                                  -${fmtNum(b.total_fees_usd, 2)}
                                </td>
                              </tr>
                            );
                          })
                        )}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>

              {/* Right 5 cols: Objective 6-Check Graduation Gate */}
              <section className="xl:col-span-5 terminal-panel flex flex-col">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>GRADUATION GATE ({gate?.passed ?? 0} / {gate?.total ?? 6} PASSED)</span>
                  <span className="text-[10px] text-red-400">LIVE LOCKED</span>
                </div>
                <div className="p-3 space-y-2.5 font-mono text-xs">
                  {checks.length === 0 ? (
                    <div className="text-[#7c8da6]">Tidak ada data check Graduation Gate.</div>
                  ) : (
                    checks.map((c) => (
                      <div key={c.name} className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-bold text-[#e6edf3]">{c.name}</span>
                          <span
                            className={`px-1.5 py-0.5 text-[10px] font-bold ${
                              c.passed
                                ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                                : "bg-red-950/70 text-red-300 border border-red-500/40"
                            }`}
                          >
                            {c.passed ? "LULUS" : "GAGAL"}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-3 text-[11px] tabular-nums">
                          <span className="text-cyan-300">ACTUAL: {c.actual}</span>
                          <span className="text-[#8b9bb4]">REQ: {c.threshold}</span>
                        </div>
                        <div className="text-[10px] text-[#7c8da6] leading-relaxed">{c.detail}</div>
                      </div>
                    ))
                  )}
                </div>
              </section>
            </div>

            {/* Multi-Fold Walk-Forward Stability Table */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                <span>MULTI-FOLD WALK-FORWARD STABILITY</span>
                <div className="flex items-center gap-1">
                  {(["anchored_expanding", "rolling_window"] as const).map((sc) => (
                    <button
                      key={sc}
                      type="button"
                      onClick={() => setFoldScheme(sc)}
                      className={`px-2 py-0.5 text-[10px] uppercase border ${
                        foldScheme === sc
                          ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                          : "bg-[#06090e] text-[#8b9bb4] border-[#243042]"
                      }`}
                    >
                      {sc.replace("_", " ")}
                    </button>
                  ))}
                </div>
              </div>
              <div className="overflow-x-auto font-mono text-xs tabular-nums">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                      <th className="text-left px-3 py-2">FOLD</th>
                      <th className="text-left px-2 py-2">OOS WINDOW (UTC)</th>
                      <th className="text-right px-2 py-2">RANGING %</th>
                      <th className="text-right px-2 py-2">FILTERED OOS</th>
                      <th className="text-right px-2 py-2">FILTERED PF / T</th>
                      <th className="text-right px-2 py-2">LEGACY OOS</th>
                      <th className="text-right px-2 py-2">LEGACY PF / T</th>
                      <th className="text-right px-3 py-2">BUY &amp; HOLD</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#141a24]">
                    {multiFold.length === 0 ? (
                      <tr>
                        <td colSpan={8} className="px-3 py-5 text-center text-[#697991]">
                          Data multi-fold tidak tersedia.
                        </td>
                      </tr>
                    ) : (
                      multiFold.map((f) => {
                        const rf = f.regime_filtered_oos || {};
                        const bl = f.baseline_legacy_oos || {};
                        return (
                          <tr key={f.fold_index} className="hover:bg-[#111722]">
                            <td className="px-3 py-2 font-bold text-amber-400">FOLD #{f.fold_index}</td>
                            <td className="px-2 py-2 text-[11px] text-[#9fb0c7]">
                              {String(f.oos_start_utc || "").slice(0, 10)} →{" "}
                              {String(f.oos_end_utc || "").slice(0, 10)}
                            </td>
                            <td className="px-2 py-2 text-right text-cyan-300">
                              {fmtNum(f.oos_ranging_bar_pct, 1)}%
                            </td>
                            <td
                              className={`px-2 py-2 text-right font-bold ${
                                (rf.net_return_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              {fmtPct(rf.net_return_pct)}
                            </td>
                            <td className="px-2 py-2 text-right text-[#cbd5e1]">
                              {fmtNum(rf.profit_factor)} / {rf.total_trades ?? 0}T
                            </td>
                            <td
                              className={`px-2 py-2 text-right font-bold ${
                                (bl.net_return_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              {fmtPct(bl.net_return_pct)}
                            </td>
                            <td className="px-2 py-2 text-right text-[#cbd5e1]">
                              {fmtNum(bl.profit_factor)} / {bl.total_trades ?? 0}T
                            </td>
                            <td
                              className={`px-3 py-2 text-right ${
                                (f.buy_and_hold_oos_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              {fmtPct(f.buy_and_hold_oos_pct)}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </main>

      <StatusBar />
    </div>
  );
}
