"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Navbar } from "@/components/navbar";
import { StatusBar } from "@/components/status-bar";
import { Button } from "@/components/ui/button";
import {
  apiWatchlistList,
  apiWatchlistAdd,
  apiWatchlistRemove,
  apiAlertRulesList,
  apiAlertRuleCreate,
  apiAlertRuleToggle,
  apiAlertRuleDelete,
  apiAlertsEvaluate,
  apiAlertEventsList,
  apiAlertEventsAck,
  type WatchlistItem,
  type AlertCondition,
  type AlertRule,
  type AlertEvent,
} from "@/lib/api";

const CONDITIONS: Array<{ value: AlertCondition; label: string; unit: string }> = [
  { value: "PRICE_ABOVE", label: "Price >= Threshold", unit: "USD" },
  { value: "PRICE_BELOW", label: "Price <= Threshold", unit: "USD" },
  { value: "FUNDING_APR_ABOVE", label: "Funding APR >=", unit: "%" },
  { value: "FUNDING_APR_BELOW", label: "Funding APR <=", unit: "%" },
  { value: "CHANGE_24H_ABOVE", label: "24h Change >=", unit: "%" },
  { value: "CHANGE_24H_BELOW", label: "24h Change <=", unit: "%" },
];

function fmtPrice(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  if (val >= 1000) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  if (val >= 1) return "$" + val.toLocaleString(undefined, { minimumFractionDigits: 3, maximumFractionDigits: 4 });
  return "$" + val.toFixed(5);
}

