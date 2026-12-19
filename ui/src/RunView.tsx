import { useEffect, useState } from "react";
import { cancelRun, getResult, getRun } from "./api";
import { downloadCsv } from "./csv";
import DrawdownChart from "./DrawdownChart";
import EquityChart from "./EquityChart";
import { dateLabel, money, pct, tone } from "./format";
import MonthBars from "./MonthBars";
import MonthDetail from "./MonthDetail";
import type { Run, RunResult } from "./types";

type Tab = "overview" | "months" | "trades" | "yearly";

export function paramsLine(c: Run["config"]): string {
  const p = c.params as Record<string, unknown>;
  const stop = p.stop_pct == null || p.stop_pct === "" ? "no stop" : `stop ${p.stop_pct}% (${p.stop_mode ?? "wing_stays"})`;
  const shape = c.strategy === "iron_condor_monthly" ? `condor ±${p.short_offset} · ` : "fly · ";
  return `${shape}wing ${p.wing} · entry ${p.days_before}d before expiry · ${p.lots ?? 1} lot · ${stop}`;
}

function Stat({ label, value, cls, hint }: { label: string; value: string; cls?: string; hint?: string }) {
  return <div className="stat" title={hint}><span>{label}</span><b className={cls ?? ""}>{value}</b></div>;
}
function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return <section className="group"><h4>{title}</h4>{children}</section>;
}
function Hero({ label, value, sub, cls }: { label: string; value: string; sub?: string; cls?: string }) {
  return <div className="hero"><div className="hero-l">{label}</div><div className={`hero-v ${cls ?? ""}`}>{value}</div>{sub && <div className="hero-s">{sub}</div>}</div>;
}

