"use client";

import { useState } from "react";
import Link from "next/link";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiErrorDetail, apiRegister } from "@/lib/api";

export default function RegisterPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setSuccess("");
    if (password !== confirmPassword) {
      setError("Konfirmasi kata sandi tidak cocok.");
      return;
    }
    setLoading(true);
    try {
      await apiRegister(email, password);
      setSuccess("Akun paper trading ($10,000 simulasi) berhasil dibuat. Silakan login.");
      setEmail("");
      setPassword("");
      setConfirmPassword("");
    } catch (err: unknown) {
      setError(apiErrorDetail(err) || "Pendaftaran gagal.");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 flex items-center justify-center p-4">
        <div className="w-full max-w-md terminal-panel">
          <div className="terminal-panel-header px-4 py-2 flex items-center justify-between">
            <span>REGISTER PAPER TRADING ACCOUNT</span>
            <span className="text-[10px] text-emerald-400">$10,000 SIM</span>
          </div>
          <div className="p-5 space-y-4">
            <div className="font-mono text-xs text-[#8b9bb4]">
              Buat akun baru untuk simulasi paper perpetual futures dengan Python deterministic RiskGate.
            </div>

            {error && (
              <div className="p-2.5 border border-red-500/50 bg-red-950/40 text-red-300 font-mono text-xs">
                {error}
              </div>
            )}
            {success && (
              <div className="p-2.5 border border-emerald-500/50 bg-emerald-950/40 text-emerald-300 font-mono text-xs">
                {success}{" "}
                <Link href="/login" className="underline font-bold text-amber-300">
                  Masuk sekarang →
                </Link>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-3">
              <Input
                label="Email"
                type="email"
                placeholder="operator@asteria.local"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
              <Input
                label="Password (min. 8 karakter)"
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              <Input
                label="Confirm Password"
                type="password"
                placeholder="••••••••"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                required
              />
              <Button type="submit" disabled={loading} className="w-full">
                {loading ? "CREATING ACCOUNT…" : "CREATE PAPER ACCOUNT"}
              </Button>
            </form>

            <div className="pt-3 border-t border-[#18202c] font-mono text-xs text-center text-[#8b9bb4]">
              Sudah punya akun?{" "}
              <Link href="/login" className="text-amber-400 hover:underline font-semibold">
                SIGN IN
              </Link>
            </div>
          </div>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
