"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  apiErrorDetail,
  apiForwardPaper,
  type ForwardBook,
  type ForwardRun,
  type ForwardStatus,
} from "@/lib/api";
import { fmtPrice, fmtUsd } from "@/lib/formatters";
import { useDataRefresh } from "@/lib/use-data-refresh";
import { StatusBadge } from "./status-badge";

const states = {
  ready: "Siap diuji",
  no_key: "Perlu Gemini",
  unavailable: "Tidak tersedia",
  running: "Berjalan",
  settling: "Menyelesaikan",
  finished: "Selesai",
  incomplete: "Belum lengkap",
  stopped: "Dihentikan",
};

const actionLabels: Record<string, string> = {
  HOLD: "Tunggu",
  POSITION_OPEN: "Posisi aktif",
  NO_CONTROL_ENTRY: "Tanpa kandidat",
  INELIGIBLE: "Tidak memenuhi syarat",
  VETO: "Ditahan Gemini",
  ERROR: "Opini gagal",
  SKIPPED: "Dilewati",
  RISK_REJECTED: "Ditolak RiskGate",
  CASH_LIMIT: "Batas kas",
};
const time = (stamp: number) =>
  new Date(stamp * 1000).toLocaleString("id-ID", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Jakarta",
  });

function Book({ name, data }: { name: string; data: ForwardBook }) {
  return (
    <div className="min-w-0 border border-[#223146] bg-[#070b12] px-3 py-2 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-1">
        <h3 className="text-[11px] uppercase tracking-wider text-[#c3d2e7]">{name}</h3>
        <span className="text-[10px] text-[#97a8bc]">{data.open} terbuka</span>
      </div>
      <div className="flex flex-wrap items-baseline gap-2">
        <strong className="text-base text-white">{fmtUsd(data.equity)}</strong>
        <span
          className={data.net < 0 ? "text-red-300" : data.net > 0 ? "text-emerald-300" : "text-slate-400"}
        >
          {data.net > 0 ? "+" : ""}
          {fmtUsd(data.net)}
        </span>
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px]">
        <span>
          Win rate <b>{data.win_rate === null ? "—" : data.win_rate + "%"}</b> ({data.wins}/{data.closed})
        </span>
        <span>Drawdown {data.drawdown.toFixed(2)}%</span>
      </div>
      {data.exits.length > 0 && (
        <details>
          <summary className="cursor-pointer text-amber-300">Transaksi ditutup ({data.closed})</summary>
          {data.exits.map((trade, i) => (
            <p key={i} className="mt-1">
              {time(trade.at)} · {trade.reason} · {fmtUsd(trade.pnl)}
            </p>
          ))}
        </details>
      )}
    </div>
  );
}

function Results({ run }: { run: ForwardRun }) {
  const { journal, control, gemini } = run.summary;
  const awaiting = run.state === "running" && !run.last && !run.probe;
  return (
    <>
      <div className="flex flex-wrap gap-x-5 gap-y-1 text-[11px]">
        <span>
          {time(run.started)} – {time(run.end)} WIB
        </span>
        <span>{journal.length}/24 candle</span>
        <span>
          {run.calls}/24 panggilan · {run.tokens} token
        </span>
      </div>
      <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
        <Book name="Tanpa AI" data={control} />
        <Book name="Filter Gemini" data={gemini} />
      </div>
      <p className="text-[11px] text-slate-400">
        {awaiting
          ? "Menunggu konfirmasi harga dari server. "
          : run.last
            ? "Pembaruan terakhir " + time(run.last) + " WIB. "
            : run.probe
              ? "Harga awal " + fmtPrice(run.probe.price) + " · " + time(run.probe.at) + " WIB. "
              : ""}
        {run.pending
          ? "Sedang menilai kandidat. "
          : run.next
            ? "Candle berikutnya " + time(run.next) + " WIB. "
            : ""}
        Win rate dihitung dari transaksi tertutup.
      </p>
      {(run.missed.length > 0 || run.error || run.state === "incomplete") && (
        <p className="text-amber-300" role="status">
          Periksa kelengkapan data · {run.missed.length} candle terlewat {run.error && "· " + run.error}
        </p>
      )}
      {journal.length === 0 ? (
        <p>Belum ada keputusan pada candle baru.</p>
      ) : (
        <details className="border-t border-[#202d3d] pt-2">
          <summary className="cursor-pointer text-amber-300">Jurnal keputusan ({journal.length})</summary>
          <ol className="max-h-72 overflow-y-auto">
            {[...journal].reverse().map((row) => (
              <li key={row.slot} className="border-b border-[#202d3d] py-2 space-y-1 break-words">
                <strong className="text-white">
                  {time(row.slot)} WIB · BTC {fmtPrice(row.price)}
                </strong>
                <p>
                  1j {row.trend1} · 4j {row.trend4}
                </p>
                <p>
                  Tanpa AI {actionLabels[row.control] ?? row.control} · Gemini{" "}
                  {actionLabels[row.gemini] ?? row.gemini}
                </p>
                <p className="text-[#9fb0c7]">{row.error || row.reason}</p>
              </li>
            ))}
          </ol>
        </details>
      )}
    </>
  );
}

