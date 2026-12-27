"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { apiErrorDetail, apiLogin } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await apiLogin(email, password);
      router.push("/dashboard");
      router.refresh();
    } catch (err: unknown) {
      setError(apiErrorDetail(err) || "Login gagal — periksa email & kata sandi Anda.");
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
            <span>ASTERIA TERMINAL AUTHENTICATION</span>
            <span className="text-[10px] text-red-400">PAPER ONLY</span>
          </div>
          <div className="p-5 space-y-4">
            <div className="font-mono text-xs text-[#8b9bb4]">
              Masuk untuk mengakses paper portfolio isolated-margin, AI Trading Desk, dan 1-Click Paper Copilot.
            </div>

            {error && (
              <div className="p-2.5 border border-red-500/50 bg-red-950/40 text-red-300 font-mono text-xs">
                {error}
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
                label="Password"
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              <Button type="submit" disabled={loading} className="w-full">
                {loading ? "AUTHENTICATING…" : "SIGN IN TO TERMINAL"}
              </Button>
            </form>

            <div className="pt-3 border-t border-[#18202c] font-mono text-xs text-center text-[#8b9bb4]">
              Belum punya akun?{" "}
              <Link href="/register" className="text-amber-400 hover:underline font-semibold">
                REGISTER PAPER ACCOUNT
              </Link>
            </div>
          </div>
        </div>
      </main>

      <StatusBar />
    </div>
  );
}
