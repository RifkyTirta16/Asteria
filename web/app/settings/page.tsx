"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Navbar } from "@/components/navbar";
import { PwaInstallCard } from "@/components/pwa/pwa-install-card";
import { TelegramMonitoringPanel } from "@/components/settings/telegram-monitoring-panel";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiMe,
  apiSettingsRisk,
  apiSettingsRiskPut,
  type RiskConfig,
  apiSettingsByok,
  apiSettingsByokDelete,
  apiSettingsByokList,
  type ByokHint,
} from "@/lib/api";
import { subscribeBFCacheRestore, subscribeSessionEnded } from "@/lib/session-sync";

function subscribeOnline(onStoreChange: () => void): () => void {
  window.addEventListener("online", onStoreChange);
  window.addEventListener("offline", onStoreChange);
  return () => {
    window.removeEventListener("online", onStoreChange);
    window.removeEventListener("offline", onStoreChange);
  };
}

function getOnlineSnapshot(): boolean {
  return typeof navigator === "undefined" ? true : navigator.onLine;
}

function getOnlineServerSnapshot(): boolean {
  return true;
}

const DEFAULT_RISK_CONFIG: RiskConfig = {
  max_risk_per_trade_pct: 0.02,
  max_leverage: 10.0,
  min_risk_reward: 2.0,
  mandatory_stop_loss: true,
  kill_switch_active: true,
};

