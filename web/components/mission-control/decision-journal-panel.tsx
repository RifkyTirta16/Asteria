"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiAutomationDecisions,
  apiDeleteAutomationMemory,
  apiErrorDetail,
  apiErrorStatus,
  apiExportAutomationMemory,
  type AutomationDecisionItem,
  type AutomationDecisionSummary,
  type DecisionFactorValue,
} from "@/lib/api";
import { fmtUsd } from "@/lib/formatters";
import {
  formatCurrencyAmount,
  formatUtcTimestamp,
  type BadgeTone,
  type SessionAccessState,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface DecisionJournalPanelProps {
  sessionState: SessionAccessState;
  userId: number | null;
  refreshSignal: string | null;
}

type JournalPhase = "loading" | "ready" | "unavailable" | "error";

interface ScopedJournalData {
  scopeKey: string;
  phase: JournalPhase;
  items: AutomationDecisionItem[];
  summary: AutomationDecisionSummary | null;
  nextCursor: string | null;
  errorMsg: string | null;
}

const OUTCOME_OPTIONS = [
  { value: "ALL", label: "Semua hasil" },
  { value: "PAPER_ORDER", label: "PAPER_ORDER" },
  { value: "OBSERVED", label: "OBSERVED" },
  { value: "HOLD", label: "HOLD" },
  { value: "REJECTED", label: "REJECTED" },
  { value: "BLOCKED_STOPPED", label: "BLOCKED_STOPPED" },
] as const;

const REGIME_OPTIONS = [
  { value: "ALL", label: "Semua rezim" },
  { value: "TRENDING", label: "TRENDING" },
  { value: "RANGING", label: "RANGING" },
  { value: "VOLATILE", label: "VOLATILE" },
] as const;

function formatSignedPnl(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const prefix = val > 0 ? "+" : val < 0 ? "-" : "";
  return `${prefix}${fmtUsd(Math.abs(val), 2)}`;
}

function formatSignedFunding(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const prefix = val > 0 ? "+" : val < 0 ? "-" : "";
  return `${prefix}${fmtUsd(Math.abs(val), 4)}`;
}

function classifyEvaluationMethod(methodVersion: string): {
  badgeLabel: string;
  tone: BadgeTone;
  isLedger: boolean;
  isHorizon: boolean;
} {
  const m = (methodVersion || "").trim().toLowerCase();
  if (m === "ledger_v1") {
    return {
      badgeLabel: "LEDGER_V1 · POSISI DITUTUP",
      tone: "healthy",
      isLedger: true,
      isHorizon: false,
    };
  }
  if (m === "horizon_v1") {
    return {
      badgeLabel: "HORIZON_V1 · TANPA TRANSAKSI",
      tone: "paper",
      isLedger: false,
      isHorizon: true,
    };
  }
  return {
    badgeLabel: `MANUAL · ${methodVersion || "eval"}`,
    tone: "neutral",
    isLedger: false,
    isHorizon: false,
  };
}

function outcomeTone(outcome: string): BadgeTone {
  const up = outcome.toUpperCase();
  if (up === "PAPER_ORDER") return "healthy";
  if (up === "OBSERVED") return "paper";
  if (up === "REJECTED" || up === "BLOCKED_STOPPED" || up === "BLOCKED_STALE") return "error";
  return "neutral";
}

function formatFactorValue(val: DecisionFactorValue): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "boolean") return val ? "YA" : "TIDAK";
  if (typeof val === "number") return Number.isFinite(val) ? String(val) : "—";
  if (Array.isArray(val)) return val.length === 0 ? "[]" : val.join("; ");
  return val;
}

function formatFactorLabel(key: string): string {
  return key.replace(/_/g, " ").toUpperCase();
}

