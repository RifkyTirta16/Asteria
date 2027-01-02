import { apiRequest } from "./client";

export type ForwardBook = {
  equity: number;
  net: number;
  open: number;
  closed: number;
  wins: number;
  win_rate: number | null;
  drawdown: number;
  exits: { at: number; pnl: number; reason: string }[];
};

type Decision = {
  slot: number;
  price: number;
  trend1: string;
  trend4: string;
  control: string;
  gemini: string;
  reason: string;
  error: string | null;
};

export type ForwardRun = {
  state: "running" | "settling" | "finished" | "incomplete" | "stopped";
  started: number;
  end: number;
  next: number | null;
  last: number | null;
  probe: { at: number; price: number } | null;
  missed: number[];
  pending: boolean;
  calls: number;
  tokens: number;
  error: string | null;
  summary: { control: ForwardBook; gemini: ForwardBook; journal: Decision[] };
};

export type ForwardStatus = ForwardRun | { state: "ready" | "no_key" | "unavailable" };

export async function apiForwardPaper(userId: number, op: "status" | "start" | "stop", signal: AbortSignal) {
  const data = await apiRequest<ForwardStatus>("/api/v1/m12/" + op, {
    method: op === "status" ? "GET" : "POST",
    headers: { "x-asteria-account": String(userId) },
    signal,
  });
  if (
    !data ||
    !["ready", "no_key", "unavailable", "running", "settling", "finished", "incomplete", "stopped"].includes(
      data.state,
    )
  ) {
    throw Error("Status simulasi tidak valid.");
  }
  return data;
}
