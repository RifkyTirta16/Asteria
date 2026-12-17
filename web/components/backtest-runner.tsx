"use client";

import { useEffect, useState } from "react";
import { apiCreateBacktest, apiGetBacktest } from "@/lib/api";
import { Button } from "./ui/button";

type WindowResult = {
  net_return_pct: number;
  buy_and_hold_return_pct: number;
  max_drawdown_pct: number;
  total_trades: number;
  bars_evaluated: number;
  start_utc: string;
  end_utc: string;
};

type Result = {
  symbol: string;
  strategy_profile: string;
  overall: WindowResult;
  out_of_sample: WindowResult;
};

export function BacktestRunner() {
  const [symbol, setSymbol] = useState("BTC");
  const [profile, setProfile] = useState("regime_filtered");
  const [days, setDays] = useState(7);
  const [pending, setPending] = useState(false);
  const [job, setJob] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const busy = pending || !!job;

  useEffect(() => {
    if (!job) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await apiGetBacktest(job);
        if (stopped) return;
        if (data.status === "completed") setResult(data.result);
        else if (data.status === "failed") setError(data.error);
        else {
          timer = setTimeout(poll, 2500);
          return;
        }
        setJob("");
      } catch {
        if (stopped) return;
        setError("Status simulasi tidak tersedia. Periksa koneksi dan sesi login.");
        setJob("");
      }
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [job]);

  async function run() {
    setPending(true);
    setResult(null);
    setError("");
    try {
      const data = await apiCreateBacktest({ symbol, strategy_profile: profile, days });
      setJob(data.job_id);
    } catch (err: any) {
      setError(err.status === 401 ? "Login untuk menjalankan simulasi." : err.detail || "Gagal memulai simulasi.");
    } finally {
      setPending(false);
    }
  }

  const field = "bg-[#070a0f] text-slate-200 border border-[#243042] px-2 py-1.5";
  return (
    <section className="terminal-panel p-3 space-y-2 font-mono text-xs">
      <h2 className="font-bold text-amber-400">SIMULASI WALK-FORWARD · 1H + 4H</h2>
      <div className="flex flex-wrap gap-2">
        <select aria-label="Simbol simulasi" className={field} disabled={busy} value={symbol} onChange={e => setSymbol(e.target.value)}>
          {["BTC", "ETH", "SOL"].map(s => <option key={s}>{s}</option>)}
        </select>
        <select aria-label="Strategi" className={field} disabled={busy} value={profile} onChange={e => setProfile(e.target.value)}>
          {["regime_filtered", "baseline_legacy", "range_mean_reversion", "structural_trend_v2"].map(s => <option key={s}>{s}</option>)}
        </select>
        <select aria-label="Periode" className={field} disabled={busy} value={days} onChange={e => setDays(Number(e.target.value))}>
          {[7, 14, 30].map(n => <option value={n} key={n}>{n} hari</option>)}
        </select>
        <Button size="sm" disabled={busy} onClick={run}>{busy ? "MENGHITUNG…" : "JALANKAN BACKTEST"}</Button>
      </div>
      <p className="text-slate-400">Candle tertutup dan funding Hyperliquid · 60% latih / 40% uji · Hasil sementara terpisah dari laporan di bawah.</p>
      {error && <p role="alert" className="text-red-300">{error}</p>}
      {result && <div role="status" className="space-y-1 tabular-nums text-slate-200">
        <strong>{result.symbol} · {result.strategy_profile}</strong>
        {(["overall", "out_of_sample"] as const).map(key => {
          const row = result[key];
          return <p key={key}>
            {key === "overall" ? "Total" : "Uji OOS"} · {row.start_utc.slice(0,10)} – {row.end_utc.slice(0,10)} · {row.bars_evaluated} bar · {row.total_trades} transaksi · Return {row.net_return_pct.toFixed(2)}% · B&amp;H {row.buy_and_hold_return_pct.toFixed(2)}% · Max DD {row.max_drawdown_pct.toFixed(2)}%
          </p>;
        })}
      </div>}
    </section>
  );
}
