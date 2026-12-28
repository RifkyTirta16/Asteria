"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  apiArenaCompareRuns,
  apiArenaCreateRun,
  apiArenaDeleteRun,
  apiArenaGetRun,
  apiArenaListRuns,
  apiArenaVerifyReplay,
  apiErrorDetail,
  apiErrorStatus,
  type ArenaComparabilityReport,
  type ArenaProfile,
  type ArenaReplayVerification,
  type ArenaRunResult,
  type ArenaRunSummary,
  type ArenaWindowMetrics,
} from "@/lib/api";
import { fmtUsd } from "@/lib/formatters";
import { formatUtcTimestamp } from "@/lib/mission-control";
import { StatusBadge } from "@/components/mission-control/status-badge";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { ArenaEquityChart } from "./arena-equity-chart";
import { InteractiveReplayPanel } from "./interactive-replay-panel";
import { RegimeStudyPanel } from "./regime-study-panel";

const ALL_PROFILES: readonly { id: ArenaProfile; label: string }[] = [
  { id: "baseline_legacy", label: "baseline_legacy (Acuan)" },
  { id: "regime_filtered", label: "regime_filtered" },
  { id: "range_mean_reversion", label: "range_mean_reversion" },
  { id: "structural_trend_v2", label: "structural_trend_v2" },
];

type WindowTab = "out_of_sample" | "overall" | "in_sample";

function fmtSignedPct(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return `${v >= 0 ? "+" : ""}${v.toFixed(2)}%`;
}

function fmtSignedUsd(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const prefix = v > 0 ? "+" : v < 0 ? "-" : "";
  return `${prefix}${fmtUsd(Math.abs(v), 2)}`;
}

