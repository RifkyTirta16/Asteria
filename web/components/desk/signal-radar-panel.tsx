"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  apiDeskSignals,
  apiErrorDetail,
  type DeskStrategyProfile,
  type SignalRadarItem,
  type SignalRadarResponse,
} from "@/lib/api";
import { fmtPrice } from "@/lib/formatters";

interface SignalRadarPanelProps {
  compact?: boolean;
  selectedSymbol?: string;
  strategyProfile?: DeskStrategyProfile;
  onStrategyProfileChange?: (profile: DeskStrategyProfile) => void;
  onSelectSignal?: (item: SignalRadarItem) => void;
}

const PROFILE_OPTIONS: Array<{ value: DeskStrategyProfile; label: string }> = [
  { value: "regime_filtered", label: "regime_filtered" },
  { value: "structural_trend_v2", label: "structural_trend_v2" },
  { value: "range_mean_reversion", label: "range_mean_reversion" },
  { value: "baseline_legacy", label: "baseline_legacy" },
];

function actionBadgeClass(action: SignalRadarItem["action"]): string {
  if (action === "LONG") return "bg-emerald-950/75 border-emerald-500/50 text-emerald-300";
  if (action === "SHORT") return "bg-red-950/75 border-red-500/50 text-red-300";
  return "bg-[#111722] border-[#2b3648] text-[#9fb0c7]";
}

function regimeLabel(regime: string | null): string {
  if (!regime) return "—";
  if (regime === "volatile_chop") return "CHOP";
  if (regime === "trending") return "TREND";
  if (regime === "ranging") return "RANGE";
  return regime.toUpperCase();
}

function regimeTextClass(regime: string | null): string {
  if (regime === "trending") return "text-emerald-300";
  if (regime === "volatile_chop") return "text-amber-300";
  if (regime === "ranging") return "text-cyan-300";
  return "text-[#8b9bb4]";
}

function deskHref(item: SignalRadarItem, profile: DeskStrategyProfile): string {
  const qs = new URLSearchParams({ symbol: item.symbol, profile });
  if (item.action === "LONG" || item.action === "SHORT") {
    qs.set("side", item.action);
  }
  return `/desk?${qs.toString()}`;
}

