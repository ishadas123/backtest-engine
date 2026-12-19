import type { Coverage, Run, RunResult } from "./types";

// Served by the API itself in normal use (same origin). `npm run dev` talks to the API on port 8000.
const BASE = import.meta.env.DEV ? "http://127.0.0.1:8000" : "";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(BASE + path, init);
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const j = await r.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* keep statusText */
    }
    throw new Error(`${r.status}: ${detail}`);
  }
  return (await r.json()) as T;
}

export const getCoverage = () => call<Coverage>("/data/coverage");
export const listRuns = () => call<Run[]>("/runs?limit=200");
export const getRun = (id: number) => call<Run>(`/runs/${id}`);
export const getResult = (id: number) => call<RunResult>(`/runs/${id}/result`);
export const cancelRun = (id: number) => call<{ status: string }>(`/runs/${id}/cancel`, { method: "POST" });
export const createRun = (body: unknown) =>
  call<{ run_id: number; status: string }>("/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