export function ArenaView() {
  const [authState, setAuthState] = useState<"loading" | "authenticated" | "unauthenticated">("loading");
  const [sessionGeneration, setSessionGeneration] = useState(0);
  const [runs, setRuns] = useState<ArenaRunSummary[]>([]);
  const [activeRun, setActiveRun] = useState<ArenaRunResult | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const launcherRef = useRef<HTMLElement | null>(null);

  // Runner form state
  const [symbol, setSymbol] = useState<string>("BTC");
  const [days, setDays] = useState<7 | 14 | 30>(7);
  const [slippageBps, setSlippageBps] = useState<string>("5");
  const [takerFeeBps, setTakerFeeBps] = useState<string>("5");
  const [selectedProfiles, setSelectedProfiles] = useState<ArenaProfile[]>([
    "baseline_legacy",
    "regime_filtered",
  ]);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);

  // Inspection & verification state
  const [windowTab, setWindowTab] = useState<WindowTab>("out_of_sample");
  const [decisionProfileFilter, setDecisionProfileFilter] = useState<string>("ALL");
  const [decisionOnlyOpened, setDecisionOnlyOpened] = useState<boolean>(false);
  const [verifyingReplay, setVerifyingReplay] = useState(false);
  const [replayResult, setReplayResult] = useState<ArenaReplayVerification | null>(null);
  const [replayError, setReplayError] = useState<string | null>(null);

  // Run-to-run comparability validator state
  const [compareA, setCompareA] = useState<string>("");
  const [compareB, setCompareB] = useState<string>("");
  const [comparing, setComparing] = useState(false);
  const [comparability, setComparability] = useState<ArenaComparabilityReport | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  const loadRunsList = useCallback(async () => {
    try {
      const list = await apiArenaListRuns(20);
      setRuns(list.items);
      setAuthState("authenticated");
      setLoadError(null);
      if (list.items.length > 0) {
        setCompareA((prev) => prev || list.items[0].run_id);
        if (list.items.length > 1) {
          setCompareB((prev) => prev || list.items[1].run_id);
        }
      }
      return list.items;
    } catch (err) {
      const code = apiErrorStatus(err);
      if (code === 401) {
        setAuthState("unauthenticated");
        setRuns([]);
        setActiveRun(null);
        setLoadError(null);
        return [];
      }
      setLoadError(apiErrorDetail(err) || "Gagal memuat riwayat Strategy Arena.");
      setAuthState("authenticated");
      return [];
    }
  }, []);

  const clearSessionArenaData = useCallback(() => {
    setSessionGeneration((g) => g + 1);
    setAuthState("unauthenticated");
    setRuns([]);
    setActiveRun(null);
    setReplayResult(null);
    setReplayError(null);
    setComparability(null);
    setCompareError(null);
    setLoadError(null);
  }, []);

  useEffect(() => {
    window.addEventListener("asteria-session-expired", clearSessionArenaData);
    return () => window.removeEventListener("asteria-session-expired", clearSessionArenaData);
  }, [clearSessionArenaData]);

  useEffect(() => {
    let cancelled = false;
    void apiArenaListRuns(20)
      .then((list) => {
        if (cancelled) return;
        setRuns(list.items);
        setAuthState("authenticated");
        setLoadError(null);
        if (list.items.length > 0) {
          setCompareA(list.items[0].run_id);
          if (list.items.length > 1) setCompareB(list.items[1].run_id);
          void apiArenaGetRun(list.items[0].run_id)
            .then((full) => {
              if (!cancelled) setActiveRun(full);
            })
            .catch(() => {
              // ignore initial detail preload failure
            });
        }
      })
      .catch((err) => {
        if (cancelled) return;
        const code = apiErrorStatus(err);
        if (code === 401) {
          setAuthState("unauthenticated");
          setRuns([]);
          setActiveRun(null);
        } else {
          setLoadError(apiErrorDetail(err) || "Gagal memuat Strategy Arena.");
          setAuthState("authenticated");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const toggleProfile = (profile: ArenaProfile) => {
    setSelectedProfiles((prev) =>
      prev.includes(profile) ? prev.filter((p) => p !== profile) : [...prev, profile],
    );
  };

  const handleRunArena = async () => {
    if (creating || selectedProfiles.length < 2) return;
    setCreating(true);
    setCreateError(null);
    setReplayResult(null);
    setReplayError(null);
    try {
      const slip = Number(slippageBps);
      const fee = Number(takerFeeBps);
      const result = await apiArenaCreateRun({
        symbols: [symbol],
        profiles: selectedProfiles,
        days,
        slippage_bps: Number.isFinite(slip) && slip >= 0 ? slip : 5,
        taker_fee_bps: Number.isFinite(fee) && fee >= 0 ? fee : 5,
      });
      setActiveRun(result);
      setDecisionProfileFilter("ALL");
      await loadRunsList();
    } catch (err) {
      const code = apiErrorStatus(err);
      if (code === 401) {
        setAuthState("unauthenticated");
        setRuns([]);
        setActiveRun(null);
        return;
      }
      setCreateError(apiErrorDetail(err) || "Gagal menjalankan simulasi Strategy Arena.");
    } finally {
      setCreating(false);
    }
  };

  const handleOpenRun = async (runId: string) => {
    setReplayResult(null);
    setReplayError(null);
    try {
      const detail = await apiArenaGetRun(runId);
      setActiveRun(detail);
      setDecisionProfileFilter("ALL");
    } catch (err) {
      if (apiErrorStatus(err) === 401) {
        clearSessionArenaData();
        return;
      }
      setLoadError(apiErrorDetail(err) || "Gagal memuat detail run Arena.");
    }
  };

  const handleDeleteRun = async (runId: string) => {
    try {
      await apiArenaDeleteRun(runId);
      if (activeRun?.manifest.run_id === runId) {
        setActiveRun(null);
        setReplayResult(null);
      }
      await loadRunsList();
    } catch (err) {
      setLoadError(apiErrorDetail(err) || "Gagal menghapus run Arena.");
    }
  };

  const handleVerifyReplay = async () => {
    if (!activeRun || verifyingReplay) return;
    setVerifyingReplay(true);
    setReplayError(null);
    try {
      const verification = await apiArenaVerifyReplay(activeRun.manifest.run_id);
      setReplayResult(verification);
    } catch (err) {
      setReplayError(apiErrorDetail(err) || "Verifikasi replay gagal.");
    } finally {
      setVerifyingReplay(false);
    }
  };

  const handleValidateComparability = async () => {
    if (!compareA || !compareB || comparing) return;
    setComparing(true);
    setCompareError(null);
    try {
      const report = await apiArenaCompareRuns(compareA, compareB);
      setComparability(report);
    } catch (err) {
      setCompareError(apiErrorDetail(err) || "Gagal memeriksa kesetaraan asumsi run.");
    } finally {
      setComparing(false);
    }
  };

  const activeDecisions = activeRun
    ? activeRun.participants
        .filter((p) => decisionProfileFilter === "ALL" || p.profile === decisionProfileFilter)
        .flatMap((p) => p.decisions.map((d) => ({ profile: p.profile, ...d })))
        .filter((d) => !decisionOnlyOpened || d.opened_order_key !== null)
        .slice(-60)
        .reverse()
    : [];

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Command Header */}
        <section
          aria-labelledby="arena-title"
          className="terminal-panel px-3 py-2.5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-2.5"
        >
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1
                id="arena-title"
                className="font-mono text-xs sm:text-sm font-bold tracking-widest uppercase text-amber-400"
              >
                STRATEGY ARENA · FROZEN-MANIFEST BENCHMARK (M5)
              </h1>
              <StatusBadge tone="paper" label="PAPER ONLY · TERISOLASI" />
              <StatusBadge tone="neutral" label="TIDAK ADA PROMOSI OTOMATIS" />
            </div>
            <p className="font-sans text-xs text-[#9fb0c7] leading-snug">
              Bandingkan beberapa profil strategi pada urutan candle tertutup, biaya, slippage, dan funding
              yang identik. Saldo simulasi setiap peserta terpisah total dari portofolio utama dan worker.
            </p>
          </div>
          <div className="flex items-center gap-2 font-mono text-[11px] shrink-0">
            <Link
              href="/research"
              className="px-2.5 py-1 border border-[#1d2736] bg-[#070a0f] text-[#9fb0c7] hover:text-amber-300"
            >
              LAPORAN 202H
            </Link>
            <Link
              href="/mission-control"
              className="px-2.5 py-1 border border-[#1d2736] bg-[#070a0f] text-[#9fb0c7] hover:text-amber-300"
            >
              MISSION CONTROL
            </Link>
          </div>
        </section>

        {authState === "loading" ? (
          <div className="terminal-panel p-8 text-center font-mono text-xs text-[#7c8da6]">
            Memuat Strategy Arena…
          </div>
        ) : authState === "unauthenticated" ? (
          <section data-testid="arena-auth-gate" className="terminal-panel p-5 space-y-3 border-amber-500/40">
            <div className="font-mono text-xs font-bold uppercase text-amber-300">
              LOGIN DIPERLUKAN UNTUK MENJALANKAN &amp; MENYIMPAN EKSPERIMEN ARENA
            </div>
            <p className="font-sans text-xs text-[#9fb0c7] leading-relaxed">
              Setiap run Strategy Arena, manifest beku, dan dataset replay terisolasi per akun pengguna.
              Silakan masuk untuk menjalankan perbandingan profil atau meninjau riwayat run akun Anda.
            </p>
            <Link
              href="/login"
              className="inline-block px-3 py-1.5 font-mono text-xs font-bold bg-amber-500 text-black hover:bg-amber-400"
            >
              MASUK KE AKUN
            </Link>
          </section>
        ) : (
          <>
            {/* Experiment Launcher + Saved Runs Row */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
              {/* Launcher */}
              <section
                ref={launcherRef}
                aria-labelledby="arena-launcher-heading"
                data-testid="panel-arena-launcher"
                className="terminal-panel xl:col-span-7"
              >
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
                  <h2
                    id="arena-launcher-heading"
                    className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                  >
                    LUNCURKAN EKSPERIMEN BARU
                  </h2>
                  <span className="font-mono text-[10px] text-[#7c8da6]">
                    MINIMAL 2 PROFIL · INPUT IDENTIK
                  </span>
                </div>

                <div className="p-3 space-y-3 font-mono text-[11px]">
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                    <label className="flex flex-col gap-1">
                      <span className="text-[9px] text-[#7c8da6]">SIMBOL</span>
                      <select
                        aria-label="Simbol Arena"
                        value={symbol}
                        onChange={(e) => setSymbol(e.target.value)}
                        className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3]"
                      >
                        <option value="BTC">BTC</option>
                        <option value="ETH">ETH</option>
                        <option value="SOL">SOL</option>
                      </select>
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-[9px] text-[#7c8da6]">RENTANG</span>
                      <select
                        aria-label="Rentang hari Arena"
                        value={days}
                        onChange={(e) => setDays(Number(e.target.value) as 7 | 14 | 30)}
                        className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3]"
                      >
                        <option value={7}>7 Hari (1h+4h)</option>
                        <option value={14}>14 Hari (1h+4h)</option>
                        <option value={30}>30 Hari (1h+4h)</option>
                      </select>
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-[9px] text-[#7c8da6]">SLIPPAGE (BPS)</span>
                      <input
                        aria-label="Slippage bps"
                        type="number"
                        min={0}
                        max={100}
                        step={0.5}
                        value={slippageBps}
                        onChange={(e) => setSlippageBps(e.target.value)}
                        className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3]"
                      />
                    </label>
                    <label className="flex flex-col gap-1">
                      <span className="text-[9px] text-[#7c8da6]">TAKER FEE (BPS)</span>
                      <input
                        aria-label="Taker fee bps"
                        type="number"
                        min={0}
                        max={100}
                        step={0.5}
                        value={takerFeeBps}
                        onChange={(e) => setTakerFeeBps(e.target.value)}
                        className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3]"
                      />
                    </label>
                  </div>

                  <fieldset className="space-y-1.5">
                    <legend className="text-[9px] text-[#7c8da6] uppercase">
                      PROFIL PESERTA (PILIH MINIMAL 2)
                    </legend>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                      {ALL_PROFILES.map((item) => {
                        const checked = selectedProfiles.includes(item.id);
                        return (
                          <label
                            key={item.id}
                            className={`flex items-center gap-2 p-2 border cursor-pointer ${
                              checked
                                ? "bg-amber-950/20 border-amber-500/50 text-[#e6edf3]"
                                : "bg-[#070a0f] border-[#18202c] text-[#8b9bb4]"
                            }`}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleProfile(item.id)}
                              className="accent-amber-400"
                            />
                            <span>{item.label}</span>
                          </label>
                        );
                      })}
                    </div>
                  </fieldset>

                  {createError && (
                    <div
                      role="alert"
                      className="p-2.5 bg-red-950/30 border border-red-500/45 font-sans text-xs text-red-200"
                    >
                      {createError}
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-sans text-[11px] text-[#8b9bb4]">
                      Pemisahan In-Sample 60% / Out-of-Sample 40% dan pemanasan 55 bar dibekukan sebelum run.
                    </span>
                    <Button
                      variant="default"
                      size="sm"
                      onClick={() => void handleRunArena()}
                      disabled={creating || selectedProfiles.length < 2}
                    >
                      {creating ? "MENJALANKAN SIMULASI…" : "JALANKAN ARENA"}
                    </Button>
                  </div>
                </div>
              </section>

              {/* Saved Runs & Comparability Guard */}
              <section
                aria-labelledby="arena-saved-heading"
                data-testid="panel-arena-saved-runs"
                className="terminal-panel xl:col-span-5"
              >
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
                  <h2
                    id="arena-saved-heading"
                    className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                  >
                    RIWAYAT RUN &amp; VALIDASI KESETARAAN
                  </h2>
                  <StatusBadge tone="neutral" label={`${runs.length} RUN`} />
                </div>

                <div className="p-3 space-y-2.5">
                  {loadError && (
                    <div
                      role="alert"
                      className="p-2 bg-red-950/30 border border-red-500/40 text-xs text-red-200"
                    >
                      {loadError}
                    </div>
                  )}

                  {runs.length === 0 ? (
                    <div className="p-3 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#8b9bb4]">
                      Belum ada run Strategy Arena tersimpan. Jalankan perbandingan pertama di panel kiri.
                    </div>
                  ) : (
                    <div className="space-y-1.5 max-h-52 overflow-y-auto pr-0.5">
                      {runs.map((r) => {
                        const isSelected = activeRun?.manifest.run_id === r.run_id;
                        return (
                          <div
                            key={r.run_id}
                            data-testid={`saved-run-${r.run_id}`}
                            className={`p-2 border font-mono text-[10px] flex flex-wrap items-center justify-between gap-2 ${
                              isSelected
                                ? "bg-amber-950/20 border-amber-500/50"
                                : "bg-[#070a0f] border-[#18202c]"
                            }`}
                          >
                            <div className="space-y-0.5 min-w-0">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <strong className="text-[#e6edf3]">{r.run_id}</strong>
                                <span className="text-amber-300">{r.symbols.join("/")}</span>
                                {r.incomplete && <StatusBadge tone="error" label="TIDAK LENGKAP" />}
                              </div>
                              <div className="text-[#7c8da6] truncate">
                                {r.profiles.join(" vs ")} · hash {r.dataset_hash.slice(0, 10)}
                              </div>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => void handleOpenRun(r.run_id)}
                              >
                                BUKA
                              </Button>
                              <Button
                                variant="ghost"
                                size="sm"
                                onClick={() => void handleDeleteRun(r.run_id)}
                              >
                                HAPUS
                              </Button>
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {runs.length >= 2 && (
                    <div className="border-t border-[#18202c] pt-2.5 space-y-2 font-mono text-[10px]">
                      <div className="text-[#8b9bb4] uppercase">CEK KESETARAAN ASUMSI ANTAR RUN</div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                        <select
                          aria-label="Pilih Run A"
                          value={compareA}
                          onChange={(e) => setCompareA(e.target.value)}
                          className="bg-[#070a0f] border border-[#1d2736] px-2 py-1 text-[#e6edf3]"
                        >
                          {runs.map((r) => (
                            <option key={`a-${r.run_id}`} value={r.run_id}>
                              A: {r.run_id}
                            </option>
                          ))}
                        </select>
                        <select
                          aria-label="Pilih Run B"
                          value={compareB}
                          onChange={(e) => setCompareB(e.target.value)}
                          className="bg-[#070a0f] border border-[#1d2736] px-2 py-1 text-[#e6edf3]"
                        >
                          {runs.map((r) => (
                            <option key={`b-${r.run_id}`} value={r.run_id}>
                              B: {r.run_id}
                            </option>
                          ))}
                        </select>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void handleValidateComparability()}
                        disabled={comparing || !compareA || !compareB}
                      >
                        {comparing ? "MEMERIKSA…" : "VALIDASI KESETARAAN RUN"}
                      </Button>

                      {compareError && (
                        <div role="alert" className="p-2 bg-red-950/30 border border-red-500/40 text-red-200">
                          {compareError}
                        </div>
                      )}

                      {comparability && (
                        <div
                          data-testid="arena-comparability-result"
                          className={`p-2 border font-sans text-xs space-y-1 ${
                            comparability.comparable
                              ? "bg-emerald-950/25 border-emerald-500/40 text-emerald-200"
                              : "bg-red-950/30 border-red-500/45 text-red-200"
                          }`}
                        >
                          <div className="font-mono text-[10px] font-bold uppercase">
                            {comparability.single_ranking_allowed
                              ? "ASUMSI IDENTIK — DAPAT DIPERINGKATKAN SETARA"
                              : "TIDAK DAPAT DIPERINGKATKAN TUNGGAL (ASUMSI BERBEDA)"}
                          </div>
                          {comparability.differences.length > 0 && (
                            <ul className="list-disc pl-4 text-[11px] space-y-0.5">
                              {comparability.differences.map((d) => (
                                <li key={d}>{d}</li>
                              ))}
                            </ul>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </section>
            </div>

            {/* Active Arena Run Detail */}
            {activeRun && (
              <div className="space-y-3" data-testid="arena-active-run">
                {/* Warnings & Incomplete Data Disclosure */}
                {activeRun.warnings.length > 0 && (
                  <div
                    role="status"
                    data-testid="arena-warnings-banner"
                    className={`p-3 border space-y-1 ${
                      activeRun.manifest.incomplete
                        ? "bg-red-950/30 border-red-500/50"
                        : "bg-amber-950/20 border-amber-500/40"
                    }`}
                  >
                    <div className="font-mono text-[11px] font-bold uppercase text-amber-300">
                      {activeRun.manifest.incomplete
                        ? "RUN TIDAK LENGKAP & PENGUNGKAPAN BATASAN"
                        : "CATATAN INTEGRITAS EKSPERIMEN"}
                    </div>
                    <ul className="list-disc pl-4 font-sans text-xs text-[#e6edf3] space-y-0.5">
                      {activeRun.warnings.map((w) => (
                        <li key={w}>{w}</li>
                      ))}
                    </ul>
                    {activeRun.manifest.data_gaps.length > 0 && (
                      <div className="pt-1 font-mono text-[10px] text-red-200 space-y-0.5">
                        {activeRun.manifest.data_gaps.map((g, idx) => (
                          <div key={`${g.symbol}-${g.timeframe}-${idx}`}>
                            GAP {g.symbol} ({g.timeframe}): {g.reason}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Frozen Manifest Card + Replay Equivalence Verification */}
                <section
                  aria-labelledby="arena-manifest-heading"
                  data-testid="panel-arena-manifest"
                  className="terminal-panel"
                >
                  <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2
                        id="arena-manifest-heading"
                        className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                      >
                        MANIFEST EKSPERIMEN BEKU · {activeRun.manifest.run_id}
                      </h2>
                      <StatusBadge
                        tone={activeRun.manifest.incomplete ? "error" : "healthy"}
                        label={activeRun.manifest.incomplete ? "TIDAK LENGKAP" : "DATASET LENGKAP"}
                      />
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => void handleVerifyReplay()}
                      disabled={verifyingReplay}
                    >
                      {verifyingReplay ? "MEMVERIFIKASI REPLAY…" : "VERIFIKASI REPLAY MANIFEST"}
                    </Button>
                  </div>

                  <div className="p-3 space-y-2.5 font-mono text-[10px] tabular-nums">
                    {replayError && (
                      <div role="alert" className="p-2 bg-red-950/30 border border-red-500/40 text-red-200">
                        {replayError}
                      </div>
                    )}
                    {replayResult && (
                      <div
                        data-testid="arena-replay-verification"
                        className={`p-2.5 border ${
                          replayResult.equivalent
                            ? "bg-emerald-950/25 border-emerald-500/45 text-emerald-200"
                            : "bg-red-950/30 border-red-500/45 text-red-200"
                        }`}
                      >
                        <strong>
                          {replayResult.equivalent
                            ? "REPLAY IDENTIK (BIT-FOR-BIT VERIFIED)"
                            : "REPLAY TIDAK COCOK"}
                        </strong>{" "}
                        — Profil terverifikasi: {replayResult.verified_profiles.join(", ")} · Hash dataset:{" "}
                        {replayResult.replayed_dataset_hash.slice(0, 16)}
                      </div>
                    )}

                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                        <div className="text-[9px] text-[#7c8da6]">DATASET HASH (SHA-256)</div>
                        <div className="text-[#e6edf3] truncate mt-0.5">
                          {activeRun.manifest.dataset_hash}
                        </div>
                      </div>
                      <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                        <div className="text-[9px] text-[#7c8da6]">FINGERPRINT ASUMSI</div>
                        <div className="text-[#e6edf3] truncate mt-0.5">
                          {activeRun.manifest.assumptions_fingerprint}
                        </div>
                      </div>
                      <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                        <div className="text-[9px] text-[#7c8da6]">BIAYA &amp; LEVERAGE</div>
                        <div className="text-[#e6edf3] mt-0.5">
                          Slip {activeRun.manifest.slippage_bps}bps · Fee {activeRun.manifest.taker_fee_bps}
                          bps · {activeRun.manifest.requested_leverage}x
                        </div>
                      </div>
                      <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                        <div className="text-[9px] text-[#7c8da6]">COMMIT &amp; WARMUP</div>
                        <div className="text-[#e6edf3] mt-0.5">
                          {activeRun.manifest.git_commit} · {activeRun.manifest.warmup_bars} bar ·{" "}
                          {activeRun.manifest.dataset_source}
                        </div>
                      </div>
                    </div>
                  </div>
                </section>

                {/* M6 Experimental Regime Study (FIX-11) */}
                <RegimeStudyPanel
                  runId={activeRun.manifest.run_id}
                  runIncomplete={activeRun.manifest.incomplete}
                  hasReplayDataset={
                    runs.find((r) => r.run_id === activeRun.manifest.run_id)?.has_replay_dataset ?? true
                  }
                  sessionGeneration={sessionGeneration}
                  onUnauthorized={clearSessionArenaData}
                  onFocusLauncher={() => {
                    launcherRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                />

                {/* M7 Interactive Per-Candle Replay */}
                <InteractiveReplayPanel
                  runId={activeRun.manifest.run_id}
                  symbols={activeRun.manifest.symbols}
                  totalBarsHint={activeRun.participants[0]?.equity_curve.length ?? 0}
                  hasReplayDataset={
                    runs.find((r) => r.run_id === activeRun.manifest.run_id)?.has_replay_dataset ?? true
                  }
                  sessionGeneration={sessionGeneration}
                  onUnauthorized={clearSessionArenaData}
                  onFocusLauncher={() => {
                    launcherRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                />

                {/* Comparative Table across Windows */}
                <section
                  aria-labelledby="arena-table-heading"
                  data-testid="panel-arena-comparison"
                  className="terminal-panel"
                >
                  <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                    <h2
                      id="arena-table-heading"
                      className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                    >
                      TABEL PERBANDINGAN PROFIL (SETELAH BIAYA &amp; FUNDING)
                    </h2>
                    <div className="flex items-center gap-1 font-mono text-[10px]">
                      {(
                        [
                          { id: "out_of_sample", label: "OUT-OF-SAMPLE" },
                          { id: "overall", label: "OVERALL" },
                          { id: "in_sample", label: "IN-SAMPLE" },
                        ] as const
                      ).map((tab) => (
                        <button
                          key={tab.id}
                          type="button"
                          onClick={() => setWindowTab(tab.id)}
                          className={`px-2 py-0.5 border ${
                            windowTab === tab.id
                              ? "border-amber-400 bg-amber-950/40 text-amber-300 font-bold"
                              : "border-[#1d2736] bg-[#070a0f] text-[#8b9bb4]"
                          }`}
                        >
                          {tab.label}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="p-3 overflow-x-auto">
                    <table className="w-full min-w-[760px] font-mono text-[11px] tabular-nums border-collapse">
                      <thead>
                        <tr className="border-b border-[#1d2736] text-[10px] text-[#7c8da6] text-left">
                          <th className="py-1.5 pr-3">PROFIL</th>
                          <th className="py-1.5 pr-3">RETURN NETO</th>
                          <th className="py-1.5 pr-3">DELTA VS BASELINE</th>
                          <th className="py-1.5 pr-3">MAX DD</th>
                          <th className="py-1.5 pr-3">BIAYA + FUNDING</th>
                          <th className="py-1.5 pr-3">TRANSAKSI</th>
                          <th className="py-1.5 pr-3">WIN RATE</th>
                          <th className="py-1.5 pr-3">EKSPOSUR</th>
                          <th className="py-1.5">BUY &amp; HOLD</th>
                        </tr>
                      </thead>
                      <tbody>
                        {activeRun.participants.map((p) => {
                          const w: ArenaWindowMetrics = p[windowTab];
                          const baseW: ArenaWindowMetrics = activeRun.participants[0][windowTab];
                          const isBase = p.profile === activeRun.baseline_profile;
                          const deltaRet = w.net_return_pct - baseW.net_return_pct;
                          return (
                            <tr key={p.profile} className="border-b border-[#141c28]">
                              <td className="py-2 pr-3 font-bold text-[#e6edf3]">
                                {p.profile}
                                {isBase && <span className="ml-1.5 text-[9px] text-amber-300">[ACUAN]</span>}
                              </td>
                              <td
                                className={`py-2 pr-3 font-bold ${
                                  w.net_return_pct >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {fmtSignedPct(w.net_return_pct)}
                              </td>
                              <td
                                className={`py-2 pr-3 ${
                                  isBase
                                    ? "text-[#7c8da6]"
                                    : deltaRet >= 0
                                      ? "text-emerald-400"
                                      : "text-red-400"
                                }`}
                              >
                                {isBase ? "—" : fmtSignedPct(deltaRet)}
                              </td>
                              <td className="py-2 pr-3 text-amber-300">{w.max_drawdown_pct.toFixed(2)}%</td>
                              <td className="py-2 pr-3 text-[#cbd5e1]">
                                {fmtUsd(w.total_fees_usd, 2)} / {fmtSignedUsd(w.total_funding_usd)}
                              </td>
                              <td className="py-2 pr-3">
                                <span className="text-[#e6edf3]">{w.total_trades}</span>
                                {w.low_sample_size && (
                                  <span className="ml-1.5 px-1 py-0.5 text-[9px] bg-amber-950/50 border border-amber-500/40 text-amber-300">
                                    SAMPEL KECIL
                                  </span>
                                )}
                              </td>
                              <td className="py-2 pr-3 text-[#e6edf3]">
                                {w.total_trades > 0 ? `${w.win_rate_pct.toFixed(1)}%` : "—"}
                              </td>
                              <td className="py-2 pr-3 text-[#cbd5e1]">{w.exposure_pct.toFixed(1)}%</td>
                              <td className="py-2 text-[#8b9bb4]">
                                {fmtSignedPct(w.buy_and_hold_return_pct)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </section>

                {/* Synchronized Equity Curve */}
                <section aria-labelledby="arena-chart-heading" className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5">
                    <h2
                      id="arena-chart-heading"
                      className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                    >
                      KURVA EKUITAS TERSINKRONISASI
                    </h2>
                  </div>
                  <div className="p-3">
                    <ArenaEquityChart
                      participants={activeRun.participants}
                      splitUtc={activeRun.manifest.split_utc}
                    />
                  </div>
                </section>

                {/* Per-Regime Breakdown + Decision-by-Decision Inspector */}
                <div className="grid grid-cols-1 xl:grid-cols-12 gap-3 items-start">
                  <section
                    aria-labelledby="arena-regime-heading"
                    data-testid="panel-arena-regimes"
                    className="terminal-panel xl:col-span-5"
                  >
                    <div className="terminal-panel-header px-3 py-1.5">
                      <h2
                        id="arena-regime-heading"
                        className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                      >
                        KINERJA PER REZIM (1H)
                      </h2>
                    </div>
                    <div className="p-3 space-y-3">
                      {activeRun.participants.map((p) => (
                        <div key={`reg-${p.profile}`} className="space-y-1.5">
                          <div className="font-mono text-[11px] font-bold text-[#e6edf3]">{p.profile}</div>
                          <div className="overflow-x-auto">
                            <table className="w-full font-mono text-[10px] tabular-nums border-collapse">
                              <thead>
                                <tr className="border-b border-[#1d2736] text-[#7c8da6] text-left">
                                  <th className="py-1 pr-2">REZIM</th>
                                  <th className="py-1 pr-2">BAR</th>
                                  <th className="py-1 pr-2">TRADE</th>
                                  <th className="py-1 pr-2">WR</th>
                                  <th className="py-1">NET PNL</th>
                                </tr>
                              </thead>
                              <tbody>
                                {p.by_regime.map((r) => (
                                  <tr key={`${p.profile}-${r.regime}`} className="border-b border-[#141c28]">
                                    <td className="py-1 pr-2 uppercase text-[#cbd5e1]">{r.regime}</td>
                                    <td className="py-1 pr-2 text-[#8b9bb4]">{r.bars}</td>
                                    <td className="py-1 pr-2 text-[#e6edf3]">
                                      {r.trades}
                                      {r.low_sample_size && r.trades > 0 && (
                                        <span className="ml-1 text-[9px] text-amber-300">*</span>
                                      )}
                                    </td>
                                    <td className="py-1 pr-2 text-[#cbd5e1]">
                                      {r.win_rate_pct !== null ? `${r.win_rate_pct.toFixed(0)}%` : "—"}
                                    </td>
                                    <td
                                      className={`py-1 ${
                                        r.net_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                                      }`}
                                    >
                                      {fmtSignedUsd(r.net_pnl_usd)}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>

                  <section
                    aria-labelledby="arena-decisions-heading"
                    data-testid="panel-arena-decisions"
                    className="terminal-panel xl:col-span-7"
                  >
                    <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                      <h2
                        id="arena-decisions-heading"
                        className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
                      >
                        RINCIAN PER KEPUTUSAN (REPLAY DETERMINISTIK)
                      </h2>
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[10px]">
                        <select
                          aria-label="Filter profil keputusan Arena"
                          value={decisionProfileFilter}
                          onChange={(e) => setDecisionProfileFilter(e.target.value)}
                          className="bg-[#070a0f] border border-[#1d2736] px-1.5 py-0.5 text-[#e6edf3]"
                        >
                          <option value="ALL">Semua profil</option>
                          {activeRun.participants.map((p) => (
                            <option key={p.profile} value={p.profile}>
                              {p.profile}
                            </option>
                          ))}
                        </select>
                        <label className="inline-flex items-center gap-1 text-[#cbd5e1] cursor-pointer">
                          <input
                            type="checkbox"
                            checked={decisionOnlyOpened}
                            onChange={(e) => setDecisionOnlyOpened(e.target.checked)}
                            className="accent-amber-400"
                          />
                          <span>Hanya order</span>
                        </label>
                      </div>
                    </div>

                    <div className="p-3 space-y-1.5 max-h-96 overflow-y-auto">
                      {activeDecisions.length === 0 ? (
                        <div className="p-3 bg-[#070a0f] border border-[#18202c] font-sans text-xs text-[#8b9bb4]">
                          Tidak ada keputusan yang cocok dengan filter ini.
                        </div>
                      ) : (
                        activeDecisions.map((d) => (
                          <div
                            key={d.decision_key}
                            className="p-2 bg-[#070a0f] border border-[#18202c] font-mono text-[10px] space-y-1"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <StatusBadge
                                  tone={
                                    d.opened_order_key
                                      ? "healthy"
                                      : d.regime_filter_blocked
                                        ? "degraded"
                                        : "neutral"
                                  }
                                  label={d.proposal_side}
                                />
                                <span className="text-amber-300">{d.profile}</span>
                                <span className="text-[#e6edf3]">{d.symbol}</span>
                                <span className="text-[#7c8da6] uppercase">{d.regime_1h}</span>
                                {d.opened_order_key && (
                                  <span className="text-emerald-300">{d.opened_order_key}</span>
                                )}
                              </div>
                              <span className="text-[#8b9bb4] tabular-nums">
                                {formatUtcTimestamp(d.bar_close_utc)}
                              </span>
                            </div>
                            <div className="font-sans text-[11px] text-[#cbd5e1]">{d.reason}</div>
                          </div>
                        ))
                      )}
                    </div>
                  </section>
                </div>
              </div>
            )}
          </>
        )}
      </main>

      <StatusBar wsConnected={false} />
    </div>
  );
}
