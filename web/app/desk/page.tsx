"use client";

import { SignalRadarPanel } from "@/components/desk/signal-radar-panel";
import { useDataRefresh } from "@/lib/use-data-refresh";
import { fmtUsd } from "@/lib/formatters";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import {
  apiErrorDetail,
  apiDeskDebate,
  apiDeskHistory,
  apiMarketsOverview,
  apiMarketsScreener,
  apiCopilotPrepare,
  apiCopilotConfirm,
  apiCopilotCancel,
  type DebateResult,
  type DebateRun,
  type DeskStrategyProfile,
  type OverviewResponse,
  type ScreenerItem,
  type SignalRadarItem,
  type CopilotTicket,
} from "@/lib/api";

const SYMBOLS = ["BTC", "ETH", "SOL", "HYPE", "DOGE", "SUI", "XRP"] as const;
const VALID_PROFILES: ReadonlySet<string> = new Set([
  "regime_filtered",
  "baseline_legacy",
  "range_mean_reversion",
  "structural_trend_v2",
]);

function DeskContent() {
  const searchParams = useSearchParams();
  const initialSymbol =
    searchParams
      .get("symbol")
      ?.trim()
      .toUpperCase()
      .replace(/[^A-Z0-9]/g, "") || "BTC";
  const rawProfile = searchParams.get("profile")?.trim() || "";
  const initialProfile: DeskStrategyProfile = VALID_PROFILES.has(rawProfile)
    ? (rawProfile as DeskStrategyProfile)
    : "regime_filtered";
  const rawSide = searchParams.get("side")?.trim().toUpperCase();
  const initialSide: "LONG" | "SHORT" = rawSide === "SHORT" ? "SHORT" : "LONG";

  const [symbol, setSymbol] = useState(initialSymbol);
  const [deskMode, setDeskMode] = useState<"deterministic" | "byok">("deterministic");
  const [byokProvider, setByokProvider] = useState("gemini");
  const [strategyProfile, setStrategyProfile] = useState<DeskStrategyProfile>(initialProfile);
  const [leverage, setLeverage] = useState("3");

  const [debateResult, setDebateResult] = useState<DebateResult | null>(null);
  const [debateLoading, setDebateLoading] = useState(false);
  const [debateError, setDebateError] = useState("");
  const [showRawJson, setShowRawJson] = useState(false);

  const [debateHistory, setDebateHistory] = useState<DebateRun[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [screenerMap, setScreenerMap] = useState<Record<string, ScreenerItem>>({});

  // Copilot Ticket
  const [copilotSide, setCopilotSide] = useState<"LONG" | "SHORT">(initialSide);
  const [ticket, setTicket] = useState<CopilotTicket | null>(null);
  const [ticketLoading, setTicketLoading] = useState(false);
  const [ticketStatus, setTicketStatus] = useState("");
  const [ticketTone, setTicketTone] = useState<"info" | "ok" | "err">("info");

  const loadHistoryAndOverview = useCallback(async () => {
    try {
      const [ovRes, scrRes] = await Promise.allSettled([
        apiMarketsOverview(),
        apiMarketsScreener({ limit: 250 }),
      ]);
      if (ovRes.status === "fulfilled") setOverview(ovRes.value);
      if (scrRes.status === "fulfilled") {
        const m: Record<string, ScreenerItem> = {};
        for (const it of scrRes.value.items || []) {
          m[it.symbol.toUpperCase()] = it;
        }
        setScreenerMap(m);
      }
    } catch {
      // ignore
    }
    try {
      const hist = await apiDeskHistory(50);
      setDebateHistory(hist);
    } catch {
      // unauthenticated or empty
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useDataRefresh(loadHistoryAndOverview);

  const [historyTime, setHistoryTime] = useState("");
  const ticketVersion = useRef(0);
  useEffect(() => {
    ticketVersion.current++;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- Invalidate the prepared order when any trade input changes.
    setTicket(null);
    setTicketStatus("");
  }, [symbol, leverage, copilotSide]);

  const runDebate = async () => {
    setHistoryTime("");
    setDebateResult(null);
    setDebateLoading(true);
    setDebateError("");
    try {
      const lev = Math.max(1, Math.min(10, parseFloat(leverage) || 3));
      const data = await apiDeskDebate({
        symbol: symbol.toUpperCase(),
        mode: deskMode,
        provider: deskMode === "byok" ? byokProvider : undefined,
        strategy_profile: strategyProfile,
        leverage: lev,
        allow_live_fetch: true,
      });
      setDebateResult(data);
      const stance = String(data.analyst?.stance || "").toUpperCase();
      if (stance === "LONG" || stance === "SHORT") {
        setCopilotSide(stance);
      }
      await loadHistoryAndOverview();
    } catch (err: unknown) {
      setDebateError(apiErrorDetail(err) || "Debat gagal (pastikan sudah login & data pasar tersedia).");
    } finally {
      setDebateLoading(false);
    }
  };

  const prepareTicket = async () => {
    const version = ++ticketVersion.current;
    setTicketLoading(true);
    setTicketStatus("");
    setTicket(null);
    try {
      const lev = Math.max(1, Math.min(10, parseFloat(leverage) || 3));
      const data = await apiCopilotPrepare({
        symbol: symbol.toUpperCase(),
        side: copilotSide,
        leverage: lev,
        allow_live_fetch: true,
      });
      if (ticketVersion.current !== version || data.symbol !== symbol || data.side !== copilotSide) return;
      setTicket(data);
      setTicketTone("info");
      setTicketStatus(`Tiket ${data.ticket_id} siap dikonfirmasi (TTL ${data.ttl_seconds}s).`);
    } catch (err: unknown) {
      setTicketTone("err");
      setTicketStatus(apiErrorDetail(err) || "Gagal menyiapkan tiket Paper Copilot.");
    } finally {
      setTicketLoading(false);
    }
  };

  const confirmTicket = async () => {
    if (!ticket || ticket.symbol !== symbol || ticket.side !== copilotSide) return;
    setTicketLoading(true);
    try {
      const res = await apiCopilotConfirm({
        ticket_id: ticket.ticket_id,
        confirm_token: ticket.confirm_token,
      });
      setTicket(null);
      setTicketTone("ok");
      setTicketStatus(`PAPER FILLED: ${res.side} ${res.symbol} @ ${fmtUsd(res.entry_price)}.`);
    } catch (err: unknown) {
      setTicketTone("err");
      setTicketStatus(apiErrorDetail(err) || "Konfirmasi tiket gagal.");
    } finally {
      setTicketLoading(false);
    }
  };

  const cancelTicket = async () => {
    if (!ticket || ticket.symbol !== symbol || ticket.side !== copilotSide) return;
    setTicketLoading(true);
    try {
      await apiCopilotCancel({ ticket_id: ticket.ticket_id, confirm_token: ticket.confirm_token });
      setTicket(null);
      setTicketTone("info");
      setTicketStatus("Tiket dibatalkan.");
    } catch (err: unknown) {
      setTicketTone("err");
      setTicketStatus(apiErrorDetail(err) || "Gagal membatalkan tiket.");
    } finally {
      setTicketLoading(false);
    }
  };

  const verdictBadge = (verdict: string) => {
    const v = (verdict || "").toUpperCase();
    const cls =
      v === "PROCEED"
        ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
        : v === "CAUTION"
          ? "bg-amber-950/70 text-amber-300 border border-amber-500/40"
          : "bg-red-950/70 text-red-300 border border-red-500/40";
    return <span className={`px-1.5 py-0.5 text-[10px] font-bold uppercase ${cls}`}>{v || "N/A"}</span>;
  };

  const symKey = symbol.toUpperCase();
  const mkt = overview?.markets?.[symKey];
  const scr = screenerMap[symKey];
  const tf1h = mkt?.timeframes?.["1h"];
  const ctxMark = mkt?.mark_price ?? scr?.mark_price;
  const ctxFundingApr =
    mkt?.funding_rate_annualized_pct ??
    scr?.funding_rate_annualized_pct ??
    (mkt ? mkt.funding_rate_hourly * 24 * 365 * 100 : null);

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              AI RESEARCH DESK — ANALYST → BEAR SKEPTIC → HARDCODED RISKGATE
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Debat terstruktur 2 tahap dengan validasi RiskGate deterministik Python (SL wajib, risk ≤ 2%,
              R:R ≥ 2.0, leverage ≤ 10x).
            </div>
          </div>
          <span className="px-2 py-0.5 bg-red-950/60 border border-red-500/40 text-red-300 text-[10px] font-bold">
            NO LLM EXECUTION AUTHORITY
          </span>
        </div>

        <SignalRadarPanel
          selectedSymbol={symbol}
          strategyProfile={strategyProfile}
          onStrategyProfileChange={(next) => {
            setStrategyProfile(next);
            setDebateResult(null);
            setHistoryTime("");
          }}
          onSelectSignal={(item: SignalRadarItem) => {
            setSymbol(item.symbol);
            setDebateResult(null);
            setHistoryTime("");
            if (item.action === "LONG" || item.action === "SHORT") {
              setCopilotSide(item.action);
            }
          }}
        />

        {/* 3-Column Dense AI Research Workspace */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Left 3 Columns: Debate Session History */}
          <aside className="xl:col-span-3 terminal-panel flex flex-col">
            <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
              <span>DEBATE SESSIONS</span>
              <span className="text-[10px] text-[#8b9bb4]">{debateHistory.length}</span>
            </div>
            <div className="p-2 space-y-1.5 max-h-[640px] overflow-y-auto font-mono text-[11px] tabular-nums">
              {historyLoading ? (
                <div className="py-6 text-center text-[#697991]">Memuat riwayat…</div>
              ) : debateHistory.length === 0 ? (
                <div className="py-6 text-center text-[#697991]">
                  Belum ada sesi debat tersimpan (atau belum login).
                </div>
              ) : (
                debateHistory.map((d, idx) => (
                  <button
                    key={`${d.symbol}-${d.created_at}-${idx}`}
                    type="button"
                    disabled={debateLoading}
                    onClick={() => {
                      setSymbol(d.symbol);
                      setHistoryTime(d.created_at);
                      setDebateResult(d.result || null);
                      setDebateError(d.result ? "" : "Detail sesi lama tidak tersedia.");
                      setShowRawJson(false);
                    }}
                    className="w-full text-left p-2 bg-[#070a0f] border border-[#18202c] hover:border-amber-500/50 transition-colors"
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-bold text-amber-400">{d.symbol}-PERP</span>
                      {verdictBadge(d.verdict)}
                    </div>
                    <div className="flex items-center justify-between mt-1 text-[10px]">
                      <span className="text-[#cbd5e1]">STANCE: {d.stance}</span>
                      <span className="text-[#697991]">{d.created_at.slice(5, 19).replace("T", " ")}</span>
                    </div>
                  </button>
                ))
              )}
            </div>
          </aside>

          {/* Center 6 Columns: Controls + 3-Stage Debate Output */}
          <section className="xl:col-span-6 space-y-3">
            {/* Control Strip */}
            <div className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5">DEBATE ENGINE CONTROLS</div>
              <div className="p-3 space-y-3 font-mono text-xs">
                {debateError && (
                  <div className="p-2 border border-red-500/50 bg-red-950/35 text-red-300 text-xs">
                    {debateError}
                  </div>
                )}

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 items-end">
                  <div>
                    <label className="block text-[10px] text-[#7c8da6] mb-1">SYMBOL (ANY PERP)</label>
                    <input
                      list="asteria-desk-symbols"
                      disabled={debateLoading}
                      value={symbol}
                      onChange={(e) => {
                        setSymbol(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""));
                        setDebateResult(null);
                        setHistoryTime("");
                      }}
                      placeholder="BTC, HYPE…"
                      className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs uppercase text-[#e6edf3]"
                    />
                    <datalist id="asteria-desk-symbols">
                      {SYMBOLS.map((s) => (
                        <option key={s} value={s} />
                      ))}
                    </datalist>
                  </div>

                  <div>
                    <label className="block text-[10px] text-[#7c8da6] mb-1">ENGINE MODE</label>
                    <select
                      value={deskMode}
                      onChange={(e) => setDeskMode(e.target.value as "deterministic" | "byok")}
                      className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                    >
                      <option value="deterministic">Deterministic (Free)</option>
                      <option value="byok">BYOK LLM</option>
                    </select>
                  </div>

                  <div>
                    <label className="block text-[10px] text-[#7c8da6] mb-1">
                      {deskMode === "byok" ? "PROVIDER" : "STRATEGY"}
                    </label>
                    {deskMode === "byok" ? (
                      <select
                        value={byokProvider}
                        onChange={(e) => setByokProvider(e.target.value)}
                        className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                      >
                        <option value="gemini">Gemini</option>
                        <option value="openai">OpenAI</option>
                        <option value="deepseek">DeepSeek</option>
                        <option value="ollama">Ollama (Lokal $0)</option>
                      </select>
                    ) : (
                      <select
                        value={strategyProfile}
                        onChange={(e) => setStrategyProfile(e.target.value as typeof strategyProfile)}
                        className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                      >
                        <option value="regime_filtered">regime_filtered</option>
                        <option value="structural_trend_v2">structural_trend_v2 (Research v2)</option>
                        <option value="baseline_legacy">baseline_legacy</option>
                        <option value="range_mean_reversion">range_mean_reversion</option>
                      </select>
                    )}
                  </div>

                  <div>
                    <label className="block text-[10px] text-[#7c8da6] mb-1">LEVERAGE</label>
                    <select
                      value={leverage}
                      onChange={(e) => setLeverage(e.target.value)}
                      className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                    >
                      <option value="2">2x</option>
                      <option value="3">3x</option>
                      <option value="5">5x</option>
                      <option value="10">10x</option>
                    </select>
                  </div>
                </div>
                <Button onClick={runDebate} disabled={debateLoading} className="w-full">
                  {debateLoading ? "RUNNING DEBATE PIPELINE…" : `RUN 2-STAGE AI DEBATE ON ${symbol}-PERP`}
                </Button>
              </div>
            </div>

            {/* 3-Stage Output */}
            {debateResult ? (
              <div className="space-y-3 font-mono text-xs">
                {historyTime && (
                  <p className="text-amber-300">
                    ARSIP · {debateResult.symbol} · {historyTime} · {debateResult.strategy_profile}
                  </p>
                )}
                {(() => {
                  const notes = Array.isArray(debateResult.notes) ? debateResult.notes : [];
                  const llmFailedNotes = notes.filter((n) =>
                    /LLM call failed|Fell back to deterministic/i.test(n),
                  );
                  const isLlmActive = debateResult.analysis_mode === "llm";
                  const isFallback =
                    !isLlmActive && (debateResult.mode !== "deterministic" || llmFailedNotes.length > 0);
                  if (isLlmActive) {
                    return (
                      <div
                        data-testid="desk-provider-status"
                        className="p-2.5 border border-emerald-500/40 bg-emerald-950/25 text-emerald-200 text-[11px] space-y-1"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 font-bold">
                          <span>LLM AKTIF · {debateResult.provider_used || debateResult.mode}</span>
                          <span className="px-1.5 py-0.5 text-[10px] border border-emerald-500/40 bg-emerald-950/60 text-emerald-300">
                            PAPER ONLY
                          </span>
                        </div>
                        {notes.length > 0 && (
                          <div className="text-[10px] text-emerald-100/80 leading-relaxed">
                            {notes.join(" · ")}
                          </div>
                        )}
                      </div>
                    );
                  }
                  if (isFallback) {
                    return (
                      <div
                        role="alert"
                        data-testid="desk-provider-status"
                        className="p-2.5 border border-amber-500/60 bg-amber-950/35 text-amber-200 text-[11px] space-y-1"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2 font-bold text-amber-300">
                          <span>
                            FALLBACK DETERMINISTIK · Panggilan LLM ({debateResult.mode}) gagal
                          </span>
                          <span className="px-1.5 py-0.5 text-[10px] border border-amber-500/50 bg-amber-950/60 text-amber-200">
                            PAPER ONLY
                          </span>
                        </div>
                        {notes.length > 0 && (
                          <div className="text-[10px] text-amber-100/90 leading-relaxed break-words">
                            {notes.join(" · ")}
                          </div>
                        )}
                        <div className="text-[10px] text-amber-200/80">
                          Periksa kunci BYOK Google AI Studio di Pengaturan (/settings) atau kuota provider.
                        </div>
                      </div>
                    );
                  }
                  return (
                    <div
                      data-testid="desk-provider-status"
                      className="px-2.5 py-2 border border-[#18202c] bg-[#070a0f] text-[#9fb0c7] text-[10px] flex flex-wrap items-center justify-between gap-2"
                    >
                      <span>
                        ENGINE: DETERMINISTIC (GRATIS · $0)
                        {debateResult.strategy_profile ? ` · ${debateResult.strategy_profile}` : ""}
                      </span>
                      <span className="px-1.5 py-0.5 border border-[#243042] text-[#cbd5e1]">
                        PAPER ONLY
                      </span>
                    </div>
                  );
                })()}
                {/* Stage 1: Analyst */}
                <div className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                    <span>STAGE 1 — CRYPTO FUTURES ANALYST</span>
                    <span className="text-cyan-300 font-bold">
                      STANCE: {debateResult.analyst?.stance ?? "—"}
                    </span>
                  </div>
                  <div className="p-3 space-y-2 text-[11px]">
                    <p className="text-[#d8e1ec] leading-relaxed">
                      {debateResult.analyst?.thesis || "Tidak ada tesis tertulis."}
                    </p>
                    {Array.isArray(debateResult.analyst?.key_drivers) &&
                      debateResult.analyst.key_drivers.length > 0 && (
                        <ul className="list-disc pl-4 space-y-0.5 text-[#9fb0c7]">
                          {debateResult.analyst.key_drivers.map((drv: string, i: number) => (
                            <li key={i}>{drv}</li>
                          ))}
                        </ul>
                      )}
                  </div>
                </div>

                {/* Stage 2: Bear Skeptic */}
                <div className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                    <span>STAGE 2 — ADVERSARIAL BEAR SKEPTIC</span>
                    {verdictBadge(debateResult.verdict)}
                  </div>
                  <div className="p-3 space-y-2 text-[11px]">
                    <p className="text-[#d8e1ec] leading-relaxed">
                      {debateResult.skeptic?.thesis || debateResult.skeptic?.counter_thesis || "—"}
                    </p>
                    {Array.isArray(debateResult.skeptic?.risk_flags) &&
                      debateResult.skeptic.risk_flags.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {debateResult.skeptic.risk_flags.map((flag: string, i: number) => (
                            <span
                              key={i}
                              className="px-1.5 py-0.5 bg-amber-950/60 border border-amber-500/40 text-amber-300 text-[10px]"
                            >
                              {flag}
                            </span>
                          ))}
                        </div>
                      )}
                  </div>
                </div>

                {/* Stage 3: Hardcoded RiskGate */}
                <div className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                    <span>STAGE 3 — PYTHON DETERMINISTIC RISKGATE</span>
                    <span
                      className={`px-1.5 py-0.5 text-[10px] font-bold ${
                        debateResult.decision?.approved
                          ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                          : "bg-red-950/70 text-red-300 border border-red-500/40"
                      }`}
                    >
                      {debateResult.decision?.approved ? "APPROVED (PAPER)" : "REJECTED"}
                    </span>
                  </div>
                  <div className="p-3 space-y-2 text-[11px] tabular-nums">
                    {debateResult.decision?.approved ? (
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[9px] text-[#7c8da6]">SIZE</div>
                          <div className="text-cyan-300 font-bold">
                            {Number(debateResult.decision.position_size_coins || 0).toFixed(4)}{" "}
                            {debateResult.symbol}
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[9px] text-[#7c8da6]">LEVERAGE</div>
                          <div className="text-[#e6edf3] font-bold">
                            {Number(debateResult.decision.effective_leverage || 0).toFixed(1)}x
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[9px] text-[#7c8da6]">MARGIN REQ</div>
                          <div className="text-[#e6edf3] font-bold">
                            {fmtUsd(debateResult.decision.margin_required_usd)}
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[9px] text-[#7c8da6]">MAX RISK</div>
                          <div className="text-amber-300 font-bold">
                            {fmtUsd(debateResult.decision.actual_risk_usd)}
                          </div>
                        </div>
                      </div>
                    ) : (
                      <div className="p-2 bg-red-950/35 border border-red-500/40 text-red-300">
                        {(debateResult.decision?.rejection_reasons || []).join(" · ") ||
                          "Tidak ada trade proposal yang lolos aturan RiskGate."}
                      </div>
                    )}

                    <div className="pt-1 flex justify-end">
                      <button
                        type="button"
                        onClick={() => setShowRawJson((v) => !v)}
                        className="text-[10px] text-[#7c8da6] hover:text-amber-400 underline"
                      >
                        {showRawJson ? "Sembunyikan Raw Audit JSON" : "Lihat Raw Audit JSON"}
                      </button>
                    </div>
                    {showRawJson && (
                      <pre className="p-2.5 bg-[#05070a] border border-[#18202c] text-[10px] text-emerald-300 overflow-x-auto max-h-64">
                        {JSON.stringify(debateResult, null, 2)}
                      </pre>
                    )}
                  </div>
                </div>
              </div>
            ) : (
              <div className="terminal-panel p-8 text-center font-mono text-xs text-[#7c8da6]">
                Pilih simbol dan klik <span className="text-amber-400 font-bold">RUN DEBATE</span> untuk
                menjalankan pipeline Analyst → Bear Skeptic → RiskGate terhadap snapshot pasar live terbaru.
              </div>
            )}
          </section>

          {/* Right 3 Columns: Live Market Context + 1-Click Paper Copilot */}
          <aside className="xl:col-span-3 space-y-3">
            {/* Live Context for Selected Symbol */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5">LIVE CONTEXT — {symbol}-PERP</div>
              <div className="p-3 font-mono text-[11px] tabular-nums space-y-1.5">
                {ctxMark !== undefined ? (
                  <>
                    <div className="flex justify-between">
                      <span className="text-[#7c8da6]">Mark Price</span>
                      <span className="text-cyan-300 font-bold">{fmtUsd(ctxMark)}</span>
                    </div>
                    {mkt ? (
                      <>
                        <div className="flex justify-between">
                          <span className="text-[#7c8da6]">1h Regime</span>
                          <span className="text-amber-400 font-bold uppercase">
                            {(mkt.regime_1h || "N/A").replace("_", " ")}
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span className="text-[#7c8da6]">1h ADX / ER</span>
                          <span>
                            {tf1h?.adx_14 !== undefined && tf1h?.adx_14 !== null
                              ? tf1h.adx_14.toFixed(1)
                              : "—"}{" "}
                            /{" "}
                            {tf1h?.efficiency_ratio_20 !== undefined && tf1h?.efficiency_ratio_20 !== null
                              ? tf1h.efficiency_ratio_20.toFixed(2)
                              : "—"}
                          </span>
                        </div>
                      </>
                    ) : (
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">24h Change</span>
                        <span
                          className={
                            (scr?.change_24h_pct ?? 0) >= 0
                              ? "text-emerald-400 font-bold"
                              : "text-red-400 font-bold"
                          }
                        >
                          {scr?.change_24h_pct !== null && scr?.change_24h_pct !== undefined
                            ? `${scr.change_24h_pct >= 0 ? "+" : ""}${scr.change_24h_pct.toFixed(2)}%`
                            : "—"}
                        </span>
                      </div>
                    )}
                    <div className="flex justify-between">
                      <span className="text-[#7c8da6]">Funding APR</span>
                      <span>
                        {ctxFundingApr !== null && ctxFundingApr !== undefined
                          ? `${ctxFundingApr.toFixed(1)}%`
                          : "—"}
                      </span>
                    </div>
                    {mkt ? (
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">L2 Imbalance</span>
                        <span>
                          {(mkt.imbalance_ratio ?? 0) >= 0 ? "+" : ""}
                          {(mkt.imbalance_ratio ?? 0).toFixed(3)}
                        </span>
                      </div>
                    ) : (
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Open Interest</span>
                        <span>
                          {scr?.open_interest_usd ? `$${(scr.open_interest_usd / 1e6).toFixed(1)}M` : "—"}
                        </span>
                      </div>
                    )}
                  </>
                ) : (
                  <div className="text-[#697991]">Menunggu snapshot {symbol}…</div>
                )}
              </div>
            </section>

            {/* 1-Click Paper Copilot */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>1-CLICK PAPER COPILOT</span>
                <span className="text-[10px] text-red-400">PAPER</span>
              </div>
              <div className="p-3 font-mono text-xs space-y-3 tabular-nums">
                {mkt?.regime_1h === "volatile_chop" && (
                  <div className="p-2 border border-amber-500/50 bg-amber-950/30 text-[11px] text-amber-200 font-sans leading-relaxed">
                    Peringatan: {symbol} sedang berada di kondisi <strong>CHOP</strong> (rawan whipsaw stop
                    loss dua arah). Pastikan ukuran posisi kecil atau tunggu kondisi TRENDING.
                  </div>
                )}
                <div className="grid grid-cols-2 gap-1.5">
                  <button
                    type="button"
                    onClick={() => setCopilotSide("LONG")}
                    className={`py-1.5 font-bold border ${
                      copilotSide === "LONG"
                        ? "bg-emerald-600 text-white border-emerald-400"
                        : "bg-[#0c1118] text-[#8b9bb4] border-[#243042]"
                    }`}
                  >
                    LONG {symbol}
                  </button>
                  <button
                    type="button"
                    onClick={() => setCopilotSide("SHORT")}
                    className={`py-1.5 font-bold border ${
                      copilotSide === "SHORT"
                        ? "bg-red-600 text-white border-red-400"
                        : "bg-[#0c1118] text-[#8b9bb4] border-[#243042]"
                    }`}
                  >
                    SHORT {symbol}
                  </button>
                </div>

                {ticketStatus && (
                  <div
                    className={`p-2 text-[11px] border ${
                      ticketTone === "err"
                        ? "border-red-500/50 bg-red-950/40 text-red-300"
                        : ticketTone === "ok"
                          ? "border-emerald-500/50 bg-emerald-950/40 text-emerald-300"
                          : "border-cyan-500/50 bg-cyan-950/35 text-cyan-200"
                    }`}
                  >
                    {ticketStatus}
                  </div>
                )}

                <Button onClick={prepareTicket} disabled={ticketLoading} className="w-full">
                  {ticketLoading ? "PREPARING…" : `PREPARE ${copilotSide} ${symbol}`}
                </Button>

                {ticket && ticket.symbol === symbol && ticket.side === copilotSide && (
                  <div className="p-2.5 bg-[#0f131b] border border-amber-500/50 space-y-2 text-[11px]">
                    <div className="flex justify-between text-amber-400 font-bold">
                      <span>#{ticket.ticket_id.slice(0, 10)}</span>
                      <span>TTL {ticket.ttl_seconds}s</span>
                    </div>
                    <div className="space-y-0.5 text-[#cbd5e1]">
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Mark</span>
                        <span>{fmtUsd(ticket.prepared_mark_price)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-red-400">SL</span>
                        <span className="text-red-300">{fmtUsd(ticket.stop_loss)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-emerald-400">TP</span>
                        <span className="text-emerald-300">{fmtUsd(ticket.take_profit)}</span>
                      </div>
                      <div className="flex justify-between">
                        <span className="text-[#7c8da6]">Margin / Risk</span>
                        <span>
                          {fmtUsd(ticket.margin_required_usd)} / {fmtUsd(ticket.max_loss_usd)}
                        </span>
                      </div>
                    </div>
                    <div className="grid grid-cols-2 gap-1.5 pt-1">
                      <Button size="sm" onClick={confirmTicket} disabled={ticketLoading}>
                        CONFIRM
                      </Button>
                      <Button variant="outline" size="sm" onClick={cancelTicket} disabled={ticketLoading}>
                        CANCEL
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            </section>
          </aside>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}

export default function DeskPage() {
  return (
    <Suspense
      fallback={
        <div className="min-h-screen flex items-center justify-center bg-[#05070a] font-mono text-xs text-[#7c8da6]">
          Memuat AI Research Desk…
        </div>
      }
    >
      <DeskContent />
    </Suspense>
  );
}
