import { dateLabel, money, tone } from "./format";
import type { MonthRow, TradeRow } from "./types";

export default function MonthDetail({ m, trades, onClose }: { m: MonthRow; trades: TradeRow[]; onClose: () => void }) {
  const st = m.structure;
  const legs = trades.filter((t) => t.expiry === m.expiry);
  return (
    <div className="detail">
      <div className="head">
        <h3 className="dh">Month {m.month} · expiry {m.expiry}</h3>
        <button className="chip" onClick={onClose}>Close</button>
      </div>
      <div className="facts">
        <div><span>Spot at decision</span><b>{money(m.spot_at_decision)}</b></div>
        <div><span>At-the-money strike</span><b>{money(m.atm)}</b></div>
        <div><span>Decided</span><b>{dateLabel(m.decision_day)}</b></div>
        <div><span>Entered (at the open)</span><b>{dateLabel(m.entry_day)}</b></div>
        <div><span>Last exit</span><b>{dateLabel(m.exit_day)}</b></div>
        <div><span>Stops hit</span><b>{m.stops_hit ?? 0}{m.stopped_legs.length ? ` (${m.stopped_legs.join(", ")})` : ""}</b></div>
      </div>
      <p className="outcome"><strong>What happened:</strong> {m.outcome}.</p>
      {st && (
        <div className="structure">
          <h4>Structure as entered (payoff at expiry, before costs)</h4>
          <div className="facts">
            <div><span>Net credit received</span><b>{money(st.net_premium)}</b></div>
            <div><span>Maximum profit</span><b>{money(st.max_profit)}</b></div>
            <div><span>Maximum loss</span><b>{st.loss_possible ? money(st.max_loss) : "none (credit exceeds the wing)"}</b></div>
            <div><span>Breakevens</span><b>{st.breakevens.length ? st.breakevens.map((b) => money(b)).join(" and ") : "none"}</b></div>
            <div><span>Reward / risk</span><b>{st.reward_risk ?? "–"}</b></div>
          </div>
          <p className="muted small">This describes the four legs as entered and held to expiry. A stop or an early exit changes what the month actually earned, so compare it with the result below.</p>
        </div>
      )}
      <table>
        <thead><tr><th>Leg</th><th className="n">Strike</th><th>Side</th><th>In</th><th>Out</th><th className="n">Entry</th><th className="n">Exit</th><th className="n">Gross</th><th className="n">Costs</th><th className="n">Net</th></tr></thead>
        <tbody>
          {legs.map((t, i) => (
            <tr key={i}><td>{t.leg}</td><td className="n">{t.strike} {t.option_type}</td><td>{t.direction}</td><td>{t.entry_ts.slice(0, 10)}</td><td>{t.exit_ts.slice(0, 10)}</td>
              <td className="n">{money(t.entry_price)}</td><td className="n">{money(t.exit_price)}</td><td className={`n ${tone(t.gross_pnl)}`}>{money(t.gross_pnl)}</td><td className="n">{money(t.costs)}</td><td className={`n ${tone(t.net_pnl)}`}>{money(t.net_pnl)}</td></tr>
          ))}
          <tr className="total"><td colSpan={7}>Month</td><td className={`n ${tone(m.gross_pnl)}`}>{money(m.gross_pnl)}</td><td className="n">{money(m.costs)}</td><td className={`n ${tone(m.net_pnl)}`}>{money(m.net_pnl)}</td></tr>
        </tbody>
      </table>
    </div>
  );
}
