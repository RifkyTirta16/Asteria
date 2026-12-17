"use client";

import { useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiResearchReports, type ResearchReport } from "@/lib/api";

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

  useEffect(() => {
    let mounted = true;
    apiResearchReports()
      .then((data) => {
        if (mounted) {
          setReport(data);
          setLoading(false);
        }
      })
      .catch((err: any) => {
        if (mounted) {
          setError(err?.detail || "Tidak dapat memuat laporan riset dari backend.");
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

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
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
                      multiFold.map((f: any) => {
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
