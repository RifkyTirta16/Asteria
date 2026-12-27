"use client";

import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";

interface EmergencyStopDialogProps {
  open: boolean;
  openPositionsCount: number;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => Promise<void>;
}

export function EmergencyStopDialog({
  open,
  openPositionsCount,
  busy,
  onCancel,
  onConfirm,
}: EmergencyStopDialogProps) {
  const cancelBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) return;
    cancelBtnRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        onCancel();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, busy, onCancel]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 bg-black/80 flex items-center justify-center p-4"
      onClick={() => {
        if (!busy) onCancel();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="emergency-stop-dialog-title"
        aria-describedby="emergency-stop-dialog-desc"
        data-testid="emergency-stop-dialog"
        className="w-full max-w-lg bg-[#0a0d12] border border-red-500/60 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="px-3.5 py-2.5 border-b border-red-500/35 bg-red-950/40 flex items-center justify-between gap-2 font-mono">
          <h3
            id="emergency-stop-dialog-title"
            className="text-xs font-bold uppercase tracking-widest text-red-300"
          >
            KONFIRMASI EMERGENCY STOP
          </h3>
          <span className="text-[10px] text-red-300/80">PAPER ONLY</span>
        </div>

        <div id="emergency-stop-dialog-desc" className="p-4 space-y-3">
          <p className="font-sans text-xs text-[#e6edf3] leading-relaxed">
            Tindakan ini akan mengirim perintah{" "}
            <code className="font-mono text-[11px] text-red-300">emergency_stop</code> terverifikasi ke server
            untuk menghentikan bot otonom pada akun Anda.
          </p>

          <div className="p-3 bg-[#070a0f] border border-[#1e2633] space-y-2 font-sans text-xs text-[#cbd5e1]">
            <div className="font-mono text-[10px] font-bold uppercase tracking-wider text-amber-400">
              DAMPAK PADA POSISI TERBUKA ({openPositionsCount} POSISI AKTIF)
            </div>
            <ul className="list-disc pl-4 space-y-1 text-[11px] text-[#9fb0c7] leading-relaxed">
              <li>
                <strong className="text-[#e6edf3]">Seluruh entri otomatis baru diblokir</strong> pada semua
                state dan status bot berubah menjadi <code className="font-mono text-red-300">STOPPED</code>{" "}
                setelah dikonfirmasi server.
              </li>
              <li>
                <strong className="text-[#e6edf3]">
                  Posisi terbuka TIDAK dilikuidasi atau ditutup otomatis.
                </strong>{" "}
                Posisi paper yang sudah terbuka tetap dipantau oleh aturan Stop Loss, Take Profit, dan
                Liquidation hingga Anda menutupnya atau level terpicu.
              </li>
              <li>
                Menyalakan ulang bot setelah <code className="font-mono text-amber-300">emergency_stop</code>{" "}
                memerlukan pengakuan eksplisit setelah penyebab diperiksa.
              </li>
              <li>Perintah ini tidak memanggil reset akun maupun kill-switch portofolio manual.</li>
            </ul>
          </div>

          <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2 pt-1">
            <Button
              ref={cancelBtnRef}
              type="button"
              variant="outline"
              size="sm"
              onClick={onCancel}
              disabled={busy}
            >
              BATALKAN
            </Button>
            <Button
              type="button"
              variant="destructive"
              size="sm"
              onClick={() => void onConfirm()}
              disabled={busy}
            >
              {busy ? "MENGIRIM…" : "KONFIRMASI EMERGENCY STOP"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
