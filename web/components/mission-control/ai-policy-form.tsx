"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiUpdateAutomationAiPolicy,
  type AdvisorProvider,
  type AutomationAiPolicy,
  type AutomationAiPolicyUpdateRequest,
  type AutomationAiSpendSummary,
} from "@/lib/api";
import { Button } from "@/components/ui/button";

interface AiPolicyFormProps {
  userId: number | null;
  isOnline: boolean;
  serverPolicy: AutomationAiPolicy;
  onSaved: (result: { policy: AutomationAiPolicy; spend: AutomationAiSpendSummary }) => void;
  onUnauthorized: () => void;
}

interface PolicyDraft {
  userId: number | null;
  aiEnabled: boolean;
  aiRequiresOpinion: boolean;
  advisorProvider: "" | AdvisorProvider;
  dailyLimitInput: string;
  monthlyLimitInput: string;
  retentionDaysInput: string;
}

interface SaveFeedback {
  userId: number | null;
  tone: "ok" | "error" | "degraded";
  text: string;
}

const PROVIDER_OPTIONS: readonly { value: "" | AdvisorProvider; label: string }[] = [
  { value: "", label: "Tidak dipilih (null — nonaktif)" },
  { value: "gemini", label: "Gemini (BYOK)" },
  { value: "openai", label: "OpenAI (BYOK)" },
  { value: "deepseek", label: "DeepSeek (BYOK)" },
];

function policyToDraft(userId: number | null, p: AutomationAiPolicy): PolicyDraft {
  return {
    userId,
    aiEnabled: Boolean(p.ai_enabled),
    aiRequiresOpinion: Boolean(p.ai_requires_opinion),
    advisorProvider: p.advisor_provider ?? "",
    dailyLimitInput: p.daily_limit !== null && Number.isFinite(p.daily_limit) ? String(p.daily_limit) : "",
    monthlyLimitInput:
      p.monthly_limit !== null && Number.isFinite(p.monthly_limit) ? String(p.monthly_limit) : "",
    retentionDaysInput: String(p.retention_days ?? 90),
  };
}

function parseOptionalUsdLimit(
  raw: string,
  label: string,
): {
  kind: "empty" | "zero" | "positive" | "invalid";
  value: number | null;
  error?: string;
} {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { kind: "empty", value: null };
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0) {
    return {
      kind: "invalid",
      value: null,
      error: `${label} harus berupa angka valid ≥ 0 (atau kosongkan untuk menghapus batas).`,
    };
  }
  if (num === 0) {
    return { kind: "zero", value: 0 };
  }
  return { kind: "positive", value: num };
}

function describeLimitStatus(kind: "empty" | "zero" | "positive" | "invalid", val: number | null): string {
  if (kind === "empty") return "Kosong — batas dihapus/tidak ditetapkan (panggilan berbayar diblokir)";
  if (kind === "zero") return "Nol ($0) — panggilan berbayar diblokir sepenuhnya";
  if (kind === "positive" && val !== null) return `Positif ($${val} USD) — memenuhi syarat batas positif`;
  return "Nilai tidak valid";
}

function isAbortOrTimeout(err: unknown): boolean {
  return err instanceof Error && (err.name === "AbortError" || err.name === "TimeoutError");
}

