import { useState } from "react";
import { dateLabel, money, money0 } from "./format";
import type { RunResult } from "./types";
import { useWidth } from "./useWidth";

const H = 280;
const M = { l: 72, r: 76, t: 14, b: 28 };

function niceTicks(lo: number, hi: number, n = 4): number[] {
  const span = hi - lo || 1;
  const raw = span / n;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(v);
  return out;
}

/** Month-end equity: starting capital, then one point per traded month at its expiry date. One series, so no legend. */
export default function EquityChart({ equity }: { equity: RunResult["equity"] }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const pts = equity.filter((p) => p.ts !== null).map((p) => ({ t: Date.parse(p.ts + "T00:00:00Z"), v: Number(p.equity), ts: p.ts as string }));
  if (pts.length < 2) return <div className="empty">No traded months, so there is no equity curve.</div>;
  const start = pts[0].v;
  const vals = pts.map((p) => p.v);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo || Math.abs(hi) * 0.01 || 1) * 0.08;
  const y0 = lo - pad, y1 = hi + pad;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  const x = (t: number) => M.l + ((t - t0) / (t1 - t0 || 1)) * (W - M.l - M.r);
  const y = (v: number) => M.t + (1 - (v - y0) / (y1 - y0)) * (H - M.t - M.b);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
  const ticks = niceTicks(y0, y1);
  const short = t1 - t0 < 100 * 86400000;      // under about three months: label days, not months
  const xt = [0, 1, 2, 3, 4].map((k) => t0 + ((t1 - t0) * k) / 4);
  const last = pts[pts.length - 1];
  const hp = hover === null ? null : pts[hover];
  const onMove = (e: React.MouseEvent<SVGRectElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const t = t0 + ((e.clientX - r.left) / r.width) * (t1 - t0);
    let best = 0;
    pts.forEach((p, i) => { if (Math.abs(p.t - t) < Math.abs(pts[best].t - t)) best = i; });
    setHover(best);
  };
  return (
    <div className="chart" ref={ref}>
      <svg width={W} height={H} role="img" aria-label="Equity at each month end">
        {ticks.map((v) => (
          <g key={v}>
            <line x1={M.l} x2={W - M.r} y1={y(v)} y2={y(v)} className="grid" />
            <text x={M.l - 8} y={y(v) + 4} textAnchor="end" className="axis">{money0(v)}</text>
          </g>
        ))}
        {xt.map((t, i) => (
          <text key={i} x={x(t)} y={H - 8} textAnchor={i === 0 ? "start" : i === xt.length - 1 ? "end" : "middle"} className="axis">
            {new Date(t).toLocaleDateString("en-GB", short ? { day: "2-digit", month: "short", timeZone: "UTC" } : { month: "short", year: "2-digit", timeZone: "UTC" })}
          </text>
        ))}
        <line x1={M.l} x2={W - M.r} y1={y(start)} y2={y(start)} className="ref" />
        <text x={W - M.r + 6} y={y(start) + 4} className="axis">start</text>
        <path d={path} className="line" />
        <circle cx={x(last.t)} cy={y(last.v)} r={4} className="dot" />
        <text x={x(last.t) + 8} y={y(last.v) - 8} className="endlabel">{money0(last.v)}</text>
        {hp && (
          <g>
            <line x1={x(hp.t)} x2={x(hp.t)} y1={M.t} y2={H - M.b} className="cross" />
            <circle cx={x(hp.t)} cy={y(hp.v)} r={5} className="dot" />
          </g>
        )}
        <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hp && (
        <div className="tip" style={{ left: Math.min(Math.max(x(hp.t) + 12, 0), W - 190), top: 8 }}>
          <div className="tip-h">{dateLabel(hp.ts)}</div>
          <div>Equity {money(hp.v)}</div>
          <div className="muted">{hover === 0 ? "starting capital" : `${hp.v - start >= 0 ? "+" : ""}${money(hp.v - start)} vs start`}</div>
        </div>
      )}
    </div>
  );
}