function fmtCompactUsd(val: number | null | undefined): string {
  if (val === null || val === undefined || !Number.isFinite(val)) return "—";
  const abs = Math.abs(val);
  const sign = val < 0 ? "-" : "";
  if (abs >= 1e9) return `${sign}$${(abs / 1e9).toFixed(2)}B`;
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${abs.toFixed(0)}`;
}

export default function AlertsPage() {
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [events, setEvents] = useState<AlertEvent[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);

  const [loading, setLoading] = useState(true);
  const [authNeeded, setAuthNeeded] = useState(false);
  const [notice, setNotice] = useState("");
  const [noticeTone, setNoticeTone] = useState<"ok" | "err" | "info">("info");

  // Watchlist add form
  const [newWatchSymbol, setNewWatchSymbol] = useState("");
  const [newWatchNote, setNewWatchNote] = useState("");

  // Alert rule form
  const [ruleSymbol, setRuleSymbol] = useState("BTC");
  const [ruleCond, setRuleCond] = useState<AlertCondition>("PRICE_ABOVE");
  const [ruleThreshold, setRuleThreshold] = useState("");
  const [ruleCooldown, setRuleCooldown] = useState("300");
  const [ruleNote, setRuleNote] = useState("");
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [wRes, rRes, eRes] = await Promise.all([
        apiWatchlistList(),
        apiAlertRulesList(),
        apiAlertEventsList(50),
      ]);
      setWatchlist(wRes.items || []);
      setRules(rRes || []);
      setEvents(eRes.events || []);
      setUnreadCount(eRes.unread_count || 0);
      setAuthNeeded(false);
    } catch (err: any) {
      if (err?.status === 401) {
        setAuthNeeded(true);
      } else {
        setNoticeTone("err");
        setNotice(err?.detail || "Gagal memuat data Watchlist & Alerts.");
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
    const id = setInterval(loadAll, 20000);
    return () => clearInterval(id);
  }, [loadAll]);

  const handleAddWatch = async (e: React.FormEvent) => {
    e.preventDefault();
    const sym = newWatchSymbol.trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (!sym) return;
    setBusy(true);
    setNotice("");
    try {
      await apiWatchlistAdd(sym, newWatchNote.trim());
      setNewWatchSymbol("");
      setNewWatchNote("");
      setNoticeTone("ok");
      setNotice(`${sym}-PERP ditambahkan ke Watchlist.`);
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal menambahkan simbol ke Watchlist.");
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveWatch = async (symbol: string) => {
    try {
      await apiWatchlistRemove(symbol);
      setNoticeTone("info");
      setNotice(`${symbol}-PERP dihapus dari Watchlist.`);
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal menghapus dari Watchlist.");
    }
  };

  const handleCreateRule = async (e: React.FormEvent) => {
    e.preventDefault();
    const sym = ruleSymbol.trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    const thr = parseFloat(ruleThreshold);
    if (!sym || !Number.isFinite(thr)) {
      setNoticeTone("err");
      setNotice("Masukkan simbol dan nilai threshold numerik yang valid.");
      return;
    }
    setBusy(true);
    setNotice("");
    try {
      await apiAlertRuleCreate({
        symbol: sym,
        condition: ruleCond,
        threshold: thr,
        cooldown_seconds: Math.max(30, parseInt(ruleCooldown, 10) || 300),
        note: ruleNote.trim(),
      });
      setRuleThreshold("");
      setRuleNote("");
      setNoticeTone("ok");
      setNotice(`Aturan alert ${sym} (${ruleCond} ${thr}) dibuat.`);
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal membuat aturan alert.");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleRule = async (rule: AlertRule) => {
    try {
      await apiAlertRuleToggle(rule.id, !rule.is_active);
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal mengubah status aturan.");
    }
  };

  const handleDeleteRule = async (ruleId: number) => {
    try {
      await apiAlertRuleDelete(ruleId);
      setNoticeTone("info");
      setNotice(`Aturan #${ruleId} dihapus.`);
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal menghapus aturan.");
    }
  };

  const handleEvaluateNow = async () => {
    setBusy(true);
    setNotice("");
    try {
      const res = await apiAlertsEvaluate();
      setNoticeTone(res.triggered_count > 0 ? "ok" : "info");
      setNotice(
        `Evaluasi selesai: ${res.evaluated_rules} aturan aktif diperiksa, ${res.triggered_count} alert baru terpicu (unread: ${res.unread_count}).`
      );
      window.dispatchEvent(new Event("asteria-alerts-updated"));
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal mengevaluasi aturan alert.");
    } finally {
      setBusy(false);
    }
  };

  const handleAckAll = async () => {
    setBusy(true);
    try {
      const res = await apiAlertEventsAck();
      setNoticeTone("ok");
      setNotice(`${res.acknowledged_count} notifikasi ditandai sudah dibaca.`);
      window.dispatchEvent(new Event("asteria-alerts-updated"));
      await loadAll();
    } catch (err: any) {
      setNoticeTone("err");
      setNotice(err?.detail || "Gagal acknowledge notifikasi.");
    } finally {
      setBusy(false);
    }
  };

  const selectedCondMeta = CONDITIONS.find((c) => c.value === ruleCond) || CONDITIONS[0];

  return (
    <div className="min-h-screen flex flex-col bg-[#05070a] text-[#e6edf3]">
      <Navbar />

      <main className="flex-1 p-3 space-y-3 max-w-[1680px] w-full mx-auto">
        <div className="terminal-panel px-3 py-2 flex flex-wrap items-center justify-between gap-2 font-mono">
          <div>
            <div className="text-xs font-bold text-amber-400 tracking-widest">
              WATCHLIST &amp; REAL-TIME DETERMINISTIC ALERT ENGINE
            </div>
            <div className="text-[11px] text-[#8b9bb4]">
              Watchlist per-user terisolasi + mesin alert harga, funding APR &amp; perubahan 24j dengan cooldown anti-spam terhadap data live Hyperliquid.
            </div>
          </div>
          {!authNeeded && (
            <div className="flex items-center gap-2">
              <Button size="sm" onClick={handleEvaluateNow} disabled={busy}>
                {busy ? "EVALUATING…" : "EVALUATE RULES NOW"}
              </Button>
              <Button
                variant="outline"
                size="sm"
                onClick={handleAckAll}
                disabled={busy || unreadCount === 0}
              >
                ACK ALL ({unreadCount})
              </Button>
            </div>
          )}
        </div>

        {notice && (
          <div
            className={`p-2.5 border font-mono text-xs ${
              noticeTone === "err"
                ? "border-red-500/50 bg-red-950/40 text-red-300"
                : noticeTone === "ok"
                  ? "border-emerald-500/50 bg-emerald-950/35 text-emerald-300"
                  : "border-cyan-500/50 bg-cyan-950/35 text-cyan-200"
            }`}
          >
            {notice}
          </div>
        )}

        {loading ? (
          <div className="terminal-panel p-10 text-center font-mono text-xs text-[#7c8da6]">
            Memuat Watchlist &amp; Alert Engine…
          </div>
        ) : authNeeded ? (
          <div className="terminal-panel p-6 font-mono text-xs space-y-3">
            <div className="text-amber-400 font-bold">Autentikasi Diperlukan</div>
            <div className="text-[#9fb0c7]">
              Watchlist dan Alert Rules bersifat privat per-user (anti-IDOR). Silakan login untuk mengelola daftar pantauan &amp; aturan alert Anda.
            </div>
            <Link href="/login">
              <Button size="sm">LOGIN KE ASTERIA</Button>
            </Link>
          </div>
        ) : (
          <>
            {/* Top Panel: Per-User Live Watchlist */}
            <section className="terminal-panel">
              <div className="terminal-panel-header px-3 py-1.5 flex flex-wrap items-center justify-between gap-2">
                <span>MY WATCHLIST ({watchlist.length} CONTRACTS)</span>
                <form onSubmit={handleAddWatch} className="flex flex-wrap items-center gap-1.5">
                  <input
                    value={newWatchSymbol}
                    onChange={(e) => setNewWatchSymbol(e.target.value)}
                    placeholder="Simbol (HYPE, BTC…)"
                    className="h-6 w-36 px-2 bg-[#06090e] border border-[#243042] text-[11px] uppercase text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
                  />
                  <input
                    value={newWatchNote}
                    onChange={(e) => setNewWatchNote(e.target.value)}
                    placeholder="Catatan singkat…"
                    className="h-6 w-40 px-2 bg-[#06090e] border border-[#243042] text-[11px] text-[#e6edf3] placeholder:text-[#55647a] focus:outline-none focus:border-amber-500"
                  />
                  <Button type="submit" size="sm" disabled={busy || !newWatchSymbol.trim()}>
                    + PIN
                  </Button>
                </form>
              </div>
              <div className="overflow-x-auto font-mono text-xs tabular-nums">
                <table className="w-full">
                  <thead>
                    <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                      <th className="text-left px-3 py-1.5">SYMBOL</th>
                      <th className="text-right px-2 py-1.5">MARK PRICE</th>
                      <th className="text-right px-2 py-1.5">24H CHG</th>
                      <th className="text-right px-2 py-1.5">FUND APR</th>
                      <th className="text-right px-2 py-1.5">OPEN INT</th>
                      <th className="text-left px-2 py-1.5">NOTE</th>
                      <th className="text-right px-3 py-1.5">ACTIONS</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#141a24]">
                    {watchlist.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="px-3 py-5 text-center text-[#697991]">
                          Watchlist masih kosong. Tambahkan ticker di atas atau klik bintang ★ pada Screener / Crypto Desk.
                        </td>
                      </tr>
                    ) : (
                      watchlist.map((w) => (
                        <tr key={w.id} className="hover:bg-[#111722]">
                          <td className="px-3 py-2 font-bold text-amber-400">
                            <Link href={`/terminal?symbol=${encodeURIComponent(w.symbol)}`} className="hover:underline">
                              ★ {w.symbol}-PERP
                            </Link>
                          </td>
                          <td className="px-2 py-2 text-right text-cyan-300 font-semibold">
                            {fmtPrice(w.mark_price)}
                          </td>
                          <td
                            className={`px-2 py-2 text-right font-bold ${
                              (w.change_24h_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {w.change_24h_pct !== null && w.change_24h_pct !== undefined
                              ? `${w.change_24h_pct >= 0 ? "+" : ""}${w.change_24h_pct.toFixed(2)}%`
                              : "—"}
                          </td>
                          <td
                            className={`px-2 py-2 text-right ${
                              (w.funding_rate_annualized_pct ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"
                            }`}
                          >
                            {w.funding_rate_annualized_pct !== null && w.funding_rate_annualized_pct !== undefined
                              ? `${w.funding_rate_annualized_pct >= 0 ? "+" : ""}${w.funding_rate_annualized_pct.toFixed(1)}%`
                              : "—"}
                          </td>
                          <td className="px-2 py-2 text-right text-[#cbd5e1]">
                            {fmtCompactUsd(w.open_interest_usd)}
                          </td>
                          <td className="px-2 py-2 text-[11px] text-[#8b9bb4]">{w.note || "—"}</td>
                          <td className="px-3 py-2 text-right space-x-1.5 whitespace-nowrap">
                            <Link
                              href={`/terminal?symbol=${encodeURIComponent(w.symbol)}`}
                              className="px-2 py-0.5 bg-[#111722] border border-[#2b3648] hover:border-amber-500 text-[10px] text-cyan-300 font-bold"
                            >
                              CHART
                            </Link>
                            <button
                              type="button"
                              onClick={() => handleRemoveWatch(w.symbol)}
                              className="px-2 py-0.5 bg-[#1a0d10] border border-red-500/40 hover:bg-red-950/60 text-[10px] text-red-300 font-bold"
                            >
                              REMOVE
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>

            {/* Bottom 12-Col Split: Rule Builder & Rules Table (7 cols) + Triggered Events Feed (5 cols) */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-3">
              {/* Alert Rules */}
              <div className="xl:col-span-7 space-y-3">
                <section className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5">CREATE ALERT RULE</div>
                  <form onSubmit={handleCreateRule} className="p-3 font-mono text-xs space-y-2.5">
                    <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                      <div>
                        <label className="block text-[10px] text-[#7c8da6] mb-1">SYMBOL</label>
                        <input
                          value={ruleSymbol}
                          onChange={(e) => setRuleSymbol(e.target.value.toUpperCase())}
                          placeholder="BTC"
                          className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs uppercase text-[#e6edf3]"
                          required
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <label className="block text-[10px] text-[#7c8da6] mb-1">CONDITION</label>
                        <select
                          value={ruleCond}
                          onChange={(e) => setRuleCond(e.target.value as AlertCondition)}
                          className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                        >
                          {CONDITIONS.map((c) => (
                            <option key={c.value} value={c.value}>
                              {c.label} ({c.unit})
                            </option>
                          ))}
                        </select>
                      </div>
                      <div>
                        <label className="block text-[10px] text-[#7c8da6] mb-1">
                          THRESHOLD ({selectedCondMeta.unit})
                        </label>
                        <input
                          type="number"
                          step="any"
                          value={ruleThreshold}
                          onChange={(e) => setRuleThreshold(e.target.value)}
                          placeholder="e.g. 45000"
                          className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                          required
                        />
                      </div>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 items-end">
                      <div>
                        <label className="block text-[10px] text-[#7c8da6] mb-1">COOLDOWN (SEC)</label>
                        <input
                          type="number"
                          min="30"
                          max="86400"
                          value={ruleCooldown}
                          onChange={(e) => setRuleCooldown(e.target.value)}
                          className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                        />
                      </div>
                      <div className="sm:col-span-2">
                        <label className="block text-[10px] text-[#7c8da6] mb-1">NOTE (OPTIONAL)</label>
                        <input
                          value={ruleNote}
                          onChange={(e) => setRuleNote(e.target.value)}
                          placeholder="Alasan / level kunci…"
                          className="w-full h-8 px-2 bg-[#06090e] border border-[#243042] text-xs text-[#e6edf3]"
                        />
                      </div>
                      <Button type="submit" disabled={busy} className="w-full">
                        + CREATE RULE
                      </Button>
                    </div>
                  </form>
                </section>

                <section className="terminal-panel">
                  <div className="terminal-panel-header px-3 py-1.5">
                    ACTIVE &amp; PAUSED RULES ({rules.length})
                  </div>
                  <div className="overflow-x-auto font-mono text-xs tabular-nums">
                    <table className="w-full">
                      <thead>
                        <tr className="border-b border-[#18202c] text-[10px] text-[#7c8da6] bg-[#080b10]">
                          <th className="text-left px-3 py-1.5">SYMBOL</th>
                          <th className="text-left px-2 py-1.5">CONDITION</th>
                          <th className="text-right px-2 py-1.5">THRESHOLD</th>
                          <th className="text-right px-2 py-1.5">LIVE MARK</th>
                          <th className="text-center px-2 py-1.5">STATUS</th>
                          <th className="text-right px-3 py-1.5">ACTION</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#141a24]">
                        {rules.length === 0 ? (
                          <tr>
                            <td colSpan={6} className="px-3 py-5 text-center text-[#697991]">
                              Belum ada aturan alert yang dibuat.
                            </td>
                          </tr>
                        ) : (
                          rules.map((r) => (
                            <tr key={r.id} className="hover:bg-[#111722]">
                              <td className="px-3 py-2 font-bold text-amber-400">{r.symbol}</td>
                              <td className="px-2 py-2 text-[11px] text-[#cbd5e1]">
                                <div>{r.condition}</div>
                                {r.note && <div className="text-[10px] text-[#7c8da6]">{r.note}</div>}
                              </td>
                              <td className="px-2 py-2 text-right font-semibold">{r.threshold}</td>
                              <td className="px-2 py-2 text-right text-cyan-300">
                                {fmtPrice(r.current_mark_price)}
                              </td>
                              <td className="px-2 py-2 text-center">
                                <span
                                  className={`px-1.5 py-0.5 text-[10px] font-bold ${
                                    r.is_active
                                      ? "bg-emerald-950/70 text-emerald-300 border border-emerald-500/40"
                                      : "bg-[#141a24] text-[#8b9bb4] border border-[#243042]"
                                  }`}
                                >
                                  {r.is_active ? "ACTIVE" : "PAUSED"}
                                </span>
                              </td>
                              <td className="px-3 py-2 text-right space-x-1 whitespace-nowrap">
                                <button
                                  type="button"
                                  onClick={() => handleToggleRule(r)}
                                  className="px-1.5 py-0.5 bg-[#111722] border border-[#2b3648] hover:border-amber-500 text-[10px] text-[#cbd5e1]"
                                >
                                  {r.is_active ? "PAUSE" : "RESUME"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => handleDeleteRule(r.id)}
                                  className="px-1.5 py-0.5 bg-[#1a0d10] border border-red-500/40 text-[10px] text-red-300"
                                >
                                  DEL
                                </button>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                </section>
              </div>

              {/* Triggered Alert Events Log */}
              <section className="xl:col-span-5 terminal-panel flex flex-col">
                <div className="terminal-panel-header px-3 py-1.5 flex items-center justify-between">
                  <span>TRIGGERED ALERT EVENTS ({events.length})</span>
                  <span className="text-[10px] text-amber-300">{unreadCount} UNREAD</span>
                </div>
                <div className="p-2.5 space-y-2 max-h-[540px] overflow-y-auto font-mono text-[11px] tabular-nums">
                  {events.length === 0 ? (
                    <div className="py-10 text-center text-[#697991]">
                      Belum ada alert terpicu. Buat aturan di sebelah kiri lalu klik{" "}
                      <span className="text-amber-400 font-bold">EVALUATE RULES NOW</span>.
                    </div>
                  ) : (
                    events.map((ev) => (
                      <div
                        key={ev.id}
                        className={`p-2.5 border space-y-1 ${
                          ev.acknowledged
                            ? "bg-[#070a0f] border-[#18202c]"
                            : "bg-amber-950/20 border-amber-500/60"
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-1.5">
                            <span className="font-bold text-amber-400">{ev.symbol}-PERP</span>
                            <span className="px-1.5 py-0.5 text-[9px] bg-[#141b26] border border-[#283447] text-cyan-300">
                              {ev.condition}
                            </span>
                            {!ev.acknowledged && (
                              <span className="px-1 py-0.5 text-[9px] bg-amber-500 text-[#05070a] font-bold">
                                NEW
                              </span>
                            )}
                          </div>
                          <span className="text-[10px] text-[#7c8da6]">
                            {ev.triggered_at_utc.replace("T", " ").slice(5, 19)} UTC
                          </span>
                        </div>
                        <div className="text-[#e6edf3]">{ev.message}</div>
                      </div>
                    ))
                  )}
                </div>
              </section>
            </div>
          </>
        )}
      </main>

      <StatusBar />
    </div>
  );
}
