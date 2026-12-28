"use client";

import { useEffect, useRef, useState } from "react";
import {
  apiArenaRegimeStudy,
  apiErrorDetail,
  apiErrorStatus,
  type RegimeStudyResponse,
  type RegimeStudyWindow,
} from "@/lib/api";
import { fmtUsd } from "@/lib/formatters";
import { formatUtcTimestamp } from "@/lib/mission-control";
import { StatusBadge } from "@/components/mission-control/status-badge";
import { Button } from "@/components/ui/button";

interface RegimeStudyPanelProps {
  runId: string;
  runIncomplete: boolean;
  hasReplayDataset: boolean;
  sessionGeneration: number;
  onUnauthorized: () => void;
  onFocusLauncher: () => void;
}

type StudyWindowTab = "out_of_sample" | "in_sample";

interface ScopedStudyState {
  runId: string;
  sessionGeneration: number;
  data: RegimeStudyResponse;
}

interface ScopedStudyError {
  runId: string;
  sessionGeneration: number;
  statusCode?: number;
  title: string;
  detail: string;
  offerNewRun?: boolean;
}

const REGIME_CATEGORIES: readonly {
  key: string;
  label: string;
  description: string;
}[] = [
  {
    key: "normal",
    label: "normal",
    description: "Kondisi normal — tidak ada penolakan tambahan dari kebijakan M6.",
  },
  {
    key: "thin_volume",
    label: "thin_volume",
    description: "Volume × harga tutup < 25% median 24 jam sebelumnya (proksi aktivitas tipis).",
  },
  {
    key: "volatility_spike",
    label: "volatility_spike",
    description: "True range relatif ≥ 3× median 24 jam sebelumnya (lonjakan volatilitas).",
  },
  {
    key: "thin_and_spike",
    label: "thin_and_spike",
    description: "Aktivitas tipis dan lonjakan volatilitas terjadi bersamaan (dihitung sekali).",
  },
  {
    key: "insufficient_history",
    label: "insufficient_history",
    description: "Riwayat 26 candle tertutup tidak cukup atau median nol — entry dilewati.",
  },
];

const REASON_LABELS: Record<string, string> = {
  thin_volume: "Aktivitas volume tipis (< 25% median 24j)",
  volatility_spike: "Lonjakan volatilitas (true range ≥ 3× median 24j)",
  thin_and_spike: "Volume tipis + lonjakan volatilitas bersamaan",
  insufficient_history: "Riwayat candle tidak mencukupi / median nol",
  normal: "Normal",
};

function fmtSignedPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const normalized = Object.is(v, -0) || Math.abs(v) < 1e-9 ? 0 : v;
  return `${normalized >= 0 ? "+" : ""}${normalized.toFixed(2)}%`;
}

function fmtSignedPp(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const normalized = Object.is(v, -0) || Math.abs(v) < 1e-9 ? 0 : v;
  return `${normalized >= 0 ? "+" : ""}${normalized.toFixed(2)} pp`;
}

function fmtSignedUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const normalized = Object.is(v, -0) || Math.abs(v) < 1e-9 ? 0 : v;
  const prefix = normalized > 0 ? "+" : normalized < 0 ? "-" : "";
  return `${prefix}${fmtUsd(Math.abs(normalized), 2)}`;
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

