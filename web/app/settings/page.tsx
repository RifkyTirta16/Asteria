"use client";

import { useState, useEffect } from "react";
import { Navbar } from "@/components/navbar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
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
  const [riskPctDisplay, setRiskPctDisplay] = useState("2.0");
  const [provider, setProvider] = useState("gemini");
  const [apiKey, setApiKey] = useState("");
  const [byokHints, setByokHints] = useState<ByokHint[]>([]);
  const [saved, setSaved] = useState("");
  const [loadingRisk, setLoadingRisk] = useState(false);

  const loadSettings = async () => {
    try {
      const data = await apiSettingsRisk();
      setRiskConfig(data);
      setRiskPctDisplay(((data.max_risk_per_trade_pct ?? 0.02) * 100).toFixed(2));
    } catch {
      // keep safe defaults if unauthenticated
    }
    try {
      const hints = await apiSettingsByokList();
      setByokHints(hints);
    } catch {
      setByokHints([]);
    }
  };

  useEffect(() => {
    loadSettings();
  }, []);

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
      setSaved("Konfigurasi risiko disimpan (dikoreksi ke koridor aman oleh server jika diperlukan).");
      setTimeout(() => setSaved(""), 4000);
    } catch (err: any) {
      setSaved(err.detail || "Gagal menyimpan konfigurasi risiko");
    } finally {
      setLoadingRisk(false);
    }
  };

  const handleByOKSave = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const data = await apiSettingsByok({ provider, secret_key: apiKey });
      setSaved(`Kunci ${provider} disimpan dan dienkripsi (hint: …${data.key_hint_last4 ?? apiKey.slice(-4)}).`);
      setApiKey("");
      await loadSettings();
      setTimeout(() => setSaved(""), 4000);
    } catch (err: any) {
      setSaved(err.detail || "Gagal menyimpan kunci BYOK");
    }
  };

  const handleByokDelete = async (p: string) => {
    if (!window.confirm(`Revoke kunci BYOK ${p}?`)) return;
    try {
      await apiSettingsByokDelete(p);
      setSaved(`Kunci ${p} dicabut.`);
      await loadSettings();
      setTimeout(() => setSaved(""), 4000);
    } catch (err: any) {
      setSaved(err.detail || "Gagal mencabut kunci");
    }
  };

  return (
    <div className="min-h-screen bg-gray-50 dark:bg-gray-900 text-gray-900 dark:text-gray-100">
      <Navbar />
      <main className="max-w-3xl mx-auto p-6">
        <div className="mb-8">
          <h1 className="text-2xl font-bold">Pengaturan Akun</h1>
          <p className="text-muted-foreground text-sm">
            Kelola konfigurasi risiko dan kunci LLM BYOK (Bring Your Own Key).
            Semua kunci dienkripsi envelope sebelum disimpan.
          </p>
        </div>

        {saved && (
          <div className="mb-4 p-3 rounded-md border border-green-200 bg-green-50 text-green-800 text-sm">{saved}</div>
        )}

        <Card>
          <CardHeader>
            <CardTitle>Konfigurasi Risiko</CardTitle>
            <CardDescription>
              Nilai akan diklamp oleh server ke koridor aman: risiko ≤ 2%, leverage ≤ 10x,
              R:R ≥ 2.0, SL wajib, kill-switch tidak dapat dimatikan user.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleRiskSave} className="space-y-4">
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
                label="Leverage Cap (max)"
                type="number"
                step="1"
                min="1"
                max="10"
                value={riskConfig.max_leverage}
                onChange={(e) => setRiskConfig({ ...riskConfig, max_leverage: parseFloat(e.target.value) || 10 })}
              />
              <Input
                label="Min Risk:Reward"
                type="number"
                step="0.1"
                min="2"
                value={riskConfig.min_risk_reward}
                onChange={(e) => setRiskConfig({ ...riskConfig, min_risk_reward: parseFloat(e.target.value) || 2 })}
              />
              <p className="text-xs text-muted-foreground">
                Server akan memaksa max_risk_per_trade_pct ≤ 0.02, max_leverage ≤ 10.0,
                min_risk_reward ≥ 2.0, mandatory_stop_loss = true, dan kill_switch_active = true.
              </p>
              <Button type="submit" disabled={loadingRisk} className="w-full">
                {loadingRisk ? "Menyimpan…" : "Simpan Konfigurasi Risiko"}
              </Button>
            </form>
          </CardContent>
        </Card>

        <Card className="mt-6">
          <CardHeader>
            <CardTitle>Kunci LLM BYOK</CardTitle>
            <CardDescription>
              Simpan kunci API LLM milik Anda (Gemini, OpenAI, DeepSeek) dengan
              envelope AES-256-GCM. Kunci asli tidak pernah dikirim balik ke frontend.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <label className="text-sm font-medium">Provider</label>
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className="w-full h-10 rounded-md border border-input bg-background px-3 py-2 text-sm"
              >
                <option value="gemini">Gemini</option>
                <option value="openai">OpenAI</option>
                <option value="deepseek">DeepSeek</option>
                <option value="ollama">Ollama (lokal)</option>
              </select>
            </div>
            <Input
              label="Kunci API"
              type="password"
              placeholder="sk-... atau kunci provider lainnya"
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
            />
            <Button onClick={handleByOKSave} className="w-full" disabled={!apiKey.trim()}>
              Simpan &amp; Enkripsi Kunci
            </Button>
            {byokHints.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-gray-200 dark:border-gray-700">
                <div className="text-xs font-semibold text-muted-foreground">Kunci Aktif (Terenkripsi)</div>
                {byokHints.map((h) => (
                  <div key={h.provider} className="flex items-center justify-between text-sm p-2 rounded border border-gray-200 dark:border-gray-700">
                    <div>
                      <span className="font-medium uppercase">{h.provider}</span>
                      <span className="ml-2 font-mono text-xs text-muted-foreground">…{h.key_hint_last4 || "****"}</span>
                    </div>
                    <Button variant="outline" size="sm" onClick={() => handleByokDelete(h.provider)}>
                      Cabut
                    </Button>
                  </div>
                ))}
              </div>
            )}
            <p className="text-xs text-muted-foreground">
              Mode deterministic fallback tersedia tanpa kunci LLM (gratis).
            </p>
          </CardContent>
        </Card>
      </main>
    </div>
  );
}
