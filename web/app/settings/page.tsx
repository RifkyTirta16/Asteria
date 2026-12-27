"use client";

import { useDataRefresh } from "@/lib/use-data-refresh";
import { useCallback, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  apiErrorDetail,
  apiErrorStatus,
  apiSettingsRisk,
  apiSettingsRiskPut,
  type RiskConfig,
  apiSettingsByok,
  apiSettingsByokDelete,
  apiSettingsByokList,
  type ByokHint,
} from "@/lib/api";

export default function SettingsPage() {
  const [riskConfig, setRiskConfig] = useState<RiskConfig>({
    max_risk_per_trade_pct: 0.02,
    max_leverage: 10.0,
    min_risk_reward: 2.0,
    mandatory_stop_loss: true,
    kill_switch_active: true,
  });
  const [riskPctDisplay, setRiskPctDisplay] = useState("2.00");
  const [provider, setProvider] = useState("gemini");
  const [apiKey, setApiKey] = useState("");
  const [byokHints, setByokHints] = useState<ByokHint[]>([]);
  const [saved, setSaved] = useState("");
  const [savedTone, setSavedTone] = useState<"ok" | "err">("ok");
  const [access, setAccess] = useState<"loading" | "ready" | "login" | "error">("loading");
  const [loadingRisk, setLoadingRisk] = useState(false);

  const loadSettings = useCallback(async () => {
    try {
      const data = await apiSettingsRisk();
      setRiskConfig(data);
      setRiskPctDisplay(((data.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2));
    } catch (err: unknown) {
      setAccess(apiErrorStatus(err) === 401 ? "login" : "error");
      return;
    }
    try {
      const hints = await apiSettingsByokList();
      setByokHints(hints);
      setAccess("ready");
    } catch (err: unknown) {
      setAccess(apiErrorStatus(err) === 401 ? "login" : "error");
    }
  }, []);

  useDataRefresh(loadSettings);

  const handleRiskSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoadingRisk(true);
    setSaved("");
    try {
      const pctNum = parseFloat(riskPctDisplay);
      const frac = Number.isFinite(pctNum) ? Math.min(0.02, Math.max(0.001, pctNum / 100.0)) : 0.02;
      const data = await apiSettingsRiskPut({
        max_risk_per_trade_pct: frac,
        max_leverage: parseFloat(riskConfig.max_leverage.toString()),
        min_risk_reward: parseFloat(riskConfig.min_risk_reward.toString()),
      });
      setRiskConfig(data);
      setRiskPctDisplay(((data.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2));
      setSavedTone("ok");
      setSaved("Konfigurasi risiko disimpan (diklamp server ke koridor aman).");
    } catch (err: unknown) {
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal menyimpan konfigurasi risiko (pastikan sudah login).");
    } finally {
      setLoadingRisk(false);
    }
  };

  const handleByokSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaved("");
    try {
      const data = await apiSettingsByok({ provider, secret_key: apiKey });
      setSavedTone("ok");
      setSaved(`Kunci ${provider.toUpperCase()} disimpan & dienkripsi AES-256-GCM (hint: …${data.key_hint_last4 ?? apiKey.slice(-4)}).`);
      setApiKey("");
      await loadSettings();
    } catch (err: unknown) {
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal menyimpan kunci BYOK (pastikan sudah login).");
    }
  };

  const handleByokDelete = async (p: string) => {
    if (!window.confirm(`Cabut kunci BYOK ${p.toUpperCase()}?`)) return;
    try {
      await apiSettingsByokDelete(p);
      setSavedTone("ok");
      setSaved(`Kunci BYOK ${p.toUpperCase()} berhasil dicabut.`);
      await loadSettings();
    } catch (err: unknown) {
      setSavedTone("err");
      setSaved(apiErrorDetail(err) || "Gagal mencabut kunci BYOK.");
    }
  };

  if (access !== "ready") return (
    <>
      <Navbar />
      <main className="p-6 text-sm" role="status">
        {access === "login" ? <a className="text-amber-400 underline" href="/login">Login untuk mengelola risiko dan kunci BYOK</a>
          : access === "loading" ? "Memuat pengaturan…" :
          <Button onClick={loadSettings}>Gagal memuat pengaturan. Coba lagi</Button>}
      </main>
    </>
  );

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-5xl w-full mx-auto">
        <div className="terminal-panel px-3 py-2 font-mono">
          <div className="text-xs font-bold text-amber-400 tracking-widest">
            ACCOUNT RISK CORRIDOR &amp; ENCRYPTED BYOK VAULT
          </div>
          <div className="text-[11px] text-[#8b9bb4]">
            Parameter risiko diklamp keras oleh Python RiskGate di server. Kunci LLM dienkripsi envelope AES-256-GCM dan tidak pernah dikembalikan ke browser.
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
                <Button type="submit" disabled={loadingRisk} className="w-full">
                  {loadingRisk ? "SAVING…" : "SIMPAN KONFIGURASI RISIKO"}
                </Button>
              </form>
            </div>
          </section>

          {/* BYOK Vault */}
          <section className="terminal-panel">
            <div className="terminal-panel-header px-3 py-1.5">
              LLM BYOK VAULT (AES-256-GCM ENVELOPE)
            </div>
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

                <Button type="submit" className="w-full" disabled={!apiKey.trim()}>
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
                      <Button variant="outline" size="sm" onClick={() => handleByokDelete(h.provider)}>
                        REVOKE
                      </Button>
                    </div>
                  ))
                )}
              </div>
            </div>
          </section>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
