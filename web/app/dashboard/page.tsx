"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import {
  apiMarketsOverview,
  apiPortfolio,
  apiResearchReports,
  type OverviewResponse,
  type Portfolio,
  type ResearchReport,
} from "@/lib/api";

function fmtUsd(val: number | null | undefined, digits = 2): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  return "$" + val.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtCompactUsd(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

function regimePill(regime: string | null | undefined) {
  const key = (regime || "").toLowerCase();
  if (key === "trending") {
    return "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40";
  }
  if (key === "ranging") {
    return "bg-cyan-950/70 text-cyan-300 border border-cyan-500/40";
  }
  if (key === "volatile_chop") {
    return "bg-amber-950/70 text-amber-300 border border-amber-500/40";
  }
  return "bg-[#141a24] text-[#8b9bb4] border border-[#243042]";
}

function PulseGauge({ score, label }: { score: number; label: string }) {
  const clamped = Math.max(0, Math.min(100, score));
  // Semicircle from 180deg (left) to 0deg (right)
  const angleRad = Math.PI * (1 - clamped / 100);
  const cx = 100;
  const cy = 92;
  const r = 72;
  const nx = cx + r * Math.cos(angleRad);
  const ny = cy - r * Math.sin(angleRad);
  const color = clamped >= 55 ? "#10b981" : clamped >= 35 ? "#f59e0b" : "#22d3ee";

  return (
    <div className="flex flex-col items-center">
      <svg viewBox="0 0 200 112" className="w-full max-w-[210px] h-auto overflow-visible">
        <path
          d="M 28 92 A 72 72 0 0 1 172 92"
          fill="none"
          stroke="#1b2432"
          strokeWidth="12"
          strokeLinecap="butt"
        />
        <path
          d="M 28 92 A 72 72 0 0 1 78 24"
          fill="none"
          stroke="#0e7490"
          strokeWidth="12"
          strokeOpacity="0.65"
        />
        <path
          d="M 78 24 A 72 72 0 0 1 122 24"
          fill="none"
          stroke="#b45309"
          strokeWidth="12"
          strokeOpacity="0.7"
        />
        <path
          d="M 122 24 A 72 72 0 0 1 172 92"
          fill="none"
          stroke="#059669"
          strokeWidth="12"
          strokeOpacity="0.75"
        />
        <line x1={cx} y1={cy} x2={nx} y2={ny} stroke={color} strokeWidth="3" />
        <circle cx={cx} cy={cy} r="5" fill={color} />
        <text
          x={cx}
          y="76"
          textAnchor="middle"
          fill="#e6edf3"
          fontSize="22"
          fontWeight="800"
          fontFamily="monospace"
        >
          {clamped}
        </text>
        <text
          x={cx}
          y="108"
          textAnchor="middle"
          fill={color}
          fontSize="9"
          fontWeight="700"
          fontFamily="monospace"
          letterSpacing="1.2"
        >
          {label}
        </text>
      </svg>
      <div className="w-full flex justify-between text-[10px] font-mono text-[#697991] px-2 -mt-1">
        <span>RANGING</span>
        <span>TRANSITION</span>
        <span>TRENDING</span>
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [portfolio, setPortfolio] = useState<Portfolio | null>(null);
  const [portfolioAuthNeeded, setPortfolioAuthNeeded] = useState(false);
  const [research, setResearch] = useState<ResearchReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [lastUpdated, setLastUpdated] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [ovRes, resRep] = await Promise.allSettled([
        apiMarketsOverview(),
        apiResearchReports(),
      ]);
      if (ovRes.status === "fulfilled") {
        setOverview(ovRes.value);
        setError("");
      } else {
        setError("Gagal memuat market overview dari backend.");
      }
      if (resRep.status === "fulfilled") {
        setResearch(resRep.value);
      }
      try {
        const port = await apiPortfolio();
        setPortfolio(port);
        setPortfolioAuthNeeded(false);
      } catch (err: any) {
        setPortfolio(null);
        setPortfolioAuthNeeded(err?.status === 401);
      }
      setLastUpdated(new Date().toISOString().slice(11, 19) + " UTC");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
    const id = setInterval(loadAll, 15000);
    return () => clearInterval(id);
  }, [loadAll]);

  const markets = overview ? Object.values(overview.markets || {}) : [];
  const whales = overview?.whales || [];
  const deltas = overview?.deltas || [];
  const pulse = overview?.pulse;
  const gate = research?.graduation_gate;

  const totalOi = markets.reduce((acc, m) => acc + (m.open_interest_usd || 0), 0);
  const totalVol24h = markets.reduce((acc, m) => acc + (m.volume_24h_usd || 0), 0);

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Top Desk Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 terminal-panel font-mono">
          <div className="flex flex-wrap items-center gap-4 text-xs">
            <span className="text-amber-400 font-bold tracking-widest">INSTITUTIONAL OVERVIEW</span>
            <span className="text-[#7c8da6]">
              TOTAL OI: <strong className="text-[#e6edf3] tabular-nums">{fmtCompactUsd(totalOi)}</strong>
            </span>
            <span className="text-[#7c8da6]">
              24H VOL: <strong className="text-[#e6edf3] tabular-nums">{fmtCompactUsd(totalVol24h)}</strong>
            </span>
            <span className="text-[#7c8da6]">
              WHALE TVL:{" "}
              <strong className="text-cyan-300 tabular-nums">
                {fmtCompactUsd(overview?.whale_totals?.total_tvl_usd)}
              </strong>
            </span>
            <span className="text-[#7c8da6]">
              GRADUATION GATE:{" "}
              <strong className="text-red-400 tabular-nums">
                {gate ? `${gate.passed}/${gate.total} (PAPER ONLY)` : "—"}
              </strong>
            </span>
          </div>
          <div className="flex items-center gap-2">
            {lastUpdated && <span className="text-[10px] text-[#697991] tabular-nums">SYNC {lastUpdated}</span>}
            <Button variant="outline" size="sm" onClick={loadAll}>
              REFRESH
            </Button>
          </div>
        </div>

        {error && (
          <div className="p-2.5 border border-red-500/40 bg-red-950/30 text-red-300 font-mono text-xs">
            {error}
          </div>
        )}

        {/* Main 12-Col Institutional Workspace Grid */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Left 9 Columns: Primary Market, Regime, Whale & Account Panels */}
          <div className="xl:col-span-9 space-y-3">
            {/* Row 1: Live Perp Markets + Multi-TF Regime Matrix */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
              {/* Live Hyperliquid Perpetuals */}
              <section className="lg:col-span-7 terminal-panel flex flex-col">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>HYPERLIQUID PERPETUALS — LIVE DB SNAPSHOT</span>
                  <Link href="/terminal" className="text-[10px] text-cyan-400 hover:underline">
                    OPEN CRYPTO DESK →
                  </Link>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full font-mono text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                        <th className="text-left px-3 py-1.5">CONTRACT</th>
                        <th className="text-right px-2 py-1.5">MARK</th>
                        <th className="text-right px-2 py-1.5">FUND APR</th>
                        <th className="text-right px-2 py-1.5">OPEN INT</th>
                        <th className="text-right px-2 py-1.5">SPREAD</th>
                        <th className="text-right px-2 py-1.5">OB IMB</th>
                        <th className="text-center px-3 py-1.5">1H REGIME</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {loading && markets.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="px-3 py-6 text-center text-[#697991]">
                            Memuat snapshot pasar…
                          </td>
                        </tr>
                      ) : markets.length === 0 ? (
                        <tr>
                          <td colSpan={7} className="px-3 py-6 text-center text-[#697991]">
                            Belum ada snapshot pasar (jalankan market ingestor — nol harga sintetis).
                          </td>
                        </tr>
                      ) : (
                        markets.map((m) => {
                          const apr =
                            m.funding_rate_annualized_pct ?? m.funding_rate_hourly * 24 * 365 * 100;
                          const imb = m.imbalance_ratio ?? 0;
                          return (
                            <tr key={m.symbol} className="hover:bg-[#111722] transition-colors">
                              <td className="px-3 py-2 font-bold">
                                <Link
                                  href={`/terminal?symbol=${m.symbol}`}
                                  className="text-amber-400 hover:text-amber-300"
                                >
                                  {m.symbol}-PERP
                                </Link>
                              </td>
                              <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                                {fmtUsd(m.mark_price, m.mark_price >= 1000 ? 2 : 3)}
                              </td>
                              <td
                                className={`px-2 py-2 text-right ${
                                  apr >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {apr >= 0 ? "+" : ""}
                                {apr.toFixed(1)}%
                              </td>
                              <td className="px-2 py-2 text-right text-[#cbd5e1]">
                                {fmtCompactUsd(m.open_interest_usd)}
                              </td>
                              <td className="px-2 py-2 text-right text-[#9fb0c7]">
                                {m.spread_bps !== undefined ? `${m.spread_bps.toFixed(2)} bps` : "—"}
                              </td>
                              <td
                                className={`px-2 py-2 text-right ${
                                  imb >= 0 ? "text-emerald-400" : "text-red-400"
                                }`}
                              >
                                {imb >= 0 ? "+" : ""}
                                {imb.toFixed(2)}
                              </td>
                              <td className="px-3 py-2 text-center">
                                <span
                                  className={`px-1.5 py-0.5 text-[10px] font-bold uppercase ${regimePill(
                                    m.regime_1h
                                  )}`}
                                >
                                  {(m.regime_1h || "N/A").replace("_", " ")}
                                </span>
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </section>

              {/* Multi-Timeframe Regime Heatmap */}
              <section className="lg:col-span-5 terminal-panel flex flex-col">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
                  <span className="truncate">MULTI-TF REGIME MATRIX (15M/1H/4H)</span>
                  <Link href="/derivatives" className="text-[10px] text-cyan-400 hover:underline whitespace-nowrap shrink-0">
                    FULL MATRIX →
                  </Link>
                </div>
                <div className="p-2.5 flex-1">
                  <table className="w-full font-mono text-[11px] tabular-nums">
                    <thead>
                      <tr className="text-[10px] text-[#7c8da6] border-b border-[#18202c]">
                        <th className="text-left pb-1.5">SYM</th>
                        <th className="text-center pb-1.5">15M</th>
                        <th className="text-center pb-1.5">1H</th>
                        <th className="text-center pb-1.5">4H</th>
                        <th className="text-right pb-1.5">1H ADX / ER</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {markets.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="py-5 text-center text-[#697991]">
                            Menunggu indikator multi-timeframe…
                          </td>
                        </tr>
                      ) : (
                        markets.map((m) => {
                          const tf15 = m.timeframes?.["15m"];
                          const tf1h = m.timeframes?.["1h"];
                          const tf4h = m.timeframes?.["4h"];
                          return (
                            <tr key={m.symbol}>
                              <td className="py-2 font-bold text-[#e6edf3]">{m.symbol}</td>
                              {(["15m", "1h", "4h"] as const).map((tf) => {
                                const info = tf === "15m" ? tf15 : tf === "1h" ? tf1h : tf4h;
                                const reg = info?.regime || (tf === "1h" ? m.regime_1h : null);
                                return (
                                  <td key={tf} className="py-2 text-center px-1">
                                    <span
                                      className={`inline-block w-full py-0.5 text-[10px] font-bold uppercase ${regimePill(
                                        reg
                                      )}`}
                                    >
                                      {reg ? reg.replace("volatile_chop", "CHOP").toUpperCase() : "N/A"}
                                    </span>
                                  </td>
                                );
                              })}
                              <td className="py-2 text-right text-[#a7b7ce]">
                                {tf1h?.adx_14 !== undefined && tf1h?.adx_14 !== null
                                  ? `${tf1h.adx_14.toFixed(1)}`
                                  : "—"}{" "}
                                /{" "}
                                {tf1h?.efficiency_ratio_20 !== undefined &&
                                tf1h?.efficiency_ratio_20 !== null
                                  ? tf1h.efficiency_ratio_20.toFixed(2)
                                  : "—"}
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                  <p className="mt-2.5 text-[10px] font-mono text-[#697991] leading-relaxed">
                    Filter rezim deterministik (ADX-14 &amp; Efficiency Ratio-20) memblokir entri baru pada kondisi
                    <span className="text-cyan-300"> RANGING</span> untuk mencegah overtrading &amp; fee bleed.
                  </p>
                </div>
              </section>
            </div>

            {/* Row 2: Whale Intelligence & Delta Feed */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
              {/* Top Tracked Whale Vaults */}
              <section className="lg:col-span-7 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>CLASSIFIED MAINNET WHALE VAULTS</span>
                  <Link href="/whales" className="text-[10px] text-cyan-400 hover:underline">
                    WHALE RADAR →
                  </Link>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full font-mono text-xs tabular-nums">
                    <thead>
                      <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                        <th className="text-left px-3 py-1.5">LABEL</th>
                        <th className="text-left px-2 py-1.5">TYPE</th>
                        <th className="text-right px-2 py-1.5">ACCT VALUE</th>
                        <th className="text-right px-2 py-1.5">NOTIONAL</th>
                        <th className="text-right px-2 py-1.5">UW LONG</th>
                        <th className="text-center px-3 py-1.5">SIGNAL</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#141a24]">
                      {whales.length === 0 ? (
                        <tr>
                          <td colSpan={6} className="px-3 py-6 text-center text-[#697991]">
                            Belum ada snapshot whale di database.
                          </td>
                        </tr>
                      ) : (
                        whales.slice(0, 6).map((w) => {
                          const wt = (w.wallet_type || "").toLowerCase();
                          const shortType = wt.includes("directional")
                            ? "DIR"
                            : wt.includes("market_maker") || wt.includes("liquidity")
                              ? "MM"
                              : wt.includes("alloc") || wt.includes("vault")
                                ? "ALLOC"
                                : wt.slice(0, 6).toUpperCase();
                          const shortSignal =
                            w.signal_quality === "underwater_bagholders"
                              ? "BAGHOLDER"
                              : (w.signal_quality || "N/A").replace(/_/g, " ").toUpperCase();
                          return (
                            <tr key={w.address} className="hover:bg-[#111722]">
                              <td className="px-3 py-1.5 font-semibold text-[#e6edf3] max-w-[155px] truncate" title={w.label}>
                                {w.label}
                              </td>
                              <td className="px-2 py-1.5 whitespace-nowrap">
                                <span className="px-1.5 py-0.5 text-[10px] bg-[#141b26] border border-[#243042] text-[#a7b7ce] uppercase">
                                  {shortType}
                                </span>
                              </td>
                              <td className="px-2 py-1.5 text-right text-cyan-300 whitespace-nowrap">
                                {fmtCompactUsd(w.account_value_usd)}
                              </td>
                              <td className="px-2 py-1.5 text-right text-[#cbd5e1] whitespace-nowrap">
                                {fmtCompactUsd(w.total_notional_usd)}
                              </td>
                              <td
                                className={`px-2 py-1.5 text-right whitespace-nowrap ${
                                  w.underwater_long_pct > 50 ? "text-amber-400 font-bold" : "text-[#9fb0c7]"
                                }`}
                              >
                                {w.underwater_long_pct.toFixed(0)}%
                              </td>
                              <td className="px-3 py-1.5 text-center whitespace-nowrap">
                                <span
                                  title={w.signal_quality}
                                  className={`px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                                    w.signal_quality === "high"
                                      ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                                      : w.signal_quality === "neutral"
                                        ? "bg-[#141a24] text-[#9fb0c7] border border-[#243042]"
                                        : "bg-amber-950/70 text-amber-300 border border-amber-500/40"
                                  }`}
                                >
                                  {shortSignal}
                                </span>
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </section>

              {/* Live Whale Delta Stream */}
              <section className="lg:col-span-5 terminal-panel flex flex-col">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>WHALE NOTIONAL DELTA STREAM</span>
                  <span className="text-[10px] text-[#7c8da6]">{deltas.length} EVENTS</span>
                </div>
                <div className="p-2.5 space-y-1.5 max-h-[240px] overflow-y-auto font-mono text-[11px] tabular-nums">
                  {deltas.length === 0 ? (
                    <div className="py-6 text-center text-[#697991]">
                      Belum ada perubahan posisi besar (&ge; ambang delta) sejak siklus terakhir.
                    </div>
                  ) : (
                    deltas.slice(0, 8).map((d, idx) => (
                      <div
                        key={`${d.address}-${d.symbol}-${d.recorded_at_utc}-${idx}`}
                        className="flex items-center justify-between gap-2 px-2 py-1.5 bg-[#070a0f] border border-[#18202c]"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="font-bold text-amber-400">{d.symbol}</span>
                            <span
                              className={`text-[10px] font-bold ${
                                d.side === "LONG" ? "text-emerald-400" : "text-red-400"
                              }`}
                            >
                              {d.event_type} {d.side}
                            </span>
                          </div>
                          <div className="text-[10px] text-[#7c8da6] truncate">{d.label}</div>
                        </div>
                        <div className="text-right shrink-0">
                          <div className="text-cyan-300 font-semibold">{fmtCompactUsd(d.delta_notional_usd)}</div>
                          <div className="text-[10px] text-[#697991]">{d.recorded_at_utc.slice(11, 19)} UTC</div>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </section>
            </div>

            {/* Row 3: Paper Portfolio Summary + Graduation Gate Summary */}
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
              {/* Paper Portfolio Card */}
              <section className="lg:col-span-6 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>PAPER PORTFOLIO (ISOLATED MARGIN)</span>
                  <Link href="/portfolio" className="text-[10px] text-cyan-400 hover:underline">
                    PORTFOLIO DESK →
                  </Link>
                </div>
                <div className="p-3 font-mono text-xs tabular-nums">
                  {portfolio ? (
                    <div className="space-y-3">
                      <div className="grid grid-cols-3 gap-2">
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">EQUITY</div>
                          <div className="text-sm font-bold text-cyan-300 mt-0.5">
                            {fmtUsd(portfolio.equity_usd ?? portfolio.cash_balance)}
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">OPEN POSITIONS</div>
                          <div className="text-sm font-bold text-[#e6edf3] mt-0.5">
                            {portfolio.positions?.length || 0}
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">KILL-SWITCH</div>
                          <div
                            className={`text-sm font-bold mt-0.5 ${
                              portfolio.kill_switch_active ? "text-red-400" : "text-emerald-400"
                            }`}
                          >
                            {portfolio.kill_switch_active ? "TRIGGERED" : "ARMED"}
                          </div>
                        </div>
                      </div>
                      <div className="flex items-center justify-between text-[11px] text-[#8b9bb4]">
                        <span>Cash Balance: {fmtUsd(portfolio.cash_balance)}</span>
                        <span>Closed Trades: {portfolio.recent_trades?.length || 0}</span>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center justify-between gap-3 py-2">
                      <span className="text-[#8b9bb4]">
                        {portfolioAuthNeeded
                          ? "Login untuk melihat akun paper trading, posisi terbuka & kill-switch Anda."
                          : "Data portofolio belum tersedia."}
                      </span>
                      <Link href="/login">
                        <Button size="sm">LOGIN</Button>
                      </Link>
                    </div>
                  )}
                </div>
              </section>

              {/* Graduation Gate Benchmark Card */}
              <section className="lg:col-span-6 terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>202.71D WALK-FORWARD &amp; GRADUATION GATE</span>
                  <Link href="/research" className="text-[10px] text-cyan-400 hover:underline">
                    BACKTEST LAB →
                  </Link>
                </div>
                <div className="p-3 font-mono text-xs tabular-nums space-y-2.5">
                  {research?.available && research.summary ? (
                    <>
                      <div className="grid grid-cols-3 gap-2">
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">OOS FILTERED</div>
                          <div className="text-sm font-bold text-red-400 mt-0.5">
                            {research.summary.regime_filtered_oos?.net_return_pct?.toFixed(2) ?? "—"}%
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">OOS LEGACY</div>
                          <div className="text-sm font-bold text-red-400 mt-0.5">
                            {research.summary.baseline_legacy_oos?.net_return_pct?.toFixed(2) ?? "—"}%
                          </div>
                        </div>
                        <div className="p-2 bg-[#070a0f] border border-[#18202c]">
                          <div className="text-[10px] text-[#7c8da6]">GATE PASSED</div>
                          <div className="text-sm font-bold text-amber-400 mt-0.5">
                            {gate?.passed ?? 0} / {gate?.total ?? 6}
                          </div>
                        </div>
                      </div>
                      <div className="text-[10px] text-[#8b9bb4]">
                        {gate?.verdict || "PAPER ONLY — LIVE EXECUTION HARD DISABLED"}
                      </div>
                    </>
                  ) : (
                    <div className="text-[#7c8da6] py-2">Laporan walk-forward belum tersedia.</div>
                  )}
                </div>
              </section>
            </div>
          </div>

          {/* Right 3 Columns: MARKET PULSE Rail */}
          <aside className="xl:col-span-3 space-y-3">
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                <span>MARKET REGIME PULSE</span>
                <span className="text-[10px] text-[#7c8da6]">LIVE 1H</span>
              </div>
              <div className="p-3 space-y-3">
                <PulseGauge
                  score={pulse?.trend_score ?? 0}
                  label={pulse?.regime_label ?? "NO DATA"}
                />
                <div className="grid grid-cols-2 gap-2 font-mono text-[11px] tabular-nums pt-2 border-t border-[#18202c]">
                  <div className="p-2 bg-[#070a0f] border border-[#141a24]">
                    <div className="text-[10px] text-[#7c8da6]">AVG ADX-14</div>
                    <div className="text-xs font-bold text-[#e6edf3]">{pulse?.avg_adx_1h?.toFixed(1) ?? "—"}</div>
                  </div>
                  <div className="p-2 bg-[#070a0f] border border-[#141a24]">
                    <div className="text-[10px] text-[#7c8da6]">AVG ER-20</div>
                    <div className="text-xs font-bold text-[#e6edf3]">{pulse?.avg_er_1h?.toFixed(3) ?? "—"}</div>
                  </div>
                  <div className="p-2 bg-[#070a0f] border border-[#141a24]">
                    <div className="text-[10px] text-[#7c8da6]">AVG OB IMB</div>
                    <div
                      className={`text-xs font-bold ${
                        (pulse?.avg_imbalance ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {(pulse?.avg_imbalance ?? 0) >= 0 ? "+" : ""}
                      {pulse?.avg_imbalance?.toFixed(3) ?? "—"}
                    </div>
                  </div>
                  <div className="p-2 bg-[#070a0f] border border-[#141a24]">
                    <div className="text-[10px] text-[#7c8da6]">AVG FUND APR</div>
                    <div
                      className={`text-xs font-bold ${
                        (pulse?.avg_funding_apr_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {(pulse?.avg_funding_apr_pct ?? 0) >= 0 ? "+" : ""}
                      {pulse?.avg_funding_apr_pct?.toFixed(1) ?? "—"}%
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* On-Chain & Whale Health Rail */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5">ON-CHAIN &amp; WHALE STATUS</div>
              <div className="p-3 space-y-2 font-mono text-[11px] tabular-nums">
                <div className="flex justify-between">
                  <span className="text-[#7c8da6]">Tracked Vaults</span>
                  <span className="text-[#e6edf3] font-bold">{overview?.whale_totals?.tracked_wallets ?? 0}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#7c8da6]">Combined TVL</span>
                  <span className="text-cyan-300 font-bold">
                    {fmtCompactUsd(overview?.whale_totals?.total_tvl_usd)}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-[#7c8da6]">Bagholder Alerts (&gt;50% UW)</span>
                  <span
                    className={`font-bold ${
                      (overview?.whale_totals?.bagholder_alerts ?? 0) > 0
                        ? "text-amber-400"
                        : "text-emerald-400"
                    }`}
                  >
                    {overview?.whale_totals?.bagholder_alerts ?? 0}
                  </span>
                </div>
                <div className="pt-2 border-t border-[#18202c]">
                  <div className="text-[10px] text-[#7c8da6] mb-1">ETHERSCAN V2 EXCHANGE FLOW</div>
                  <div className="px-2 py-1 bg-[#070a0f] border border-[#1b2432] text-[10px] text-[#a7b7ce]">
                    {overview?.exchange_flow?.status === "ok"
                      ? `ETH Net: ${overview.exchange_flow.net_inflow_eth} · Stables: ${fmtCompactUsd(
                          overview.exchange_flow.net_inflow_usd_stablecoins
                        )}`
                      : `STATUS: ${(overview?.exchange_flow?.status || "disabled_no_api_key").toUpperCase()}`}
                  </div>
                </div>
              </div>
            </section>

            {/* Quick Desk Launch & Safety Rail */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5">EXECUTION GUARDRAIL</div>
              <div className="p-3 space-y-2 font-mono text-[11px]">
                <div className="p-2 bg-red-950/35 border border-red-500/40 text-red-300 text-[10px] leading-relaxed">
                  <strong>LIVE_EXECUTION_HARD_DISABLED = TRUE</strong>
                  <br />
                  Seluruh order hanya disimulasikan via Paper Isolated Margin + Python Deterministic RiskGate.
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  <Link href="/terminal">
                    <Button size="sm" className="w-full">
                      CRYPTO DESK
                    </Button>
                  </Link>
                  <Link href="/desk">
                    <Button variant="outline" size="sm" className="w-full">
                      AI DEBATE
                    </Button>
                  </Link>
                </div>
              </div>
            </section>
          </aside>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