export default function SettingsPage() {
  const isOnline = useSyncExternalStore(subscribeOnline, getOnlineSnapshot, getOnlineServerSnapshot);

  const [riskConfig, setRiskConfig] = useState<RiskConfig>(DEFAULT_RISK_CONFIG);
  const [riskPctDisplay, setRiskPctDisplay] = useState("2.00");
  const [provider, setProvider] = useState("gemini");
  const [apiKey, setApiKey] = useState("");
  const [byokHints, setByokHints] = useState<ByokHint[]>([]);
  const [saved, setSaved] = useState("");
  const [savedTone, setSavedTone] = useState<"ok" | "err">("ok");
  const [access, setAccess] = useState<"loading" | "ready" | "login" | "error">("loading");
  const [loadingRisk, setLoadingRisk] = useState(false);
  const [riskLoadError, setRiskLoadError] = useState<string | null>(null);
  const [userId, setUserId] = useState<number | null>(null);
  const [sessionGeneration, setSessionGeneration] = useState(0);

  const mountedRef = useRef(true);
  const generationRef = useRef(0);
  const activeUserIdRef = useRef<number | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      generationRef.current += 1;
    };
  }, []);

  const clearPrivateState = useCallback((nextAccess: "login" | "error" = "login") => {
    generationRef.current += 1;
    activeUserIdRef.current = null;
    setUserId(null);
    setSessionGeneration((g) => g + 1);
    setRiskConfig(DEFAULT_RISK_CONFIG);
    setRiskPctDisplay("2.00");
    setApiKey("");
    setByokHints([]);
    setSaved("");
    setRiskLoadError(null);
    setAccess(nextAccess);
  }, []);

  const loadSettings = useCallback(async () => {
    const gen = ++generationRef.current;
    let me;
    try {
      me = await apiMe();
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearPrivateState("login");
      } else {
        setAccess("error");
      }
      return;
    }
    if (!mountedRef.current || gen !== generationRef.current) return;

    if (activeUserIdRef.current !== null && activeUserIdRef.current !== me.user_id) {
      setApiKey("");
      setByokHints([]);
      setSaved("Sesi akun berubah — data pengaturan sebelumnya dibersihkan.");
      setSavedTone("ok");
      setSessionGeneration((g) => g + 1);
    }
    activeUserIdRef.current = me.user_id;
    setUserId(me.user_id);
    // Render Telegram & PWA panels as soon as session auth is verified,
    // even if Risk/BYOK hit a transient backend error.
    setAccess("ready");

    const [riskRes, byokRes] = await Promise.allSettled([apiSettingsRisk(), apiSettingsByokList()]);
    if (!mountedRef.current || gen !== generationRef.current) return;

    const riskErr = riskRes.status === "rejected" ? apiErrorStatus(riskRes.reason) : undefined;
    const byokErr = byokRes.status === "rejected" ? apiErrorStatus(byokRes.reason) : undefined;
    if (riskErr === 401 || byokErr === 401) {
      clearPrivateState("login");
      return;
    }

    const errors: string[] = [];
    if (riskRes.status === "fulfilled") {
      setRiskConfig(riskRes.value);
      setRiskPctDisplay(((riskRes.value.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2));
    } else {
      errors.push(apiErrorDetail(riskRes.reason) || "Gagal memuat konfigurasi risiko.");
    }

    if (byokRes.status === "fulfilled") {
      setByokHints(byokRes.value);
    } else {
      errors.push(apiErrorDetail(byokRes.reason) || "Gagal memuat daftar kunci BYOK.");
    }

    setRiskLoadError(errors.length > 0 ? errors.join(" ") : null);
  }, [clearPrivateState]);

  useDataRefresh(loadSettings);

  useEffect(() => {
    const onExpired = () => {
      if (!mountedRef.current) return;
      clearPrivateState("login");
    };
    window.addEventListener("asteria-session-expired", onExpired);
    const unsubscribeLogout = subscribeSessionEnded(onExpired);
    const unsubscribeBFCache = subscribeBFCacheRestore(() => {
      if (!mountedRef.current) return;
      void loadSettings();
    });
    return () => {
      window.removeEventListener("asteria-session-expired", onExpired);
      unsubscribeLogout();
      unsubscribeBFCache();
    };
  }, [clearPrivateState, loadSettings]);

  const handleRiskSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isOnline) {
      setSavedTone("err");
      setSaved("Koneksi offline — perubahan risiko tidak dikirim atau diantrekan.");
      return;
    }
    setLoadingRisk(true);
    setSaved("");
    const gen = generationRef.current;
    try {
      const pctNum = parseFloat(riskPctDisplay);
      const frac = Number.isFinite(pctNum) ? Math.min(0.02, Math.max(0.001, pctNum / 100.0)) : 0.02;
      const data = await apiSettingsRiskPut({
        max_risk_per_trade_pct: frac,
        max_leverage: parseFloat(riskConfig.max_leverage.toString()),
        min_risk_reward: parseFloat(riskConfig.min_risk_reward.toString()),
      });
      if (!mountedRef.current || gen !== generationRef.current) return;
      setRiskConfig(data);
      setRiskPctDisplay(((data.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2));
      setSavedTone("ok");
      setSaved("Konfigurasi risiko disimpan (diklamp server ke koridor aman).");
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearPrivateState("login");
        return;
      }
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal menyimpan konfigurasi risiko (pastikan sudah login).");
    } finally {
      if (mountedRef.current) setLoadingRisk(false);
    }
  };

  const handleByokSave = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isOnline) {
      setSavedTone("err");
      setSaved("Koneksi offline — kunci BYOK tidak dikirim atau diantrekan.");
      return;
    }
    setSaved("");
    const gen = generationRef.current;
    try {
      const data = await apiSettingsByok({ provider, secret_key: apiKey });
      if (!mountedRef.current || gen !== generationRef.current) return;
      setSavedTone("ok");
      setSaved(
        `Kunci ${provider.toUpperCase()} disimpan & dienkripsi AES-256-GCM (hint: …${data.key_hint_last4 ?? apiKey.slice(-4)}).`,
      );
      setApiKey("");
      await loadSettings();
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearPrivateState("login");
        return;
      }
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal menyimpan kunci BYOK (pastikan sudah login).");
    }
  };

  const handleByokDelete = async (p: string) => {
    if (!isOnline) {
      setSavedTone("err");
      setSaved("Koneksi offline — pencabutan kunci BYOK tidak dikirim atau diantrekan.");
      return;
    }
    if (!window.confirm(`Cabut kunci BYOK ${p.toUpperCase()}?`)) return;
    const gen = generationRef.current;
    try {
      await apiSettingsByokDelete(p);
      if (!mountedRef.current || gen !== generationRef.current) return;
      setSavedTone("ok");
      setSaved(`Kunci BYOK ${p.toUpperCase()} berhasil dicabut.`);
      await loadSettings();
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== generationRef.current) return;
      if (apiErrorStatus(err) === 401) {
        clearPrivateState("login");
        return;
      }
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal mencabut kunci BYOK.");
    }
  };

  if (access !== "ready")
    return (
      <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
        <Navbar />
        <main className="flex-1 p-4 sm:p-6 space-y-4 max-w-5xl w-full mx-auto">
          <div className="p-3 terminal-panel text-sm" role="status">
            {access === "login" ? (
              <a className="text-amber-400 underline" href="/login">
                Login untuk mengelola risiko dan kunci BYOK
              </a>
            ) : access === "loading" ? (
              "Memuat pengaturan…"
            ) : (
              <Button onClick={() => void loadSettings()}>Gagal memuat pengaturan. Coba lagi</Button>
            )}
          </div>
          <PwaInstallCard />
        </main>
        <StatusBar />
      </div>
    );

  const sessionKey = `${userId ?? "anon"}-${sessionGeneration}`;

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-5xl w-full mx-auto">
        <div className="terminal-panel px-3 py-2 font-mono">
          <div className="text-xs font-bold text-amber-400 tracking-widest">
            ACCOUNT RISK CORRIDOR, BYOK VAULT &amp; TELEGRAM MONITORING
          </div>
          <div className="text-[11px] text-[#8b9bb4]">
            Parameter risiko diklamp keras oleh Python RiskGate di server. Kunci LLM dienkripsi envelope
            AES-256-GCM dan tidak pernah dikembalikan ke browser.
          </div>
        </div>

        {saved && (
          <div
            className={`p-2.5 border font-mono text-xs ${
              savedTone === "err"
                ? "border-red-500/50 bg-red-950/40 text-red-300"
                : "border-emerald-500/50 bg-emerald-950/35 text-emerald-300"
            }`}
          >
            {saved}
          </div>
        )}

        {riskLoadError && (
          <div
            role="alert"
            className="p-2.5 border border-amber-500/50 bg-amber-950/30 font-mono text-xs text-amber-200 flex flex-wrap items-center justify-between gap-2"
          >
            <span>Sebagian pengaturan gagal dimuat: {riskLoadError}</span>
            <Button variant="outline" size="sm" onClick={() => void loadSettings()} disabled={!isOnline}>
              COBA LAGI
            </Button>
          </div>
        )}

        {/* M8-UI-2: Telegram Pairing & Notification Settings */}
        <TelegramMonitoringPanel
          key={sessionKey}
          sessionKey={sessionKey}
          isOnline={isOnline}
          onSessionExpired={() => clearPrivateState("login")}
        />

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
          {/* Risk Corridor */}
          <section className="terminal-panel">
            <div className="terminal-panel-header px-3 py-1.5">
              DETERMINISTIC RISK CORRIDOR (SERVER-CLAMPED)
            </div>
            <div className="p-3">
              <form onSubmit={handleRiskSave} className="space-y-3">
                <Input
                  label="Max Risiko per Trade (% ekuitas, 0.1 – 2.0)"
                  type="number"
                  step="0.1"
                  min="0.1"
                  max="2"
                  value={riskPctDisplay}
                  onChange={(e) => setRiskPctDisplay(e.target.value)}
                />
                <Input
                  label="Max Leverage Cap (1 – 10x)"
                  type="number"
                  step="1"
                  min="1"
                  max="10"
                  value={riskConfig.max_leverage}
                  onChange={(e) =>
                    setRiskConfig({ ...riskConfig, max_leverage: parseFloat(e.target.value) || 10 })
                  }
                />
                <Input
                  label="Min Risk:Reward Ratio (≥ 2.0)"
                  type="number"
                  step="0.1"
                  min="2"
                  value={riskConfig.min_risk_reward}
                  onChange={(e) =>
                    setRiskConfig({ ...riskConfig, min_risk_reward: parseFloat(e.target.value) || 2 })
                  }
                />
                <div className="p-2 bg-[#070a0f] border border-[#18202c] font-mono text-[10px] text-[#8b9bb4] leading-relaxed">
                  INVARIANT SERVER: <code>max_risk ≤ 2.0%</code> · <code>leverage ≤ 10x</code> ·{" "}
                  <code>min_rr ≥ 2.0</code> · <code>mandatory_stop_loss = TRUE</code> ·{" "}
                  <code>LIVE_EXECUTION_HARD_DISABLED = TRUE</code>
                </div>
                <Button type="submit" disabled={loadingRisk || !isOnline} className="w-full">
                  {loadingRisk ? "SAVING…" : "SIMPAN KONFIGURASI RISIKO"}
                </Button>
              </form>
            </div>
          </section>

          {/* BYOK Vault */}
          <section className="terminal-panel">
            <div className="terminal-panel-header px-3 py-1.5">LLM BYOK VAULT (AES-256-GCM ENVELOPE)</div>
            <div className="p-3 space-y-3">
              <form onSubmit={handleByokSave} className="space-y-3">
                <div className="space-y-1">
                  <label className="block font-mono text-[10px] font-semibold uppercase tracking-wider text-[#8b9bb4]">
                    LLM PROVIDER
                  </label>
                  <select
                    value={provider}
                    onChange={(e) => setProvider(e.target.value)}
                    className="w-full h-8 px-2.5 bg-[#06090e] border border-[#243042] font-mono text-xs text-[#e6edf3]"
                  >
                    <option value="gemini">Gemini</option>
                    <option value="openai">OpenAI</option>
                    <option value="deepseek">DeepSeek</option>
                    <option value="ollama">Ollama (lokal)</option>
                  </select>
                </div>

                <Input
                  label="API Secret Key (Write-Only)"
                  type="password"
                  placeholder="Masukkan API key provider…"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                />

                <Button type="submit" className="w-full" disabled={!apiKey.trim() || !isOnline}>
                  SIMPAN &amp; ENKRIPSI KUNCI BYOK
                </Button>
              </form>

              <div className="pt-2 border-t border-[#18202c] space-y-2 font-mono">
                <div className="text-[10px] text-[#7c8da6] uppercase">ACTIVE ENCRYPTED KEYS</div>
                {byokHints.length === 0 ? (
                  <div className="text-[11px] text-[#697991]">
                    Belum ada kunci BYOK tersimpan. Mode <code>deterministic</code> tetap aktif gratis 24/7.
                  </div>
                ) : (
                  byokHints.map((h) => (
                    <div
                      key={h.provider}
                      className="flex items-center justify-between p-2 bg-[#070a0f] border border-[#18202c] text-xs"
                    >
                      <div>
                        <span className="font-bold text-amber-400 uppercase">{h.provider}</span>
                        <span className="ml-2 text-[#8b9bb4]">••••{h.key_hint_last4 || "****"}</span>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        disabled={!isOnline}
                        onClick={() => void handleByokDelete(h.provider)}
                      >
                        REVOKE
                      </Button>
                    </div>
                  ))
                )}
              </div>
            </div>
          </section>
        </div>

        {/* M8-UI-3: PWA Installation Card */}
        <PwaInstallCard />
      </main>

      <StatusBar />
    </div>
  );
}
