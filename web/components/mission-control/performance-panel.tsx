"use client";

import Link from "next/link";
import type { Portfolio } from "@/lib/api";
import { fmtPrice, fmtUsd } from "@/lib/formatters";
import {
  formatUtcTimestamp,
  type BadgeTone,
  type ProbePhase,
  type SessionAccessState,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface PerformancePanelProps {
  sessionState: SessionAccessState;
  portfolioPhase: ProbePhase;
  portfolio: Portfolio | null;
  portfolioError: string | null;
  portfolioVerifiedAt: string | null;
  accountSwitchedNotice: string | null;
  isRefreshing: boolean;
  onRetry: () => Promise<void>;
}

export function PerformancePanel({
  sessionState,
  portfolioPhase,
  portfolio,
  portfolioError,
  portfolioVerifiedAt,
  accountSwitchedNotice,
  isRefreshing,
  onRetry,
}: PerformancePanelProps) {
  const badge: { tone: BadgeTone; label: string } =
    sessionState === "loading" || portfolioPhase === "loading"
      ? { tone: "loading", label: "MEMERIKSA SESI" }
      : sessionState === "expired"
        ? { tone: "error", label: "SESI BERAKHIR" }
        : sessionState === "unauthenticated"
          ? { tone: "neutral", label: "BELUM LOGIN" }
          : portfolioPhase === "error" || !portfolio
            ? { tone: "error", label: "GAGAL MEMUAT" }
            : { tone: "healthy", label: "TERAUTENTIKASI" };

  const positions = portfolio?.positions || [];
  const perf = portfolio?.performance;
  const totalEquity = portfolio ? (portfolio.equity_usd ?? portfolio.cash_balance) : 0;
  const netPnl = portfolio ? totalEquity - portfolio.initial_equity : 0;
  const unrealizedPnl = positions.reduce((sum, pos) => sum + pos.unrealized_pnl_usd, 0);

  return (
    <section
      aria-labelledby="performance-panel-heading"
      className="terminal-panel"
      data-testid="panel-performance"
    >
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2
          id="performance-panel-heading"
          className="text-[11px] font-bold tracking-wider uppercase text-amber-400"
        >
          PERFORMA &amp; PORTOFOLIO PAPER · /API/V1/PORTFOLIO
        </h2>
        <StatusBadge tone={badge.tone} label={badge.label} />
      </div>

      <div className="p-3 space-y-3">
        {sessionState === "loading" || portfolioPhase === "loading" ? (
          <div className="space-y-2 py-3 animate-pulse motion-reduce:animate-none">
            <div className="h-12 bg-[#111722]" />
            <div className="h-12 bg-[#111722]" />
          </div>
        ) : sessionState === "expired" ? (
          <div
            role="alert"
            className="p-3.5 bg-red-950/30 border border-red-500/45 space-y-2.5"
            data-testid="session-expired-notice"
          >
            <div className="font-mono text-xs font-bold text-red-300">
              SESI BERAKHIR — DATA PRIBADI TELAH DIBERSIHKAN
            </div>
            <p className="font-sans text-xs text-[#cbd5e1] leading-relaxed">
              Sesi login Anda tidak lagi aktif (HTTP 401). Seluruh data ekuitas, posisi, dan metrik performa
              akun telah dihapus dari layar. Login kembali untuk melihat portofolio Anda.
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <Link href="/login">
                <Button size="sm">LOGIN KEMBALI</Button>
              </Link>
              <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
                PERIKSA ULANG
              </Button>
            </div>
          </div>
        ) : sessionState === "unauthenticated" ? (
          <div
            className="p-3.5 bg-[#070a0f] border border-[#18202c] space-y-2.5"
            data-testid="guest-portfolio-notice"
          >
            <div className="font-mono text-xs font-bold text-[#e6edf3]">DATA AKUN PRIBADI DISEMBUNYIKAN</div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Login ke akun Asteria untuk menampilkan ekuitas paper, posisi terbuka, status kill-switch
              portofolio, dan performa trade terealisasi milik akun Anda.
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-0.5">
              <Link href="/login">
                <Button size="sm">LOGIN</Button>
              </Link>
              <Link href="/register">
                <Button variant="outline" size="sm">
                  REGISTER
                </Button>
              </Link>
            </div>
          </div>
        ) : portfolioPhase === "error" || !portfolio ? (
          <div role="alert" className="p-3 bg-red-950/25 border border-red-500/40 space-y-2.5">
            <div className="font-mono text-xs font-bold text-red-300">Gagal memuat portofolio akun</div>
            <p className="font-sans text-xs text-[#cbd5e1]">
              {portfolioError || "Endpoint /api/v1/portfolio gagal merespons."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
              COBA LAGI
            </Button>
          </div>
        ) : (
          <>
            {accountSwitchedNotice && (
              <div
                role="status"
                className="p-2 bg-cyan-950/35 border border-cyan-500/40 font-sans text-[11px] text-cyan-200"
              >
                {accountSwitchedNotice}
              </div>
            )}

            {/* Account Summary Grid (1 col mobile, 2 col sm+) */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono tabular-nums">
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[10px] text-[#7c8da6]">EKUITAS AKUN PAPER</div>
                <div className="text-base font-bold text-cyan-300 mt-0.5">{fmtUsd(totalEquity)}</div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  Kas bebas: {fmtUsd(portfolio.cash_balance)}
                </div>
              </div>

              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[10px] text-[#7c8da6]">NET PNL VS MODAL AWAL</div>
                <div
                  className={`text-base font-bold mt-0.5 ${
                    netPnl >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {netPnl >= 0 ? "+" : ""}
                  {fmtUsd(netPnl)}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  Unrealized: {unrealizedPnl >= 0 ? "+" : ""}
                  {fmtUsd(unrealizedPnl)}
                </div>
              </div>

              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[10px] text-[#7c8da6]">POSISI PAPER TERBUKA</div>
                <div className="text-base font-bold text-[#e6edf3] mt-0.5">{positions.length}</div>
                <div className="text-[10px] text-[#697991] mt-0.5">
                  Modal awal: {fmtUsd(portfolio.initial_equity)}
                </div>
              </div>

              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[10px] text-[#7c8da6]">KILL-SWITCH PORTOFOLIO</div>
                <div
                  className={`text-base font-bold mt-0.5 ${
                    portfolio.kill_switch_active ? "text-red-400" : "text-emerald-400"
                  }`}
                >
                  {portfolio.kill_switch_active ? "AKTIF (TERPICU)" : "SIAGA (ARMED)"}
                </div>
                <div className="text-[10px] text-[#697991] mt-0.5">Indikator baca-saja</div>
              </div>
            </div>

            {/* Realized Performance Metrics */}
            <div className="pt-2 border-t border-[#18202c] space-y-2">
              <div className="flex items-center justify-between font-mono text-[10px]">
                <span className="text-[#9fb0c7] font-bold uppercase tracking-wider">
                  RINGKASAN PERFORMA TEREALISASI
                </span>
                <span className="text-[#7c8da6] tabular-nums">
                  {perf?.total_trades ?? portfolio.recent_trades.length} TRADE TERTUTUP
                </span>
              </div>

              {perf && perf.total_trades > 0 ? (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 font-mono text-[11px] tabular-nums">
                  <div className="p-2 bg-[#080b10] border border-[#161e2b]">
                    <div className="text-[9px] text-[#7c8da6]">WIN RATE</div>
                    <div className="font-bold text-[#e6edf3] mt-0.5">
                      {perf.win_rate_pct.toFixed(1)}% ({perf.wins}W/{perf.losses}L)
                    </div>
                  </div>
                  <div className="p-2 bg-[#080b10] border border-[#161e2b]">
                    <div className="text-[9px] text-[#7c8da6]">PROFIT FACTOR</div>
                    <div className="font-bold text-cyan-300 mt-0.5">
                      {perf.profit_factor !== null ? perf.profit_factor.toFixed(2) : "—"}
                    </div>
                  </div>
                  <div className="p-2 bg-[#080b10] border border-[#161e2b]">
                    <div className="text-[9px] text-[#7c8da6]">MAX DRAWDOWN</div>
                    <div className="font-bold text-amber-300 mt-0.5">
                      -{perf.max_drawdown_pct.toFixed(2)}%
                    </div>
                  </div>
                </div>
              ) : (
                <p className="p-2.5 bg-[#080b10] border border-[#161e2b] font-sans text-[11px] text-[#8b9bb4]">
                  Belum ada trade paper tertutup pada akun ini. Metrik win rate dan profit factor akan
                  dihitung otomatis setelah posisi ditutup.
                </p>
              )}
            </div>

            {/* Active Open Positions */}
            <div className="pt-2 border-t border-[#18202c] space-y-2">
              <div className="flex items-center justify-between font-mono text-[10px]">
                <span className="text-[#9fb0c7] font-bold uppercase tracking-wider">
                  POSISI AKTIF ({positions.length})
                </span>
                <Link
                  href="/portfolio"
                  className="text-cyan-400 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-500"
                >
                  BUKA PORTFOLIO DESK →
                </Link>
              </div>

              {positions.length === 0 ? (
                <p className="p-2.5 bg-[#080b10] border border-[#161e2b] font-sans text-[11px] text-[#8b9bb4]">
                  Tidak ada posisi paper terbuka saat ini.
                </p>
              ) : (
                <div className="space-y-1.5 font-mono text-[11px] tabular-nums">
                  {positions.slice(0, 5).map((pos) => {
                    const hasFunding =
                      typeof pos.funding_usd === "number" && Number.isFinite(pos.funding_usd);
                    const fundingVal = hasFunding ? (pos.funding_usd as number) : 0;
                    const fundingSign = fundingVal > 0 ? "+" : fundingVal < 0 ? "-" : "";
                    return (
                      <div
                        key={pos.id}
                        data-testid={`open-position-row-${pos.id}`}
                        className="p-2 bg-[#070a0f] border border-[#18202c] space-y-1"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-bold text-amber-400">{pos.symbol}-PERP</span>
                            <span
                              className={`px-1.5 py-0.5 text-[10px] font-bold border ${
                                pos.side === "LONG"
                                  ? "bg-emerald-950/60 text-emerald-300 border-emerald-500/40"
                                  : "bg-red-950/60 text-red-300 border-red-500/40"
                              }`}
                            >
                              {pos.side}
                            </span>
                            <span className="text-[#9fb0c7]">
                              {pos.size_coins.toFixed(4)} @ {fmtPrice(pos.entry_price)}
                            </span>
                            {pos.mark_stale && <StatusBadge tone="degraded" label="HARGA KEDALUWARSA" />}
                          </div>
                          <span
                            className={`font-bold ${
                              pos.unrealized_pnl_usd >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {pos.unrealized_pnl_usd >= 0 ? "+" : ""}
                            {fmtUsd(pos.unrealized_pnl_usd)}
                          </span>
                        </div>
                        {(hasFunding || pos.mark_price !== undefined || pos.mark_stale) && (
                          <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-[#8b9bb4]">
                            <span>
                              Mark:{" "}
                              <strong className={pos.mark_stale ? "text-amber-300" : "text-[#cbd5e1]"}>
                                {fmtPrice(pos.mark_price)}
                              </strong>
                              {pos.mark_stale ? " (kedaluwarsa)" : ""}
                            </span>
                            {hasFunding && (
                              <span
                                data-testid={`position-funding-${pos.id}`}
                                className={
                                  fundingVal > 0
                                    ? "text-emerald-400"
                                    : fundingVal < 0
                                      ? "text-red-400"
                                      : "text-[#8b9bb4]"
                                }
                              >
                                Funding: {fundingSign}
                                {fmtUsd(Math.abs(fundingVal), 4)}
                              </span>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {positions.length > 5 && (
                    <div className="text-[10px] text-[#7c8da6]">
                      +{positions.length - 5} posisi lainnya di halaman Portfolio.
                    </div>
                  )}
                </div>
              )}
            </div>

            <div className="pt-2 border-t border-[#141a24] flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-[#697991]">
              <span>Akun: {portfolio.name || `#${portfolio.account_id}`}</span>
              <span>Terverifikasi: {formatUtcTimestamp(portfolioVerifiedAt)}</span>
            </div>
          </>
        )}
      </div>
    </section>
  );
}
