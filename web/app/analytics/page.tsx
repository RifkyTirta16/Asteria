"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import Link from "next/link";
import { useCallback, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiErrorDetail, apiAnalyticsMatrix, type AnalyticsMatrixResponse } from "@/lib/api";

const BASKETS: Array<{ id: string; label: string; symbols: string[] }> = [
  { id: "majors", label: "CORE MAJORS", symbols: ["BTC", "ETH", "SOL", "HYPE", "DOGE", "SUI"] },
  { id: "defi", label: "L1 & DEFI", symbols: ["BTC", "ETH", "SOL", "AVAX", "LINK", "AAVE"] },
  { id: "beta", label: "HIGH BETA", symbols: ["BTC", "XRP", "DOGE", "SUI", "ARB", "OP"] },
];

function corrCellStyle(val: number | null | undefined, isDiag: boolean): string {
  if (isDiag) return "bg-[#1a2230] text-[#cbd5e1] font-bold";
  if (val === null || val === undefined || !Number.isFinite(val)) {
    return "bg-[#0a0d12] text-[#55647a]";
  }
  if (val >= 0.8) return "bg-emerald-900/75 text-emerald-200 font-bold";
  if (val >= 0.55) return "bg-emerald-950/75 text-emerald-300";
  if (val >= 0.25) return "bg-cyan-950/60 text-cyan-300";
  if (val <= -0.5) return "bg-red-900/70 text-red-200 font-bold";
  if (val <= -0.2) return "bg-red-950/60 text-red-300";
  return "bg-[#0f141c] text-[#9fb0c7]";
}