export function DecisionJournalPanel({ sessionState, userId, refreshSignal }: DecisionJournalPanelProps) {
  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";

  const [outcomeFilter, setOutcomeFilter] = useState<string>("ALL");
  const [regimeFilter, setRegimeFilter] = useState<string>("ALL");
  const [symbolInput, setSymbolInput] = useState<string>("");
  const [appliedSymbol, setAppliedSymbol] = useState<string>("");
  const [manualReloadCount, setManualReloadCount] = useState(0);

  const [journalData, setJournalData] = useState<ScopedJournalData | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  const [expandedState, setExpandedState] = useState<{ scopeKey: string; id: string } | null>(null);
  const [actionNoticeState, setActionNoticeState] = useState<{
    userId: number | null;
    tone: "ok" | "error";
    text: string;
  } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const scopeKey = `${userId ?? "none"}|${outcomeFilter}|${regimeFilter}|${appliedSymbol}`;
  const activeScopeRef = useRef(scopeKey);
  useEffect(() => {
    activeScopeRef.current = scopeKey;
  }, [scopeKey]);

  // Fetch decisions cleanly in an async effect with cancellation; zero synchronous setState.
  useEffect(() => {
    if (sessionState !== "authenticated") {
      return;
    }
    let cancelled = false;
    const targetScope = scopeKey;

    void apiAutomationDecisions({
      limit: 10,
      outcome: outcomeFilter === "ALL" ? undefined : outcomeFilter,
      regime: regimeFilter === "ALL" ? undefined : regimeFilter,
      symbol: appliedSymbol || undefined,
    })
      .then((res) => {
        if (cancelled) return;
        if (!res || !res.summary || !Array.isArray(res.items)) {
          setJournalData({
            scopeKey: targetScope,
            phase: "unavailable",
            items: [],
            summary: null,
            nextCursor: null,
            errorMsg: null,
          });
          return;
        }
        setJournalData({
          scopeKey: targetScope,
          phase: "ready",
          items: res.items,
          summary: res.summary,
          nextCursor: res.next_cursor ?? null,
          errorMsg: null,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        const code = apiErrorStatus(err);
        if (code === 401) {
          setJournalData(null);
          return;
        }
        if (code === 404 || code === 501) {
          setJournalData({
            scopeKey: targetScope,
            phase: "unavailable",
            items: [],
            summary: null,
            nextCursor: null,
            errorMsg: null,
          });
          return;
        }
        const detail = apiErrorDetail(err);
        setJournalData({
          scopeKey: targetScope,
          phase: "error",
          items: [],
          summary: null,
          nextCursor: null,
          errorMsg: detail ? `HTTP ${code}: ${detail}` : "Gagal memuat jurnal keputusan M4.",
        });
      });

    return () => {
      cancelled = true;
    };
  }, [sessionState, scopeKey, outcomeFilter, regimeFilter, appliedSymbol, refreshSignal, manualReloadCount]);

  // Derive scoped view instantaneously so account switches & 401s never flash stale private data.
  const activeData =
    sessionState === "authenticated" && journalData !== null && journalData.scopeKey === scopeKey
      ? journalData
      : null;

  const phase: JournalPhase = activeData ? activeData.phase : "loading";
  const items = activeData ? activeData.items : [];
  const summary = activeData ? activeData.summary : null;
  const nextCursor = activeData ? activeData.nextCursor : null;
  const errorMsg = activeData ? activeData.errorMsg : null;

  const expandedId =
    sessionState === "authenticated" && expandedState !== null && expandedState.scopeKey === scopeKey
      ? expandedState.id
      : null;

  const actionNotice =
    sessionState === "authenticated" && actionNoticeState !== null && actionNoticeState.userId === userId
      ? actionNoticeState
      : null;

  const handleLoadMore = useCallback(async () => {
    if (loadingMore || !nextCursor || sessionState !== "authenticated") return;
    const targetScope = scopeKey;
    setLoadingMore(true);
    try {
      const res = await apiAutomationDecisions({
        limit: 10,
        outcome: outcomeFilter === "ALL" ? undefined : outcomeFilter,
        regime: regimeFilter === "ALL" ? undefined : regimeFilter,
        symbol: appliedSymbol || undefined,
        cursor: nextCursor,
      });
      if (activeScopeRef.current !== targetScope || !res || !Array.isArray(res.items)) return;
      setJournalData((prev) => {
        if (!prev || prev.scopeKey !== targetScope) return prev;
        const seen = new Set(prev.items.map((d) => d.decision_id));
        const merged = [...prev.items];
        for (const row of res.items) {
          if (!seen.has(row.decision_id)) {
            seen.add(row.decision_id);
            merged.push(row);
          }
        }
        return {
          ...prev,
          items: merged,
          summary: res.summary ?? prev.summary,
          nextCursor: res.next_cursor ?? null,
        };
      });
    } catch (err) {
      const code = apiErrorStatus(err);
      if (code === 401) {
        setJournalData(null);
      } else {
        setActionNoticeState({
          userId,
          tone: "error",
          text: apiErrorDetail(err) || "Gagal memuat halaman keputusan berikutnya.",
        });
      }
    } finally {
      setLoadingMore(false);
    }
  }, [appliedSymbol, loadingMore, nextCursor, outcomeFilter, regimeFilter, scopeKey, sessionState, userId]);

  const handleExport = async () => {
    if (exporting || sessionState !== "authenticated") return;
    setExporting(true);
    setActionNoticeState(null);
    try {
      const bundle = await apiExportAutomationMemory();
      const jsonText = JSON.stringify(bundle, null, 2);
      if (typeof window !== "undefined" && typeof Blob !== "undefined") {
        const blob = new Blob([jsonText], { type: "application/json;charset=utf-8" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = `asteria-decision-memory-${bundle.exported_at_utc.slice(0, 10)}.json`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
      }
      setActionNoticeState({
        userId,
        tone: "ok",
        text: `Ekspor memori teredaksi berhasil (${bundle.decisions.length} keputusan, ${bundle.ai_usage_records.length} catatan AI, retensi ${bundle.retention_days} hari).`,
      });
    } catch (err) {
      const code = apiErrorStatus(err);
      if (code === 401) {
        setJournalData(null);
        return;
      }
      setActionNoticeState({
        userId,
        tone: "error",
        text: apiErrorDetail(err) || "Gagal mengekspor jurnal keputusan.",
      });
    } finally {
      setExporting(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (deleting || sessionState !== "authenticated") return;
    setDeleting(true);
    setActionNoticeState(null);
    try {
      const res = await apiDeleteAutomationMemory();
      setConfirmDeleteOpen(false);
      setActionNoticeState({
        userId,
        tone: "ok",
        text: `Memori dibersihkan: ${res.deleted_decisions} keputusan & ${res.deleted_evaluations} evaluasi dihapus (${res.preserved_active_billing_records} catatan penagihan AI bulan berjalan tetap dijaga untuk proteksi kuota).`,
      });
      setManualReloadCount((c) => c + 1);
    } catch (err) {
      const code = apiErrorStatus(err);
      if (code === 401) {
        setJournalData(null);
        return;
      }
      setActionNoticeState({
        userId,
        tone: "error",
        text: apiErrorDetail(err) || "Gagal menghapus memori keputusan.",
      });
    } finally {
      setDeleting(false);
    }
  };

  const badge: { tone: BadgeTone; label: string } = isPrivateHidden
    ? { tone: "neutral", label: "PERLU LOGIN" }
    : sessionState === "loading" || phase === "loading"
      ? { tone: "loading", label: "MEMUAT" }
      : phase === "error"
        ? { tone: "error", label: "GAGAL MEMUAT" }
        : phase === "ready" && summary
          ? {
              tone: summary.total_decisions > 0 ? "healthy" : "neutral",
              label: `${summary.total_decisions} KEPUTUSAN`,
            }
          : { tone: "neutral", label: "BELUM TERSEDIA · M4" };

  return (
    <section
      aria-labelledby="decision-journal-heading"
      className="terminal-panel"
      data-testid="panel-decision-journal"
    >
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="decision-journal-heading"
            className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
          >
            JURNAL KEPUTUSAN &amp; MEMORI AI (M4)
          </h2>
          <StatusBadge tone={badge.tone} label={badge.label} />
        </div>
        {!isPrivateHidden && phase === "ready" && (
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void handleExport()}
              disabled={exporting || deleting}
            >
              {exporting ? "MENGEKSPOR…" : "EKSPOR JSON"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setConfirmDeleteOpen((prev) => !prev)}
              disabled={exporting || deleting}
            >
              HAPUS MEMORI
            </Button>
          </div>
        )}
      </div>

      <div className="p-3 space-y-3">
        {isPrivateHidden ? (
          <div className="p-3 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-[#e6edf3]">
              Jurnal keputusan per akun disembunyikan
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Riwayat keputusan otomatis (termasuk HOLD, penolakan RiskGate, faktor terukur, dan evaluasi
              terpisah) bersifat privat per akun. Login untuk memeriksa jurnal akun Anda.
            </p>
          </div>
        ) : sessionState === "loading" || phase === "loading" ? (
          <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
            <div className="h-4 w-1/2 bg-[#151c27]" />
            <div className="h-14 w-full bg-[#111722]" />
          </div>
        ) : phase === "error" ? (
          <div role="alert" className="p-3 bg-red-950/25 border border-red-500/40 space-y-2">
            <div className="font-mono text-xs font-bold text-red-300">Gagal memuat jurnal keputusan</div>
            <p className="font-sans text-xs text-[#cbd5e1]">{errorMsg}</p>
            <Button variant="outline" size="sm" onClick={() => setManualReloadCount((c) => c + 1)}>
              COBA LAGI
            </Button>
          </div>
        ) : phase === "unavailable" ? (
          <div className="p-3 bg-[#080c12] border border-[#1c2533] font-sans text-xs text-[#8b9bb4] leading-relaxed">
            Endpoint jurnal keputusan M4 (<code>/api/v1/automation/decisions</code>) belum tersedia pada
            server aktif.
          </div>
        ) : phase === "ready" && summary ? (
          <>
            {actionNotice && (
              <div
                role={actionNotice.tone === "error" ? "alert" : "status"}
                data-testid="memory-action-notice"
                className={`p-2.5 border font-sans text-xs leading-relaxed ${
                  actionNotice.tone === "error"
                    ? "bg-red-950/30 border-red-500/40 text-red-200"
                    : "bg-emerald-950/25 border-emerald-500/40 text-emerald-200"
                }`}
              >
                {actionNotice.text}
              </div>
            )}

            {confirmDeleteOpen && (
              <div
                role="region"
                aria-label="Konfirmasi penghapusan memori keputusan"
                data-testid="memory-delete-confirm"
                className="p-2.5 bg-red-950/25 border border-red-500/45 space-y-2"
              >
                <div className="font-mono text-[11px] font-bold text-red-300 uppercase">
                  KONFIRMASI HAPUS MEMORI KEPUTUSAN
                </div>
                <p className="font-sans text-xs text-[#e6edf3] leading-relaxed">
                  Tindakan ini menghapus seluruh jurnal keputusan &amp; evaluasi terpisah milik akun Anda.
                  Catatan penagihan AI bulan berjalan tetap dipertahankan agar batas anggaran tidak dapat
                  direset.
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={() => void handleConfirmDelete()}
                    disabled={deleting}
                  >
                    {deleting ? "MENGHAPUS…" : "YA, HAPUS MEMORI"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setConfirmDeleteOpen(false)}
                    disabled={deleting}
                  >
                    BATAL
                  </Button>
                </div>
              </div>
            )}

            {/* Transparent Sample Summary Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 font-mono text-[11px] tabular-nums">
              <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">SAMPEL KEPUTUSAN</div>
                <div className="text-sm font-bold text-[#e6edf3] mt-0.5">{summary.total_decisions}</div>
                <div className="text-[10px] text-[#8b9bb4]">
                  HOLD: {summary.hold_count} · OBS: {summary.observed_count}
                </div>
              </div>
              <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">EVALUASI TERPISAH</div>
                <div className="text-sm font-bold text-[#e6edf3] mt-0.5">
                  {summary.evaluated_decisions} / {summary.total_decisions}
                </div>
                <div className="text-[10px] text-[#8b9bb4]">
                  Belum dievaluasi: {summary.missing_evaluations_count}
                </div>
              </div>
              <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">WIN RATE TRADE SAJA</div>
                <div className="text-sm font-bold text-[#e6edf3] mt-0.5">
                  {summary.trade_win_rate_pct !== null ? `${summary.trade_win_rate_pct.toFixed(1)}%` : "—"}
                </div>
                <div className="text-[10px] text-[#8b9bb4]">
                  Trade selesai: {summary.trade_evaluated_count} (min {summary.min_sample_size})
                </div>
              </div>
              <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">NET PNL TRADE (FEE)</div>
                <div
                  className={`text-sm font-bold mt-0.5 ${
                    summary.trade_net_pnl_usd === null
                      ? "text-[#7c8da6]"
                      : summary.trade_net_pnl_usd >= 0
                        ? "text-emerald-400"
                        : "text-red-400"
                  }`}
                >
                  {summary.trade_net_pnl_usd !== null ? formatSignedPnl(summary.trade_net_pnl_usd) : "—"}
                </div>
                <div className="text-[10px] text-[#8b9bb4]">
                  {summary.period_start_utc
                    ? `${summary.period_start_utc.slice(0, 10)} → ${summary.period_end_utc?.slice(0, 10) ?? ""}`
                    : "Periode: —"}
                </div>
              </div>
            </div>

            {/* Explicit Sample Limitations Notice */}
            {summary.limitations.length > 0 && (
              <div
                data-testid="decision-sample-limitations"
                className="p-2.5 bg-amber-950/20 border border-amber-500/35 space-y-1"
              >
                <div className="font-mono text-[10px] font-bold uppercase text-amber-300">
                  KETERBATASAN SAMPEL &amp; INTERPRETASI
                </div>
                <ul className="list-disc pl-4 space-y-0.5 font-sans text-[11px] text-[#cbd5e1]">
                  {summary.limitations.map((lim) => (
                    <li key={lim}>{lim}</li>
                  ))}
                </ul>
              </div>
            )}

            {/* Filter Bar */}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setAppliedSymbol(symbolInput.trim().toUpperCase());
              }}
              className="flex flex-wrap items-end gap-2 font-mono text-[11px]"
            >
              <label className="flex flex-col gap-1">
                <span className="text-[9px] uppercase text-[#7c8da6]">HASIL</span>
                <select
                  aria-label="Filter hasil keputusan"
                  value={outcomeFilter}
                  onChange={(e) => setOutcomeFilter(e.target.value)}
                  className="bg-[#070a0f] border border-[#1d2736] px-2 py-1 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400"
                >
                  {OUTCOME_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-[9px] uppercase text-[#7c8da6]">REZIM</span>
                <select
                  aria-label="Filter rezim pasar"
                  value={regimeFilter}
                  onChange={(e) => setRegimeFilter(e.target.value)}
                  className="bg-[#070a0f] border border-[#1d2736] px-2 py-1 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400"
                >
                  {REGIME_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>

              <label className="flex flex-col gap-1">
                <span className="text-[9px] uppercase text-[#7c8da6]">SIMBOL</span>
                <input
                  type="text"
                  aria-label="Filter simbol keputusan"
                  placeholder="cth. BTC"
                  value={symbolInput}
                  onChange={(e) => setSymbolInput(e.target.value)}
                  className="w-24 bg-[#070a0f] border border-[#1d2736] px-2 py-1 text-[#e6edf3] text-[11px] uppercase focus:outline-none focus:border-amber-400"
                />
              </label>

              <Button type="submit" variant="outline" size="sm">
                TERAPKAN
              </Button>
              {(outcomeFilter !== "ALL" || regimeFilter !== "ALL" || appliedSymbol !== "") && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setOutcomeFilter("ALL");
                    setRegimeFilter("ALL");
                    setSymbolInput("");
                    setAppliedSymbol("");
                  }}
                >
                  RESET
                </Button>
              )}
            </form>

            {/* Decision List */}
            {items.length === 0 ? (
              <div className="p-3 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#8b9bb4]">
                Tidak ada rekaman keputusan untuk kombinasi filter saat ini.
              </div>
            ) : (
              <div className="space-y-2">
                {items.map((dec) => {
                  const isExpanded = expandedId === dec.decision_id;
                  const factorEntries = Object.entries(dec.factors || {});
                  return (
                    <article
                      key={dec.decision_id}
                      data-testid={`decision-row-${dec.decision_id}`}
                      className="bg-[#070a0f] border border-[#18202c]"
                    >
                      <button
                        type="button"
                        aria-expanded={isExpanded}
                        onClick={() =>
                          setExpandedState(isExpanded ? null : { scopeKey, id: dec.decision_id })
                        }
                        className="w-full text-left p-2.5 hover:bg-[#0d131d] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 transition-colors"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                            <StatusBadge tone={outcomeTone(dec.outcome)} label={dec.outcome} />
                            <span className="font-bold text-[#e6edf3]">
                              {dec.signal} {dec.symbol}
                            </span>
                            <span className="text-[#7c8da6]">({dec.timeframe})</span>
                            {dec.regime && <StatusBadge tone="neutral" label={dec.regime} />}
                            <span className="text-[10px] text-[#7c8da6]">
                              {dec.strategy_name} v{dec.strategy_version}
                            </span>
                          </div>
                          <div className="flex items-center gap-2 font-mono text-[10px] text-[#8b9bb4] tabular-nums">
                            <span>{formatUtcTimestamp(dec.candle_close_at)}</span>
                            <span className="text-amber-300">
                              {isExpanded ? "TUTUP DETAIL ▲" : "DETAIL ALASAN ▼"}
                            </span>
                          </div>
                        </div>
                        <p className="mt-1.5 font-sans text-xs text-[#cbd5e1] leading-snug">{dec.reason}</p>
                        <div className="mt-1 flex flex-wrap items-center gap-3 font-mono text-[10px] text-[#7c8da6]">
                          <span>ID: {dec.decision_id}</span>
                          <span>RiskGate: {dec.risk_approved ? "LOLOS" : "DITOLAK / N/A"}</span>
                          <span>Evaluasi: {dec.evaluations.length}</span>
                          {dec.order_position_id !== null && <span>Order #{dec.order_position_id}</span>}
                        </div>
                      </button>

                      {isExpanded && (
                        <div
                          data-testid={`decision-detail-${dec.decision_id}`}
                          className="border-t border-[#18202c] p-3 bg-[#05080d] space-y-3"
                        >
                          {/* Quantitative Factors */}
                          <div className="space-y-1.5">
                            <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-amber-400">
                              FAKTOR TERUKUR (TANPA PROMPT MENTAH / RAHASIA)
                            </div>
                            {factorEntries.length === 0 ? (
                              <div className="font-sans text-xs text-[#7c8da6]">
                                Tidak ada faktor tambahan tercatat pada keputusan ini.
                              </div>
                            ) : (
                              <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 font-mono text-[10px] tabular-nums">
                                {factorEntries.map(([k, v]) => (
                                  <div key={k} className="p-1.5 bg-[#090e16] border border-[#18202c]">
                                    <div className="text-[9px] text-[#7c8da6]">{formatFactorLabel(k)}</div>
                                    <div className="text-[#e6edf3] break-words mt-0.5">
                                      {formatFactorValue(v)}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            )}
                          </div>

                          {/* Separate Evaluations */}
                          <div className="space-y-1.5">
                            <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-amber-400">
                              EVALUASI HASIL TERPISAH (KEPUTUSAN ASLI IMMUTABLE)
                            </div>
                            {dec.evaluations.length === 0 ? (
                              <div className="font-sans text-xs text-[#8b9bb4]">
                                Belum ada evaluasi hasil untuk keputusan ini.
                              </div>
                            ) : (
                              <div className="space-y-1.5">
                                {(() => {
                                  const hasLedgerEval = dec.evaluations.some(
                                    (e) => e.method_version.trim().toLowerCase() === "ledger_v1",
                                  );
                                  const sortedEvals = [...dec.evaluations].sort((a, b) => {
                                    const aLed =
                                      a.method_version.trim().toLowerCase() === "ledger_v1" ? 0 : 1;
                                    const bLed =
                                      b.method_version.trim().toLowerCase() === "ledger_v1" ? 0 : 1;
                                    return aLed - bLed;
                                  });
                                  return sortedEvals.map((ev) => {
                                    const methodMeta = classifyEvaluationMethod(ev.method_version);
                                    const isSecondaryManual =
                                      hasLedgerEval && !methodMeta.isLedger && !methodMeta.isHorizon;
                                    return (
                                      <div
                                        key={ev.evaluation_id}
                                        data-testid={`decision-eval-${ev.evaluation_id}`}
                                        className="p-2 bg-[#090e16] border border-[#18202c] font-mono text-[11px] tabular-nums flex flex-wrap items-center justify-between gap-2"
                                      >
                                        <div className="space-y-0.5">
                                          <div className="flex flex-wrap items-center gap-1.5">
                                            <StatusBadge
                                              tone={methodMeta.tone}
                                              label={methodMeta.badgeLabel}
                                            />
                                            <StatusBadge tone="neutral" label={ev.position_status} />
                                            {isSecondaryManual && (
                                              <StatusBadge
                                                tone="degraded"
                                                label="SEKUNDER · TIDAK DIHITUNG GANDA"
                                              />
                                            )}
                                            <span className="text-[#e6edf3]">Horizon {ev.horizon}</span>
                                          </div>
                                          {ev.notes && (
                                            <div className="font-sans text-[11px] text-[#9fb0c7]">
                                              {ev.notes}
                                            </div>
                                          )}
                                          {(ev.funding_usd !== null || ev.fees_usd !== null) && (
                                            <div className="flex flex-wrap items-center gap-3 text-[10px] text-[#8b9bb4]">
                                              {ev.funding_usd !== null && (
                                                <span
                                                  className={
                                                    ev.funding_usd > 0
                                                      ? "text-emerald-400"
                                                      : ev.funding_usd < 0
                                                        ? "text-red-400"
                                                        : "text-[#8b9bb4]"
                                                  }
                                                >
                                                  Funding: {formatSignedFunding(ev.funding_usd)}
                                                </span>
                                              )}
                                              {ev.fees_usd !== null && (
                                                <span>Biaya: {fmtUsd(ev.fees_usd, 4)}</span>
                                              )}
                                            </div>
                                          )}
                                        </div>
                                        <div className="text-right space-y-0.5">
                                          <div
                                            className={
                                              ev.pnl_after_fees_usd === null
                                                ? "text-[#7c8da6]"
                                                : ev.pnl_after_fees_usd >= 0
                                                  ? "text-emerald-400 font-bold"
                                                  : "text-red-400 font-bold"
                                            }
                                          >
                                            PnL:{" "}
                                            {ev.pnl_after_fees_usd !== null
                                              ? formatSignedPnl(ev.pnl_after_fees_usd)
                                              : "—"}
                                          </div>
                                          <div className="text-[10px] text-[#7c8da6]">
                                            Dievaluasi: {formatUtcTimestamp(ev.evaluated_at)}
                                          </div>
                                        </div>
                                      </div>
                                    );
                                  });
                                })()}
                              </div>
                            )}
                          </div>

                          {/* Linked AI Usage Record */}
                          {dec.ai_usage && (
                            <div className="space-y-1">
                              <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-amber-400">
                                PEMAKAIAN AI TERKAIT
                              </div>
                              <div className="p-2 bg-[#090e16] border border-[#18202c] font-mono text-[10px] text-[#cbd5e1] flex flex-wrap items-center justify-between gap-2 tabular-nums">
                                <span>
                                  {dec.ai_usage.provider}/{dec.ai_usage.model} · tarif{" "}
                                  {dec.ai_usage.tariff_version}
                                </span>
                                <span>
                                  Token: {dec.ai_usage.input_tokens} in / {dec.ai_usage.output_tokens} out ·
                                  Biaya efektif:{" "}
                                  {formatCurrencyAmount(dec.ai_usage.effective_cost, dec.ai_usage.currency)} (
                                  {dec.ai_usage.status})
                                </span>
                              </div>
                            </div>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}

            {nextCursor && (
              <div className="pt-1">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleLoadMore()}
                  disabled={loadingMore}
                >
                  {loadingMore ? "MEMUAT…" : "MUAT LEBIH BANYAK KEPUTUSAN"}
                </Button>
              </div>
            )}
          </>
        ) : null}
      </div>
    </section>
  );
}
