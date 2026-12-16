"use client";

import { useState, useEffect } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  apiDeskDebate,
  apiDeskHistory,
  type DebateResult,
  type DebateRun,
  apiCopilotPrepare,
  apiCopilotConfirm,
  apiCopilotCancel,
  type CopilotTicket,
} from "@/lib/api";

export default function DeskPage() {
  const [symbol, setSymbol] = useState("BTC");
  const [deskMode, setDeskMode] = useState<"deterministic" | "byok">("deterministic");
  const [byokProvider, setByokProvider] = useState("gemini");
  const [strategyProfile, setStrategyProfile] = useState<"regime_filtered" | "baseline_legacy" | "range_mean_reversion">("regime_filtered");
  const [debateResult, setDebateResult] = useState<DebateResult | null>(null);
  const [debateLoading, setDebateLoading] = useState(false);
  const [debateError, setDebateError] = useState("");
  const [debateHistory, setDebateHistory] = useState<DebateRun[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);

  // Copilot ticket state
  const [copilotSymbol, setCopilotSymbol] = useState("BTC");
  const [copilotSide, setCopilotSide] = useState<"LONG" | "SHORT">("LONG");
  const [ticket, setTicket] = useState<CopilotTicket | null>(null);
  const [ticketLoading, setTicketLoading] = useState(false);
  const [ticketStatus, setTicketStatus] = useState("");
  const [confirmToken, setConfirmToken] = useState("");

  const runDebate = async () => {
    setDebateLoading(true);
    setDebateResult(null);
    setDebateError("");
    try {
      const data = await apiDeskDebate({
        symbol: symbol.toUpperCase(),
        mode: deskMode,
        provider: deskMode === "byok" ? byokProvider : undefined,
        strategy_profile: strategyProfile,
        leverage: 3.0,
      });
      setDebateResult(data);
    } catch (err: any) {
      setDebateError(err.detail || "Debat gagal");
    } finally {
      setDebateLoading(false);
    }
  };

  useEffect(() => {
    let mounted = true;
    apiDeskHistory(50)
      .then((data) => {
        if (mounted) setDebateHistory(data);
      })
      .catch(() => {
        if (mounted) setHistoryLoading(false);
      })
      .finally(() => {
        if (mounted) setHistoryLoading(false);
      });
    return () => {
      mounted = false;
    };
  }, []);

  const prepareTicket = async () => {
    setTicketLoading(true);
    setTicketStatus("");
    setTicket(null);
    try {
      const data = await apiCopilotPrepare({ symbol: copilotSymbol.toUpperCase(), side: copilotSide, leverage: 3.0 });
      setTicket(data);
      setConfirmToken(data.confirm_token);
      setTicketStatus(`Tiket ${data.ticket_id} siap dikonfirmasi (TTL 5 menit).`);
    } catch (err: any) {
      setTicketStatus(err.detail || "Gagal menyiapkan tiket");
    } finally {
      setTicketLoading(false);
    }
  };

  const confirmTicket = async () => {
    if (!ticket) return;
    try {
      const data = await apiCopilotConfirm({
        ticket_id: ticket.ticket_id,
        confirm_token: ticket.confirm_token,
      });
      setTicketStatus("Tiket dikonfirmasi (paper trade disimulasikan).");
      setTicket(null);
    } catch (err: any) {
      setTicketStatus(err.detail || "Gagal mengonfirmasi tiket");
    }
  };

  const cancelTicket = async () => {
    if (!ticket) return;
    try {
      await apiCopilotCancel({ ticket_id: ticket.ticket_id, confirm_token: ticket.confirm_token });
      setTicketStatus("Tiket dibatalkan.");
      setTicket(null);
      setConfirmToken("");
    } catch (err: any) {
      setTicketStatus(err.detail || "Gagal membatalkan tiket");
    }
  };

  const verdictBadge = (verdict: string) => {
    const colors: Record<string, string> = {
      PROCEED: "bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400",
      CAUTION: "bg-orange-100 text-orange-800 dark:bg-orange-900/30 dark:text-orange-400",
      VETO: "bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400",
    };
    return (
      <span className={`px-2 py-0.5 rounded text-xs font-medium ${colors[verdict] || ""}`}>
        {verdict}
      </span>
    );
  };

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />
      <main className="max-w-7xl mx-auto p-6">
        <div className="mb-8">
          <h1 className="text-2xl font-bold">AI Trading Desk</h1>
          <p className="text-muted-foreground text-sm">
            Jalankan debat analis (Analyst → Bear Skeptic) lalu RiskGate. Semua keputusan eksekusi
            melewati aturan risiko yang dikodekan keras — tidak pernah diserahkan ke LLM.
          </p>
        </div>

        <div className="grid lg:grid-cols-3 gap-6">
          {/* Left: Debate Runner */}
          <Card className="lg:col-span-2">
            <CardHeader>
              <CardTitle>Jalankan Analisis</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4">
              {debateError && (
                <div className="mb-2 p-3 rounded-md border border-destructive/50 bg-destructive/10 text-destructive text-sm">{debateError}</div>
              )}
              <div className="grid sm:grid-cols-4 gap-3 items-end">
                <Input
                  label="Simbol"
                  value={symbol}
                  onChange={(e) => setSymbol(e.target.value.toUpperCase())}
                  placeholder="BTC"
                />
                <div className="space-y-1">
                  <label className="text-xs font-medium">Mode AI</label>
                  <select
                    value={deskMode}
                    onChange={(e) => setDeskMode(e.target.value as "deterministic" | "byok")}
                    className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
                  >
                    <option value="deterministic">Deterministic (Gratis)</option>
                    <option value="byok">BYOK LLM</option>
                  </select>
                </div>
                {deskMode === "byok" ? (
                  <div className="space-y-1">
                    <label className="text-xs font-medium">Provider BYOK</label>
                    <select
                      value={byokProvider}
                      onChange={(e) => setByokProvider(e.target.value)}
                      className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
                    >
                      <option value="gemini">Gemini</option>
                      <option value="openai">OpenAI</option>
                      <option value="deepseek">DeepSeek</option>
                      <option value="ollama">Ollama</option>
                    </select>
                  </div>
                ) : (
                  <div className="space-y-1">
                    <label className="text-xs font-medium">Profil Strategi</label>
                    <select
                      value={strategyProfile}
                      onChange={(e) => setStrategyProfile(e.target.value as any)}
                      className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
                    >
                      <option value="regime_filtered">regime_filtered</option>
                      <option value="baseline_legacy">baseline_legacy</option>
                      <option value="range_mean_reversion">range_mean_reversion</option>
                    </select>
                  </div>
                )}
                <Button onClick={runDebate} disabled={debateLoading} className="w-full">
                  {debateLoading ? "Menjalankan…" : "Jalankan Debat"}
                </Button>
              </div>
              {debateResult && (
                <div className="space-y-3">
                  <div className="grid sm:grid-cols-3 gap-3 text-xs">
                    <div className="p-3 rounded border border-gray-200 dark:border-gray-700">
                      <div className="font-semibold mb-1">Stage 1: Analyst</div>
                      <div className="font-mono">{debateResult.analyst?.stance ?? "—"}</div>
                      <p className="text-muted-foreground mt-1">{debateResult.analyst?.thesis ?? ""}</p>
                    </div>
                    <div className="p-3 rounded border border-gray-200 dark:border-gray-700">
                      <div className="font-semibold mb-1">Stage 2: Bear Skeptic</div>
                      <div>{verdictBadge(debateResult.verdict)}</div>
                      <p className="text-muted-foreground mt-1">{debateResult.skeptic?.thesis ?? ""}</p>
                    </div>
                    <div className="p-3 rounded border border-gray-200 dark:border-gray-700">
                      <div className="font-semibold mb-1">Stage 3: Hardcoded RiskGate</div>
                      <div className={`font-mono font-bold ${debateResult.decision?.approved ? "text-green-600" : "text-red-600"}`}>
                        {debateResult.decision?.approved ? "APPROVED (PAPER)" : "REJECTED"}
                      </div>
                      <p className="text-muted-foreground mt-1">
                        {(debateResult.decision?.rejection_reasons || []).join("; ") || "Lolos seluruh aturan risiko."}
                      </p>
                    </div>
                  </div>
                  <div className="bg-gray-900 dark:bg-gray-950 p-4 rounded-lg text-xs font-mono overflow-x-auto text-green-400 max-h-72 overflow-y-auto">
                    {JSON.stringify(debateResult, null, 2)}
                  </div>
                </div>
              )}
              <p className="text-xs text-muted-foreground">
                Verifikasi: semua keputusan eksekusi melewati RiskGate (SL wajib, risk ≤ 2%,
                R:R ≥ 2.0, leverage ≤ 10x, daily DD ≤ 5%). Tidak ada eksekusi uang asli.
              </p>
            </CardContent>
          </Card>

          {/* Right: Copilot Ticket */}
          <Card>
            <CardHeader>
              <CardTitle>1-Click Paper Copilot</CardTitle>
              <CardDescription>Siapkan tiket konfirmasi untuk trade paper.</CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid md:grid-cols-2 gap-4">
                <Input
                  label="Simbol"
                  value={copilotSymbol}
                  onChange={(e) => setCopilotSymbol(e.target.value.toUpperCase())}
                  placeholder="BTC"
                />
                <select
                  value={copilotSide}
                  onChange={(e) => setCopilotSide(e.target.value as "LONG" | "SHORT")}
                  className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
                >
                  <option value="LONG">LONG</option>
                  <option value="SHORT">SHORT</option>
                </select>
              </div>
              {ticketStatus && (
                <div className={`p-3 rounded-md text-sm ${
                  ticketStatus.includes("Gagal") || ticketStatus.includes("gagal")
                    ? "border border-destructive/50 bg-destructive/10 text-destructive"
                    : ticketStatus.includes("dikonfirmasi") || ticketStatus.includes("dibatalkan")
                      ? "border border-green-200 bg-green-50 text-green-800"
                      : "border border-blue-200 bg-blue-50 text-blue-800"
                }`}>{ticketStatus}</div>
              )}
              <div className="flex gap-2">
                <Button onClick={prepareTicket} disabled={ticketLoading} className="w-auto">
                  {ticketLoading ? "Menyiapkan…" : "Siapkan Tiket"}
                </Button>
                {ticket && (
                  <>
                    <Button onClick={confirmTicket} variant="default" className="w-auto" disabled={!ticket.confirm_token}>
                      Konfirmasi Paper
                    </Button>
                    <Button onClick={cancelTicket} variant="outline" className="w-auto">
                      Batalkan
                    </Button>
                  </>
                )}
              </div>
              {ticket && (
                <div className="bg-orange-50 dark:bg-orange-900/20 border border-orange-100 dark:border-orange-800/30 rounded-lg p-4">
                  <h4 className="text-sm font-semibold text-orange-800 dark:text-orange-400 mb-2">
                    Tiket #{ticket.ticket_id}
                  </h4>
                  <div className="space-y-2 text-xs text-muted-foreground">
                    <div>Simbol: {ticket.symbol} • Sisi: {ticket.side}</div>
                    <div>Status: {ticket.status}</div>
                    <div>TTL: {ticket.ttl_seconds} detik</div>
                    <div className="text-orange-600 dark:text-orange-400 font-medium">
                      Paper only — tidak ada eksekusi uang asli
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="mt-8">
          <Card>
            <CardHeader>
              <CardTitle>Riwayat Debat</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-gray-200 dark:border-gray-700">
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Simbol</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Stance</th>
                      <th className="text-center pb-3 text-gray-500 dark:text-gray-400 font-medium">Verdict</th>
                      <th className="text-left pb-3 text-gray-500 dark:text-gray-400 font-medium">Waktu</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-gray-200 dark:divide-gray-700">
                    {historyLoading ? (
                      <tr><td colSpan={4} className="pb-4 text-center text-sm text-muted-foreground">Memuat riwayat…</td></tr>
                    ) : debateHistory.length === 0 ? (
                      <tr><td colSpan={4} className="pb-4 text-center text-sm text-muted-foreground">Belum ada riwayat debat</td></tr>
                    ) : (
                      debateHistory.map((d) => (
                        <tr key={`${d.symbol}-${d.created_at}`} className="hover:bg-gray-50 dark:hover:bg-gray-800/50">
                          <td className="pb-3 font-medium">{d.symbol}</td>
                          <td className="pb-3">{d.stance}</td>
                          <td className="text-center pb-3">{verdictBadge(d.verdict)}</td>
                          <td className="pb-3 text-xs text-muted-foreground font-mono">{d.created_at}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>
        </div>
      </main>
    </div>
  );
}
