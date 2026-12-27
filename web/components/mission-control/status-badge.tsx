"use client";

import type { BadgeTone } from "@/lib/mission-control";

interface StatusBadgeProps {
  tone: BadgeTone;
  label: string;
  pulse?: boolean;
  className?: string;
}

const TONE_STYLES: Record<BadgeTone, { container: string; dot: string }> = {
  healthy: {
    container: "bg-emerald-950/60 border-emerald-500/45 text-emerald-300",
    dot: "bg-emerald-400",
  },
  degraded: {
    container: "bg-amber-950/60 border-amber-500/45 text-amber-300",
    dot: "bg-amber-400",
  },
  error: {
    container: "bg-red-950/60 border-red-500/50 text-red-300",
    dot: "bg-red-400",
  },
  neutral: {
    container: "bg-[#111722] border-[#263245] text-[#a7b7ce]",
    dot: "bg-[#697991]",
  },
  loading: {
    container: "bg-cyan-950/50 border-cyan-500/40 text-cyan-300",
    dot: "bg-cyan-400",
  },
  paper: {
    container: "bg-red-950/70 border-red-500/50 text-red-300",
    dot: "bg-red-400",
  },
};

export function StatusBadge({ tone, label, pulse = false, className = "" }: StatusBadgeProps) {
  const style = TONE_STYLES[tone];
  return (
    <span
      className={[
        "inline-flex items-center gap-1.5 px-2 py-0.5 border font-mono text-[10px] font-bold uppercase tracking-wider whitespace-nowrap",
        style.container,
        className,
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <span
        aria-hidden="true"
        className={[
          "h-1.5 w-1.5 rounded-full shrink-0",
          style.dot,
          pulse ? "animate-pulse motion-reduce:animate-none" : "",
        ]
          .filter(Boolean)
          .join(" ")}
      />
      <span>{label}</span>
    </span>
  );
}
