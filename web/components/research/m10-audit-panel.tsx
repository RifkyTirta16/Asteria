"use client";

import { useState } from "react";
import type { M10SuiteSummary, M10WindowSplit } from "@/lib/api";

interface M10AuditPanelProps {
  m10Suite: M10SuiteSummary | null;
}

type AuditTab = "baseline" | "hypotheses" | "diagnostics";
type DiagnosticsSplit = "test" | "validation";

const HOUR_MS = 3_600_000;

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function fmtSignedUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : "-"}$${Math.abs(v).toFixed(2)}`;
}

function fmtPlainUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `$${v.toFixed(2)}`;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return v.toFixed(digits);
}

function fmtUtcFromMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return "—";
  return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
}

function fmtSplitSpan(split: M10WindowSplit | undefined): string {
  if (!split) return "—";
  return `${fmtUtcFromMs(split.start_ms)} → ${fmtUtcFromMs(split.end_ms + HOUR_MS)} UTC (${split.bars} jam)`;
}

function lossStageLabel(stage: string | null): string {
  if (stage === "price_loss") return "Harga";
  if (stage === "execution_flip") return "Eksekusi";
  if (stage === "funding_flip") return "Funding";
  return "—";
}

function toneTextClass(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "text-[#8b9bb4]";
  return v >= 0 ? "text-emerald-400" : "text-red-400";
}

export function M10AuditPanel({ m10Suite }: M10AuditPanelProps) {
  const [selectedWindowId, setSelectedWindowId] = useState<string>("");
  const [activeTab, setActiveTab] = useState<AuditTab>("baseline");
  const [diagSplit, setDiagSplit] = useState<DiagnosticsSplit>("test");
  const [selectedCaseKey, setSelectedCaseKey] = useState<string>("BTC::regime_filtered");

  const windows = m10Suite?.windows ?? [];
  const minSampleTrades = m10Suite?.min_sample_trades ?? 20;

  if (!m10Suite || windows.length === 0) {
    return (
      <section
        data-testid="m10-audit-panel"
        aria-labelledby="m10-audit-heading"
        className="terminal-panel overflow-hidden"
      >
        <div className="terminal-panel-header px-3 py-2 flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2
              id="m10-audit-heading"
              className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-400"
            >
              AUDIT M10 / M10-H1 / M10.5
            </h2>
            <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-amber-950/70 border border-amber-500/40 text-amber-300">
              PAPER ONLY
            </span>
          </div>
        </div>
        <div className="p-4 font-mono text-xs text-[#8b9bb4]">
          Arsip laporan M10 v2, hipotesis 4H, dan diagnosis M10.5 belum tersedia pada server ini.
        </div>
      </section>
    );
  }

  const activeWindow = windows.find((w) => w.window_id === selectedWindowId) ?? windows[0];
  const evalProto = activeWindow.evaluation;
  const hypotheses = activeWindow.hypotheses;
  const diagnostics = activeWindow.diagnostics;
  const hypRows = hypotheses?.hypotheses ?? [];
  const hypPassedCount = hypRows.filter((h) => h.gate_passed).length;

  const diagSummaryRows =
    diagnostics === null
      ? []
      : diagSplit === "test"
        ? diagnostics.test_summary
        : diagnostics.validation_summary;
  const diagCases = diagnostics?.cases ?? [];
  const activeCase =
    diagCases.find((c) => `${c.portfolio}::${c.profile}` === selectedCaseKey) ??
    diagCases.find((c) => c.portfolio === "BTC" && c.profile === "regime_filtered") ??
    diagCases[0] ??
    null;

  return (
    <section
      data-testid="m10-audit-panel"
      aria-labelledby="m10-audit-heading"
      className="terminal-panel overflow-hidden"
    >
      <div className="terminal-panel-header px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <h2
            id="m10-audit-heading"
            className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-400"
          >
            AUDIT M10 v2 · HIPOTESIS 4H · DIAGNOSIS M10.5
          </h2>
          <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-red-950/70 border border-red-500/45 text-red-300">
            PAPER ONLY
          </span>
          <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-[#0d121b] border border-[#243042] text-[#cbd5e1]">
            NO AUTO PROMOTION
          </span>
          <span className="px-1.5 py-0.5 text-[10px] font-mono bg-[#0d121b] border border-[#243042] text-cyan-300">
            ANGGARAN ${m10Suite.budget_approved_usd.toFixed(0)}
          </span>
          <span className="px-1.5 py-0.5 text-[10px] font-mono bg-amber-950/50 border border-amber-500/40 text-amber-300">
            MIN {minSampleTrades} TRX
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {windows.map((win) => {
            const active = win.window_id === activeWindow.window_id;
            return (
              <button
                key={win.window_id}
                type="button"
                aria-pressed={active}
                onClick={() => setSelectedWindowId(win.window_id)}
                className={`min-h-[32px] px-2.5 py-1 border font-mono text-[10px] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                  active
                    ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                    : "bg-[#06090e] text-[#9fb0c7] border-[#243042] hover:border-amber-500/50 hover:text-[#e6edf3]"
                }`}
              >
                {win.label}
              </button>
            );
          })}
        </div>
      </div>

      <div className="p-3 space-y-3">
        {/* Protocol & Period Summary Bar */}
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-2 font-mono text-[11px] tabular-nums">
          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] min-w-0">
            <div className="text-[10px] text-[#7c8da6] uppercase">Dataset Beku</div>
            <div data-testid="m10-active-dataset-id" className="mt-1 font-bold text-cyan-300 break-all">
              {activeWindow.dataset_id}
            </div>
            <div className="text-[10px] text-[#697991] break-all">
              SHA-256: {activeWindow.dataset_hash.slice(0, 12)}… · {activeWindow.symbols.join(", ")}
            </div>
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] min-w-0">
            <div className="text-[10px] text-[#7c8da6] uppercase">Periode Validasi (Saldo Reset)</div>
            <div className="mt-1 text-[#e6edf3] leading-snug">{fmtSplitSpan(evalProto.validation)}</div>
            <div className="text-[10px] text-[#697991]">Batas akhir eksklusif · tanpa posisi bawaan</div>
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] min-w-0">
            <div className="text-[10px] text-[#7c8da6] uppercase">Periode Uji Akhir (OOS)</div>
            <div className="mt-1 text-[#e6edf3] leading-snug">{fmtSplitSpan(evalProto.test)}</div>
            <div className="text-[10px] text-[#697991]">
              Biaya standar &amp; uji tekanan 2× dijalankan terpisah
            </div>
          </div>

          <div className="p-2.5 bg-[#070a0f] border border-[#18202c] min-w-0">
            <div className="text-[10px] text-[#7c8da6] uppercase">Asumsi Eksekusi M10 v2</div>
            <div className="mt-1 text-[#e6edf3] leading-snug">
              Saldo ${evalProto.initial_balance_usd.toLocaleString("id-ID")} · {evalProto.requested_leverage}×
            </div>
            <div className="text-[10px] text-[#697991] leading-snug">
              Taker {evalProto.taker_fee_bps} bps · Slippage {evalProto.slippage_bps} bps · Stres{" "}
              {evalProto.stress_multiplier}×
            </div>
          </div>
        </div>

        {/* Sub-tabs */}
        <div
          role="tablist"
          aria-label="Tampilan audit riset M10"
          className="flex flex-wrap items-center gap-1.5 border-b border-[#18202c] pb-2"
        >
          {(
            [
              { id: "baseline", label: "Audit Baseline M10 v2" },
              { id: "hypotheses", label: "Lab Hipotesis 4H (M10-H1)" },
              { id: "diagnostics", label: "Diagnosis Transaksi (M10.5)" },
            ] as const
          ).map((tab) => {
            const selected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                role="tab"
                type="button"
                id={`m10-tab-${tab.id}`}
                aria-selected={selected}
                aria-controls={`m10-tabpanel-${tab.id}`}
                onClick={() => setActiveTab(tab.id)}
                className={`min-h-[34px] px-3 py-1 border font-mono text-[11px] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                  selected
                    ? "bg-amber-500/15 border-amber-400 text-amber-300 font-bold"
                    : "bg-[#06090e] border-[#1f2937] text-[#8b9bb4] hover:text-[#e6edf3] hover:border-[#334155]"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {/* Tab 1: Baseline M10 v2 */}
        {activeTab === "baseline" && (
          <div
            role="tabpanel"
            id="m10-tabpanel-baseline"
            aria-labelledby="m10-tab-baseline"
            className="space-y-2.5"
          >
            <div className="text-[11px] font-sans text-[#9fb0c7] leading-relaxed">
              Setiap profil dan periode dijalankan pada portofolio terpisah ($10.000). Profil terbaik historis
              hanya pembanding dan belum memenuhi syarat promosi otomatis.
            </div>
            <div className="overflow-x-auto border border-[#18202c]">
              <table className="w-full min-w-[780px] font-mono text-xs tabular-nums">
                <thead>
                  <tr className="border-b border-[#18202c] bg-[#080b10] text-[10px] text-[#7c8da6]">
                    <th className="text-left px-3 py-2">PROFIL (1J)</th>
                    <th className="text-right px-2 py-2">VALIDASI</th>
                    <th className="text-right px-2 py-2">UJI AKHIR</th>
                    <th className="text-right px-2 py-2">BIAYA 2×</th>
                    <th className="text-right px-2 py-2">BELI &amp; TAHAN</th>
                    <th className="text-right px-2 py-2">DD MAKS.</th>
                    <th className="text-right px-2 py-2">BIAYA / FUNDING</th>
                    <th className="text-center px-3 py-2">SAMPEL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {activeWindow.profiles.map((row) => {
                    const lowSample = row.oos_trades < minSampleTrades;
                    return (
                      <tr key={row.profile} className="hover:bg-[#111722]">
                        <td className="px-3 py-2 font-bold text-[#e6edf3]">
                          <code>{row.profile}</code>
                        </td>
                        <td className="px-2 py-2 text-right">
                          <span className={toneTextClass(row.validation_return_pct)}>
                            {fmtPct(row.validation_return_pct)}
                          </span>
                          <div className="text-[10px] text-[#697991]">{row.validation_trades} trx</div>
                        </td>
                        <td className="px-2 py-2 text-right font-bold">
                          <span className={toneTextClass(row.oos_return_pct)}>
                            {fmtPct(row.oos_return_pct)}
                          </span>
                          <div className="text-[10px] font-normal text-[#697991]">{row.oos_trades} trx</div>
                        </td>
                        <td className="px-2 py-2 text-right">
                          <span className={toneTextClass(row.stress_return_pct)}>
                            {fmtPct(row.stress_return_pct)}
                          </span>
                          <div className="text-[10px] text-[#697991]">{row.stress_trades} trx</div>
                        </td>
                        <td className={`px-2 py-2 text-right ${toneTextClass(row.oos_buy_and_hold_pct)}`}>
                          {fmtPct(row.oos_buy_and_hold_pct)}
                        </td>
                        <td className="px-2 py-2 text-right text-[#cbd5e1]">
                          {fmtNum(row.oos_max_drawdown_pct)}%
                        </td>
                        <td className="px-2 py-2 text-right text-[#9fb0c7]">
                          <div>{fmtPlainUsd(row.oos_fees_usd)}</div>
                          <div className={`text-[10px] ${toneTextClass(row.oos_funding_usd)}`}>
                            {fmtSignedUsd(row.oos_funding_usd)}
                          </div>
                        </td>
                        <td className="px-3 py-2 text-center">
                          {lowSample ? (
                            <span className="inline-block px-1.5 py-0.5 text-[10px] font-bold bg-amber-950/60 border border-amber-500/45 text-amber-300 whitespace-nowrap">
                              SAMPEL &lt; {minSampleTrades}
                            </span>
                          ) : (
                            <span className="inline-block px-1.5 py-0.5 text-[10px] font-bold bg-emerald-950/50 border border-emerald-500/40 text-emerald-300 whitespace-nowrap">
                              MEMADAI ({row.oos_trades})
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Tab 2: M10-H1 Hypotheses */}
        {activeTab === "hypotheses" && (
          <div
            role="tabpanel"
            id="m10-tabpanel-hypotheses"
            aria-labelledby="m10-tab-hypotheses"
            className="space-y-2.5"
          >
            {!hypotheses || hypRows.length === 0 ? (
              <div className="p-3 bg-[#070a0f] border border-[#18202c] font-mono text-xs text-[#8b9bb4]">
                Data eksperimen hipotesis 4H belum tersedia untuk window ini.
              </div>
            ) : (
              <>
                <div className="p-2.5 bg-[#070a0f] border border-amber-500/35 flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                  <span className="text-[#cbd5e1]">
                    Pembanding baseline 1j terbaik:{" "}
                    <strong className="text-cyan-300">{hypotheses.baseline_best_oos_profile ?? "—"}</strong> (
                    {fmtPct(hypotheses.baseline_best_oos_return_pct)}) · Hipotesis diuji tanpa tuning.
                  </span>
                  <span className="px-2 py-0.5 text-[10px] font-bold bg-red-950/70 border border-red-500/45 text-red-300">
                    {hypPassedCount}/{hypRows.length} LULUS GERBANG M10
                  </span>
                </div>

                <div className="overflow-x-auto border border-[#18202c]">
                  <table className="w-full min-w-[780px] font-mono text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-[#18202c] bg-[#080b10] text-[10px] text-[#7c8da6]">
                        <th className="text-left px-3 py-2">HIPOTESIS (4J)</th>
                        <th className="text-right px-2 py-2">VALIDASI</th>
                        <th className="text-right px-2 py-2">UJI AKHIR</th>
                        <th className="text-right px-2 py-2">BIAYA 2×</th>
                        <th className="text-right px-2 py-2">PF / DD MAKS.</th>
                        <th className="text-center px-2 py-2">GERBANG</th>
                        <th className="text-left px-3 py-2">CEK GAGAL</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {hypRows.map((h) => (
                        <tr key={h.hypothesis} className="hover:bg-[#111722]">
                          <td className="px-3 py-2 font-bold text-[#e6edf3]">
                            <code>{h.hypothesis}</code>
                            {h.oos_trades < minSampleTrades && (
                              <div className="mt-0.5">
                                <span className="inline-block px-1 py-0.5 text-[9px] bg-amber-950/60 border border-amber-500/40 text-amber-300">
                                  SAMPEL &lt; {minSampleTrades}
                                </span>
                              </div>
                            )}
                          </td>
                          <td className="px-2 py-2 text-right">
                            <span className={toneTextClass(h.validation_return_pct)}>
                              {fmtPct(h.validation_return_pct)}
                            </span>
                            <div className="text-[10px] text-[#697991]">{h.validation_trades} trx</div>
                          </td>
                          <td className="px-2 py-2 text-right font-bold">
                            <span className={toneTextClass(h.oos_return_pct)}>
                              {fmtPct(h.oos_return_pct)}
                            </span>
                            <div className="text-[10px] font-normal text-[#697991]">{h.oos_trades} trx</div>
                          </td>
                          <td className="px-2 py-2 text-right">
                            <span className={toneTextClass(h.stress_return_pct)}>
                              {fmtPct(h.stress_return_pct)}
                            </span>
                            <div className="text-[10px] text-[#697991]">{h.stress_trades} trx</div>
                          </td>
                          <td className="px-2 py-2 text-right text-[#cbd5e1]">
                            <div>PF {fmtNum(h.oos_profit_factor)}</div>
                            <div className="text-[10px] text-[#697991]">
                              DD {fmtNum(h.oos_max_drawdown_pct)}%
                            </div>
                          </td>
                          <td className="px-2 py-2 text-center">
                            <span
                              className={`inline-block px-1.5 py-0.5 text-[10px] font-bold border ${
                                h.gate_passed
                                  ? "bg-emerald-950/70 border-emerald-500/45 text-emerald-300"
                                  : "bg-red-950/70 border-red-500/45 text-red-300"
                              }`}
                            >
                              {h.gate_passed ? "LULUS" : "GAGAL"}
                            </span>
                          </td>
                          <td className="px-3 py-2">
                            {h.gate_failed_checks.length === 0 ? (
                              <span className="text-[#8b9bb4]">—</span>
                            ) : (
                              <div className="flex flex-wrap gap-1">
                                {h.gate_failed_checks.map((chk) => (
                                  <span
                                    key={chk}
                                    className="px-1.5 py-0.5 text-[10px] bg-[#0a0f17] border border-[#243042] text-[#cbd5e1]"
                                  >
                                    {chk}
                                  </span>
                                ))}
                              </div>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <p className="font-sans text-[11px] text-[#9fb0c7] leading-relaxed">
                  Anti-cherry-picking: kinerja positif di uji akhir tetap tidak cukup jika validasi merugi dan
                  jumlah transaksi masih di bawah {minSampleTrades}. Tidak ada hipotesis yang diaktifkan ke
                  worker.
                </p>
              </>
            )}
          </div>
        )}

        {/* Tab 3: M10.5 Trade Diagnostics */}
        {activeTab === "diagnostics" && (
          <div
            role="tabpanel"
            id="m10-tabpanel-diagnostics"
            aria-labelledby="m10-tab-diagnostics"
            className="space-y-3"
          >
            {!diagnostics ? (
              <div className="p-3 bg-[#070a0f] border border-[#18202c] font-mono text-xs text-[#8b9bb4]">
                Laporan diagnosis transaksi M10.5 belum tersedia untuk window ini.
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-sans text-[11px] text-[#9fb0c7] leading-relaxed">
                    Dekomposisi mekanis per transaksi: Harga − Slippage − Biaya + Funding + Koreksi margin =
                    Bersih.
                  </div>
                  <div className="flex items-center gap-1">
                    {(
                      [
                        { id: "test", label: "Uji Akhir" },
                        { id: "validation", label: "Validasi" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        aria-pressed={diagSplit === opt.id}
                        onClick={() => setDiagSplit(opt.id)}
                        className={`min-h-[30px] px-2.5 py-0.5 border font-mono text-[10px] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                          diagSplit === opt.id
                            ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                            : "bg-[#06090e] text-[#9fb0c7] border-[#243042] hover:text-[#e6edf3]"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Attribution summary table */}
                <div className="overflow-x-auto border border-[#18202c]">
                  <table className="w-full min-w-[780px] font-mono text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-[#18202c] bg-[#080b10] text-[10px] text-[#7c8da6]">
                        <th className="text-left px-3 py-2">PORTOFOLIO</th>
                        <th className="text-left px-2 py-2">PROFIL</th>
                        <th className="text-right px-2 py-2">RUGI / TOTAL</th>
                        <th className="text-right px-2 py-2">HARGA</th>
                        <th className="text-right px-2 py-2">SLIPPAGE</th>
                        <th className="text-right px-2 py-2">BIAYA</th>
                        <th className="text-right px-2 py-2">FUNDING</th>
                        <th className="text-right px-2 py-2">KOREKSI</th>
                        <th className="text-right px-2 py-2">BERSIH</th>
                        <th className="text-right px-3 py-2">RETURN</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {diagSummaryRows.map((r) => (
                        <tr key={`${r.portfolio}-${r.profile}`} className="hover:bg-[#111722]">
                          <td className="px-3 py-1.5 text-[#cbd5e1]">{r.portfolio}</td>
                          <td className="px-2 py-1.5 font-bold text-[#e6edf3]">
                            <code>{r.profile}</code>
                          </td>
                          <td className="px-2 py-1.5 text-right text-[#cbd5e1]">
                            {r.losses} / {r.trades}
                          </td>
                          <td className={`px-2 py-1.5 text-right ${toneTextClass(r.price_usd)}`}>
                            {fmtSignedUsd(r.price_usd)}
                          </td>
                          <td className="px-2 py-1.5 text-right text-[#9fb0c7]">
                            {fmtPlainUsd(r.slippage_usd)}
                          </td>
                          <td className="px-2 py-1.5 text-right text-[#9fb0c7]">{fmtPlainUsd(r.fees_usd)}</td>
                          <td className={`px-2 py-1.5 text-right ${toneTextClass(r.funding_usd)}`}>
                            {fmtSignedUsd(r.funding_usd)}
                          </td>
                          <td className="px-2 py-1.5 text-right text-[#9fb0c7]">
                            {fmtPlainUsd(r.floor_usd)}
                          </td>
                          <td className={`px-2 py-1.5 text-right font-bold ${toneTextClass(r.net_usd)}`}>
                            {fmtSignedUsd(r.net_usd)}
                          </td>
                          <td className={`px-3 py-1.5 text-right font-bold ${toneTextClass(r.return_pct)}`}>
                            {fmtPct(r.return_pct)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* Case detail selector & ledger */}
                {activeCase && (
                  <div className="space-y-2.5 pt-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {diagCases.map((c) => {
                        const key = `${c.portfolio}::${c.profile}`;
                        const active = key === `${activeCase.portfolio}::${activeCase.profile}`;
                        return (
                          <button
                            key={key}
                            type="button"
                            aria-pressed={active}
                            onClick={() => setSelectedCaseKey(key)}
                            className={`min-h-[30px] px-2 py-0.5 border font-mono text-[10px] transition-colors focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                              active
                                ? "bg-cyan-950/70 border-cyan-400 text-cyan-200 font-bold"
                                : "bg-[#06090e] border-[#1f2937] text-[#8b9bb4] hover:text-[#e6edf3]"
                            }`}
                          >
                            {c.portfolio} · {c.profile}
                          </button>
                        );
                      })}
                    </div>

                    <div className="grid grid-cols-1 lg:grid-cols-3 gap-2 font-mono text-xs tabular-nums">
                      <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
                        <div className="text-[10px] text-[#7c8da6] uppercase">
                          Tahap Rugi Pertama (Uji Akhir)
                        </div>
                        <div className="text-[#e6edf3] font-bold">{activeCase.losses} transaksi rugi</div>
                        <div className="flex flex-wrap gap-2 text-[11px]">
                          <span className="text-red-300">Harga: {activeCase.negative_price_losses}</span>
                          <span className="text-amber-300">Eksekusi: {activeCase.execution_flips}</span>
                          <span className="text-cyan-300">Funding: {activeCase.funding_flips}</span>
                        </div>
                      </div>

                      {(["LONG", "SHORT"] as const).map((side) => {
                        const metric = activeCase.sides[side];
                        return (
                          <div key={side} className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1">
                            <div className="text-[10px] text-[#7c8da6] uppercase">{side}</div>
                            <div className="flex justify-between text-[11px]">
                              <span className="text-[#8b9bb4]">Validasi:</span>
                              <span className={toneTextClass(metric?.validation?.net_usd)}>
                                {metric?.validation
                                  ? `${metric.validation.trades} trx / ${fmtSignedUsd(metric.validation.net_usd)}`
                                  : "—"}
                              </span>
                            </div>
                            <div className="flex justify-between text-[11px]">
                              <span className="text-[#8b9bb4]">Uji akhir:</span>
                              <span className={`font-bold ${toneTextClass(metric?.test?.net_usd)}`}>
                                {metric?.test
                                  ? `${metric.test.trades} trx / ${fmtSignedUsd(metric.test.net_usd)}`
                                  : "—"}
                              </span>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    <div className="overflow-x-auto border border-[#18202c]">
                      <table className="w-full min-w-[780px] font-mono text-xs tabular-nums">
                        <thead>
                          <tr className="border-b border-[#18202c] bg-[#080b10] text-[10px] text-[#7c8da6]">
                            <th className="text-left px-3 py-2">MASUK UTC</th>
                            <th className="text-left px-2 py-2">ASET</th>
                            <th className="text-left px-2 py-2">ARAH</th>
                            <th className="text-left px-2 py-2">REZIM 1J</th>
                            <th className="text-left px-2 py-2">TREN 4J</th>
                            <th className="text-right px-2 py-2">JAM</th>
                            <th className="text-left px-2 py-2">KELUAR</th>
                            <th className="text-right px-2 py-2">HARGA</th>
                            <th className="text-right px-2 py-2">BERSIH</th>
                            <th className="text-left px-3 py-2">RUGI SEJAK</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#141a24]">
                          {activeCase.trades.length === 0 ? (
                            <tr>
                              <td colSpan={10} className="px-3 py-4 text-center text-[#8b9bb4]">
                                Tidak ada transaksi tertutup pada periode uji akhir.
                              </td>
                            </tr>
                          ) : (
                            activeCase.trades.map((tr, idx) => (
                              <tr
                                key={`${tr.opened_utc}-${tr.symbol}-${tr.side}-${idx}`}
                                className="hover:bg-[#111722]"
                              >
                                <td className="px-3 py-1.5 text-[#cbd5e1] whitespace-nowrap">
                                  {tr.opened_utc}
                                </td>
                                <td className="px-2 py-1.5 font-bold text-[#e6edf3]">{tr.symbol}</td>
                                <td
                                  className={`px-2 py-1.5 font-bold ${
                                    tr.side === "LONG" ? "text-emerald-300" : "text-red-300"
                                  }`}
                                >
                                  {tr.side}
                                </td>
                                <td className="px-2 py-1.5 text-[#9fb0c7]">{tr.regime_1h}</td>
                                <td className="px-2 py-1.5 text-[#9fb0c7]">{tr.bias_4h}</td>
                                <td className="px-2 py-1.5 text-right text-[#cbd5e1]">{tr.hours}</td>
                                <td className="px-2 py-1.5 text-[#9fb0c7]">{tr.exit}</td>
                                <td className={`px-2 py-1.5 text-right ${toneTextClass(tr.price_usd)}`}>
                                  {fmtSignedUsd(tr.price_usd)}
                                </td>
                                <td
                                  className={`px-2 py-1.5 text-right font-bold ${toneTextClass(tr.net_usd)}`}
                                >
                                  {fmtSignedUsd(tr.net_usd)}
                                </td>
                                <td className="px-3 py-1.5">
                                  {tr.loss_stage ? (
                                    <span
                                      className={`inline-block px-1.5 py-0.5 text-[10px] border ${
                                        tr.loss_stage === "execution_flip"
                                          ? "bg-amber-950/60 border-amber-500/45 text-amber-300"
                                          : "bg-red-950/60 border-red-500/40 text-red-300"
                                      }`}
                                    >
                                      {lossStageLabel(tr.loss_stage)}
                                    </span>
                                  ) : (
                                    <span className="text-[#697991]">—</span>
                                  )}
                                </td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        )}

        {/* Interpretation boundary footer */}
        <div className="p-2.5 bg-[#070a0f] border border-[#1a2230] font-sans text-[11px] text-[#8b9bb4] leading-relaxed">
          Batas interpretasi: kelompok dengan kurang dari {minSampleTrades} transaksi belum memenuhi syarat
          sampel minimum M10. Laporan di atas bersifat baca-saja dari arsip riset offline — aktivasi strategi
          ke worker tetap dikunci dan seluruh simulasi tetap paper-only.
        </div>
      </div>
    </section>
  );
}
