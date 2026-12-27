"use client";

import { useEffect, useState } from "react";
import {
  apiAutomationAiUsage,
  apiErrorStatus,
  type AutomationAiUsageDetailResponse,
  type AutomationStatusResponse,
} from "@/lib/api";
import {
  evaluateBudgetMeter,
  formatCurrencyAmount,
  type AutomationPhase,
  type BadgeTone,
  type BudgetMeterSummary,
  type SessionAccessState,
} from "@/lib/mission-control";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "./status-badge";

interface AiBudgetPanelProps {
  sessionState: SessionAccessState;
  userId?: number | null;
  refreshSignal?: string | null;
  automationPhase: AutomationPhase;
  automationStatus: AutomationStatusResponse | null;
  automationError: string | null;
  isRefreshing: boolean;
  onRetry: () => Promise<void>;
}

function progressBarClass(tone: BadgeTone): string {
  if (tone === "error") return "bg-red-500";
  if (tone === "degraded") return "bg-amber-400";
  if (tone === "healthy") return "bg-emerald-400";
  return "bg-cyan-400";
}

function BudgetMeterCard({
  title,
  spent,
  limit,
  currency,
  meter,
}: {
  title: string;
  spent: number;
  limit: number | null;
  currency: string;
  meter: BudgetMeterSummary;
}) {
  return (
    <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2 font-mono tabular-nums">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[9px] text-[#7c8da6]">{title}</span>
        <StatusBadge tone={meter.tone} label={meter.statusLabel} />
      </div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-bold text-[#e6edf3]">{formatCurrencyAmount(spent, currency)}</span>
        <span className="text-[10px] text-[#8b9bb4]">
          Batas: {limit !== null ? formatCurrencyAmount(limit, currency) : "Tidak ditetapkan"}
        </span>
      </div>
      {meter.pct !== null && (
        <div className="space-y-1">
          <div
            role="progressbar"
            aria-label={title}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(meter.pct)}
            className="h-1.5 w-full bg-[#141c28] overflow-hidden"
          >
            <div
              className={`h-full transition-all ${progressBarClass(meter.tone)}`}
              style={{ width: `${meter.pct.toFixed(1)}%` }}
            />
          </div>
          <div className="text-[10px] text-[#7c8da6] text-right">
            {meter.rawPct !== null ? `${meter.rawPct.toFixed(1)}% terpakai` : "—"}
          </div>
        </div>
      )}
    </div>
  );
}

