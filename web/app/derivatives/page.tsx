"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiMarketsOverview, type OverviewResponse, type TimeframeSummary } from "@/lib/api";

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

function regimeStyle(regime: string | null | undefined) {
  const key = (regime || "").toLowerCase();
  if (key === "trending") return "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40";
  if (key === "ranging") return "bg-cyan-950/70 text-cyan-300 border border-cyan-500/40";
  if (key === "volatile_chop") return "bg-amber-950/70 text-amber-300 border border-amber-500/40";
  return "bg-[#141a24] text-[#8b9bb4] border border-[#243042]";
}

export default function DerivativesPage() {
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const res = await apiMarketsOverview();
      setOverview(res);
      setError("");
    } catch (err: any) {
      setError(err?.detail || "Gagal memuat data derivatif dari backend.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, [load]);

  const markets = overview ? Object.values(overview.markets || {}) : [];

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              PERPETUAL DERIVATIVES &amp; MULTI-TIMEFRAME REGIME MATRIX
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Basis Mark vs Oracle, Funding Rate 1h/APR, Open Interest, L2 Microstructure &amp; indikator 15m / 1h / 4h real-time.
            </div>
          </div>
          <Button variant="outline" size="sm" onClick={load}>
            REFRESH
          </Button>
        </div>

        {error && (
          <div className="p-2.5 border border-red-500/40 bg-red-950/35 text-red-300 font-mono text-xs">
            {error}
          </div>
        )}

        {/* Section 1: Perpetual Funding, Basis, OI & L2 Orderbook Table */}
        <section className="terminal-panel">
          <div className="terminal-panel-header px-3 py-1.5">
            PERPETUAL CONTRACT MICROSTRUCTURE (HYPERLIQUID MAINNET)
          </div>
          <div className="overflow-x-auto font-mono text-xs tabular-nums">
            <table className="w-full">
              <thead>
                <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                  <th className="text-left px-3 py-2">CONTRACT</th>
                  <th className="text-right px-2 py-2">MARK</th>
                  <th className="text-right px-2 py-2">ORACLE</th>
                  <th className="text-right px-2 py-2">BASIS BPS</th>
                  <th className="text-right px-2 py-2">FUND / 1H</th>
                  <th className="text-right px-2 py-2">FUND APR</th>
                  <th className="text-right px-2 py-2">OPEN INTEREST</th>
                  <th className="text-right px-2 py-2">24H VOLUME</th>
                  <th className="text-right px-2 py-2">SPREAD</th>
                  <th className="text-right px-2 py-2">BID / ASK DEPTH</th>
                  <th className="text-right px-3 py-2">OB IMB</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#141a24]">
                {loading && markets.length === 0 ? (
                  <tr>
                    <td colSpan={11} className="px-3 py-6 text-center text-[#697991]">
                      Memuat matriks derivatif…
                    </td>
                  </tr>
                ) : markets.length === 0 ? (
                  <tr>
                    <td colSpan={11} className="px-3 py-6 text-center text-[#697991]">
                      Belum ada snapshot pasar (jalankan market ingestor).
                    </td>
                  </tr>
                ) : (
                  markets.map((m) => {
                    const oracle = m.oracle_price ?? m.mark_price;
                    const basisBps = oracle > 0 ? ((m.mark_price - oracle) / oracle) * 10000 : 0;
                    const apr =
                      m.funding_rate_annualized_pct ?? m.funding_rate_hourly * 24 * 365 * 100;
                    const imb = m.imbalance_ratio ?? 0;
                    const digits = m.mark_price >= 1000 ? 2 : 3;
                    return (
                      <tr key={m.symbol} className="hover:bg-[#111722]">
                        <td className="px-3 py-2.5 font-bold">
                          <Link
                            href={`/terminal?symbol=${m.symbol}`}
                            className="text-amber-400 hover:underline"
                          >
                            {m.symbol}-PERP
                          </Link>
                        </td>
                        <td className="px-2 py-2.5 text-right text-cyan-300 font-semibold">
                          {fmtUsd(m.mark_price, digits)}
                        </td>
                        <td className="px-2 py-2.5 text-right text-[#a7b7ce]">{fmtUsd(oracle, digits)}</td>
                        <td
                          className={`px-2 py-2.5 text-right ${
                            basisBps >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {basisBps >= 0 ? "+" : ""}
                          {basisBps.toFixed(2)}
                        </td>
                        <td className="px-2 py-2.5 text-right text-[#cbd5e1]">
                          {(m.funding_rate_hourly * 100).toFixed(4)}%
                        </td>
                        <td
                          className={`px-2 py-2.5 text-right font-bold ${
                            apr >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {apr >= 0 ? "+" : ""}
                          {apr.toFixed(1)}%
                        </td>
                        <td className="px-2 py-2.5 text-right">{fmtCompactUsd(m.open_interest_usd)}</td>
                        <td className="px-2 py-2.5 text-right text-[#a7b7ce]">
                          {fmtCompactUsd(m.volume_24h_usd)}
                        </td>
                        <td className="px-2 py-2.5 text-right text-[#9fb0c7]">
                          {m.spread_bps !== undefined ? `${m.spread_bps.toFixed(2)} bps` : "—"}
                        </td>
                        <td className="px-2 py-2.5 text-right text-[11px]">
                          {m.orderbook ? (
                            <span>
                              <span className="text-emerald-400">{fmtCompactUsd(m.orderbook.bid_depth_usd)}</span>
                              <span className="text-[#55647a]"> / </span>
                              <span className="text-red-400">{fmtCompactUsd(m.orderbook.ask_depth_usd)}</span>
                            </span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td
                          className={`px-3 py-2.5 text-right font-bold ${
                            imb >= 0 ? "text-emerald-400" : "text-red-400"
                          }`}
                        >
                          {imb >= 0 ? "+" : ""}
                          {imb.toFixed(3)}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* Section 2: Detailed Multi-Timeframe Technical & Regime Cards per Symbol */}
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
          {markets.map((m) => {
            const digits = m.mark_price >= 1000 ? 2 : 3;
            return (
              <section key={m.symbol} className="terminal-panel">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>{m.symbol}-PERP — 15M / 1H / 4H INDICATORS</span>
                  <Link href={`/terminal?symbol=${m.symbol}`} className="text-[10px] text-cyan-400 hover:underline">
                    CHART →
                  </Link>
                </div>
                <div className="p-2.5 space-y-2 font-mono text-[11px] tabular-nums">
                  {(["15m", "1h", "4h"] as const).map((tf) => {
                    const info: TimeframeSummary | undefined = m.timeframes?.[tf];
                    return (
                      <div key={tf} className="p-2 bg-[#070a0f] border border-[#18202c] space-y-1.5">
                        <div className="flex items-center justify-between">
                          <span className="font-bold text-amber-400 uppercase">{tf} TIMEFRAME</span>
                          <div className="flex items-center gap-1.5">
                            <span className="text-[10px] text-[#9fb0c7] uppercase">
                              {info?.trend_bias || "—"}
                            </span>
                            <span
                              className={`px-1.5 py-0.5 text-[10px] font-bold uppercase ${regimeStyle(
                                info?.regime
                              )}`}
                            >
                              {(info?.regime || "N/A").replace("_", " ")}
                            </span>
                          </div>
                        </div>
                        <div className="grid grid-cols-3 gap-x-2 gap-y-1 text-[10px]">
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">EMA20</span>
                            <span className="text-amber-300">{fmtUsd(info?.ema_20, digits)}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">EMA50</span>
                            <span className="text-cyan-300">{fmtUsd(info?.ema_50, digits)}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">ATR%</span>
                            <span>{info?.atr_pct !== null && info?.atr_pct !== undefined ? `${info.atr_pct.toFixed(2)}%` : "—"}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">ADX14</span>
                            <span>{info?.adx_14 !== null && info?.adx_14 !== undefined ? info.adx_14.toFixed(1) : "—"}</span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">+DI/-DI</span>
                            <span>
                              {info?.plus_di_14 !== null && info?.plus_di_14 !== undefined
                                ? `${info.plus_di_14.toFixed(0)}/${(info.minus_di_14 ?? 0).toFixed(0)}`
                                : "—"}
                            </span>
                          </div>
                          <div className="flex justify-between">
                            <span className="text-[#7c8da6]">ER20</span>
                            <span>
                              {info?.efficiency_ratio_20 !== null && info?.efficiency_ratio_20 !== undefined
                                ? info.efficiency_ratio_20.toFixed(2)
                                : "—"}
                            </span>
                          </div>
                        </div>
                        <div className="flex justify-between text-[10px] pt-1 border-t border-[#141a24] text-[#7c8da6]">
                          <span>Swing L: {fmtUsd(info?.recent_swing_low, digits)}</span>
                          <span>Swing H: {fmtUsd(info?.recent_swing_high, digits)}</span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </section>
            );
          })}
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