export function SignalRadarPanel({
  compact = false,
  selectedSymbol,
  strategyProfile,
  onStrategyProfileChange,
  onSelectSignal,
}: SignalRadarPanelProps) {
  const [internalProfile, setInternalProfile] = useState<DeskStrategyProfile>("regime_filtered");
  const activeProfile = strategyProfile ?? internalProfile;
  const [refreshTick, setRefreshTick] = useState(0);
  const [forceRefresh, setForceRefresh] = useState(false);

  const [data, setData] = useState<SignalRadarResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    apiDeskSignals({ strategy_profile: activeProfile, refresh: forceRefresh || undefined }, controller.signal)
      .then((res) => {
        if (!active) return;
        setData(res);
        setError(null);
        setLoading(false);
        setForceRefresh(false);
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        setError(apiErrorDetail(err) || "Gagal memindai sinyal pasar.");
        setLoading(false);
        setForceRefresh(false);
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [activeProfile, refreshTick, forceRefresh]);

  const triggerRescan = () => {
    setLoading(true);
    setError(null);
    setForceRefresh(true);
    setRefreshTick((t) => t + 1);
  };

  const handleProfileChange = (next: DeskStrategyProfile) => {
    setLoading(true);
    setError(null);
    if (onStrategyProfileChange) {
      onStrategyProfileChange(next);
    } else {
      setInternalProfile(next);
    }
  };

  const signals = data?.signals ?? [];
  const activeCount = data?.active_count ?? 0;
  const holdCount = data?.hold_count ?? 0;

  return (
    <section
      data-testid="signal-radar-panel"
      aria-labelledby="signal-radar-title"
      className="terminal-panel overflow-hidden"
    >
      <div className="terminal-panel-header px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <h2
            id="signal-radar-title"
            className="font-mono text-[11px] font-bold uppercase tracking-wider text-amber-400"
          >
            RADAR SINYAL AKTIF (LONG / SHORT / HOLD)
          </h2>
          <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-red-950/65 border border-red-500/45 text-red-300">
            PAPER ONLY
          </span>
          <span className="px-1.5 py-0.5 text-[10px] font-mono bg-[#0d121b] border border-[#243042] text-cyan-300">
            DETERMINISTIK $0
          </span>
          {data && (
            <>
              <span className="px-1.5 py-0.5 text-[10px] font-mono font-bold bg-emerald-950/60 border border-emerald-500/40 text-emerald-300">
                AKTIF: {activeCount}
              </span>
              <span className="px-1.5 py-0.5 text-[10px] font-mono bg-[#0d121b] border border-[#243042] text-[#9fb0c7]">
                HOLD: {holdCount}
              </span>
            </>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {!compact && (
            <select
              aria-label="Profil strategi Radar Sinyal"
              value={activeProfile}
              onChange={(e) => handleProfileChange(e.target.value as DeskStrategyProfile)}
              className="h-7 px-2 bg-[#06090e] border border-[#243042] font-mono text-[10px] text-[#e6edf3] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
            >
              {PROFILE_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          )}
          <Button
            variant="outline"
            size="sm"
            onClick={triggerRescan}
            disabled={loading}
            className="h-7 px-2.5 text-[10px]"
          >
            {loading ? "MEMINDAI…" : "SCAN ULANG"}
          </Button>
          {compact && (
            <Link
              href="/desk"
              className="text-[10px] font-mono text-cyan-400 hover:underline whitespace-nowrap"
            >
              BUKA DESK →
            </Link>
          )}
        </div>
      </div>

      <div className="p-2.5 space-y-2">
        {error ? (
          <div
            role="alert"
            data-testid="signal-radar-error"
            className="p-2.5 border border-red-500/45 bg-red-950/30 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 font-mono text-xs"
          >
            <span className="text-red-200 break-words">{error}</span>
            <Button variant="outline" size="sm" onClick={triggerRescan} className="shrink-0">
              COBA LAGI
            </Button>
          </div>
        ) : loading && signals.length === 0 ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2" aria-live="polite">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="h-14 bg-[#070a0f] border border-[#18202c] animate-pulse" />
            ))}
          </div>
        ) : signals.length === 0 ? (
          <div className="p-4 text-center font-mono text-xs text-[#8b9bb4] bg-[#070a0f] border border-[#18202c]">
            Belum ada sinyal pasar yang dapat dipindai saat ini. Coba klik SCAN ULANG.
          </div>
        ) : (
          <div className="overflow-x-auto border border-[#18202c]">
            <table className="w-full min-w-[780px] font-mono text-xs tabular-nums">
              <thead>
                <tr className="border-b border-[#18202c] bg-[#080b10] text-[10px] text-[#7c8da6]">
                  <th className="text-left px-3 py-1.5">KOIN</th>
                  <th className="text-center px-2 py-1.5">AKSI</th>
                  <th className="text-right px-2 py-1.5">MARK / ENTRY</th>
                  <th className="text-right px-2 py-1.5">STOP LOSS</th>
                  <th className="text-right px-2 py-1.5">TAKE PROFIT</th>
                  <th className="text-right px-2 py-1.5">R:R</th>
                  <th className="text-center px-2 py-1.5">KONDISI (1J / 4J)</th>
                  {!compact && <th className="text-left px-2 py-1.5">ALASAN SINGKAT</th>}
                  <th className="text-right px-3 py-1.5">TINDAKAN</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#141a24]">
                {signals.map((item) => {
                  const isSelected = selectedSymbol?.toUpperCase() === item.symbol;
                  return (
                    <tr
                      key={item.symbol}
                      className={`hover:bg-[#111722] transition-colors ${
                        isSelected ? "bg-amber-950/15" : ""
                      }`}
                    >
                      <td className="px-3 py-2 font-bold text-amber-400 whitespace-nowrap">
                        {item.symbol}-PERP
                      </td>
                      <td className="px-2 py-2 text-center whitespace-nowrap">
                        <span
                          className={`inline-block min-w-[54px] px-1.5 py-0.5 border text-[10px] font-bold ${actionBadgeClass(
                            item.action,
                          )}`}
                        >
                          {item.action}
                        </span>
                      </td>
                      <td className="px-2 py-2 text-right whitespace-nowrap">
                        <div className="text-cyan-300 font-semibold">{fmtPrice(item.mark_price)}</div>
                        {item.entry_price !== null && (
                          <div className="text-[10px] text-[#8b9bb4]">
                            Entry: {fmtPrice(item.entry_price)}
                          </div>
                        )}
                      </td>
                      <td className="px-2 py-2 text-right whitespace-nowrap">
                        {item.stop_loss !== null ? (
                          <>
                            <div className="text-red-300">{fmtPrice(item.stop_loss)}</div>
                            {item.stop_distance_pct !== null && (
                              <div className="text-[10px] text-[#697991]">
                                -{item.stop_distance_pct.toFixed(2)}%
                              </div>
                            )}
                          </>
                        ) : (
                          <span className="text-[#697991]">—</span>
                        )}
                      </td>
                      <td className="px-2 py-2 text-right whitespace-nowrap">
                        {item.take_profit !== null ? (
                          <>
                            <div className="text-emerald-300">{fmtPrice(item.take_profit)}</div>
                            {item.target_distance_pct !== null && (
                              <div className="text-[10px] text-[#697991]">
                                +{item.target_distance_pct.toFixed(2)}%
                              </div>
                            )}
                          </>
                        ) : (
                          <span className="text-[#697991]">—</span>
                        )}
                      </td>
                      <td className="px-2 py-2 text-right text-[#cbd5e1] whitespace-nowrap">
                        {item.risk_reward !== null ? `1:${item.risk_reward.toFixed(2)}` : "—"}
                      </td>
                      <td className="px-2 py-2 text-center whitespace-nowrap">
                        <span className={`text-[10px] font-bold ${regimeTextClass(item.regime_1h)}`}>
                          {regimeLabel(item.regime_1h)}
                        </span>
                        <span className="text-[#55647a] mx-1">/</span>
                        <span className="text-[10px] text-[#9fb0c7] uppercase">{item.trend_4h ?? "—"}</span>
                      </td>
                      {!compact && (
                        <td className="px-2 py-2 font-sans text-[11px] text-[#cbd5e1] max-w-[300px]">
                          {item.reason_id}
                        </td>
                      )}
                      <td className="px-3 py-2 text-right whitespace-nowrap">
                        {onSelectSignal ? (
                          <button
                            type="button"
                            onClick={() => onSelectSignal(item)}
                            className="px-2 py-1 bg-[#111722] border border-[#2b3648] hover:border-amber-400 text-[10px] font-bold text-amber-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
                          >
                            PILIH
                          </button>
                        ) : (
                          <Link
                            href={deskHref(item, activeProfile)}
                            className="inline-block px-2 py-1 bg-[#111722] border border-[#2b3648] hover:border-amber-400 text-[10px] font-bold text-cyan-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
                          >
                            ANALISIS →
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] font-mono text-[#7c8da6]">
          <span>
            Sinyal bersifat simulasi &amp; edukatif (bukan saran keuangan; eksekusi uang asli dikunci).
          </span>
          {data?.scanned_at_utc && (
            <span>
              Scan UTC: {data.scanned_at_utc.slice(11, 19)}
              {data.cached ? " (cache 60d)" : " (segar)"}
            </span>
          )}
        </div>
      </div>
    </section>
  );
}
