import { useCallback, useEffect, useState } from "react";
import { getCoverage, listRuns } from "./api";
import NewRunForm, { formFromRun } from "./NewRunForm";
import RunView, { paramsLine } from "./RunView";
import type { Coverage, Run } from "./types";

type View = { kind: "new" } | { kind: "run"; id: number };

export default function App() {
  const [view, setView] = useState<View>({ kind: "new" });
  const [runs, setRuns] = useState<Run[]>([]);
  const [cov, setCov] = useState<Coverage | null>(null);
  const [down, setDown] = useState<string | null>(null);
  const [prefill, setPrefill] = useState<ReturnType<typeof formFromRun> | undefined>(undefined);

  const refresh = useCallback(async () => {
    try { setRuns(await listRuns()); setDown(null); } catch (e) { setDown((e as Error).message); }
  }, []);
  useEffect(() => {
    getCoverage().then(setCov).catch((e) => setDown((e as Error).message));
    refresh();
    const t = window.setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [refresh]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand"><div className="logo">B</div><h1>Backtest engine</h1></div>
        <span className="tierbadge" role="note" title="Stops are checked against the day's high; nothing intraday is tested. Not validated against StockMock.">
          <strong>End-of-day data</strong> · daily-bar based · not validated against StockMock
        </span>
        <span className="spacer" />
        <span className="covline">
          {cov ? (cov.calendar ? `Calendar ${cov.calendar.first} to ${cov.calendar.last} (${cov.calendar.trading_days.toLocaleString("en-IN")} trading days) · ` : "No calendar stored · ") +
            `${cov.eod_rows.toLocaleString("en-IN")} end-of-day rows · ${cov.candle_rows_1m.toLocaleString("en-IN")} one-minute rows` : "Reading data coverage…"}
        </span>
      </header>
      {down && <div className="error banner">Cannot reach the API ({down}). Start it with scripts\run_api.py.</div>}
      <div className="cols">
        <nav>
          <button className={`primary wide ${view.kind === "new" ? "on" : ""}`} onClick={() => { setPrefill(undefined); setView({ kind: "new" }); }}>+ New run</button>
          <h3>Runs</h3>
          {runs.length === 0 && <div className="muted small">No runs yet.</div>}
          <ul>
            {runs.map((r) => (
              <li key={r.run_id}>
                <button className={view.kind === "run" && view.id === r.run_id ? "on" : ""} onClick={() => setView({ kind: "run", id: r.run_id })}>
                  <span className="rid">#{r.run_id}</span> <span className={`pill ${r.status}`}>{r.status}</span>
                  <span className="muted small block">{paramsLine(r.config)}</span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <main>
          {view.kind === "new" ? <NewRunForm key={JSON.stringify(prefill)} initial={prefill} onCreated={(id) => { refresh(); setView({ kind: "run", id }); }} /> : <RunView key={view.id} id={view.id} onChanged={refresh} onReuse={(r) => { setPrefill(formFromRun(r.config)); setView({ kind: "new" }); }} />}
        </main>
      </div>
    </div>
  );
}