export function RegimeStudyPanel({
  runId,
  runIncomplete,
  hasReplayDataset,
  sessionGeneration,
  onUnauthorized,
  onFocusLauncher,
}: RegimeStudyPanelProps) {
  const [studyRecord, setStudyRecord] = useState<ScopedStudyState | null>(null);
  const [errorRecord, setErrorRecord] = useState<ScopedStudyError | null>(null);
  const [loadingRunKey, setLoadingRunKey] = useState<string | null>(null);
  const [tabState, setTabState] = useState<{ runId: string; tab: StudyWindowTab }>({
    runId,
    tab: "out_of_sample",
  });

  const requestSeqRef = useRef(0);
  const inFlightControllerRef = useRef<AbortController | null>(null);
  const activeTargetRef = useRef<{ runId: string; sessionGeneration: number }>({
    runId,
    sessionGeneration,
  });

  useEffect(() => {
    activeTargetRef.current = { runId, sessionGeneration };
    // Abort any stale in-flight study request when the selected run or session changes.
    if (inFlightControllerRef.current) {
      inFlightControllerRef.current.abort();
      inFlightControllerRef.current = null;
    }
  }, [runId, sessionGeneration]);

  useEffect(() => {
    return () => {
      if (inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
        inFlightControllerRef.current = null;
      }
    };
  }, []);

  const currentKey = `${sessionGeneration}:${runId}`;
  const loading = loadingRunKey === currentKey;
  const study =
    studyRecord !== null && studyRecord.runId === runId && studyRecord.sessionGeneration === sessionGeneration
      ? studyRecord.data
      : null;
  const error =
    errorRecord !== null && errorRecord.runId === runId && errorRecord.sessionGeneration === sessionGeneration
      ? errorRecord
      : null;
  const activeTab: StudyWindowTab = tabState.runId === runId ? tabState.tab : "out_of_sample";

  const handleRunStudy = async () => {
    if (loading) return;
    if (typeof navigator !== "undefined" && !navigator.onLine) {
      setErrorRecord({
        runId,
        sessionGeneration,
        title: "PERANGKAT OFFLINE",
        detail: "Koneksi jaringan terputus. Studi rezim M6 tidak dapat dijalankan saat offline.",
      });
      return;
    }

    if (inFlightControllerRef.current) {
      inFlightControllerRef.current.abort();
    }
    const controller = new AbortController();
    inFlightControllerRef.current = controller;
    const seq = ++requestSeqRef.current;
    const targetRunId = runId;
    const targetSessionGen = sessionGeneration;

    setLoadingRunKey(currentKey);
    setErrorRecord(null);

    try {
      const response = await apiArenaRegimeStudy(targetRunId, { signal: controller.signal });
      // Ignore stale responses if the user switched runs, logged out, or started a newer request.
      if (
        seq !== requestSeqRef.current ||
        activeTargetRef.current.runId !== targetRunId ||
        activeTargetRef.current.sessionGeneration !== targetSessionGen
      ) {
        return;
      }
      setStudyRecord({
        runId: targetRunId,
        sessionGeneration: targetSessionGen,
        data: response,
      });
      setTabState({ runId: targetRunId, tab: "out_of_sample" });
    } catch (err) {
      if (isAbortError(err)) return;
      if (
        seq !== requestSeqRef.current ||
        activeTargetRef.current.runId !== targetRunId ||
        activeTargetRef.current.sessionGeneration !== targetSessionGen
      ) {
        return;
      }
      const code = apiErrorStatus(err);
      if (code === 401) {
        setStudyRecord(null);
        setErrorRecord(null);
        onUnauthorized();
        return;
      }
      const detail = apiErrorDetail(err);
      if (code === 403) {
        setErrorRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          statusCode: 403,
          title: "HTTP 403 · AKSES / CSRF DITOLAK",
          detail: detail || "Periksa sesi aktif atau muat ulang halaman untuk memperbarui token CSRF.",
        });
      } else if (code === 404) {
        setErrorRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          statusCode: 404,
          title: "HTTP 404 · RUN TIDAK DITEMUKAN",
          detail: detail || "Run Arena tidak ditemukan pada akun aktif.",
        });
      } else if (code === 409) {
        setErrorRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          statusCode: 409,
          title: "HTTP 409 · RUN TIDAK KONSISTEN / TIDAK LENGKAP",
          detail:
            detail ||
            "Studi tidak dapat diulang dengan input yang konsisten (dataset tidak tersimpan, berlubang, atau asumsi tidak cocok). Buat run baru yang lengkap.",
          offerNewRun: true,
        });
      } else if (code === 429) {
        setErrorRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          statusCode: 429,
          title: "HTTP 429 · BATAS PERMINTAAN TERCAPAI",
          detail:
            detail || "Batas 3 studi rezim per menit per akun tercapai. Tunggu sebentar lalu coba lagi.",
        });
      } else {
        setErrorRecord({
          runId: targetRunId,
          sessionGeneration: targetSessionGen,
          statusCode: code,
          title: code ? `HTTP ${code} · STUDI GAGAL` : "GANGGUAN JARINGAN",
          detail: detail || "Tidak dapat menghubungi endpoint studi rezim M6. Periksa koneksi dan coba lagi.",
        });
      }
    } finally {
      if (inFlightControllerRef.current === controller) {
        inFlightControllerRef.current = null;
      }
      setLoadingRunKey((prev) => (prev === `${targetSessionGen}:${targetRunId}` ? null : prev));
    }
  };

  const activeWindow: RegimeStudyWindow | null = study
    ? activeTab === "out_of_sample"
      ? study.out_of_sample
      : study.in_sample
    : null;

  const totalVetoes = activeWindow
    ? Object.values(activeWindow.veto_counts || {}).reduce((acc, n) => acc + (Number(n) || 0), 0)
    : 0;
  const totalMarketObs = activeWindow
    ? Object.values(activeWindow.market_counts || {}).reduce((acc, n) => acc + (Number(n) || 0), 0)
    : 0;

  return (
    <section
      aria-labelledby="regime-study-heading"
      data-testid="panel-regime-study"
      className="terminal-panel border-cyan-500/40"
    >
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2
            id="regime-study-heading"
            className="text-[11px] font-bold tracking-wider uppercase text-cyan-300"
          >
            STUDI REZIM PASAR M6 (EKSPERIMEN · FIX-11)
          </h2>
          <StatusBadge tone="paper" label="EKSPERIMEN · PAPER ONLY" />
          <StatusBadge tone="neutral" label="TANPA PROMOSI KE WORKER" />
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void handleRunStudy()}
          disabled={loading}
          data-testid="btn-run-regime-study"
        >
          {loading ? "MENJALANKAN STUDI M6…" : study ? "JALANKAN ULANG STUDI M6" : "JALANKAN STUDI REZIM M6"}
        </Button>
      </div>

      <div className="p-3 space-y-3">
        {/* Experimental framing & run prerequisites */}
        <div className="p-2.5 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#9fb0c7] leading-relaxed space-y-1">
          <p>
            Eksperimen terisolasi untuk mengukur dampak menunda entry saat aktivitas tipis (
            <code className="font-mono text-[11px] text-cyan-300">thin_volume</code>) atau lonjakan
            volatilitas (<code className="font-mono text-[11px] text-cyan-300">volatility_spike</code>)
            menggunakan kebijakan <strong className="font-mono text-[#e6edf3]">volume_range_v1</strong>{" "}
            dibanding pembanding <strong className="font-mono text-[#e6edf3]">regime_filtered</strong> pada
            dataset beku run <strong className="font-mono text-amber-300">{runId}</strong>.
          </p>
          <p className="text-[11px] text-[#8b9bb4]">
            Studi hanya berjalan setelah Anda menekan tombol di atas (tanpa polling), tidak membuat run baru,
            tidak memodifikasi portofolio, dan{" "}
            <strong className="text-[#cbd5e1]">tidak pernah mempromosikan strategi ke worker</strong>.
          </p>
        </div>

        {(runIncomplete || !hasReplayDataset) && (
          <div
            role="status"
            data-testid="regime-study-run-warning"
            className="p-2.5 bg-amber-950/25 border border-amber-500/45 flex flex-wrap items-center justify-between gap-2"
          >
            <p className="font-sans text-xs text-amber-200 leading-relaxed">
              {!hasReplayDataset
                ? "Run terpilih tidak menyimpan dataset beku — server dapat menolak studi M6 dengan HTTP 409."
                : "Run terpilih ditandai TIDAK LENGKAP (ada celah data) — studi M6 memerlukan seri candle & funding yang utuh."}
            </p>
            <Button variant="outline" size="sm" onClick={onFocusLauncher}>
              BUAT RUN BARU
            </Button>
          </div>
        )}

        {error && (
          <div
            role="alert"
            data-testid="regime-study-error"
            className="p-3 bg-red-950/30 border border-red-500/45 space-y-2"
          >
            <div className="font-mono text-[11px] font-bold uppercase text-red-300">{error.title}</div>
            <p className="font-sans text-xs text-[#e6edf3] leading-relaxed">{error.detail}</p>
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={() => void handleRunStudy()} disabled={loading}>
                COBA LAGI
              </Button>
              {error.offerNewRun && (
                <Button variant="default" size="sm" onClick={onFocusLauncher}>
                  BUAT RUN BARU YANG LENGKAP
                </Button>
              )}
            </div>
          </div>
        )}

        {loading && !study && (
          <div
            role="status"
            data-testid="regime-study-loading"
            className="p-4 bg-[#070a0f] border border-[#18202c] font-mono text-xs text-cyan-300 animate-pulse motion-reduce:animate-none"
          >
            Menjalankan simulasi pembanding (regime_filtered) vs kandidat (volume_range_v1) pada dataset beku…
          </div>
        )}

        {study && activeWindow && (
          <div className="space-y-3" data-testid="regime-study-results">
            {/* Policy metadata + Window tabs (starts on out_of_sample) */}
            <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-[#18202c]">
              <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-[#9fb0c7]">
                <span className="px-2 py-0.5 bg-[#070a0f] border border-[#1d2736] text-cyan-300">
                  KEBIJAKAN: {study.policy.version}
                </span>
                <span>Referensi {study.policy.reference_hours}j</span>
                <span>Min turnover {(study.policy.min_turnover_ratio * 100).toFixed(0)}%</span>
                <span>Max TR {study.policy.max_true_range_ratio.toFixed(1)}×</span>
                <span>Simbol: {study.symbols.join("/")}</span>
              </div>

              <div
                role="tablist"
                aria-label="Periode evaluasi studi rezim M6"
                className="flex items-center gap-1 font-mono text-[10px]"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "out_of_sample"}
                  onClick={() => setTabState({ runId, tab: "out_of_sample" })}
                  className={`px-2.5 py-1 border focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                    activeTab === "out_of_sample"
                      ? "border-cyan-400 bg-cyan-950/40 text-cyan-200 font-bold"
                      : "border-[#1d2736] bg-[#070a0f] text-[#8b9bb4] hover:text-[#e6edf3]"
                  }`}
                >
                  OUT-OF-SAMPLE (UTAMA)
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "in_sample"}
                  onClick={() => setTabState({ runId, tab: "in_sample" })}
                  className={`px-2.5 py-1 border focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400 ${
                    activeTab === "in_sample"
                      ? "border-amber-400 bg-amber-950/40 text-amber-200 font-bold"
                      : "border-[#1d2736] bg-[#070a0f] text-[#8b9bb4] hover:text-[#e6edf3]"
                  }`}
                >
                  IN-SAMPLE (TERPISAH)
                </button>
              </div>
            </div>

            {/* Period UTC & Sample Warning */}
            <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-[#9fb0c7] tabular-nums">
              <span data-testid="regime-study-period">
                Periode UTC ({activeTab === "out_of_sample" ? "Out-of-Sample" : "In-Sample"}):{" "}
                <strong className="text-[#e6edf3]">
                  {formatUtcTimestamp(activeWindow.baseline.start_utc)} →{" "}
                  {formatUtcTimestamp(activeWindow.baseline.end_utc)}
                </strong>{" "}
                ({activeWindow.baseline.bars_evaluated} candle 1h)
              </span>
              <span>Pembanding: {study.baseline_profile}</span>
            </div>

            {activeWindow.low_sample_size && (
              <div
                role="status"
                data-testid="regime-study-low-sample"
                className="p-2.5 bg-amber-950/25 border border-amber-500/45 font-sans text-xs text-amber-200 leading-relaxed"
              >
                <strong className="font-mono text-[11px] uppercase text-amber-300">
                  SAMPEL KECIL (&lt; 20 TRANSAKSI):
                </strong>{" "}
                Baseline mencatat {activeWindow.baseline.total_trades} transaksi dan kandidat mencatat{" "}
                {activeWindow.candidate.total_trades} transaksi pada jendela ini. Hasil belum cukup secara
                statistik dan jumlah lebih besar pun belum membuktikan keunggulan strategi.
              </div>
            )}

            {/* Delta KPI Cards in percentage points (pp) */}
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono text-[11px] tabular-nums">
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">DELTA RETURN NETO (KANDIDAT − BASELINE)</div>
                <div
                  data-testid="regime-study-delta-return"
                  className={`text-sm font-bold mt-0.5 ${
                    activeWindow.delta_return_pp > 0
                      ? "text-emerald-400"
                      : activeWindow.delta_return_pp < 0
                        ? "text-red-400"
                        : "text-[#e6edf3]"
                  }`}
                >
                  {fmtSignedPp(activeWindow.delta_return_pp)}
                </div>
                <div className="text-[10px] text-[#8b9bb4]">Dalam poin persentase (pp)</div>
              </div>

              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">DELTA MAX DRAWDOWN (KANDIDAT − BASELINE)</div>
                <div
                  data-testid="regime-study-delta-drawdown"
                  className={`text-sm font-bold mt-0.5 ${
                    activeWindow.delta_drawdown_pp < 0
                      ? "text-emerald-400"
                      : activeWindow.delta_drawdown_pp > 0
                        ? "text-red-400"
                        : "text-[#e6edf3]"
                  }`}
                >
                  {fmtSignedPp(activeWindow.delta_drawdown_pp)}
                </div>
                <div className="text-[10px] text-[#8b9bb4]">
                  Positif = penurunan lebih dalam; negatif = drawdown lebih kecil
                </div>
              </div>

              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">ENTRY DIBATALKAN (VETO KEBIJAKAN)</div>
                <div data-testid="regime-study-veto-total" className="text-sm font-bold text-cyan-300 mt-0.5">
                  {totalVetoes} veto
                </div>
                <div className="text-[10px] text-[#8b9bb4]">
                  Dari {totalMarketObs} observasi pasar (simbol × jam)
                </div>
              </div>
            </div>

            {/* Baseline vs Candidate Comparison Table */}
            <div className="overflow-x-auto">
              <table
                data-testid="regime-study-comparison-table"
                className="w-full min-w-[680px] font-mono text-[11px] tabular-nums border-collapse"
              >
                <thead>
                  <tr className="border-b border-[#1d2736] text-[10px] text-[#7c8da6] text-left">
                    <th className="py-1.5 pr-3">VARIAN</th>
                    <th className="py-1.5 pr-3">RETURN NETO</th>
                    <th className="py-1.5 pr-3">MAX DRAWDOWN</th>
                    <th className="py-1.5 pr-3">TRANSAKSI (W/L)</th>
                    <th className="py-1.5 pr-3">BIAYA (FEES)</th>
                    <th className="py-1.5 pr-3">FUNDING</th>
                    <th className="py-1.5">BUY &amp; HOLD</th>
                  </tr>
                </thead>
                <tbody>
                  {[
                    { label: `Baseline (${study.baseline_profile})`, m: activeWindow.baseline },
                    { label: `Kandidat (${study.policy.version})`, m: activeWindow.candidate },
                  ].map((row) => (
                    <tr key={row.label} className="border-b border-[#141c28]">
                      <td className="py-2 pr-3 font-bold text-[#e6edf3]">{row.label}</td>
                      <td
                        className={`py-2 pr-3 font-bold ${
                          row.m.net_return_pct >= 0 ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        {fmtSignedPct(row.m.net_return_pct)}
                      </td>
                      <td className="py-2 pr-3 text-amber-300">{row.m.max_drawdown_pct.toFixed(2)}%</td>
                      <td className="py-2 pr-3 text-[#e6edf3]">
                        {row.m.total_trades} ({row.m.wins}W/{row.m.losses}L)
                      </td>
                      <td className="py-2 pr-3 text-[#cbd5e1]">{fmtUsd(row.m.total_fees_usd, 2)}</td>
                      <td
                        className={`py-2 pr-3 ${
                          row.m.total_funding_usd > 0
                            ? "text-emerald-400"
                            : row.m.total_funding_usd < 0
                              ? "text-red-400"
                              : "text-[#8b9bb4]"
                        }`}
                      >
                        {fmtSignedUsd(row.m.total_funding_usd)}
                      </td>
                      <td className="py-2 text-[#8b9bb4]">{fmtSignedPct(row.m.buy_and_hold_return_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Separate market_counts vs veto_counts breakdown */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              <div
                data-testid="regime-study-counts-panel"
                className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2"
              >
                <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-amber-400">
                  DISTRIBUSI KONDISI PASAR VS VETO ENTRY (TERPISAH)
                </div>
                <p className="font-sans text-[11px] text-[#8b9bb4] leading-snug">
                  <strong className="font-mono text-[#cbd5e1]">market_counts</strong> menghitung seluruh
                  pasangan simbol × jam; <strong className="font-mono text-cyan-300">veto_counts</strong>{" "}
                  khusus menghitung entry yang dibatalkan kebijakan. Kategori yang tidak muncul bernilai 0.
                </p>
                <div className="overflow-x-auto">
                  <table className="w-full font-mono text-[10px] tabular-nums border-collapse">
                    <thead>
                      <tr className="border-b border-[#1d2736] text-[#7c8da6] text-left">
                        <th className="py-1 pr-2">KATEGORI</th>
                        <th className="py-1 pr-2 text-right">MARKET COUNTS</th>
                        <th className="py-1 text-right">VETO COUNTS</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(() => {
                        const knownKeys = new Set(REGIME_CATEGORIES.map((c) => c.key));
                        const extraKeys = Array.from(
                          new Set([
                            ...Object.keys(activeWindow.market_counts || {}),
                            ...Object.keys(activeWindow.veto_counts || {}),
                          ]),
                        ).filter((k) => !knownKeys.has(k));
                        const rows = [
                          ...REGIME_CATEGORIES,
                          ...extraKeys.map((k) => ({
                            key: k,
                            label: k,
                            description: REASON_LABELS[k] || `Kategori kondisi pasar: ${k}`,
                          })),
                        ];
                        return rows.map((cat) => {
                          const mCount = activeWindow.market_counts[cat.key] ?? 0;
                          const vCount = activeWindow.veto_counts[cat.key] ?? 0;
                          return (
                            <tr key={cat.key} className="border-b border-[#141c28]" title={cat.description}>
                              <td className="py-1.5 pr-2 text-[#e6edf3]">{cat.label}</td>
                              <td className="py-1.5 pr-2 text-right text-[#cbd5e1]">{mCount}</td>
                              <td
                                className={`py-1.5 text-right font-bold ${
                                  vCount > 0 ? "text-cyan-300" : "text-[#697991]"
                                }`}
                              >
                                {vCount}
                              </td>
                            </tr>
                          );
                        });
                      })()}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* blocked_entries list */}
              <div
                data-testid="regime-study-blocked-entries"
                className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2"
              >
                <div className="flex items-center justify-between gap-2 font-mono text-[10px]">
                  <span className="font-bold uppercase tracking-wider text-amber-400">
                    DAFTAR ENTRY DIBATALKAN (BLOCKED ENTRIES)
                  </span>
                  <span className="text-[#8b9bb4]">{activeWindow.blocked_entries.length} item</span>
                </div>

                {activeWindow.blocked_entries.length === 0 ? (
                  <p
                    data-testid="regime-study-no-vetoes"
                    className="p-2.5 bg-[#0a0f17] border border-[#1a2433] font-sans text-xs text-[#8b9bb4] leading-relaxed"
                  >
                    Tidak ada entry yang dibatalkan kebijakan{" "}
                    <code className="font-mono text-[11px] text-cyan-300">{study.policy.version}</code> pada
                    periode {activeTab === "out_of_sample" ? "out-of-sample" : "in-sample"} ini.
                  </p>
                ) : (
                  <div className="space-y-1.5 max-h-56 overflow-y-auto pr-0.5">
                    {activeWindow.blocked_entries.map((entry, idx) => (
                      <div
                        key={`${entry.symbol}-${entry.bar_close_utc}-${entry.side}-${idx}`}
                        data-testid="regime-study-blocked-row"
                        className="p-2 bg-[#0a0f17] border border-[#1a2433] font-mono text-[10px] space-y-0.5"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-bold text-amber-300">{entry.symbol}</span>
                            <StatusBadge
                              tone={entry.side.toUpperCase() === "LONG" ? "healthy" : "error"}
                              label={entry.side.toUpperCase()}
                            />
                            <StatusBadge tone="neutral" label={entry.regime_1h.toUpperCase()} />
                          </div>
                          <span className="text-[#9fb0c7] tabular-nums">
                            {formatUtcTimestamp(entry.bar_close_utc)}
                          </span>
                        </div>
                        <div className="font-sans text-[11px] text-cyan-200">
                          {REASON_LABELS[entry.reason] || entry.reason}{" "}
                          <span className="font-mono text-[10px] text-[#7c8da6]">({entry.reason})</span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