export function AiBudgetPanel({
  sessionState,
  userId = null,
  refreshSignal = null,
  automationPhase,
  automationStatus,
  automationError,
  isRefreshing,
  onRetry,
}: AiBudgetPanelProps) {
  const isPrivateHidden = sessionState === "unauthenticated" || sessionState === "expired";
  const hasC2 = !isPrivateHidden && automationPhase === "ready" && automationStatus !== null;
  const usage = hasC2 ? automationStatus.ai_usage : null;

  const [usageDetailRecord, setUsageDetailRecord] = useState<{
    userId: number | null;
    data: AutomationAiUsageDetailResponse;
  } | null>(null);

  useEffect(() => {
    if (sessionState !== "authenticated" || automationPhase !== "ready") {
      return;
    }
    let cancelled = false;
    void apiAutomationAiUsage(5)
      .then((res) => {
        if (cancelled) return;
        if (res && res.policy && res.spend && Array.isArray(res.items)) {
          setUsageDetailRecord({ userId, data: res });
        } else {
          setUsageDetailRecord(null);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        const code = apiErrorStatus(err);
        if (code === 401 || code === 404 || code === 501) {
          setUsageDetailRecord(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [sessionState, userId, automationPhase, refreshSignal]);

  const usageDetail =
    sessionState === "authenticated" &&
    automationPhase === "ready" &&
    usageDetailRecord !== null &&
    usageDetailRecord.userId === userId
      ? usageDetailRecord.data
      : null;

  const dailyMeter = usage ? evaluateBudgetMeter(usage.spent_today, usage.daily_limit) : null;
  const monthlyMeter = usage ? evaluateBudgetMeter(usage.spent_month, usage.monthly_limit) : null;
  const anyLimitReached = Boolean(dailyMeter?.limitReached || monthlyMeter?.limitReached);

  const headerBadge: { tone: BadgeTone; label: string } = isPrivateHidden
    ? { tone: "neutral", label: "PERLU LOGIN" }
    : sessionState === "loading" || automationPhase === "loading"
      ? { tone: "loading", label: "MEMUAT" }
      : automationPhase === "error"
        ? { tone: "error", label: "GAGAL MEMUAT" }
        : hasC2
          ? usage
            ? {
                tone: anyLimitReached
                  ? "error"
                  : dailyMeter?.tone === "degraded" || monthlyMeter?.tone === "degraded"
                    ? "degraded"
                    : "healthy",
                label: `AKTIF · ${(usage.currency || "USD").toUpperCase()}`,
              }
            : { tone: "neutral", label: "AI NONAKTIF / TANPA TARIF" }
          : { tone: "neutral", label: "BELUM TERSEDIA · C2/M4" };

  return (
    <section aria-labelledby="ai-budget-heading" className="terminal-panel" data-testid="panel-ai-budget">
      <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
        <h2 id="ai-budget-heading" className="text-[11px] font-bold tracking-wider uppercase text-amber-400">
          ANGGARAN &amp; KUOTA AI
        </h2>
        <StatusBadge tone={headerBadge.tone} label={headerBadge.label} />
      </div>

      <div className="p-3 space-y-2.5">
        {sessionState === "loading" || automationPhase === "loading" ? (
          <div className="space-y-2 py-2 animate-pulse motion-reduce:animate-none">
            <div className="h-4 w-2/3 bg-[#151c27]" />
            <div className="h-10 w-full bg-[#111722]" />
          </div>
        ) : isPrivateHidden ? (
          <div className="p-3 bg-[#070a0f] border border-[#18202c] space-y-1.5">
            <div className="font-mono text-xs font-bold text-[#e6edf3]">
              Anggaran AI per akun disembunyikan
            </div>
            <p className="font-sans text-xs text-[#8b9bb4] leading-relaxed">
              Kuota dan pemakaian biaya AI bersifat privat per akun. Login untuk memeriksa batas anggaran AI
              akun Anda. Mode deterministik Asteria tetap dapat digunakan tanpa kunci AI.
            </p>
          </div>
        ) : automationPhase === "error" ? (
          <div role="alert" className="p-3 bg-red-950/25 border border-red-500/40 space-y-2">
            <div className="font-mono text-xs font-bold text-red-300">Data anggaran AI gagal dimuat</div>
            <p className="font-sans text-xs text-[#cbd5e1]">
              {automationError || "Endpoint status otomasi tidak merespons."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void onRetry()} disabled={isRefreshing}>
              COBA LAGI
            </Button>
          </div>
        ) : hasC2 && usage && dailyMeter && monthlyMeter ? (
          <>
            {anyLimitReached && (
              <div
                role="alert"
                data-testid="ai-budget-exhausted-alert"
                className="p-2.5 bg-red-950/35 border border-red-500/50 font-sans text-xs text-red-200 leading-relaxed"
              >
                <strong className="font-mono text-[11px] uppercase text-red-300">
                  KUOTA ANGGARAN AI TERCAPAI:
                </strong>{" "}
                Panggilan AI berbayar ditahan oleh server. Mode deterministik tetap dapat beroperasi bila
                diizinkan strategi.
              </div>
            )}

            <div className="grid grid-cols-1 gap-2">
              <BudgetMeterCard
                title="PEMAKAIAN HARI INI"
                spent={usage.spent_today}
                limit={usage.daily_limit}
                currency={usage.currency}
                meter={dailyMeter}
              />
              <BudgetMeterCard
                title="PEMAKAIAN BULAN INI"
                spent={usage.spent_month}
                limit={usage.monthly_limit}
                currency={usage.currency}
                meter={monthlyMeter}
              />
            </div>

            <p className="p-2.5 bg-[#080c12] border border-[#1c2533] font-sans text-[11px] text-[#8b9bb4] leading-relaxed">
              Seluruh angka biaya dilaporkan server dalam satu mata uang (
              <strong className="font-mono text-[#e6edf3]">{usage.currency.toUpperCase()}</strong>). Asteria
              tidak menaksir biaya di browser tanpa tarif resmi server.
            </p>

            {usageDetail && usageDetail.spend.held_reservations_count > 0 && (
              <div
                role="status"
                data-testid="ai-held-reservations-banner"
                className="p-2.5 bg-amber-950/25 border border-amber-500/40 font-sans text-[11px] text-amber-200 leading-relaxed"
              >
                <strong className="font-mono text-[10px] uppercase text-amber-300">
                  RESERVASI DITAHAN ({usageDetail.spend.held_reservations_count}):
                </strong>{" "}
                {formatCurrencyAmount(usageDetail.spend.held_reservations_cost, usage.currency)} sedang
                ditahan (status <code>RESERVED</code>/<code>UNCERTAIN_BILLING</code>) hingga penagihan
                provider jelas.
              </div>
            )}

            {usageDetail && (
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-2 font-mono text-[10px]">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[#8b9bb4]">
                  <span>TARIF: {usageDetail.policy.tariff_version}</span>
                  <span>RETENSI: {usageDetail.policy.retention_days} HARI</span>
                  <span>
                    FALLBACK: {usageDetail.policy.ai_requires_opinion ? "HOLD WAJIB AI" : "DETERMINISTIK"}
                  </span>
                </div>
                {usageDetail.items.length > 0 && (
                  <div className="space-y-1 border-t border-[#18202c] pt-1.5">
                    <div className="text-[9px] text-[#7c8da6] uppercase">RIWAYAT PEMAKAIAN AI TERBARU</div>
                    {usageDetail.items.slice(0, 3).map((rec) => (
                      <div
                        key={rec.usage_id}
                        className="flex flex-wrap items-center justify-between gap-1 text-[#cbd5e1] tabular-nums"
                      >
                        <span className="truncate">
                          {rec.model} ({rec.status})
                        </span>
                        <span>{formatCurrencyAmount(rec.effective_cost, rec.currency)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </>
        ) : (
          <>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px] tabular-nums">
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">PEMAKAIAN HARI INI</div>
                <div className="text-sm font-bold text-[#7c8da6] mt-0.5">—</div>
                <div className="text-[10px] text-[#697991]">Batas harian: —</div>
              </div>
              <div className="p-2.5 bg-[#070a0f] border border-[#18202c]">
                <div className="text-[9px] text-[#7c8da6]">PEMAKAIAN BULAN INI</div>
                <div className="text-sm font-bold text-[#7c8da6] mt-0.5">—</div>
                <div className="text-[10px] text-[#697991]">Batas bulanan: —</div>
              </div>
            </div>
            <p className="p-2.5 bg-[#080c12] border border-[#1c2533] font-sans text-[11px] text-[#8b9bb4] leading-relaxed">
              {hasC2
                ? "Server mengembalikan ai_usage = null (mode deterministik tanpa biaya AI atau tarif belum aktif). Asteria tidak menaksir biaya tanpa tarif resmi dari server."
                : "Field ai_usage (mata uang, pemakaian harian/bulanan, dan batas anggaran) belum tersedia dari backend (menunggu C2/M4). Asteria tidak menaksir biaya tanpa tarif resmi server. Mode deterministik tetap berfungsi tanpa biaya API AI."}
            </p>
          </>
        )}
      </div>
    </section>
  );
}
