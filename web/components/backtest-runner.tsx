"use client";

import { useCallback, useEffect, useState } from "react";
import {
  apiCreateBacktest,
  apiErrorDetail,
  apiErrorStatus,
  apiGetBacktest,
  apiListBacktests,
  type BacktestJob,
  type BacktestResult,
} from "@/lib/api";
import { subscribeSessionEnded } from "@/lib/session-sync";
import { Button } from "./ui/button";

export function BacktestRunner() {
  const [symbol, setSymbol] = useState("BTC");
  const [profile, setProfile] = useState("regime_filtered");
  const [days, setDays] = useState(7);
  const [pending, setPending] = useState(false);
  const [job, setJob] = useState("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [history, setHistory] = useState<BacktestJob[]>([]);
  const busy = pending || !!job;

  const loadHistory = useCallback(async (signal?: AbortSignal) => {
    try {
      const data = await apiListBacktests(5, signal);
      if (signal?.aborted) return;
      const jobs = Array.isArray(data.jobs) ? data.jobs : [];
      setHistory(jobs);
      const active = jobs.find((item) => item.status === "queued" || item.status === "running");
      if (active) {
        setJob(active.job_id);
      }
    } catch (err: unknown) {
      if (signal?.aborted) return;
      if (apiErrorStatus(err) === 401) {
        setHistory([]);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    apiListBacktests(5, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        const jobs = Array.isArray(data.jobs) ? data.jobs : [];
        setHistory(jobs);
        const active = jobs.find((item) => item.status === "queued" || item.status === "running");
        if (active) {
          setJob(active.job_id);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (apiErrorStatus(err) === 401) {
          setHistory([]);
        }
      });

    const clearPrivate = () => {
      setHistory([]);
      setResult(null);
      setJob("");
      setError("");
    };
    const unsubscribe = subscribeSessionEnded(clearPrivate);
    window.addEventListener("asteria-session-expired", clearPrivate);
    return () => {
      controller.abort();
      unsubscribe();
      window.removeEventListener("asteria-session-expired", clearPrivate);
    };
  }, []);

  useEffect(() => {
    if (!job) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await apiGetBacktest(job);
        if (stopped) return;
        if (data.status === "completed") {
          setResult(data.result);
          void loadHistory();
        } else if (data.status === "failed") {
          setError(data.error);
          void loadHistory();
        } else {
          timer = setTimeout(poll, 2500);
          return;
        }
        setJob("");
      } catch (err: unknown) {
        if (stopped) return;
        if (apiErrorStatus(err) === 401) {
          setHistory([]);
          setResult(null);
        }
        setError("Status simulasi tidak tersedia. Periksa koneksi dan sesi login.");
        setJob("");
      }
    }
    void poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [job, loadHistory]);

  async function run() {
    setPending(true);
    setResult(null);
    setError("");
    try {
      const data = await apiCreateBacktest({ symbol, strategy_profile: profile, days });
      setJob(data.job_id);
      void loadHistory();
    } catch (err: unknown) {
      setError(
        apiErrorStatus(err) === 401
          ? "Login untuk menjalankan simulasi."
          : apiErrorDetail(err) || "Gagal memulai simulasi.",
      );
    } finally {
      setPending(false);
    }
  }

  const field = "bg-[#070a0f] text-slate-200 border border-[#243042] px-2 py-1.5";
  return (
    <section className="terminal-panel p-3 space-y-2 font-mono text-xs">
      <h2 className="font-bold text-amber-400">SIMULASI WALK-FORWARD · 1H + 4H</h2>
      <div className="flex flex-wrap gap-2">
        <select
          aria-label="Simbol simulasi"
          className={field}
          disabled={busy}
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
        >
          {["BTC", "ETH", "SOL"].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <select
          aria-label="Strategi"
          className={field}
          disabled={busy}
          value={profile}
          onChange={(e) => setProfile(e.target.value)}
        >
          {["regime_filtered", "baseline_legacy", "range_mean_reversion", "structural_trend_v2"].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <select
          aria-label="Periode"
          className={field}
          disabled={busy}
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
        >
          {[7, 14, 30].map((n) => (
            <option value={n} key={n}>
              {n} hari
            </option>
          ))}
        </select>
        <Button size="sm" disabled={busy} onClick={run}>
          {busy ? "MENGHITUNG…" : "JALANKAN BACKTEST"}
        </Button>
      </div>
      <p className="text-slate-400">
        Candle tertutup dan funding Hyperliquid · 60% latih / 40% uji · Riwayat tersimpan di database akun.
      </p>
      {error && (
        <p role="alert" className="text-red-300">
          {error}
        </p>
      )}
      {result && (
        <div role="status" className="space-y-1 tabular-nums text-slate-200">
          <strong>
            {result.symbol} · {result.strategy_profile}
          </strong>
          {(["overall", "out_of_sample"] as const).map((key) => {
            const row = result[key];
            return (
              <p key={key}>
                {key === "overall" ? "Total" : "Uji OOS"} · {row.start_utc.slice(0, 10)} –{" "}
                {row.end_utc.slice(0, 10)} · {row.bars_evaluated} bar · {row.total_trades} transaksi · Return{" "}
                {row.net_return_pct.toFixed(2)}% · B&amp;H {row.buy_and_hold_return_pct.toFixed(2)}% · Max DD{" "}
                {row.max_drawdown_pct.toFixed(2)}%
              </p>
            );
          })}
        </div>
      )}
      {history.length > 0 && (
        <div className="pt-2 border-t border-[#1c2635] space-y-1.5">
          <div className="text-[10px] font-bold text-[#8b9bb4] tracking-wider">
            RIWAYAT SIMULASI TERSIMPAN
          </div>
          <ul className="space-y-1">
            {history.map((item) => {
              const label = `${item.symbol ?? "—"} · ${item.strategy_profile ?? "—"} · ${item.days ?? "—"}h`;
              const statusTone =
                item.status === "completed"
                  ? "text-emerald-400"
                  : item.status === "failed"
                    ? "text-red-400"
                    : "text-amber-300";
              return (
                <li
                  key={item.job_id}
                  className="text-[11px] bg-[#070a0f] border border-[#1c2635] px-2 py-1 space-y-1"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-slate-300 truncate">{label}</span>
                    <div className="flex items-center gap-2 shrink-0">
                      <span className={statusTone}>{item.status.toUpperCase()}</span>
                      {item.status === "completed" && (
                        <button
                          type="button"
                          onClick={() => {
                            setError("");
                            setResult(item.result);
                          }}
                          className="px-1.5 py-0.5 border border-cyan-500/40 text-cyan-300 hover:bg-cyan-950/40 focus:outline-none focus:ring-1 focus:ring-cyan-400"
                        >
                          LIHAT
                        </button>
                      )}
                    </div>
                  </div>
                  {item.status === "failed" && item.error && (
                    <p className="text-[10px] text-red-300/90 break-words">{item.error}</p>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}
