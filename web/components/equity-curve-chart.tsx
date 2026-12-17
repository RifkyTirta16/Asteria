"use client";

import { useEffect, useRef } from "react";
import {
  createChart,
  ColorType,
  CrosshairMode,
  type IChartApi,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";
import type { EquityCurvePoint } from "@/lib/api";

export function EquityCurveChart({
  points,
  initialEquity,
}: {
  points: EquityCurvePoint[];
  initialEquity: number;
}) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Area"> | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      layout: {
        background: { type: ColorType.Solid, color: "#070a0f" },
        textColor: "#8b9bb4",
        fontFamily: "var(--font-mono), ui-monospace, monospace",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "#131924" },
        horzLines: { color: "#131924" },
      },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: {
        borderColor: "#1e2633",
        scaleMargins: { top: 0.14, bottom: 0.14 },
      },
      timeScale: {
        borderColor: "#1e2633",
        timeVisible: true,
        secondsVisible: true,
      },
      width: el.clientWidth || 600,
      height: 220,
    });

    const area = chart.addAreaSeries({
      lineColor: "#f59e0b",
      topColor: "rgba(245, 158, 11, 0.28)",
      bottomColor: "rgba(245, 158, 11, 0.02)",
      lineWidth: 2,
    });

    chartRef.current = chart;
    seriesRef.current = area;

    const handleResize = () => {
      if (containerRef.current && chartRef.current) {
        const w = containerRef.current.clientWidth;
        if (w > 0) chartRef.current.applyOptions({ width: w });
      }
    };
    window.addEventListener("resize", handleResize);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(handleResize) : null;
    ro?.observe(el);

    return () => {
      ro?.disconnect();
      window.removeEventListener("resize", handleResize);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (!seriesRef.current) return;
    const sorted = [...(points || [])].sort((a, b) => a.time - b.time);
    const dedup = new Map<number, number>();
    for (const pt of sorted) {
      if (Number.isFinite(pt.time) && Number.isFinite(pt.equity)) {
        dedup.set(pt.time, pt.equity);
      }
    }
    const data = Array.from(dedup.entries())
      .sort((a, b) => a[0] - b[0])
      .map(([t, v]) => ({ time: t as UTCTimestamp, value: v }));

    const lastVal = data.length > 0 ? data[data.length - 1].value : initialEquity;
    const isUp = lastVal >= initialEquity;
    seriesRef.current.applyOptions({
      lineColor: isUp ? "#10b981" : "#ef4444",
      topColor: isUp ? "rgba(16, 185, 129, 0.28)" : "rgba(239, 68, 68, 0.28)",
      bottomColor: isUp ? "rgba(16, 185, 129, 0.02)" : "rgba(239, 68, 68, 0.02)",
    });
    seriesRef.current.setData(data);
    if (data.length > 0) {
      chartRef.current?.timeScale().fitContent();
    }
  }, [points, initialEquity]);

  return <div ref={containerRef} className="w-full h-[220px]" />;
}
