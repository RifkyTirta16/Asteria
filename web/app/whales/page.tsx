"use client";

import { useCallback, useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { apiWhalesLatest, apiWhalesDeltas } from "@/lib/api";

interface WhaleRow {
  address: string;
  label: string;
  wallet_type: string;
  account_value_usd: number;
  total_notional_usd: number;
  positions_count: number;
  underwater_long_pct: number;
  underwater_short_pct: number;
  signal_quality: string;
  fetch_error?: string | null;
  recorded_at_utc?: string;
}

interface WhaleDeltaRow {
  address: string;
  label: string;
  wallet_type: string;
  symbol: string;
  event_type: string;
  side: string;
  delta_notional_usd: number;
  new_notional_usd: number;
  recorded_at_utc: string;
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

function walletTag(walletType: string) {
  const t = (walletType || "").toLowerCase();
  if (t.includes("directional")) {
    return { text: "DIR", cls: "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40" };
  }
  if (t.includes("market_maker") || t.includes("liquidity") || t.includes("mm")) {
    return { text: "MM", cls: "bg-cyan-950/70 text-cyan-300 border border-cyan-500/40" };
  }
  if (t.includes("alloc") || t.includes("vault") || t.includes("fund")) {
    return { text: "ALLOC", cls: "bg-amber-950/70 text-amber-300 border border-amber-500/40" };
  }
  return {
    text: t.slice(0, 6).toUpperCase() || "UNK",
    cls: "bg-[#141a24] text-[#9fb0c7] border border-[#243042]",
  };
}

export default function WhalesPage() {
  const [whales, setWhales] = useState<WhaleRow[]>([]);
  const [deltas, setDeltas] = useState<WhaleDeltaRow[]>([]);
  const [exchangeFlow, setExchangeFlow] = useState<{
    status: string;
    net_inflow_eth: number | null;
    net_inflow_usd_stablecoins: number | null;
    recorded_at_utc?: string;
  } | null>(null);
  const [symbolFilter, setSymbolFilter] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [note, setNote] = useState("");

  const loadData = useCallback(async () => {
    try {
      const [wRes, dRes] = await Promise.all([
        apiWhalesLatest(50),
        apiWhalesDeltas(50, symbolFilter || undefined),
      ]);
      setWhales(wRes.whales || []);
      setExchangeFlow(wRes.exchange_flow || null);
      setNote(wRes.note || "");
      setDeltas(dRes.deltas || []);
    } catch (err: any) {
      setNote(err?.detail || "Tidak dapat menghubungi backend whale data.");
    } finally {
      setLoading(false);
    }
  }, [symbolFilter]);

  useEffect(() => {
    loadData();
    const id = setInterval(loadData, 20000);
    return () => clearInterval(id);
  }, [loadData]);

  const totalTVL = whales.reduce((s, w) => s + (w.account_value_usd || 0), 0);
  const totalNotional = whales.reduce((s, w) => s + (w.total_notional_usd || 0), 0);
  const bagholderCount = whales.filter(
    (w) => w.underwater_long_pct > 50 || w.underwater_short_pct > 50
  ).length;

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        {/* Header Bar */}
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              WHALE &amp; ON-CHAIN INTELLIGENCE RADAR
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Klasifikasi vault Hyperliquid mainnet (Directional vs Market Maker vs Allocator), deteksi bagholder (&gt;50% underwater), dan stream perubahan notional.
            </div>
          </div>
          <Button variant="outline" size="sm" onClick={loadData}>
            REFRESH
          </Button>
        </div>

        {note && (
          <div className="p-2.5 border border-amber-500/40 bg-amber-950/30 text-amber-300 font-mono text-xs">
            {note}
          </div>
        )}

        {/* KPI Strip */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 font-mono tabular-nums">
          <div className="terminal-panel p-3">
            <div className="text-[10px] text-[#7c8da6]">COMBINED WHALE TVL</div>
            <div className="text-xl font-bold text-cyan-300 mt-1">{fmtCompactUsd(totalTVL)}</div>
            <div className="text-[10px] text-[#697991] mt-0.5">
              Gross Notional: {fmtCompactUsd(totalNotional)}
            </div>
          </div>
          <div className="terminal-panel p-3">
            <div className="text-[10px] text-[#7c8da6]">TRACKED MAINNET VAULTS</div>
            <div className="text-xl font-bold text-[#e6edf3] mt-1">{whales.length}</div>
            <div className="text-[10px] text-[#697991] mt-0.5">Snapshot aktif dari shared ingestor</div>
          </div>
          <div className="terminal-panel p-3">
            <div className="text-[10px] text-[#7c8da6]">BAGHOLDER ALERTS (&gt;50% UW)</div>
            <div
              className={`text-xl font-bold mt-1 ${
                bagholderCount > 0 ? "text-amber-400" : "text-emerald-400"
              }`}
            >
              {bagholderCount}
            </div>
            <div className="text-[10px] text-[#697991] mt-0.5">
              Posisi nyangkut mereduksi kualitas sinyal
            </div>
          </div>
          <div className="terminal-panel p-3">
            <div className="text-[10px] text-[#7c8da6]">ETHERSCAN V2 EXCHANGE FLOW</div>
            <div className="text-sm font-bold text-[#e6edf3] mt-1.5 uppercase">
              {exchangeFlow?.status === "ok"
                ? `ETH ${exchangeFlow.net_inflow_eth ?? 0}`
                : (exchangeFlow?.status || "DISABLED_NO_API_KEY").replace(/_/g, " ")}
            </div>
            <div className="text-[10px] text-[#697991] mt-0.5">
              {exchangeFlow?.status === "ok"
                ? `Stables: ${fmtCompactUsd(exchangeFlow.net_inflow_usd_stablecoins)}`
                : "Set ETHERSCAN_API_KEY untuk aliran bursa"}
            </div>
          </div>
        </div>

        {/* Main 12-Col Split: Vaults Table (8 cols) + Delta Events Timeline (4 cols) */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
          {/* Classified Vault Table */}
          <section className="xl:col-span-8 terminal-panel">
            <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
              <span>CLASSIFIED VAULT SNAPSHOTS</span>
              <span className="text-[10px] text-[#8b9bb4]">DIR = DIRECTIONAL · MM = MARKET MAKER · ALLOC = ALLOCATOR</span>
            </div>
            <div className="overflow-x-auto font-mono text-xs tabular-nums">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                    <th className="text-left px-3 py-2">LABEL &amp; ADDRESS</th>
                    <th className="text-center px-2 py-2">CLASS</th>
                    <th className="text-right px-2 py-2">ACCT VALUE</th>
                    <th className="text-right px-2 py-2">NOTIONAL</th>
                    <th className="text-right px-2 py-2">POS</th>
                    <th className="text-right px-2 py-2">UW LONG</th>
                    <th className="text-right px-2 py-2">UW SHORT</th>
                    <th className="text-center px-3 py-2">SIGNAL</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#141a24]">
                  {loading ? (
                    <tr>
                      <td colSpan={8} className="px-3 py-6 text-center text-[#697991]">
                        Memuat snapshot whale…
                      </td>
                    </tr>
                  ) : whales.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="px-3 py-6 text-center text-[#697991]">
                        Belum ada snapshot whale (jalankan market ingestor).
                      </td>
                    </tr>
                  ) : (
                    whales.map((w) => {
                      const tag = walletTag(w.wallet_type);
                      return (
                        <tr key={w.address} className="hover:bg-[#111722]">
                          <td className="px-3 py-2">
                            <div className="font-semibold text-[#e6edf3]">{w.label}</div>
                            <div className="text-[10px] text-[#697991]">
                              {w.address.slice(0, 10)}…{w.address.slice(-6)}
                            </div>
                          </td>
                          <td className="px-2 py-2 text-center">
                            <span className={`px-1.5 py-0.5 text-[10px] font-bold ${tag.cls}`}>
                              {tag.text}
                            </span>
                          </td>
                          <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                            {fmtCompactUsd(w.account_value_usd)}
                          </td>
                          <td className="px-2 py-2 text-right">{fmtCompactUsd(w.total_notional_usd)}</td>
                          <td className="px-2 py-2 text-right text-[#9fb0c7]">{w.positions_count ?? 0}</td>
                          <td
                            className={`px-2 py-2 text-right ${
                              w.underwater_long_pct > 50 ? "text-amber-400 font-bold" : "text-[#9fb0c7]"
                            }`}
                          >
                            {w.underwater_long_pct.toFixed(0)}%
                          </td>
                          <td
                            className={`px-2 py-2 text-right ${
                              w.underwater_short_pct > 50 ? "text-amber-400 font-bold" : "text-[#9fb0c7]"
                            }`}
                          >
                            {w.underwater_short_pct.toFixed(0)}%
                          </td>
                          <td className="px-3 py-2 text-center">
                            <span
                              className={`px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                                w.signal_quality === "high"
                                  ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                                  : w.signal_quality === "neutral"
                                    ? "bg-[#141a24] text-[#9fb0c7] border border-[#243042]"
                                    : "bg-amber-950/70 text-amber-300 border border-amber-500/40"
                              }`}
                            >
                              {w.signal_quality}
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

          {/* Whale Delta Events Timeline */}
          <section className="xl:col-span-4 terminal-panel flex flex-col">
            <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between gap-2">
              <span>WHALE DELTA TIMELINE</span>
              <div className="flex items-center gap-1">
                {["", "BTC", "ETH", "SOL"].map((sym) => (
                  <button
                    key={sym || "ALL"}
                    type="button"
                    onClick={() => setSymbolFilter(sym)}
                    className={`px-1.5 py-0.5 text-[10px] border ${
                      symbolFilter === sym
                        ? "bg-amber-500 text-[#05070a] border-amber-400 font-bold"
                        : "bg-[#06090e] text-[#8b9bb4] border-[#243042]"
                    }`}
                  >
                    {sym || "ALL"}
                  </button>
                ))}
              </div>
            </div>
            <div className="p-2.5 space-y-2 max-h-[540px] overflow-y-auto font-mono text-[11px] tabular-nums">
              {deltas.length === 0 ? (
                <div className="py-8 text-center text-[#697991]">
                  Belum ada event delta posisi besar yang tercatat untuk filter ini.
                </div>
              ) : (
                deltas.map((d, idx) => (
                  <div
                    key={`${d.address}-${d.symbol}-${d.recorded_at_utc}-${idx}`}
                    className="p-2 bg-[#070a0f] border border-[#18202c] space-y-1"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-1.5">
                        <span className="font-bold text-amber-400">{d.symbol}</span>
                        <span
                          className={`px-1 py-0.5 text-[9px] font-bold uppercase ${
                            d.side === "LONG"
                              ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                              : "bg-red-950/70 text-red-300 border border-red-500/40"
                          }`}
                        >
                          {d.event_type} · {d.side}
                        </span>
                      </div>
                      <span className="text-[10px] text-[#697991]">
                        {d.recorded_at_utc.replace("T", " ").slice(5, 19)}
                      </span>
                    </div>
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-[#9fb0c7] truncate max-w-[180px]">{d.label}</span>
                      <span className="text-cyan-300 font-bold">
                        Δ {fmtCompactUsd(d.delta_notional_usd)}
                      </span>
                    </div>
                    <div className="text-[10px] text-[#697991]">
                      New Notional: {fmtCompactUsd(d.new_notional_usd)}
                    </div>
                  </div>
                ))
              )}
            </div>
          </section>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