export default function AnalyticsPage() {
  const [basketId, setBasketId] = useState("majors");
  const [interval, setIntervalState] = useState<"15m" | "1h" | "4h">("1h");
  const [data, setData] = useState<AnalyticsMatrixResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const activeBasket = BASKETS.find((b) => b.id === basketId) || BASKETS[0];

  const loadAnalytics = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiAnalyticsMatrix(activeBasket.symbols, interval, 120);
      setData(res);
      setError("");
    } catch (err: unknown) {
      setError(apiErrorDetail(err) || "Gagal memuat matriks korelasi & volatilitas.");
    } finally {
      setLoading(false);
    }
  }, [activeBasket, interval]);

  useDataRefresh(loadAnalytics);

  const syms = data?.symbols || [];
  const assets = data?.assets || [];
  const fundingSorted = [...assets].sort(
    (a, b) => (b.funding_rate_annualized_pct ?? -999) - (a.funding_rate_annualized_pct ?? -999)
  );

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Header & Basket Controls */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              QUANTITATIVE CORRELATION, VOLATILITY &amp; CARRY ANALYTICS
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Matriks korelasi Pearson log-return, Beta vs BTC, Realized Volatility tahunan &amp; profil rezim dari candle Hyperliquid live.
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              {BASKETS.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  onClick={() => setBasketId(b.id)}
                  className={`px-2.5 py-1 text-[10px] font-bold transition-colors ${
                    basketId === b.id
                      ? "bg-amber-500 text-[#05070a]"
                      : "text-[#9fb0c7] hover:text-[#e6edf3]"
                  }`}
                >
                  {b.label}
                </button>
              ))}
            </div>
            <div className="flex items-center border border-[#243042] bg-[#06090e]">
              {(["15m", "1h", "4h"] as const).map((tf) => (
                <button
                  key={tf}
                  type="button"
                  onClick={() => setIntervalState(tf)}
                  className={`px-2 py-1 text-[10px] font-bold uppercase ${
                    interval === tf
                      ? "bg-cyan-500/20 text-cyan-300 border-b-2 border-cyan-400"
                      : "text-[#7c8da6] hover:text-[#e6edf3]"
                  }`}
                >
                  {tf}
                </button>
              ))}
            </div>
            <Button variant="outline" size="sm" onClick={loadAnalytics} disabled={loading}>
              {loading ? "COMPUTING…" : "RECOMPUTE"}
            </Button>
          </div>
        </div>

        {error && (
          <div className="p-2.5 border border-red-500/50 bg-red-950/35 text-red-300 font-mono text-xs">
            {error}
          </div>
        )}

        {/* Top Row: Correlation Heatmap (7 cols) + Funding Carry Ranking (5 cols) */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Pearson Correlation Heatmap */}
          <section className="xl:col-span-7 terminal-panel flex flex-col">
            <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
              <span>PEARSON LOG-RETURN CORRELATION MATRIX ({interval.toUpperCase()})</span>
              <span className="text-[10px] text-[#8b9bb4]">
                {data ? `${data.aligned_return_bars} ALIGNED BARS` : "—"}
              </span>
            </div>
            <div className="p-3 overflow-x-auto font-mono text-xs tabular-nums">
              {loading && !data ? (
                <div className="py-12 text-center text-[#7c8da6]">
                  Mengambil OHLCV live &amp; menghitung matriks korelasi…
                </div>
              ) : syms.length === 0 ? (
                <div className="py-8 text-center text-[#697991]">Data belum tersedia.</div>
              ) : (
                <table className="w-full border-collapse">
                  <thead>
                    <tr>
                      <th className="p-2 text-left text-[10px] text-[#7c8da6]">ASSET</th>
                      {syms.map((s) => (
                        <th key={s} className="p-2 text-center text-[11px] font-bold text-amber-400">
                          {s}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {syms.map((rSym) => (
                      <tr key={rSym}>
                        <td className="p-2 font-bold text-amber-400 text-[11px]">{rSym}</td>
                        {syms.map((cSym) => {
                          const val = data?.correlation_matrix?.[rSym]?.[cSym];
                          const isDiag = rSym === cSym;
                          return (
                            <td
                              key={cSym}
                              className={`p-2 text-center border border-[#05070a] ${corrCellStyle(
                                val,
                                isDiag
                              )}`}
                            >
                              {val !== null && val !== undefined ? val.toFixed(2) : "—"}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <div className="mt-3 flex flex-wrap items-center gap-3 text-[10px] text-[#7c8da6]">
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-emerald-900/75 border border-emerald-500/40" />
                  &ge; +0.80 (Tinggi — hindari duplikasi risiko posisi)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-cyan-950/60 border border-cyan-500/40" />
                  +0.25..+0.55 (Moderat)
                </span>
                <span className="inline-flex items-center gap-1">
                  <span className="w-2.5 h-2.5 bg-red-900/70 border border-red-500/40" />
                  &le; -0.20 (Invers)
                </span>
              </div>
            </div>
          </section>

          {/* Funding Carry & Volatility Bar Comparison */}
          <section className="xl:col-span-5 terminal-panel flex flex-col">
            <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
              <span>ANNUALIZED FUNDING CARRY &amp; VOLATILITY</span>
              <span className="text-[10px] text-[#8b9bb4]">LIVE PERPS</span>
            </div>
            <div className="p-3 space-y-2.5 font-mono text-xs tabular-nums">
              {fundingSorted.length === 0 ? (
                <div className="py-8 text-center text-[#697991]">Menunggu metrik basket…</div>
              ) : (
                fundingSorted.map((a) => {
                  const apr = a.funding_rate_annualized_pct ?? 0;
                  const vol = a.realized_vol_ann_pct ?? 0;
                  const barW = Math.min(100, Math.max(4, Math.abs(apr) * 2.5));
                  return (
                    <div key={a.symbol} className="p-2 bg-[#070a0f] border border-[#18202c] space-y-1">
                      <div className="flex items-center justify-between">
                        <Link
                          href={`/terminal?symbol=${encodeURIComponent(a.symbol)}`}
                          className="font-bold text-amber-400 hover:underline"
                        >
                          {a.symbol}-PERP
                        </Link>
                        <div className="flex items-center gap-3 text-[11px]">
                          <span className="text-[#8b9bb4]">VOL {vol.toFixed(0)}%</span>
                          <span
                            className={`font-bold ${
                              apr >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {apr >= 0 ? "+" : ""}
                            {apr.toFixed(1)}% APR
                          </span>
                        </div>
                      </div>
                      <div className="h-1.5 w-full bg-[#121824] overflow-hidden">
                        <div
                          className={`h-full ${apr >= 0 ? "bg-emerald-500/80" : "bg-red-500/80"}`}
                          style={{ width: `${barW}%` }}
                        />
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </section>
        </div>

        {/* Full Quantitative Risk & Regime Breakdown Table */}
        <section className="terminal-panel">
          <div className="terminal-panel-header px-3 py-1.5">
            RISK, BETA VS BTC, REALIZED VOLATILITY &amp; REGIME PROFILE
          </div>
          <div className="overflow-x-auto font-mono text-xs tabular-nums">
            <table className="w-full">
              <thead>
                <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                  <th className="text-left px-3 py-2">SYMBOL</th>
                  <th className="text-right px-2 py-2">MARK</th>
                  <th className="text-right px-2 py-2">WINDOW RET</th>
                  <th className="text-right px-2 py-2">WINDOW MDD</th>
                  <th className="text-right px-2 py-2">VOL (FULL ANN)</th>
                  <th className="text-right px-2 py-2">VOL (30B ANN)</th>
                  <th className="text-right px-2 py-2">BETA VS BTC</th>
                  <th className="text-right px-2 py-2">ATR14%</th>
                  <th className="text-right px-2 py-2">ADX / ER</th>
                  <th className="text-center px-3 py-2">REGIME</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#141a24]">
                {assets.length === 0 ? (
                  <tr>
                    <td colSpan={10} className="px-3 py-6 text-center text-[#697991]">
                      Belum ada data analitik.
                    </td>
                  </tr>
                ) : (
                  assets.map((a) => (
                    <tr key={a.symbol} className="hover:bg-[#111722]">
                      <td className="px-3 py-2 font-bold">
                        <Link
                          href={`/terminal?symbol=${encodeURIComponent(a.symbol)}`}
                          className="text-amber-400 hover:underline"
                        >
                          {a.symbol}-PERP
                        </Link>
                      </td>
                      <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                        ${a.mark_price.toLocaleString(undefined, { maximumFractionDigits: 4 })}
                      </td>
                      <td
                        className={`px-2 py-2 text-right font-bold ${
                          a.window_return_pct >= 0 ? "text-emerald-400" : "text-red-400"
                        }`}
                      >
                        {a.window_return_pct >= 0 ? "+" : ""}
                        {a.window_return_pct.toFixed(2)}%
                      </td>
                      <td className="px-2 py-2 text-right text-amber-300">
                        -{a.window_max_drawdown_pct.toFixed(2)}%
                      </td>
                      <td className="px-2 py-2 text-right">
                        {a.realized_vol_ann_pct !== null ? `${a.realized_vol_ann_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td className="px-2 py-2 text-right text-[#a7b7ce]">
                        {a.realized_vol_30b_ann_pct !== null
                          ? `${a.realized_vol_30b_ann_pct.toFixed(1)}%`
                          : "—"}
                      </td>
                      <td className="px-2 py-2 text-right font-bold text-[#e6edf3]">
                        {a.beta_vs_btc !== null ? a.beta_vs_btc.toFixed(2) : "—"}
                      </td>
                      <td className="px-2 py-2 text-right">
                        {a.atr_pct !== null ? `${a.atr_pct.toFixed(2)}%` : "—"}
                      </td>
                      <td className="px-2 py-2 text-right text-[#a7b7ce]">
                        {a.adx_14 !== null ? a.adx_14.toFixed(1) : "—"} /{" "}
                        {a.efficiency_ratio_20 !== null ? a.efficiency_ratio_20.toFixed(2) : "—"}
                      </td>
                      <td className="px-3 py-2 text-center">
                        <span className="px-1.5 py-0.5 text-[10px] font-bold uppercase bg-[#141a24] border border-[#243042] text-amber-300">
                          {a.regime.replace("_", " ")}
                        </span>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </main>

      <StatusBar />
    </div>
  );
}