export function ForwardPaperPanel({ userId, online }: { userId: number; online: boolean }) {
  const [data, setData] = useState<ForwardStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const active = useRef<AbortController | null>(null);
  const run = useCallback(
    async (op: "status" | "start" | "stop") => {
      if (!online || active.current) return;
      const controller = new AbortController();
      active.current = controller;
      const timeout = setTimeout(() => controller.abort(), 30000);
      setBusy(true);
      try {
        const value = await apiForwardPaper(userId, op, controller.signal);
        if (active.current === controller) {
          setData(value);
          setError("");
          setConfirmStop(false);
        }
      } catch (err) {
        if (active.current === controller) {
          setData(null);
          setError(apiErrorDetail(err) ?? "Status belum terverifikasi. Periksa kembali sebelum memulai.");
        }
      } finally {
        clearTimeout(timeout);
        if (active.current === controller) {
          active.current = null;
          setBusy(false);
        }
      }
    },
    [userId, online],
  );
  useEffect(
    () => () => {
      active.current?.abort();
      active.current = null;
    },
    [],
  );
  const refresh = useCallback(() => run("status"), [run]);
  const running = data?.state === "running" || data?.state === "settling";
  useDataRefresh(refresh, running ? (!data.probe && !data.last ? 15000 : 60000) : undefined);
  return (
    <section
      id="live-paper"
      aria-labelledby="forward-title"
      className="terminal-panel scroll-mt-20 p-3 space-y-3 font-mono text-xs text-[#b5c4d8] tabular-nums"
    >
      <div className="flex flex-wrap gap-2 items-center justify-between">
        <div className="flex flex-wrap gap-2 items-center">
          <h2 id="forward-title" className="text-[12px] font-bold text-amber-400 tracking-wider uppercase">
            Live Paper · BTC 24 jam
          </h2>
          <StatusBadge
            tone={error || !online ? "degraded" : running ? "healthy" : "neutral"}
            label={!online ? "Offline" : error ? "Perlu diperiksa" : data ? states[data.state] : "Memuat"}
          />
        </div>
        <div className="flex gap-2 items-center flex-wrap">
          <Button size="sm" variant="outline" disabled={busy || !online} onClick={refresh}>
            Cek simulasi
          </Button>
          {data?.state === "ready" && (
            <Button size="sm" disabled={busy || !online} onClick={() => run("start")}>
              Mulai simulasi 24 jam
            </Button>
          )}
          {data?.state === "running" && !confirmStop && (
            <Button
              size="sm"
              variant="outline"
              disabled={busy || !online}
              onClick={() => setConfirmStop(true)}
            >
              Hentikan uji
            </Button>
          )}
        </div>
      </div>
      {error && (
        <p role="alert" className="text-amber-300">
          {error}
        </p>
      )}
      {data?.state === "no_key" && (
        <p>
          Hubungkan Gemini untuk membandingkan dua simulasi.{" "}
          <Link className="text-amber-300 underline" href="/settings">
            Buka pengaturan
          </Link>
        </p>
      )}
      {data?.state === "unavailable" && <p>Penjadwal simulasi belum tersedia di server ini.</p>}
      {data?.state === "ready" && (
        <p className="max-w-4xl font-sans leading-relaxed">
          Bandingkan dua saldo virtual USD 10.000 dengan dan tanpa Gemini 3.5 Flash-Lite. Sinyal BTC 1 jam
          dengan konfirmasi 4 jam. Maksimal 24 panggilan dapat memakai kuota atau menimbulkan biaya Google.
          Uji sekali per akun. Tab boleh ditutup. Logout dari sesi ini atau pencabutan kunci menghentikan uji.
        </p>
      )}
      {data && "summary" in data && <Results run={data} />}
      {confirmStop && data?.state === "running" && (
        <div className="flex items-center gap-2 flex-wrap border border-red-900 p-2">
          <p>Hentikan uji secara permanen dan simpan hasil sementara?</p>
          <Button size="sm" variant="outline" onClick={() => setConfirmStop(false)}>
            Batal
          </Button>
          <Button size="sm" variant="destructive" disabled={busy || !online} onClick={() => run("stop")}>
            Ya, hentikan
          </Button>
        </div>
      )}
      <p className="text-[10px] uppercase tracking-wider text-slate-400">
        Simulasi harga pasar · Tanpa order bursa · Saldo portofolio utama tetap utuh
      </p>
    </section>
  );
}
