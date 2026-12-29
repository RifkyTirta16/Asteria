"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { StatusBadge } from "@/components/mission-control/status-badge";
import { Button } from "@/components/ui/button";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiMonitoringStatus,
  apiTelegramConfirm,
  apiTelegramPair,
  apiTelegramPreferences,
  apiTelegramRevoke,
  isMonitoringStatusResponse,
  isValidTelegramCode,
  normalizeTelegramCode,
  TELEGRAM_PAIR_POLL_MS,
  validateTelegramStartUrl,
  type MonitoringStatusResponse,
  type TelegramLinkState,
} from "@/lib/api";
import { formatUtcTimestamp, type BadgeTone } from "@/lib/mission-control";

interface TelegramMonitoringPanelProps {
  sessionKey: string;
  isOnline: boolean;
  onSessionExpired: () => void;
}

interface InMemoryPairSession {
  startUrl: string;
  expiresAt: string;
}

interface PanelFeedback {
  tone: "ok" | "warn" | "error";
  message: string;
}

type BusyAction = "pair" | "confirm" | "prefs" | "revoke" | null;

const TELEGRAM_STATE_META: Record<TelegramLinkState, { label: string; tone: BadgeTone }> = {
  unlinked: { label: "BELUM TERHUBUNG", tone: "neutral" },
  pending: { label: "MENUNGGU START", tone: "loading" },
  awaiting_confirmation: { label: "MENUNGGU KODE", tone: "degraded" },
  linked: { label: "TERHUBUNG", tone: "healthy" },
};

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === "AbortError";
}

function isTimeoutError(err: unknown): boolean {
  return err instanceof Error && err.name === "TimeoutError";
}

function formatCountdown(expiresAt: string | null, nowMs: number): { label: string; expired: boolean } {
  if (!expiresAt) return { label: "—", expired: false };
  const targetMs = Date.parse(expiresAt);
  if (!Number.isFinite(targetMs)) return { label: "—", expired: false };
  const remainingSec = Math.floor((targetMs - nowMs) / 1000);
  if (remainingSec <= 0) {
    return { label: "00:00 (Kedaluwarsa)", expired: true };
  }
  const mins = Math.floor(remainingSec / 60);
  const secs = remainingSec % 60;
  return {
    label: `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`,
    expired: false,
  };
}

function mapTelegramError(err: unknown, context: "load" | "pair" | "confirm" | "prefs" | "revoke"): string {
  if (isTimeoutError(err)) {
    return "Permintaan melebihi batas waktu. Status dibaca ulang dari server — periksa sebelum mengulang.";
  }
  const status = apiErrorStatus(err);
  const detail = apiErrorDetail(err);

  if (status === 403) {
    return "Token keamanan sesi (CSRF) ditolak server. Muat ulang halaman lalu coba kembali.";
  }
  if (status === 409) {
    if (detail === "TELEGRAM_ALREADY_LINKED") {
      return "Akun ini sudah terhubung dengan chat Telegram. Cabut tautan lama sebelum memasangkan yang baru.";
    }
    if (detail === "TELEGRAM_PAIR_CONFLICT") {
      return "Pemasangan bertabrakan dengan permintaan lain. Status diperbarui; coba buat tautan baru jika diperlukan.";
    }
    if (detail === "TELEGRAM_PAIR_INVALID_OR_EXPIRED") {
      return "Kode verifikasi salah, sudah dipakai, atau batas waktu 5 menit telah habis. Buat tautan baru untuk mengulang.";
    }
    if (detail === "TELEGRAM_NOT_LINKED") {
      return "Tautan Telegram sudah tidak aktif. Status telah diperbarui dari server.";
    }
    return detail || "Terjadi konflik status tautan (HTTP 409). Status telah dimuat ulang dari server.";
  }
  if (status === 422) {
    if (context === "confirm") {
      return "Format kode tidak valid. Masukkan tepat 16 karakter heksadesimal huruf kecil (0-9, a-f).";
    }
    return "Data permintaan tidak valid (HTTP 422).";
  }
  if (status === 429) {
    return "Terlalu banyak percobaan (maksimal 5 per menit per akun). Tunggu sebentar sebelum mencoba lagi.";
  }
  if (status === 503) {
    if (detail === "TELEGRAM_UNAVAILABLE") {
      return "Worker Telegram belum siap (belum dikonfigurasi atau tidak polling dalam 90 detik terakhir). Menonaktifkan notifikasi atau mencabut akses tetap dapat dilakukan.";
    }
    return detail || "Layanan Telegram sementara tidak tersedia (HTTP 503).";
  }
  if (status !== undefined) {
    return detail ? `HTTP ${status}: ${detail}` : `Permintaan gagal (HTTP ${status}).`;
  }
  return "Koneksi terputus atau server tidak merespons. Hasil belum pasti — status akan diperiksa ulang.";
}

