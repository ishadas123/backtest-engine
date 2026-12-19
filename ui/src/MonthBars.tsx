import { useState } from "react";
import { monthLabel, money, money0 } from "./format";
import type { MonthRow } from "./types";
import { useWidth } from "./useWidth";

const H = 220;
const M = { l: 72, r: 16, t: 12, b: 28 };

/** Net PnL of each traded month, after costs. Profit above the zero line, loss below it; the sign is also in the tooltip and the table. */
export default function MonthBars({ months, onPick }: { months: MonthRow[]; onPick?: (month: string) => void }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const rows = months.filter((m) => m.status === "TRADED" && m.net_pnl !== null);
  if (!rows.length) return <div className="empty">No traded months.</div>;
  const v = rows.map((r) => Number(r.net_pnl));
  const hi = Math.max(0, ...v), lo = Math.min(0, ...v);
  const pad = (hi - lo || 1) * 0.08;
  const y1 = hi + pad, y0 = lo - pad;
  const y = (n: number) => M.t + (1 - (n - y0) / (y1 - y0)) * (H - M.t - M.b);
  const band = (W - M.l - M.r) / rows.length;
  const bw = Math.min(24, Math.max(3, band - 4));
  const every = Math.ceil(56 / band);
  const span = y1 - y0;
  const step = Math.pow(10, Math.floor(Math.log10(span / 4)));
  const st = [1, 2, 2.5, 5, 10].map((k) => k * step).find((s) => span / s <= 5) ?? step;
  const ticks: number[] = [];
  for (let t = Math.ceil(y0 / st) * st; t <= y1; t += st) ticks.push(t);
  const h = hover === null ? null : rows[hover];
  return (
    <div className="chart" ref={ref}>
      <svg width={W} height={H} role="img" aria-label="Net PnL by month">
        {ticks.map((t) => (
          <g key={t}>
            <line x1={M.l} x2={W - M.r} y1={y(t)} y2={y(t)} className="grid" />
            <text x={M.l - 8} y={y(t) + 4} textAnchor="end" className="axis">{money0(t)}</text>
          </g>
        ))}
        <line x1={M.l} x2={W - M.r} y1={y(0)} y2={y(0)} className="zero" />
        {rows.map((r, i) => {
          const n = v[i];
          const cx = M.l + band * i + band / 2;
          const top = y(Math.max(n, 0)), bot = y(Math.min(n, 0));
          return (
            <g key={r.month}>
              <rect x={cx - bw / 2} y={top} width={bw} height={Math.max(1, bot - top)} rx={n === 0 ? 0 : 3} className={n >= 0 ? "bar-pos" : "bar-neg"} />
              {i % every === 0 && <text x={cx} y={H - 8} textAnchor="middle" className="axis">{monthLabel(r.month)}</text>}
              <rect x={cx - band / 2} y={M.t} width={band} height={H - M.t - M.b} fill="transparent" onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)} onClick={() => onPick?.(r.month)} style={{ cursor: onPick ? "pointer" : "default" }} />
            </g>
          );
        })}
      </svg>
      {h && (
        <div className="tip" style={{ left: Math.min(Math.max(M.l + band * hover! + band / 2 + 12, 0), W - 190), top: 8 }}>
          <div className="tip-h">{monthLabel(h.month)} (expiry {h.expiry})</div>
          <div>Net {Number(h.net_pnl) > 0 ? "profit" : Number(h.net_pnl) < 0 ? "loss" : "flat"} {money(h.net_pnl)}</div>
          <div className="muted">costs {money(h.costs)}</div>
        </div>
      )}
    </div>
  );
}
