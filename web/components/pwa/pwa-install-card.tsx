"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
}

function detectStandalone(): boolean {
  if (typeof window === "undefined") return false;
  const mediaStandalone = window.matchMedia?.("(display-mode: standalone)").matches ?? false;
  const nav = window.navigator as Navigator & { standalone?: boolean };
  return mediaStandalone || nav.standalone === true;
}

export function PwaInstallCard() {
  const [deferredPrompt, setDeferredPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [installed, setInstalled] = useState(false);
  const [installing, setInstalling] = useState(false);

  useEffect(() => {
    const onPrompt = (event: Event) => {
      event.preventDefault();
      setDeferredPrompt(event as BeforeInstallPromptEvent);
    };
    const onInstalled = () => {
      setDeferredPrompt(null);
      setInstalled(true);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);

    const standaloneTimer = setTimeout(() => {
      if (detectStandalone()) setInstalled(true);
    }, 0);

    return () => {
      clearTimeout(standaloneTimer);
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  const handleInstall = async () => {
    if (!deferredPrompt || installing) return;
    setInstalling(true);
    try {
      await deferredPrompt.prompt();
      const choice = await deferredPrompt.userChoice;
      if (choice.outcome === "accepted") {
        setInstalled(true);
      }
      setDeferredPrompt(null);
    } finally {
      setInstalling(false);
    }
  };

  return (
    <section aria-labelledby="pwa-install-title" data-testid="pwa-install-card" className="terminal-panel">
      <div className="terminal-panel-header px-3 py-1.5">
        <h2 id="pwa-install-title" className="text-[11px] font-bold tracking-wider uppercase">
          APLIKASI SELULER (PWA)
        </h2>
      </div>
      <div className="p-3 space-y-2.5">
        {installed ? (
          <p className="font-sans text-xs text-emerald-300 leading-relaxed">
            Asteria sudah terpasang dan berjalan dalam mode aplikasi standalone.
          </p>
        ) : deferredPrompt ? (
          <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2.5">
            <p className="font-sans text-xs text-[#c8d4e3] leading-relaxed">
              Pasang Asteria ke layar utama untuk akses cepat pemantauan paper trading. Data akun dan API
              tetap tidak disimpan di cache perangkat.
            </p>
            <Button
              type="button"
              size="sm"
              onClick={() => void handleInstall()}
              disabled={installing}
              className="shrink-0 min-h-[36px]"
            >
              {installing ? "MEMASANG…" : "PASANG APLIKASI ASTERIA"}
            </Button>
          </div>
        ) : (
          <div className="space-y-1.5 font-sans text-xs text-[#9fb0c7] leading-relaxed">
            <p>Untuk memasang di ponsel bila tombol instalasi browser belum muncul:</p>
            <ul className="list-disc list-inside space-y-0.5 text-[11px] text-[#c8d4e3]">
              <li>
                <strong>iOS Safari:</strong> ketuk Bagikan → <em>Tambah ke Layar Utama</em>.
              </li>
              <li>
                <strong>Android / Chrome / Desktop:</strong> buka menu browser → <em>Instal aplikasi</em> atau{" "}
                <em>Tambahkan ke layar utama</em>.
              </li>
            </ul>
          </div>
        )}
        <p className="font-mono text-[10px] text-[#697991] leading-relaxed">
          Notifikasi Asteria menggunakan Telegram (opt-in) — tidak meminta izin Web Push browser.
        </p>
      </div>
    </section>
  );
}
