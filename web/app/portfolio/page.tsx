"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import { fmtUsd } from "@/lib/formatters";
import Link from "next/link";
import { useCallback, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { EquityCurveChart } from "@/components/equity-curve-chart";
import { Button } from "@/components/ui/button";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiPortfolio,
  apiPortfolioReset,
  apiPortfolioMarkToMarket,
  apiPortfolioSaveJournal,
  apiClosePosition,
  apiSetKillSwitch,
  type Portfolio,
  type ClosedTrade,
  type PaperPosition,
} from "@/lib/api";

const STRATEGY_TAGS = [
  "regime_filtered",
  "whale_follow",
  "trend_breakout",
  "mean_reversion",
  "funding_carry",
  "manual",
] as const;

const EMOTION_TAGS = ["disciplined", "confident", "cautious", "hesitant", "fomo"] as const;

export default function PortfolioPage() {
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [authNeeded, setAuthNeeded] = useState(false);
  const [notice, setNotice] = useState("");
  const [noticeTone, setNoticeTone] = useState<"ok" | "err" | "info">("info");
  const [syncing, setSyncing] = useState(false);

  // Journal editor modal state
  const [editingTrade, setEditingTrade] = useState<ClosedTrade | null>(null);
  const [jStrategy, setJStrategy] = useState("manual");
  const [jEmotion, setJEmotion] = useState("disciplined");
  const [jNotes, setJNotes] = useState("");
  const [jSaving, setJSaving] = useState(false);

  const loadPortfolio = useCallback(async () => {
    try {
      const data = await apiPortfolio();
      setPortfolio(data);
      setError("");
      setAuthNeeded(false);
    } catch (err: unknown) {
      setPortfolio(null);
      setAuthNeeded(apiErrorStatus(err) === 401);
      setError(
        apiErrorStatus(err) === 401
          ? "Silakan login untuk mengakses akun paper trading Anda."
          : apiErrorDetail(err) || "Tidak dapat memuat portofolio dari backend."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useDataRefresh(loadPortfolio);

  const handleMarkToMarket = async () => {
    setSyncing(true);
    setNotice("");
    try {
      const res = await apiPortfolioMarkToMarket();
      if (res.auto_closed_count > 0) {
        const summary = res.closed_trades
          .map((t) => `${t.symbol} ${t.side} (${t.close_reason}, PnL ${fmtUsd(t.realized_pnl_usd)})`)
          .join("; ");
        setNoticeTone("ok");
        setNotice(`SL/TP/Liq Engine menutup otomatis ${res.auto_closed_count} posisi: ${summary}`);
      } else {
        setNoticeTone("info");
        setNotice(
          `Sinkronisasi SL/TP selesai: ${res.checked_positions} posisi terbuka dievaluasi terhadap harga live, tidak ada level SL/TP/Liq yang tersentuh.`
        );
      }
      await loadPortfolio();
    } catch (err: unknown) {
      setNoticeTone("err");
      setNotice(apiErrorDetail(err) || "Gagal mengevaluasi SL/TP/Liquidation.");
    } finally {
      setSyncing(false);
    }
  };

  const handleReset = async () => {
    if (
      !window.confirm(
        "Reset simulasi paper trading ke modal awal ($10,000)? Semua posisi terbuka, riwayat trade, dan jurnal akan dibersihkan."
      )
    ) {
      return;
    }
    try {
      await apiPortfolioReset();
      setNoticeTone("info");
      setNotice("Akun paper trading berhasil direset ke modal awal.");
      await loadPortfolio();
    } catch (err: unknown) {
      setNoticeTone("err");
      setNotice(apiErrorDetail(err) || "Gagal mereset simulasi paper.");
    }
  };

  const handleClosePosition = async (positionId: number) => {
    try {
      const res = await apiClosePosition(positionId);
      setNoticeTone("ok");
      setNotice(
        `Posisi ${res.symbol} ditutup (paper). Realized PnL: ${
          Number(res.realized_pnl_usd) >= 0 ? "+" : ""
        }${fmtUsd(Number(res.realized_pnl_usd))}.`
      );
      await loadPortfolio();
    } catch (err: unknown) {
      setNoticeTone("err");
      setNotice(apiErrorDetail(err) || "Gagal menutup posisi paper.");
    }
  };

  const handleToggleKillSwitch = async () => {
    if (!portfolio) return;
    try {
      const res = await apiSetKillSwitch(!portfolio.kill_switch_active);
      setNoticeTone(res.kill_switch_active ? "err" : "ok");
      setNotice(
        res.kill_switch_active
          ? "Kill-Switch diaktifkan — tiket order baru diblokir."
          : "Kill-Switch dinonaktifkan."
      );
      await loadPortfolio();
    } catch (err: unknown) {
      setNoticeTone("err");
      setNotice(apiErrorDetail(err) || "Gagal mengubah status Kill-Switch.");
    }
  };

  const openJournalEditor = (trade: ClosedTrade) => {
    setEditingTrade(trade);
    setJStrategy(trade.journal?.strategy_tag || "manual");
    setJEmotion(trade.journal?.emotion_tag || "disciplined");
    setJNotes(trade.journal?.notes || "");
  };

  const handleSaveJournal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingTrade?.id) return;
    setJSaving(true);
    try {
      await apiPortfolioSaveJournal(editingTrade.id, {
        strategy_tag: jStrategy,
        emotion_tag: jEmotion,
        notes: jNotes,
      });
      setEditingTrade(null);
      setNoticeTone("ok");
      setNotice(`Jurnal trade #${editingTrade.id} (${editingTrade.symbol}) berhasil disimpan.`);
      await loadPortfolio();
    } catch (err: unknown) {
      setNoticeTone("err");
      setNotice(apiErrorDetail(err) || "Gagal menyimpan jurnal trade.");
    } finally {
      setJSaving(false);
    }
  };

  const handleExportCsv = () => {
    const tradesList: ClosedTrade[] = portfolio?.recent_trades || [];
    if (tradesList.length === 0) return;
    const header = "symbol,side,realized_pnl_usd,total_fee_usd,close_reason,strategy_tag,emotion_tag,notes,closed_at_utc";
    const rows = tradesList.map((t) =>
      [
        t.symbol,
        t.side,
        t.realized_pnl_usd,
        t.total_fee_usd,
        t.close_reason,
        t.journal?.strategy_tag || "",
        t.journal?.emotion_tag || "",
        JSON.stringify(t.journal?.notes || ""),
        t.closed_at_utc,
      ].join(",")
    );
    const blob = new Blob([[header, ...rows].join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "asteria_paper_trades_journal.csv";
    link.click();
    URL.revokeObjectURL(url);
  };

  const positions: PaperPosition[] = portfolio?.positions || [];
  const trades: ClosedTrade[] = portfolio?.recent_trades || [];
  const perf = portfolio?.performance;
  const equityCurve = portfolio?.equity_curve || [];
  const unrealized = positions.reduce((s, p) => s + p.unrealized_pnl_usd, 0);
  const totalEquity = portfolio ? portfolio.equity_usd ?? portfolio.cash_balance : 0;
  const netPnl = portfolio ? totalEquity - portfolio.initial_equity : 0;
  const riskCfg = portfolio?.risk_config || {};

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              PAPER PORTFOLIO, AUTO SL/TP ENGINE &amp; TRADE JOURNAL
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Simulasi isolated margin + evaluasi otomatis Stop Loss / Take Profit / Liquidation, kurva ekuitas live &amp; jurnal trade per-user.
            </div>
          </div>
          {portfolio && (
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={handleMarkToMarket} disabled={syncing}>
                {syncing ? "EVALUATING…" : "SYNC SL/TP NOW"}
              </Button>
              <Button
                variant={portfolio.kill_switch_active ? "destructive" : "outline"}
                size="sm"
                onClick={handleToggleKillSwitch}
                className={
                  portfolio.kill_switch_active
                    ? ""
                    : "border-red-500/60 bg-[#1a0d10] text-red-300 hover:bg-red-950/80"
                }
              >
                {portfolio.kill_switch_active ? "KILL-SWITCH AKTIF" : "AKTIFKAN KILL-SWITCH"}
              </Button>
              <Button variant="outline" size="sm" onClick={handleReset}>
                RESET PAPER ($10K)
              </Button>
            </div>
          )}
        </div>

        {notice && (
          <div
            className={`p-2.5 border font-mono text-xs ${
              noticeTone === "err"
                ? "border-red-500/50 bg-red-950/40 text-red-300"
                : noticeTone === "ok"
                  ? "border-emerald-500/50 bg-emerald-950/35 text-emerald-300"
                  : "border-cyan-500/40 bg-cyan-950/35 text-cyan-200"
            }`}
          >
            {notice}
          </div>
        )}

        {loading ? (
          <div className="terminal-panel p-10 text-center font-mono text-xs text-[#7c8da6]">
            Memuat portofolio paper…
          </div>
        ) : error || !portfolio ? (
          <div className="terminal-panel p-6 font-mono text-xs space-y-3">
            <div className="text-amber-400 font-bold">Portofolio Paper Belum Dapat Diakses</div>
            <div className="text-[#9fb0c7]">{error}</div>
            <div className="flex gap-2">
              {authNeeded ? (
                <Link href="/login">
                  <Button size="sm">LOGIN KE ASTERIA</Button>
                </Link>
              ) : (
                <Button size="sm" onClick={loadPortfolio}>
                  COBA LAGI
                </Button>
              )}
            </div>
          </div>
        ) : (
          <>
            {/* KPI Strip */}
            <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 font-mono tabular-nums">
              <div className="terminal-panel p-3">
                <div className="text-[10px] text-[#7c8da6]">TOTAL EQUITY</div>
                <div className="text-xl font-bold text-cyan-300 mt-1">{fmtUsd(totalEquity)}</div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  Peak: {fmtUsd(portfolio.peak_equity)}
                </div>
              </div>
              <div className="terminal-panel p-3">
                <div className="text-[10px] text-[#7c8da6]">FREE CASH BALANCE</div>
                <div className="text-xl font-bold text-[#e6edf3] mt-1">
                  {fmtUsd(portfolio.cash_balance)}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  Initial: {fmtUsd(portfolio.initial_equity)}
                </div>
              </div>
              <div className="terminal-panel p-3">
                <div className="text-[10px] text-[#7c8da6]">UNREALIZED PNL</div>
                <div
                  className={`text-xl font-bold mt-1 ${
                    unrealized >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {unrealized >= 0 ? "+" : ""}
                  {fmtUsd(unrealized)}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">{positions.length} open positions</div>
              </div>
              <div className="terminal-panel p-3">
                <div className="text-[10px] text-[#7c8da6]">NET PNL VS INITIAL</div>
                <div
                  className={`text-xl font-bold mt-1 ${
                    netPnl >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {netPnl >= 0 ? "+" : ""}
                  {fmtUsd(netPnl)}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  {perf?.total_trades ?? trades.length} closed trades
                </div>
              </div>
              <div className="terminal-panel p-3">
                <div className="text-[10px] text-[#7c8da6]">KILL-SWITCH STATUS</div>
                <div
                  className={`text-xl font-bold mt-1 ${
                    portfolio.kill_switch_active ? "text-red-400" : "text-emerald-400"
                  }`}
                >
                  {portfolio.kill_switch_active ? "TRIGGERED" : "ARMED"}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">Daily DD limit: 5.0%</div>
              </div>
            </div>

            {/* Equity Curve + Performance Analytics */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
              <section className="xl:col-span-7 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>CUMULATIVE PAPER EQUITY CURVE</span>
                  <span className="text-[10px] text-[#8b9bb4]">
                    {equityCurve.length} POINTS · BASE {fmtUsd(portfolio.initial_equity)}
                  </span>
                </div>
                <div className="p-2 bg-[#070a0f]">
                  <EquityCurveChart
                    points={equityCurve}
                    initialEquity={portfolio.initial_equity}
                  />
                </div>
              </section>

              <section className="xl:col-span-5 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>REALIZED PERFORMANCE METRICS</span>
                  <span className="text-[10px] text-cyan-300">
                    {perf?.total_trades ?? 0} TRADES
                  </span>
                </div>
                <div className="p-3 font-mono text-xs tabular-nums space-y-2.5">
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">WIN RATE</div>
                      <div className="text-sm font-bold text-[#e6edf3]">
                        {(perf?.win_rate_pct ?? 0).toFixed(1)}%
                      </div>
                      <div className="text-[10px] text-[#697991]">
                        {perf?.wins ?? 0}W / {perf?.losses ?? 0}L
                      </div>
                    </div>
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">PROFIT FACTOR</div>
                      <div className="text-sm font-bold text-cyan-300">
                        {perf?.profit_factor !== null && perf?.profit_factor !== undefined
                          ? perf.profit_factor.toFixed(2)
                          : "—"}
                      </div>
                      <div className="text-[10px] text-[#697991]">Gross W / L</div>
                    </div>
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">EXPECTANCY</div>
                      <div
                        className={`text-sm font-bold ${
                          (perf?.expectancy_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        {(perf?.expectancy_usd ?? 0) >= 0 ? "+" : ""}
                        {fmtUsd(perf?.expectancy_usd ?? 0)}
                      </div>
                      <div className="text-[10px] text-[#697991]">Per trade</div>
                    </div>
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">MAX DRAWDOWN</div>
                      <div className="text-sm font-bold text-amber-300">
                        -{(perf?.max_drawdown_pct ?? 0).toFixed(2)}%
                      </div>
                    </div>
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">TOTAL FEES</div>
                      <div className="text-sm font-bold text-[#cbd5e1]">
                        -{fmtUsd(perf?.total_fees_usd ?? 0)}
                      </div>
                    </div>
                    <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                      <div className="text-[9px] text-[#7c8da6]">REALIZED NET</div>
                      <div
                        className={`text-sm font-bold ${
                          (perf?.net_realized_pnl_usd ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        {(perf?.net_realized_pnl_usd ?? 0) >= 0 ? "+" : ""}
                        {fmtUsd(perf?.net_realized_pnl_usd ?? 0)}
                      </div>
                    </div>
                  </div>

                  {/* Close Reason Breakdown */}
                  <div className="pt-2 border-t border-[#18202c] flex flex-wrap gap-1.5 text-[10px]">
                    <span className="text-[#7c8da6]">EXITS:</span>
                    {Object.keys(perf?.close_reason_counts || {}).length === 0 ? (
                      <span className="text-[#697991]">Belum ada trade tertutup</span>
                    ) : (
                      Object.entries(perf?.close_reason_counts || {}).map(([reason, cnt]) => (
                        <span
                          key={reason}
                          className="px-1.5 py-0.5 bg-[#111722] border border-[#243042] text-[#cbd5e1]"
                        >
                          {reason}: <strong className="text-amber-400">{cnt}</strong>
                        </span>
                      ))
                    )}
                  </div>
                </div>
              </section>
            </div>

            {/* Open Positions + Risk Corridor */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
              <section className="xl:col-span-8 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5">
                  OPEN PAPER POSITIONS ({positions.length}) — AUTO SL/TP/LIQ MONITORED
                </div>
                <div className="overflow-x-auto font-mono text-xs tabular-nums">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                        <th className="text-left px-3 py-2">SYMBOL</th>
                        <th className="text-left px-2 py-2">SIDE</th>
                        <th className="text-right px-2 py-2">SIZE</th>
                        <th className="text-right px-2 py-2">ENTRY / MARK</th>
                        <th className="text-right px-2 py-2">SL / TP</th>
                        <th className="text-right px-2 py-2">MARGIN</th>
                        <th className="text-right px-2 py-2">UNREALIZED</th>
                        <th className="text-right px-3 py-2">ACTION</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {positions.length === 0 ? (
                        <tr>
                          <td colSpan={8} className="px-3 py-6 text-center text-[#697991]">
                            Tidak ada posisi terbuka. Gunakan Crypto Desk atau AI Desk untuk membuka tiket paper.
                          </td>
                        </tr>
                      ) : (
                        positions.map((p) => (
                          <tr key={p.id} className="hover:bg-[#111722]">
                            <td className="px-3 py-2 font-bold text-amber-400">{p.symbol}-PERP</td>
                            <td
                              className={`px-2 py-2 font-bold ${
                                p.side === "LONG" ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              {p.side}
                            </td>
                            <td className="px-2 py-2 text-right">
                              {p.size_coins.toFixed(4)} {p.symbol}
                            </td>
                            <td className="px-2 py-2 text-right text-[11px]">
                              <div>{fmtUsd(p.entry_price)}</div>
                              <div className={p.mark_stale ? "text-amber-300" : "text-cyan-300"}>
                                {fmtUsd(p.mark_price ?? p.entry_price)}
                                {p.mark_stale && (
                                  <span className="ml-1 px-1 py-0.5 text-[9px] bg-amber-950/60 border border-amber-500/50 text-amber-300">
                                    KEDALUWARSA
                                  </span>
                                )}
                              </div>
                            </td>
                            <td className="px-2 py-2 text-right text-[11px]">
                              <span className="text-red-300">{fmtUsd(p.stop_loss)}</span>
                              <span className="text-[#55647a]"> / </span>
                              <span className="text-emerald-300">{fmtUsd(p.take_profit)}</span>
                            </td>
                            <td className="px-2 py-2 text-right">{fmtUsd(p.margin_locked_usd)}</td>
                            <td
                              className={`px-2 py-2 text-right font-bold ${
                                p.unrealized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              <div>
                                {p.unrealized_pnl_usd >= 0 ? "+" : ""}
                                {fmtUsd(p.unrealized_pnl_usd)}
                              </div>
                              {typeof p.funding_usd === "number" && Number.isFinite(p.funding_usd) && (
                                <div
                                  className={`text-[10px] font-normal ${
                                    p.funding_usd > 0
                                      ? "text-emerald-400"
                                      : p.funding_usd < 0
                                        ? "text-red-400"
                                        : "text-[#8b9bb4]"
                                  }`}
                                >
                                  Fnd {p.funding_usd > 0 ? "+" : p.funding_usd < 0 ? "-" : ""}
                                  {fmtUsd(Math.abs(p.funding_usd), 4)}
                                </div>
                              )}
                            </td>
                            <td className="px-3 py-2 text-right">
                              <Button variant="outline" size="sm" onClick={() => handleClosePosition(p.id)}>
                                CLOSE
                              </Button>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="xl:col-span-4 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>SERVER RISK CORRIDOR</span>
                  <Link href="/settings" className="text-[10px] text-cyan-400 hover:underline">
                    EDIT →
                  </Link>
                </div>
                <div className="p-3 font-mono text-xs tabular-nums space-y-2">
                  <div className="flex justify-between py-1 border-b border-[#141a24]">
                    <span className="text-[#8b9bb4]">Max Risk / Trade</span>
                    <span className="text-cyan-300 font-bold">
                      {((riskCfg.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2)}% (cap ≤ 2.0%)
                    </span>
                  </div>
                  <div className="flex justify-between py-1 border-b border-[#141a24]">
                    <span className="text-[#8b9bb4]">Max Leverage</span>
                    <span className="text-[#e6edf3] font-bold">
                      {(riskCfg.max_leverage ?? 10.0).toFixed(1)}x (cap ≤ 10.0x)
                    </span>
                  </div>
                  <div className="flex justify-between py-1 border-b border-[#141a24]">
                    <span className="text-[#8b9bb4]">Min Risk:Reward</span>
                    <span className="text-[#e6edf3] font-bold">
                      {(riskCfg.min_risk_reward ?? 2.0).toFixed(1)} (min ≥ 2.0)
                    </span>
                  </div>
                  <div className="flex justify-between py-1 border-b border-[#141a24]">
                    <span className="text-[#8b9bb4]">Auto SL/TP/Liq Engine</span>
                    <span className="text-emerald-400 font-bold">ACTIVE (30s)</span>
                  </div>
                  <div className="flex justify-between py-1">
                    <span className="text-[#8b9bb4]">Live Money Execution</span>
                    <span className="text-red-400 font-bold">HARD DISABLED</span>
                  </div>
                </div>
              </section>
            </div>

            {/* Closed Trades Ledger + Trade Journal */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>CLOSED PAPER TRADE LEDGER &amp; JOURNAL ({trades.length})</span>
                <Button variant="outline" size="sm" onClick={handleExportCsv} disabled={trades.length === 0}>
                  EXPORT CSV
                </Button>
              </div>
              <div className="overflow-x-auto font-mono text-xs tabular-nums">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                      <th className="text-left px-3 py-2">SYMBOL</th>
                      <th className="text-left px-2 py-2">SIDE</th>
                      <th className="text-right px-2 py-2">REALIZED PNL</th>
                      <th className="text-right px-2 py-2">FEES</th>
                      <th className="text-left px-2 py-2">EXIT REASON</th>
                      <th className="text-left px-2 py-2">TRADE JOURNAL</th>
                      <th className="text-right px-3 py-2">CLOSED UTC</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#141a24]">
                    {trades.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="px-3 py-6 text-center text-[#697991]">
                          Belum ada riwayat trade paper yang ditutup.
                        </td>
                      </tr>
                    ) : (
                      trades.map((t, idx) => (
                        <tr key={`${t.id ?? idx}-${t.closed_at_utc}`} className="hover:bg-[#111722]">
                          <td className="px-3 py-2 font-bold text-amber-400">{t.symbol}-PERP</td>
                          <td className={t.side === "LONG" ? "px-2 py-2 text-emerald-400" : "px-2 py-2 text-red-400"}>
                            {t.side}
                          </td>
                          <td
                            className={`px-2 py-2 text-right font-bold ${
                              t.realized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {t.realized_pnl_usd >= 0 ? "+" : ""}
                            {fmtUsd(t.realized_pnl_usd)}
                          </td>
                          <td className="px-2 py-2 text-right text-[#9fb0c7]">-{fmtUsd(t.total_fee_usd)}</td>
                          <td className="px-2 py-2">
                            <span className="px-1.5 py-0.5 text-[10px] bg-[#141b26] border border-[#243042] text-[#cbd5e1]">
                              {t.close_reason}
                            </span>
                          </td>
                          <td className="px-2 py-2 max-w-[260px]">
                            <div className="flex items-center justify-between gap-2">
                              <div className="min-w-0">
                                {t.journal ? (
                                  <>
                                    <div className="flex items-center gap-1 text-[10px]">
                                      <span className="px-1 bg-cyan-950/70 border border-cyan-500/40 text-cyan-300">
                                        {t.journal.strategy_tag}
                                      </span>
                                      <span className="px-1 bg-[#141a24] border border-[#243042] text-[#a7b7ce]">
                                        {t.journal.emotion_tag}
                                      </span>
                                    </div>
                                    {t.journal.notes && (
                                      <div className="text-[11px] text-[#9fb0c7] truncate mt-0.5">
                                        {t.journal.notes}
                                      </div>
                                    )}
                                  </>
                                ) : (
                                  <span className="text-[10px] text-[#697991]">Belum ada catatan</span>
                                )}
                              </div>
                              {t.id !== undefined && (
                                <button
                                  type="button"
                                  onClick={() => openJournalEditor(t)}
                                  className="shrink-0 px-1.5 py-0.5 bg-[#111722] border border-[#2b3648] hover:border-amber-500 text-[10px] text-amber-300 font-bold"
                                >
                                  {t.journal ? "EDIT" : "+ NOTE"}
                                </button>
                              )}
                            </div>
                          </td>
                          <td className="px-3 py-2 text-right text-[#7c8da6]">
                            {t.closed_at_utc.replace("T", " ").slice(5, 19)}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </main>

      {/* Trade Journal Modal */}
      {editingTrade && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => setEditingTrade(null)}
        >
          <div
            className="w-full max-w-lg bg-[#0a0d12] border border-amber-500/60 font-mono"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="terminal-panel-header px-3 py-2 flex items-center justify-between">
              <span>
                TRADE JOURNAL — {editingTrade.symbol}-PERP ({editingTrade.side} · {editingTrade.close_reason})
              </span>
              <button
                type="button"
                onClick={() => setEditingTrade(null)}
                className="text-[10px] text-[#8b9bb4] hover:text-[#e6edf3]"
              >
                ESC
              </button>
            </div>
            <form onSubmit={handleSaveJournal} className="p-4 space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-[10px] text-[#7c8da6] mb-1">STRATEGY TAG</label>
                  <select
                    value={jStrategy}
                    onChange={(e) => setJStrategy(e.target.value)}
                    className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                  >
                    {STRATEGY_TAGS.map((tg) => (
                      <option key={tg} value={tg}>
                        {tg}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-[10px] text-[#7c8da6] mb-1">EXECUTION STATE</label>
                  <select
                    value={jEmotion}
                    onChange={(e) => setJEmotion(e.target.value)}
                    className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                  >
                    {EMOTION_TAGS.map((tg) => (
                      <option key={tg} value={tg}>
                        {tg}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div>
                <label className="block text-[10px] text-[#7c8da6] mb-1">
                  THESIS, EXECUTION NOTES &amp; LESSONS LEARNED
                </label>
                <textarea
                  rows={4}
                  value={jNotes}
                  onChange={(e) => setJNotes(e.target.value)}
                  placeholder="Catat alasan entry, kondisi rezim, apakah sesuai aturan RiskGate, dan evaluasi pasca-trade…"
                  className="w-full p-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
                />
              </div>
              <div className="flex justify-end gap-2 pt-1">
                <Button type="button" variant="outline" size="sm" onClick={() => setEditingTrade(null)}>
                  BATAL
                </Button>
                <Button type="submit" size="sm" disabled={jSaving}>
                  {jSaving ? "SAVING…" : "SIMPAN JURNAL"}
                </Button>
              </div>
            </form>
          </div>
        </div>
      )}

      <StatusBar />
    </div>
  );
}