export function TelegramMonitoringPanel({
  sessionKey,
  isOnline,
  onSessionExpired,
}: TelegramMonitoringPanelProps) {
  const [phase, setPhase] = useState<"loading" | "ready" | "error" | "unavailable">("loading");
  const [status, setStatus] = useState<MonitoringStatusResponse | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Kept STRICTLY in React component memory (never storage, URL, clipboard, or logs).
  const [pairSession, setPairSession] = useState<InMemoryPairSession | null>(null);
  const [codeInput, setCodeInput] = useState("");

  const [busyAction, setBusyAction] = useState<BusyAction>(null);
  const [feedback, setFeedback] = useState<PanelFeedback | null>(null);
  const [revokeModalOpen, setRevokeModalOpen] = useState(false);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const mountedRef = useRef(true);
  const generationRef = useRef(0);
  const mutatingRef = useRef(false);
  const fetchControllerRef = useRef<AbortController | null>(null);
  const revokeTriggerRef = useRef<HTMLButtonElement | null>(null);
  const revokeConfirmRef = useRef<HTMLButtonElement | null>(null);

  const clearSecrets = useCallback(() => {
    setPairSession(null);
    setCodeInput("");
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    const currentGen = ++generationRef.current;
    return () => {
      mountedRef.current = false;
      if (generationRef.current === currentGen) {
        generationRef.current += 1;
      }
      fetchControllerRef.current?.abort();
      fetchControllerRef.current = null;
    };
  }, [sessionKey]);

  const fetchStatus = useCallback(
    async ({ silent = false }: { silent?: boolean } = {}) => {
      fetchControllerRef.current?.abort();
      const controller = new AbortController();
      fetchControllerRef.current = controller;
      const gen = generationRef.current;

      if (!silent) {
        setLoadError(null);
      }

      try {
        const res = await apiMonitoringStatus({ signal: controller.signal });
        if (!mountedRef.current || gen !== generationRef.current) return;

        if (!isMonitoringStatusResponse(res)) {
          setStatus(null);
          setLoadError(null);
          setPhase("unavailable");
          clearSecrets();
          return;
        }

        setStatus(res);
        setLoadError(null);
        setPhase("ready");
        setNowMs(Date.now());

        const tgState = res.telegram.state;
        if (tgState === "linked" || tgState === "unlinked") {
          clearSecrets();
        } else if (res.telegram.expires_at && Date.parse(res.telegram.expires_at) <= Date.now()) {
          clearSecrets();
        }
      } catch (err: unknown) {
        if (!mountedRef.current || gen !== generationRef.current) return;
        if (isAbortError(err)) return;

        const httpStatus = apiErrorStatus(err);
        if (httpStatus === 401) {
          clearSecrets();
          setStatus(null);
          onSessionExpired();
          return;
        }
        if (httpStatus === 404 || httpStatus === 501) {
          setStatus(null);
          setLoadError(null);
          setPhase("unavailable");
          clearSecrets();
          return;
        }
        setLoadError(mapTelegramError(err, "load"));
        if (!silent) {
          setPhase("error");
        }
      }
    },
    [clearSecrets, onSessionExpired],
  );

  // Initial status fetch for current sessionKey
  useEffect(() => {
    if (!isOnline) return;
    const timer = setTimeout(() => {
      void fetchStatus();
    }, 0);
    return () => clearTimeout(timer);
  }, [fetchStatus, isOnline, sessionKey]);

  const telegram = status?.telegram ?? null;
  const tgState = telegram?.state ?? "unlinked";
  const isWaitingPair = tgState === "pending" || tgState === "awaiting_confirmation";
  const activeExpiresAt = telegram?.expires_at ?? pairSession?.expiresAt ?? null;

  // Countdown tick (only while waiting for pairing/confirmation)
  useEffect(() => {
    if (!isWaitingPair || !activeExpiresAt) return;
    const id = setInterval(() => {
      if (document.hidden) return;
      const current = Date.now();
      setNowMs(current);
      if (Date.parse(activeExpiresAt) <= current) {
        clearSecrets();
      }
    }, 1000);
    return () => clearInterval(id);
  }, [activeExpiresAt, clearSecrets, isWaitingPair]);

  // Controlled polling strictly while pending/awaiting_confirmation + visible + online
  useEffect(() => {
    if (!isWaitingPair || !isOnline) return;
    const id = setInterval(() => {
      if (document.hidden || mutatingRef.current) return;
      void fetchStatus({ silent: true });
    }, TELEGRAM_PAIR_POLL_MS);
    return () => clearInterval(id);
  }, [fetchStatus, isOnline, isWaitingPair]);

  // Refresh when tab becomes visible or connectivity returns
  useEffect(() => {
    const onVisible = () => {
      if (!document.hidden && isOnline) {
        const current = Date.now();
        setNowMs(current);
        if (activeExpiresAt && Date.parse(activeExpiresAt) <= current) {
          clearSecrets();
        }
        void fetchStatus({ silent: true });
      }
    };
    const onOnline = () => {
      if (!document.hidden) {
        void fetchStatus({ silent: true });
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onOnline);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onOnline);
    };
  }, [activeExpiresAt, clearSecrets, fetchStatus, isOnline]);

  // Focus management & Escape handling for revoke confirmation modal
  useEffect(() => {
    if (!revokeModalOpen) return;
    const focusTimer = setTimeout(() => {
      revokeConfirmRef.current?.focus();
    }, 0);
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setRevokeModalOpen(false);
        revokeTriggerRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      clearTimeout(focusTimer);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [revokeModalOpen]);

  const handlePair = async () => {
    if (mutatingRef.current || !isOnline) return;
    mutatingRef.current = true;
    setBusyAction("pair");
    setFeedback(null);
    const gen = generationRef.current;

    try {
      const res = await apiTelegramPair();
      if (!mountedRef.current || gen !== generationRef.current) return;

      const safeUrl = validateTelegramStartUrl(res.start_url);
      if (!safeUrl) {
        clearSecrets();
        setFeedback({
          tone: "error",
          message:
            "Tautan pemasangan ditolak karena origin bukan https://t.me yang valid. Jangan buka tautan tidak tepercaya.",
        });
        await fetchStatus({ silent: true });
        return;
      }

      setCodeInput("");
      setPairSession({ startUrl: safeUrl, expiresAt: res.expires_at });
      setNowMs(Date.now());
      setFeedback({
        tone: "ok",
        message:
          "Tautan pemasangan dibuat (berlaku 5 menit, hanya disimpan di memori tab ini). Buka bot Telegram di chat pribadi dan tekan Start.",
      });
      await fetchStatus({ silent: true });
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      const httpStatus = apiErrorStatus(err);
      if (httpStatus === 401) {
        clearSecrets();
        onSessionExpired();
        return;
      }
      if (httpStatus === 409) {
        clearSecrets();
      }
      setFeedback({ tone: "error", message: mapTelegramError(err, "pair") });
      await fetchStatus({ silent: true });
    } finally {
      mutatingRef.current = false;
      if (mountedRef.current) setBusyAction(null);
    }
  };

  const handleConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (mutatingRef.current || !isOnline) return;
    const normalized = normalizeTelegramCode(codeInput);
    if (!isValidTelegramCode(normalized)) {
      setFeedback({
        tone: "error",
        message: "Masukkan kode verifikasi tepat 16 karakter heksadesimal huruf kecil (0-9, a-f).",
      });
      return;
    }

    mutatingRef.current = true;
    setBusyAction("confirm");
    setFeedback(null);
    const gen = generationRef.current;

    try {
      const res = await apiTelegramConfirm(normalized);
      if (!mountedRef.current || gen !== generationRef.current) return;

      clearSecrets();
      setFeedback({
        tone: "ok",
        message: res.notifications
          ? "Telegram berhasil terhubung."
          : "Telegram berhasil terhubung. Notifikasi perubahan tetap mati (default) — laporan manual tersedia lewat /status.",
      });
      await fetchStatus({ silent: true });
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      const httpStatus = apiErrorStatus(err);
      if (httpStatus === 401) {
        clearSecrets();
        onSessionExpired();
        return;
      }
      if (httpStatus === 409 || httpStatus === 422) {
        setCodeInput("");
        if (httpStatus === 409) {
          setPairSession(null);
        }
      }
      setFeedback({ tone: "error", message: mapTelegramError(err, "confirm") });
      await fetchStatus({ silent: true });
    } finally {
      mutatingRef.current = false;
      if (mountedRef.current) setBusyAction(null);
    }
  };

  const handleToggleNotifications = async (nextValue: boolean) => {
    if (mutatingRef.current || !isOnline) return;
    mutatingRef.current = true;
    setBusyAction("prefs");
    setFeedback(null);
    const gen = generationRef.current;

    try {
      const res = await apiTelegramPreferences(nextValue);
      if (!mountedRef.current || gen !== generationRef.current) return;
      setFeedback({
        tone: "ok",
        message: res.notifications
          ? "Notifikasi perubahan status diaktifkan (maks. 1 laporan per menit)."
          : "Notifikasi perubahan status dimatikan. Anda tetap dapat meminta laporan manual dengan /status.",
      });
      await fetchStatus({ silent: true });
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearSecrets();
        onSessionExpired();
        return;
      }
      setFeedback({ tone: "error", message: mapTelegramError(err, "prefs") });
      await fetchStatus({ silent: true });
    } finally {
      mutatingRef.current = false;
      if (mountedRef.current) setBusyAction(null);
    }
  };

  const handleRevoke = async () => {
    if (mutatingRef.current || !isOnline) return;
    mutatingRef.current = true;
    setBusyAction("revoke");
    setFeedback(null);
    setRevokeModalOpen(false);
    const gen = generationRef.current;

    try {
      await apiTelegramRevoke();
      if (!mountedRef.current || gen !== generationRef.current) return;
      clearSecrets();
      setFeedback({
        tone: "ok",
        message: "Tautan Telegram dicabut dan identitas chat terenkripsi dihapus dari server.",
      });
      await fetchStatus({ silent: true });
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearSecrets();
        onSessionExpired();
        return;
      }
      setFeedback({ tone: "error", message: mapTelegramError(err, "revoke") });
      await fetchStatus({ silent: true });
    } finally {
      mutatingRef.current = false;
      if (mountedRef.current) setBusyAction(null);
    }
  };

  const countdown = formatCountdown(activeExpiresAt, nowMs);
  const available = telegram?.available ?? false;
  const tgMeta = TELEGRAM_STATE_META[tgState];
  const canSubmitCode =
    isOnline && available && !countdown.expired && isValidTelegramCode(codeInput) && busyAction === null;

  return (
    <section
      id="telegram"
      aria-labelledby="telegram-settings-title"
      data-testid="telegram-monitoring-panel"
      className="terminal-panel scroll-mt-24"
    >
      <div className="terminal-panel-header px-3 py-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 id="telegram-settings-title" className="text-[11px] font-bold tracking-wider uppercase">
            PEMANTAUAN TELEGRAM (BACA-SAJA)
          </h2>
          {phase === "ready" && telegram && (
            <>
              <StatusBadge tone={tgMeta.tone} label={tgMeta.label} />
              <StatusBadge
                tone={available ? "healthy" : "degraded"}
                label={available ? "WORKER SIAP" : "WORKER BELUM SIAP"}
              />
            </>
          )}
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void fetchStatus()}
          disabled={!isOnline || busyAction !== null}
        >
          PERIKSA STATUS
        </Button>
      </div>

      <div className="p-3 space-y-3">
        <p className="font-sans text-xs text-[#9fb0c7] leading-relaxed">
          Hubungkan chat pribadi Telegram untuk membaca ringkasan status bot paper lewat perintah{" "}
          <code className="font-mono text-[#e6edf3]">/status</code>. Tidak ada perintah trading, perubahan
          risiko, atau akses kunci BYOK dari Telegram. Asteria tidak meminta token bot, chat ID, atau ID
          pengguna.
        </p>

        {!isOnline && (
          <div
            role="alert"
            className="p-2.5 border border-red-500/50 bg-red-950/35 font-mono text-[11px] text-red-200 leading-relaxed"
          >
            KONEKSI OFFLINE — Mutasi Telegram dinonaktifkan dan tidak diantrekan. Pulihkan koneksi untuk
            membuat tautan, mengonfirmasi kode, mengubah notifikasi, atau mencabut akses.
          </div>
        )}

        {feedback && (
          <div
            role={feedback.tone === "error" ? "alert" : "status"}
            data-testid="telegram-feedback"
            className={`p-2.5 border font-mono text-[11px] leading-relaxed ${
              feedback.tone === "error"
                ? "border-red-500/50 bg-red-950/35 text-red-200"
                : feedback.tone === "warn"
                  ? "border-amber-500/50 bg-amber-950/30 text-amber-200"
                  : "border-emerald-500/50 bg-emerald-950/30 text-emerald-200"
            }`}
          >
            {feedback.message}
          </div>
        )}

        {phase === "loading" ? (
          <div className="h-24 bg-[#070a0f] border border-[#18202c] animate-pulse" aria-live="polite" />
        ) : phase === "unavailable" ? (
          <div
            data-testid="telegram-unavailable"
            className="p-3 bg-[#070a0f] border border-[#1a2230] font-sans text-xs text-[#8b9bb4] leading-relaxed"
          >
            Fitur pemantauan Telegram M8 belum aktif pada server ini.
          </div>
        ) : phase === "error" || !telegram ? (
          <div
            role="alert"
            className="p-3 border border-red-500/45 bg-red-950/30 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2"
          >
            <p className="font-sans text-xs text-red-100 leading-relaxed">
              {loadError || "Gagal membaca status pemantauan Telegram."}
            </p>
            <Button variant="outline" size="sm" onClick={() => void fetchStatus()} disabled={!isOnline}>
              COBA LAGI
            </Button>
          </div>
        ) : (
          <div className="space-y-3">
            {!available && (
              <div
                data-testid="telegram-worker-offline-banner"
                className="p-2.5 border border-amber-500/45 bg-amber-950/25 font-sans text-xs text-amber-200 leading-relaxed"
              >
                <strong className="font-mono text-[10px] uppercase tracking-wider block mb-0.5">
                  WORKER TELEGRAM BELUM SIAP
                </strong>
                Worker polling Telegram belum aktif dalam 90 detik terakhir. Pemasangan baru, konfirmasi kode,
                dan pengaktifan notifikasi sementara dinonaktifkan. Anda tetap dapat{" "}
                <strong>mematikan notifikasi</strong> atau <strong>mencabut akses</strong> jika tautan sudah
                ada.
              </div>
            )}

            {/* UNLINKED */}
            {tgState === "unlinked" && (
              <div className="p-3 bg-[#070a0f] border border-[#1a2230] space-y-3">
                <ol className="list-decimal list-inside space-y-1 font-sans text-xs text-[#c8d4e3] leading-relaxed">
                  <li>Tekan tombol di bawah untuk membuat tautan rahasia sekali pakai (5 menit).</li>
                  <li>Buka chat pribadi dengan bot Asteria dan tekan Start.</li>
                  <li>Salin kode 16 karakter yang dikirim bot lalu konfirmasikan di halaman ini.</li>
                </ol>
                <Button
                  type="button"
                  onClick={() => void handlePair()}
                  disabled={!isOnline || !available || busyAction !== null}
                  className="w-full sm:w-auto min-h-[38px]"
                >
                  {busyAction === "pair" ? "MEMBUAT TAUTAN…" : "BUAT TAUTAN TELEGRAM"}
                </Button>
              </div>
            )}

            {/* PENDING or AWAITING_CONFIRMATION */}
            {isWaitingPair && (
              <div className="p-3 bg-[#070a0f] border border-amber-500/35 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                  <span className="text-amber-300 font-bold uppercase tracking-wider">
                    {tgState === "pending"
                      ? "LANGKAH 1 · BUKA BOT & TEKAN START"
                      : "LANGKAH 2 · KONFIRMASI KODE 16 KARAKTER"}
                  </span>
                  <span
                    data-testid="telegram-countdown"
                    className={`tabular-nums px-2 py-0.5 border ${
                      countdown.expired
                        ? "border-red-500/50 bg-red-950/40 text-red-300"
                        : "border-amber-500/40 bg-amber-950/30 text-amber-200"
                    }`}
                  >
                    BATAS WAKTU: {countdown.label}
                  </span>
                </div>

                {pairSession && !countdown.expired ? (
                  <div className="space-y-2">
                    <p className="font-sans text-xs text-[#c8d4e3] leading-relaxed">
                      Buka percakapan pribadi dengan bot lalu tekan <strong>Start</strong>. Tautan ini
                      bersifat rahasia dan hanya tersimpan di memori tab ini. Jangan bagikan tautan atau kode.
                    </p>
                    <a
                      href={pairSession.startUrl}
                      target="_blank"
                      rel="noreferrer noopener"
                      referrerPolicy="no-referrer"
                      data-testid="telegram-start-link"
                      className="inline-flex items-center justify-center min-h-[38px] px-3 bg-amber-500 text-[#05070a] hover:bg-amber-400 font-mono text-[11px] font-bold uppercase tracking-wider transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300"
                    >
                      BUKA BOT DI TELEGRAM (CHAT PRIBADI)
                    </a>
                  </div>
                ) : (
                  <div className="p-2.5 bg-[#0a0f17] border border-[#243042] font-sans text-xs text-[#9fb0c7] leading-relaxed">
                    {countdown.expired
                      ? "Batas waktu 5 menit telah berakhir. Buat ulang tautan atau batalkan pemasangan tertunda."
                      : "Tautan awal tidak dapat dibaca ulang dari server setelah halaman dimuat ulang (demi privasi). Jika belum menekan Start di Telegram, buat ulang tautan atau batalkan pemasangan ini."}
                  </div>
                )}

                {tgState === "awaiting_confirmation" && !countdown.expired && (
                  <form
                    onSubmit={handleConfirm}
                    autoComplete="off"
                    className="space-y-2.5 pt-2 border-t border-[#1d2736]"
                  >
                    <div className="space-y-1">
                      <label
                        htmlFor="telegram-verification-code"
                        className="block font-mono text-[10px] font-semibold uppercase tracking-wider text-[#9fb0c7]"
                      >
                        Kode Verifikasi (16 karakter heksadesimal huruf kecil)
                      </label>
                      <input
                        id="telegram-verification-code"
                        name="telegram-one-time-code"
                        type="text"
                        inputMode="text"
                        autoComplete="off"
                        autoCorrect="off"
                        autoCapitalize="none"
                        spellCheck={false}
                        data-lpignore="true"
                        data-1p-ignore="true"
                        maxLength={16}
                        placeholder="contoh: 0123456789abcdef"
                        value={codeInput}
                        onChange={(e) => setCodeInput(e.target.value)}
                        className="w-full h-9 px-2.5 bg-[#05070a] border border-[#243042] font-mono text-xs text-[#e6edf3] tracking-widest focus:outline-none focus:border-amber-500"
                      />
                    </div>
                    <Button type="submit" disabled={!canSubmitCode} className="w-full sm:w-auto min-h-[38px]">
                      {busyAction === "confirm" ? "MEMVERIFIKASI…" : "KONFIRMASI KODE"}
                    </Button>
                  </form>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[#1d2736]">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void handlePair()}
                    disabled={!isOnline || !available || busyAction !== null}
                  >
                    {busyAction === "pair" ? "MEMPROSES…" : "BUAT ULANG TAUTAN"}
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void handleRevoke()}
                    disabled={!isOnline || busyAction !== null}
                  >
                    {busyAction === "revoke" ? "MEMBATALKAN…" : "BATALKAN PEMASANGAN"}
                  </Button>
                </div>
              </div>
            )}

            {/* LINKED */}
            {tgState === "linked" && (
              <div className="p-3 bg-[#070a0f] border border-emerald-500/35 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                  <span className="text-emerald-300 font-bold uppercase tracking-wider">
                    CHAT PRIBADI TERHUBUNG
                  </span>
                  <span className="text-[#8b9bb4] tabular-nums">
                    Sejak: {formatUtcTimestamp(telegram.linked_at)}
                  </span>
                </div>

                {telegram.delivery_failed && (
                  <div
                    role="alert"
                    data-testid="telegram-delivery-failed"
                    className="p-2.5 border border-red-500/50 bg-red-950/35 font-sans text-xs text-red-200 leading-relaxed"
                  >
                    <strong className="font-mono text-[10px] uppercase tracking-wider block mb-0.5">
                      GANGGUAN PENGIRIMAN LAPORAN TERAKHIR
                    </strong>
                    Sistem mendeteksi kegagalan saat mengirim laporan terakhir ke Telegram. Status ini tidak
                    menjamin pesan terbaca. Anda dapat mencoba meminta{" "}
                    <code className="font-mono text-[#e6edf3]">/status</code> di chat pribadi atau mencabut
                    akses melalui <code className="font-mono text-[#e6edf3]">/unlink</code> maupun tombol
                    cabut di bawah.
                  </div>
                )}

                <div className="p-2.5 bg-[#0a0f17] border border-[#1d2736] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
                  <div className="space-y-0.5 min-w-0">
                    <div className="font-mono text-[11px] font-bold text-[#e6edf3] uppercase tracking-wider">
                      Notifikasi Perubahan Status:{" "}
                      <span className={telegram.notifications ? "text-emerald-300" : "text-[#9fb0c7]"}>
                        {telegram.notifications ? "AKTIF" : "MATI (DEFAULT)"}
                      </span>
                    </div>
                    <p className="font-sans text-[11px] text-[#8b9bb4] leading-snug">
                      Default selalu mati. Saat aktif, perubahan state, mode, heartbeat, kill switch,
                      Emergency Stop, atau jumlah posisi dikirim maks. 1 kali per menit.
                    </p>
                  </div>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => void handleToggleNotifications(!telegram.notifications)}
                    disabled={!isOnline || busyAction !== null || (!telegram.notifications && !available)}
                    className="shrink-0 min-h-[36px]"
                  >
                    {busyAction === "prefs"
                      ? "MENYIMPAN…"
                      : telegram.notifications
                        ? "MATIKAN NOTIFIKASI"
                        : "AKTIFKAN NOTIFIKASI"}
                  </Button>
                </div>

                <div className="p-2.5 bg-[#0a0f17] border border-[#1d2736] font-sans text-xs text-[#9fb0c7] leading-relaxed">
                  Perintah tersedia di chat pribadi: <code className="font-mono text-[#e6edf3]">/status</code>{" "}
                  untuk membaca laporan kapan saja (tetap aktif meski notifikasi mati, jeda 5 detik), dan{" "}
                  <code className="font-mono text-[#e6edf3]">/unlink</code> untuk mencabut tautan langsung
                  dari Telegram.
                </div>

                <div className="pt-1">
                  <Button
                    ref={revokeTriggerRef}
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setRevokeModalOpen(true)}
                    disabled={!isOnline || busyAction !== null}
                    className="border-red-500/50 text-red-300 hover:bg-red-950/40 min-h-[36px]"
                  >
                    {busyAction === "revoke" ? "MENCABUT…" : "PUTUSKAN TAUTAN TELEGRAM"}
                  </Button>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Accessible Revoke Confirmation Dialog */}
      {revokeModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => {
            setRevokeModalOpen(false);
            revokeTriggerRef.current?.focus();
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="telegram-revoke-dialog-title"
            className="w-full max-w-md bg-[#0b0f17] border border-red-500/55 shadow-2xl p-4 space-y-3"
            onClick={(e) => e.stopPropagation()}
          >
            <h3
              id="telegram-revoke-dialog-title"
              className="font-mono text-xs font-bold uppercase tracking-wider text-red-300"
            >
              Konfirmasi Pemutusan Tautan Telegram
            </h3>
            <p className="font-sans text-xs text-[#c8d4e3] leading-relaxed">
              Mencabut akses akan menghapus tautan dan identitas chat terenkripsi dari server Asteria. Pesan
              yang sudah terkirim sebelumnya tidak dapat ditarik kembali.
            </p>
            <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  setRevokeModalOpen(false);
                  revokeTriggerRef.current?.focus();
                }}
              >
                BATAL
              </Button>
              <Button
                ref={revokeConfirmRef}
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleRevoke()}
                disabled={!isOnline || busyAction !== null}
                className="border-red-500 bg-red-950/50 text-red-200 hover:bg-red-900/60"
              >
                YA, CABUT TAUTAN
              </Button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