export function AiPolicyForm({ userId, isOnline, serverPolicy, onSaved, onUnauthorized }: AiPolicyFormProps) {
  const [draftState, setDraftState] = useState<PolicyDraft | null>(null);
  const [saving, setSaving] = useState(false);
  const [feedbackState, setFeedbackState] = useState<SaveFeedback | null>(null);
  const savingRef = useRef(false);
  const activeUserIdRef = useRef<number | null>(userId);
  const inFlightControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    activeUserIdRef.current = userId;
    if (inFlightControllerRef.current) {
      inFlightControllerRef.current.abort();
      inFlightControllerRef.current = null;
      savingRef.current = false;
    }
  }, [userId]);

  useEffect(() => {
    return () => {
      if (inFlightControllerRef.current) {
        inFlightControllerRef.current.abort();
        inFlightControllerRef.current = null;
      }
    };
  }, []);

  // Scoped draft: automatically resets on user switch without synchronous setState in effects.
  const draft: PolicyDraft =
    draftState !== null && draftState.userId === userId ? draftState : policyToDraft(userId, serverPolicy);

  const feedback = feedbackState !== null && feedbackState.userId === userId ? feedbackState : null;

  const updateDraft = (patch: Partial<Omit<PolicyDraft, "userId">>) => {
    setDraftState({ ...draft, ...patch, userId });
    setFeedbackState(null);
  };

  const dailyParsed = parseOptionalUsdLimit(draft.dailyLimitInput, "Batas harian USD");
  const monthlyParsed = parseOptionalUsdLimit(draft.monthlyLimitInput, "Batas bulanan USD");
  const retentionParsed = Number(draft.retentionDaysInput.trim());
  const retentionValid =
    draft.retentionDaysInput.trim() !== "" &&
    Number.isInteger(retentionParsed) &&
    retentionParsed >= 7 &&
    retentionParsed <= 365;

  const dailyExceedsMonthly =
    dailyParsed.value !== null && monthlyParsed.value !== null && dailyParsed.value > monthlyParsed.value;

  const paidCallReady =
    draft.aiEnabled &&
    draft.advisorProvider !== "" &&
    dailyParsed.kind === "positive" &&
    monthlyParsed.kind === "positive" &&
    !dailyExceedsMonthly;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingRef.current) return;

    if (!isOnline) {
      setFeedbackState({
        userId,
        tone: "error",
        text: "Perangkat sedang offline. Pengaturan AI Advisor tidak dapat disimpan sampai koneksi pulih.",
      });
      return;
    }

    if (dailyParsed.kind === "invalid") {
      setFeedbackState({ userId, tone: "error", text: dailyParsed.error || "Batas harian tidak valid." });
      return;
    }
    if (monthlyParsed.kind === "invalid") {
      setFeedbackState({
        userId,
        tone: "error",
        text: monthlyParsed.error || "Batas bulanan tidak valid.",
      });
      return;
    }
    if (dailyExceedsMonthly) {
      setFeedbackState({
        userId,
        tone: "error",
        text: "Batas harian USD tidak boleh melebihi batas bulanan USD.",
      });
      return;
    }
    if (!retentionValid) {
      setFeedbackState({
        userId,
        tone: "error",
        text: "Retensi memori harus bilangan bulat antara 7 sampai 365 hari.",
      });
      return;
    }

    const payload: AutomationAiPolicyUpdateRequest = {
      ai_enabled: draft.aiEnabled,
      ai_requires_opinion: draft.aiRequiresOpinion,
      advisor_provider: draft.aiEnabled ? draft.advisorProvider || null : null,
      retention_days: retentionParsed,
    };

    if (dailyParsed.kind === "empty") {
      payload.clear_daily_limit = true;
    } else if (dailyParsed.value !== null) {
      payload.daily_limit = dailyParsed.value;
      payload.clear_daily_limit = false;
    }

    if (monthlyParsed.kind === "empty") {
      payload.clear_monthly_limit = true;
    } else if (monthlyParsed.value !== null) {
      payload.monthly_limit = monthlyParsed.value;
      payload.clear_monthly_limit = false;
    }

    const targetUserId = userId;
    const controller = new AbortController();
    inFlightControllerRef.current = controller;
    savingRef.current = true;
    setSaving(true);
    setFeedbackState(null);

    try {
      const result = await apiUpdateAutomationAiPolicy(payload, { signal: controller.signal });
      if (activeUserIdRef.current !== targetUserId) {
        return;
      }
      // Update draft strictly from confirmed server response
      setDraftState(policyToDraft(targetUserId, result.policy));
      onSaved(result);
      setFeedbackState({
        userId: targetUserId,
        tone: "ok",
        text: result.policy.ai_enabled
          ? `Pengaturan AI Advisor tersimpan (${result.policy.advisor_provider ? result.policy.advisor_provider.toUpperCase() : "tanpa provider"}, retensi ${result.policy.retention_days} hari).`
          : `Pengaturan disimpan — AI Advisor nonaktif dan pilihan provider dilepas (retensi ${result.policy.retention_days} hari).`,
      });
    } catch (err) {
      if (activeUserIdRef.current !== targetUserId) {
        return;
      }
      const code = apiErrorStatus(err);
      if (code === 401) {
        setDraftState(null);
        setFeedbackState(null);
        onUnauthorized();
        return;
      }
      if (isAbortOrTimeout(err)) {
        setFeedbackState({
          userId: targetUserId,
          tone: "degraded",
          text: "Permintaan penyimpanan melewati batas waktu (timeout). Muat ulang status sebelum mencoba kembali.",
        });
        return;
      }
      const detail = apiErrorDetail(err);
      if (code === 403) {
        setFeedbackState({
          userId: targetUserId,
          tone: "error",
          text: `HTTP 403: Akses atau token CSRF ditolak (${detail || "muat ulang halaman dan coba lagi"}).`,
        });
      } else if (code === 400 || code === 422) {
        setFeedbackState({
          userId: targetUserId,
          tone: "error",
          text: `HTTP ${code}: Validasi kebijakan ditolak server (${detail || "periksa nilai batas USD dan retensi"}).`,
        });
      } else {
        setFeedbackState({
          userId: targetUserId,
          tone: "error",
          text: detail ? `HTTP ${code ?? "ERR"}: ${detail}` : "Gagal menyimpan pengaturan AI Advisor.",
        });
      }
    } finally {
      if (inFlightControllerRef.current === controller) {
        inFlightControllerRef.current = null;
        savingRef.current = false;
        setSaving(false);
      }
    }
  };

  return (
    <form
      onSubmit={(e) => void handleSubmit(e)}
      data-testid="ai-policy-form"
      noValidate
      className="pt-2.5 border-t border-[#18202c] space-y-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[10px]">
        <span className="font-bold uppercase tracking-wider text-amber-300">
          PENGATURAN AI ADVISOR WORKER (FIX-10)
        </span>
        <Link
          href="/settings"
          data-testid="ai-policy-byok-link"
          className="text-cyan-400 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
        >
          KELOLA KUNCI BYOK DI SETTINGS →
        </Link>
      </div>

      {/* Explicit scope & paid-call prerequisites */}
      <div className="p-2.5 bg-[#070a0f] border border-[#18202c] space-y-1 font-sans text-[11px] text-[#9fb0c7] leading-relaxed">
        <p>
          Panggilan AI berbayar membutuhkan <strong className="text-[#e6edf3]">provider eksplisit</strong>,{" "}
          <strong className="text-[#e6edf3]">kunci BYOK aktif</strong> pada akun ini,{" "}
          <strong className="text-[#e6edf3]">kedua batas harian &amp; bulanan USD positif (&gt; 0)</strong>,
          dan <strong className="text-[#e6edf3]">persetujuan pengguna</strong>. Mode{" "}
          <code className="font-mono text-cyan-300">observe</code> juga dapat memakai AI bila syarat
          terpenuhi.
        </p>
        <p>
          Saat opini AI wajib tidak tersedia, bot memilih{" "}
          <strong className="font-mono text-amber-300">HOLD</strong>. Bila opsional, evaluasi deterministik
          dapat lanjut. Batas ini <strong className="text-[#e6edf3]">hanya mencakup AI advisor worker</strong>{" "}
          (bukan AI Desk). Kunci API tidak diminta atau disimpan di panel ini.
        </p>
      </div>

      {/* Toggles */}
      <div className="space-y-2">
        <label className="flex items-start gap-2.5 p-2 bg-[#070a0f] border border-[#18202c] cursor-pointer">
          <input
            type="checkbox"
            aria-label="Aktifkan AI Advisor worker"
            checked={draft.aiEnabled}
            disabled={saving}
            onChange={(e) => {
              const enabled = e.target.checked;
              updateDraft({
                aiEnabled: enabled,
                advisorProvider: enabled ? draft.advisorProvider : "",
              });
            }}
            className="mt-0.5 h-3.5 w-3.5 accent-amber-500"
          />
          <span className="space-y-0.5">
            <span className="block font-mono text-[11px] font-bold text-[#e6edf3]">
              Aktifkan AI Advisor Worker (<code className="text-amber-300">ai_enabled</code>)
            </span>
            <span className="block font-sans text-[11px] text-[#8b9bb4]">
              Menonaktifkan pilihan ini juga melepas pilihan provider (
              <code className="font-mono text-[10px] text-[#cbd5e1]">advisor_provider: null</code>).
            </span>
          </span>
        </label>

        <label className="flex items-start gap-2.5 p-2 bg-[#070a0f] border border-[#18202c] cursor-pointer">
          <input
            type="checkbox"
            aria-label="Wajib opini AI sebelum entry"
            checked={draft.aiRequiresOpinion}
            disabled={saving}
            onChange={(e) => updateDraft({ aiRequiresOpinion: e.target.checked })}
            className="mt-0.5 h-3.5 w-3.5 accent-amber-500"
          />
          <span className="space-y-0.5">
            <span className="block font-mono text-[11px] font-bold text-[#e6edf3]">
              Wajib Opini AI (<code className="text-amber-300">ai_requires_opinion</code>)
            </span>
            <span className="block font-sans text-[11px] text-[#8b9bb4]">
              Aktif = bot HOLD jika AI tidak tersedia. Nonaktif = fallback deterministik dapat lanjut.
            </span>
          </span>
        </label>
      </div>

      {/* Provider + Retention */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px]">
        <label className="flex flex-col gap-1">
          <span className="text-[9px] uppercase text-[#7c8da6]">PROVIDER ADVISOR (EKSPLISIT)</span>
          <select
            aria-label="Provider AI Advisor"
            value={draft.aiEnabled ? draft.advisorProvider : ""}
            disabled={saving || !draft.aiEnabled}
            onChange={(e) => updateDraft({ advisorProvider: e.target.value as "" | AdvisorProvider })}
            className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400 disabled:opacity-50"
          >
            {PROVIDER_OPTIONS.map((opt) => (
              <option key={opt.value || "null"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </label>

        <label className="flex flex-col gap-1">
          <span className="text-[9px] uppercase text-[#7c8da6]">RETENSI MEMORI (7–365 HARI)</span>
          <input
            type="number"
            aria-label="Retensi memori hari"
            min={7}
            max={365}
            step={1}
            value={draft.retentionDaysInput}
            disabled={saving}
            onChange={(e) => updateDraft({ retentionDaysInput: e.target.value })}
            className="bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400"
          />
        </label>
      </div>

      {/* Daily & Monthly USD Limits */}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 font-mono text-[11px]">
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-1">
            <label htmlFor="ai-daily-limit-input" className="text-[9px] uppercase text-[#7c8da6]">
              LIMIT HARIAN (USD)
            </label>
            {draft.dailyLimitInput !== "" && (
              <button
                type="button"
                disabled={saving}
                onClick={() => updateDraft({ dailyLimitInput: "" })}
                className="text-[9px] text-cyan-400 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
              >
                KOSONGKAN
              </button>
            )}
          </div>
          <input
            id="ai-daily-limit-input"
            type="number"
            aria-label="Limit harian USD"
            placeholder="Kosong = tanpa batas"
            min={0}
            step="0.01"
            value={draft.dailyLimitInput}
            disabled={saving}
            onChange={(e) => updateDraft({ dailyLimitInput: e.target.value })}
            className="w-full bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400"
          />
          <div className="font-sans text-[10px] text-[#8b9bb4]">
            {describeLimitStatus(dailyParsed.kind, dailyParsed.value)}
          </div>
        </div>

        <div className="space-y-1">
          <div className="flex items-center justify-between gap-1">
            <label htmlFor="ai-monthly-limit-input" className="text-[9px] uppercase text-[#7c8da6]">
              LIMIT BULANAN (USD)
            </label>
            {draft.monthlyLimitInput !== "" && (
              <button
                type="button"
                disabled={saving}
                onClick={() => updateDraft({ monthlyLimitInput: "" })}
                className="text-[9px] text-cyan-400 hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-amber-400"
              >
                KOSONGKAN
              </button>
            )}
          </div>
          <input
            id="ai-monthly-limit-input"
            type="number"
            aria-label="Limit bulanan USD"
            placeholder="Kosong = tanpa batas"
            min={0}
            step="0.01"
            value={draft.monthlyLimitInput}
            disabled={saving}
            onChange={(e) => updateDraft({ monthlyLimitInput: e.target.value })}
            className="w-full bg-[#070a0f] border border-[#1d2736] px-2 py-1.5 text-[#e6edf3] text-[11px] focus:outline-none focus:border-amber-400"
          />
          <div className="font-sans text-[10px] text-[#8b9bb4]">
            {describeLimitStatus(monthlyParsed.kind, monthlyParsed.value)}
          </div>
        </div>
      </div>

      {/* Live readiness summary before save */}
      <div
        data-testid="ai-policy-readiness-hint"
        className={`p-2 border font-sans text-[11px] ${
          dailyExceedsMonthly
            ? "bg-red-950/30 border-red-500/45 text-red-200"
            : paidCallReady
              ? "bg-emerald-950/20 border-emerald-500/35 text-emerald-200"
              : "bg-[#080c12] border-[#1c2533] text-[#9fb0c7]"
        }`}
      >
        {dailyExceedsMonthly
          ? "Batas harian melebihi batas bulanan — perbaiki nilai sebelum menyimpan."
          : paidCallReady
            ? `Syarat kebijakan terpenuhi untuk provider ${draft.advisorProvider.toUpperCase()} (tetap membutuhkan kunci BYOK aktif di /settings).`
            : "Dengan pengaturan draf ini, worker tidak akan mengirim panggilan AI berbayar."}
      </div>

      {feedback && (
        <div
          role={feedback.tone === "ok" ? "status" : "alert"}
          data-testid="ai-policy-feedback"
          className={[
            "p-2.5 border font-sans text-xs leading-relaxed",
            feedback.tone === "ok"
              ? "bg-emerald-950/30 border-emerald-500/45 text-emerald-200"
              : feedback.tone === "degraded"
                ? "bg-amber-950/30 border-amber-500/45 text-amber-200"
                : "bg-red-950/30 border-red-500/45 text-red-200",
          ].join(" ")}
        >
          {feedback.text}
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={saving || draftState === null}
          onClick={() => {
            setDraftState(null);
            setFeedbackState(null);
          }}
        >
          BATALKAN DRAF
        </Button>
        <Button type="submit" size="sm" disabled={saving || !isOnline}>
          {saving ? "MENYIMPAN…" : "SIMPAN KEBIJAKAN AI"}
        </Button>
      </div>
    </form>
  );
}