export default function RunView({ id, onChanged, onReuse }: { id: number; onChanged: () => void; onReuse: (r: Run) => void }) {
  const [run, setRun] = useState<Run | null>(null);
  const [res, setRes] = useState<RunResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [sel, setSel] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    setRun(null); setRes(null); setErr(null); setSel(null); setTab("overview");
    const tick = async () => {
      try {
        const r = await getRun(id);
        if (!live) return;
        setRun(r);
        if (r.status === "DONE") { setRes(await getResult(id)); onChanged(); }
        else if (r.status === "QUEUED" || r.status === "RUNNING") timer = window.setTimeout(tick, 2000);
        else onChanged();
      } catch (x) { if (live) setErr((x as Error).message); }
    };
    tick();
    return () => { live = false; if (timer) clearTimeout(timer); };
  }, [id]);   // eslint-disable-line react-hooks/exhaustive-deps

  if (err) return <div className="panel error">{err}</div>;
  if (!run) return <div className="panel muted">Loading run {id}…</div>;
  const m = res?.metrics;
  const selected = res?.months.find((x) => x.month === sel) ?? null;
  const exportMonths = () => res && downloadCsv(`run_${id}_months.csv`,
    ["month", "expiry", "status", "reason", "spot_at_decision", "atm", "decision_day", "entry_day", "exit_day", "stops_hit", "outcome", "gross_pnl", "costs", "net_pnl"],
    res.months.map((r) => [r.month, r.expiry, r.status, r.reason, r.spot_at_decision, r.atm, r.decision_day, r.entry_day, r.exit_day, r.stops_hit, r.outcome, r.gross_pnl, r.costs, r.net_pnl]));
  const exportTrades = () => res && downloadCsv(`run_${id}_trades.csv`,
    ["expiry", "leg", "strike", "option_type", "direction", "entry_ts", "exit_ts", "lots", "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl"],
    res.trades.map((t) => [t.expiry, t.leg, t.strike, t.option_type, t.direction, t.entry_ts, t.exit_ts, t.lots, t.entry_price, t.exit_price, t.gross_pnl, t.costs, t.net_pnl]));

  return (
    <div className="run">
      <div className="panel runhead">
        <div className="head">
          <h2>Run #{run.run_id}</h2>
          <span className="kv"><i>strategy</i>{run.config.strategy === "iron_condor_monthly" ? "Iron Condor" : "Iron Fly"}</span>
          <span className={`pill ${run.status}`}>{run.status}</span>
          <span className="spacer" />
          {run.status === "QUEUED" && <button className="chip" onClick={async () => { await cancelRun(id); onChanged(); }}>Cancel</button>}
          <button className="chip" onClick={() => onReuse(run)} title="Open the New run form with this run's settings filled in">Use these settings</button>
        </div>
        <div className="chips">
          {Object.entries(run.config.params).map(([k, v]) => v !== null && v !== "" && <span className="kv" key={k}><i>{k.replace("_", " ")}</i>{String(v)}</span>)}
          <span className="kv"><i>expiries</i>{dateLabel(run.config.start)} to {dateLabel(run.config.end)}</span>
          <span className="kv"><i>capital</i>{money(run.config.initial_capital)}</span>
        </div>
        <div className="muted small">created {run.created_at.replace("T", " ")}{run.data_snapshot_id && <> · <span className="mono">data {run.data_snapshot_id.slice(0, 12)} · config {run.config_hash.slice(0, 12)}</span></>}</div>
        {(run.status === "QUEUED" || run.status === "RUNNING") && <div className="note">{run.status === "QUEUED" ? "Waiting for the worker." : "Running. A long range can take a few minutes; this page updates by itself."}</div>}
        {run.status === "FAILED" && <div className="error">This run failed: {run.error}</div>}
      </div>

      {res && m && (
        <>
          <details className="panel warn" open>
            <summary><strong>Read this with the result</strong> · <span className="tier">{res.data_tier_label}</span> · {res.labels.length} notes</summary>
            <ul>{res.labels.map((l) => <li key={l}>{l}</li>)}</ul>
          </details>

          <div className="tabs" role="tablist">
            {([["overview", "Overview"], ["months", `Months (${res.months.length})`], ["trades", `Trades (${res.trades.length})`], ["yearly", "By year"]] as [Tab, string][]).map(([k, l]) => (
              <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>))}
          </div>

          {tab === "overview" && (
            <>
              <div className="heroes">
                <Hero label="Net P&L after costs" value={money(m.net_pnl)} cls={tone(m.net_pnl)} sub={m.total_return_pct ? `${pct(m.total_return_pct)} of starting capital` : undefined} />
                <Hero label="Max drawdown (month ends)" value={money(m.max_drawdown)} sub={m.max_drawdown_pct ? `${pct(m.max_drawdown_pct)} of the peak${m.drawdown_peak_date && m.drawdown_trough_date ? ` · ${dateLabel(m.drawdown_peak_date)} to ${dateLabel(m.drawdown_trough_date)}` : ""}` : undefined} />
                <Hero label="Months in profit" value={`${m.months_profitable ?? 0} of ${m.months_traded}`} sub={m.month_win_rate_pct ? pct(m.month_win_rate_pct) : undefined} />
                <Hero label="Costs" value={money(m.total_costs)} sub={m.gross_pnl ? `gross P&L ${money(m.gross_pnl)}` : undefined} />
              </div>
              <div className="groups">
                <Group title="Performance">
                  <Stat label="Average month" value={money(m.avg_month)} cls={tone(m.avg_month)} />
                  <Stat label="Best month" value={money(m.best_month)} cls={tone(m.best_month)} />
                  <Stat label="Worst month" value={money(m.worst_month)} cls={tone(m.worst_month)} />
                  <Stat label="End equity" value={money(m.end_equity)} />
                </Group>
                <Group title="Winners and losers">
                  <Stat label="Average winning month" value={money(m.avg_win_month)} cls="pos" />
                  <Stat label="Average losing month" value={money(m.avg_loss_month)} cls="neg" />
                  <Stat label="Win / loss size ratio" value={m.win_loss_ratio ?? "–"} hint="average winning month divided by the size of the average losing month" />
                  <Stat label="Profit factor (months)" value={m.month_profit_factor ?? "–"} hint="sum of winning months divided by the size of the sum of losing months" />
                </Group>
                <Group title="Streaks and stops">
                  <Stat label="Longest winning run" value={`${m.longest_win_streak ?? 0} months`} />
                  <Stat label="Longest losing run" value={`${m.longest_loss_streak ?? 0} months`} />
                  <Stat label="Months with a stop hit" value={`${m.months_with_stop ?? 0} of ${m.months_traded}`} />
                  <Stat label="Stops hit in total" value={String(m.stops_hit_total ?? 0)} />
                </Group>
                <Group title="Coverage">
                  <Stat label="Months traded" value={String(m.months_traded)} />
                  <Stat label="Months skipped" value={String(m.months_skipped)} hint="could not be priced at selection; reasons on the Months tab" />
                  <Stat label="Months failed" value={String(m.months_failed)} />
                  <Stat label="Data snapshot" value={res.data_snapshot_id ? res.data_snapshot_id.slice(0, 12) : "–"} />
                </Group>
              </div>
              <div className="panel"><h3>Equity at each month end</h3><EquityChart equity={res.equity} /><h3 className="sub">Below the running peak</h3><DrawdownChart equity={res.equity} /></div>
              <div className="panel"><h3>Net P&amp;L by month</h3><MonthBars months={res.months} onPick={(mo) => { setSel(mo); setTab("months"); }} /></div>
            </>
          )}

          {tab === "months" && (
            <div className="panel">
              <div className="head"><h3 className="dh">Months</h3><span className="spacer" /><button className="chip" onClick={exportMonths}>Download CSV</button></div>
              <p className="muted small">Click a month to see what happened in it.</p>
              <div className="scroll">
                <table className="rows">
                  <thead><tr><th>Month</th><th>Status</th><th className="n">Spot</th><th className="n">Stops</th><th>What happened</th><th className="n">Gross</th><th className="n">Costs</th><th className="n">Net P&amp;L</th></tr></thead>
                  <tbody>{res.months.map((r) => (
                    <tr key={r.month} className={sel === r.month ? "sel" : ""} onClick={() => setSel(sel === r.month ? null : r.month)}>
                      <td>{r.month}</td><td><span className={`pill ${r.status}`}>{r.status}</span></td><td className="n">{money(r.spot_at_decision)}</td>
                      <td className="n">{r.stops_hit ?? "–"}</td><td className="muted">{r.outcome ?? r.reason}</td>
                      <td className={`n ${tone(r.gross_pnl)}`}>{money(r.gross_pnl)}</td><td className="n">{money(r.costs)}</td><td className={`n ${tone(r.net_pnl)}`}>{money(r.net_pnl)}</td>
                    </tr>))}</tbody>
                </table>
              </div>
              {selected && selected.status === "TRADED" && <MonthDetail m={selected} trades={res.trades} onClose={() => setSel(null)} />}
            </div>
          )}

          {tab === "trades" && (
            <div className="panel">
              <div className="head"><h3 className="dh">Trades (one row per leg)</h3><span className="spacer" /><button className="chip" onClick={exportTrades}>Download CSV</button></div>
              <div className="scroll">
                <table>
                  <thead><tr><th>Expiry</th><th>Leg</th><th className="n">Strike</th><th>Side</th><th>Entry</th><th>Exit</th><th className="n">Lots</th><th className="n">In</th><th className="n">Out</th><th className="n">Gross</th><th className="n">Costs</th><th className="n">Net</th></tr></thead>
                  <tbody>{res.trades.map((t, i) => (
                    <tr key={i}><td>{t.expiry}</td><td>{t.leg}</td><td className="n">{t.strike ?? "–"} {t.option_type}</td><td>{t.direction}</td>
                      <td>{t.entry_ts.slice(0, 10)}</td><td>{t.exit_ts.slice(0, 10)}</td><td className="n">{t.lots}</td><td className="n">{money(t.entry_price)}</td><td className="n">{money(t.exit_price)}</td>
                      <td className={`n ${tone(t.gross_pnl)}`}>{money(t.gross_pnl)}</td><td className="n">{money(t.costs)}</td><td className={`n ${tone(t.net_pnl)}`}>{money(t.net_pnl)}</td></tr>))}</tbody>
                </table>
              </div>
            </div>
          )}

          {tab === "yearly" && (
            <div className="panel">
              <h3 className="dh">By calendar year of expiry</h3>
              <table>
                <thead><tr><th>Year</th><th className="n">Months</th><th className="n">In profit</th><th className="n">Net P&amp;L</th><th className="n">Costs</th><th className="n">Best month</th><th className="n">Worst month</th></tr></thead>
                <tbody>{res.yearly.map((y) => (
                  <tr key={y.year}><td>{y.year}</td><td className="n">{y.months}</td><td className="n">{y.profitable} of {y.months}</td><td className={`n ${tone(y.net_pnl)}`}>{money(y.net_pnl)}</td><td className="n">{money(y.costs)}</td><td className={`n ${tone(y.best)}`}>{money(y.best)}</td><td className={`n ${tone(y.worst)}`}>{money(y.worst)}</td></tr>))}</tbody>
              </table>
              <p className="muted small">A year with few months is a partial year: compare months, not totals, across years.</p>
            </div>
          )}
        </>
      )}
    </div>
  );
}
