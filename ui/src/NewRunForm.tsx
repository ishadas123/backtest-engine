import { useState } from "react";
import { createRun } from "./api";
import type { Run } from "./types";

interface Form {
  start: string; end: string; capital: string; wing: string; daysBefore: string; lots: string;
  stopPct: string; stopMode: "wing_stays" | "exit_all"; brokerage: string;
  strategy: "iron_fly_monthly" | "iron_condor_monthly"; shortOffset: string;
}

const DEFAULTS: Form = {
  start: "2024-08-01", end: "2026-11-30", capital: "1000000", wing: "200", daysBefore: "7", lots: "1",
  stopPct: "30", stopMode: "exit_all", brokerage: "20", strategy: "iron_fly_monthly", shortOffset: "300",
};

const PRESETS: { name: string; note: string; patch: Partial<Form> }[] = [
  { name: "No stop", note: "True defined-risk structure held to the close before expiry", patch: { stopPct: "", stopMode: "wing_stays" } },
  { name: "Stop 30%, exit all", note: "When a sold leg is stopped, close every other leg at the next open", patch: { stopPct: "30", stopMode: "exit_all" } },
  { name: "Stop 30%, wing stays", note: "Only the stopped leg is bought back; its wing stays open (not defined-risk)", patch: { stopPct: "30", stopMode: "wing_stays" } },
];

export function formFromRun(c: Run["config"]): Partial<Form> {
  const p = c.params as Record<string, unknown>;
  const str = (v: unknown, d: string) => (v === null || v === undefined ? d : String(v));
  return { start: c.start, end: c.end, capital: c.initial_capital, wing: str(p.wing, DEFAULTS.wing), daysBefore: str(p.days_before, DEFAULTS.daysBefore),
    lots: str(p.lots, "1"), stopPct: str(p.stop_pct, ""), stopMode: (p.stop_mode as Form["stopMode"]) ?? "wing_stays", brokerage: str(p.brokerage, "20"),
    strategy: (c.strategy as Form["strategy"]) ?? "iron_fly_monthly", shortOffset: str(p.short_offset, DEFAULTS.shortOffset) };
}

export default function NewRunForm({ onCreated, initial }: { onCreated: (id: number) => void; initial?: Partial<Form> }) {
  const [f, setF] = useState<Form>({ ...DEFAULTS, ...initial });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr(null);
    const num = (s: string) => (s.trim() === "" ? NaN : Number(s));
    const params: Record<string, unknown> = {
      wing: num(f.wing), days_before: num(f.daysBefore), lots: num(f.lots), brokerage: num(f.brokerage), stop_mode: f.stopMode,
    };
    if (f.stopPct.trim() !== "") params.stop_pct = num(f.stopPct);
    if (f.strategy === "iron_condor_monthly") params.short_offset = num(f.shortOffset);
    if (Object.values(params).some((v) => typeof v === "number" && Number.isNaN(v))) {
      setErr("Every number field must hold a number.");
      return;
    }
    setBusy(true);
    try {
      const r = await createRun({ strategy: f.strategy, params, start: f.start, end: f.end, data_tier: "A_EOD", initial_capital: f.capital });
      onCreated(r.run_id);
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="panel form">
      <h2>New run</h2>
      <p className="muted">Monthly Iron Fly or Iron Condor on end-of-day prices. The run is queued and executed by the worker; this page opens the run when it is created.</p>
      <div className="presets">
        {PRESETS.map((p) => (
          <button type="button" key={p.name} className="chip" title={p.note} onClick={() => setF({ ...f, ...p.patch })}>{p.name}</button>
        ))}
      </div>
      <div className="grid2">
        <label>Strategy
          <select value={f.strategy} onChange={set("strategy")}>
            <option value="iron_fly_monthly">Monthly Iron Fly (NIFTY)</option>
            <option value="iron_condor_monthly">Monthly Iron Condor (NIFTY)</option>
          </select>
        </label>
        <label>Data tier<input disabled value="End-of-day (daily-bar based)" /></label>
        <label>First expiry on or after<input type="date" value={f.start} onChange={set("start")} required /></label>
        <label>Last expiry on or before<input type="date" value={f.end} onChange={set("end")} required /></label>
        <label>Starting capital<input inputMode="decimal" value={f.capital} onChange={set("capital")} required /></label>
        <label>Lots per leg<input inputMode="numeric" value={f.lots} onChange={set("lots")} required /></label>
        {f.strategy === "iron_condor_monthly" &&
          <label>Sold strikes, points from at-the-money<input inputMode="decimal" value={f.shortOffset} onChange={set("shortOffset")} required /></label>}
        <label>Wing distance beyond the sold strikes (points)<input inputMode="decimal" value={f.wing} onChange={set("wing")} required /></label>
        <label>Entry, trading days before expiry<input inputMode="numeric" value={f.daysBefore} onChange={set("daysBefore")} required /></label>
        <label>Stop, % of sold-leg premium (blank = no stop)<input inputMode="decimal" value={f.stopPct} onChange={set("stopPct")} /></label>
        <label>What a stop does
          <select value={f.stopMode} onChange={set("stopMode")}>
            <option value="wing_stays">wing_stays: only the stopped leg is closed</option>
            <option value="exit_all">exit_all: close every leg at the next open</option>
          </select>
        </label>
        <label>Brokerage per order (assumption)<input inputMode="decimal" value={f.brokerage} onChange={set("brokerage")} required /></label>
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      <button className="primary" disabled={busy}>{busy ? "Queuing…" : "Queue run"}</button>
    </form>
  );
}
