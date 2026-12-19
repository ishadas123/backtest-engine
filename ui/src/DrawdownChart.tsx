import { useState } from "react";
import { dateLabel, money, money0 } from "./format";
import type { RunResult } from "./types";
import { useWidth } from "./useWidth";

const H = 150;
const M = { l: 72, r: 76, t: 10, b: 24 };

/** How far month-end equity sits below its running peak (zero = at a new high). Month ends only: a fall inside a month is not seen. */
export default function DrawdownChart({ equity }: { equity: RunResult["equity"] }) {
  const [ref, W] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number | null>(null);
  const pts = equity.filter((p) => p.ts !== null).map((p) => ({ t: Date.parse(p.ts + "T00:00:00Z"), dd: Number(p.drawdown), pc: p.drawdown_pct, ts: p.ts as string }));
  if (pts.length < 2) return null;
  const maxDd = Math.max(...pts.map((p) => p.dd));
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t;
  const top = maxDd === 0 ? 1 : maxDd * 1.1;
  const x = (t: number) => M.l + ((t - t0) / (t1 - t0 || 1)) * (W - M.l - M.r);
  const y = (d: number) => M.t + (d / top) * (H - M.t - M.b);          // 0 at the top, deeper drawdown lower
  const line = pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.dd).toFixed(1)}`).join(" ");
  const area = `${line} L${x(t1).toFixed(1)},${y(0)} L${x(t0).toFixed(1)},${y(0)} Z`;
  const ticks: number[] = [0];
  if (maxDd > 0) {
    const raw = top / 3, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((v) => v >= raw) ?? raw;
    for (let v = step; v <= top; v += step) ticks.push(v);
  }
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
      <svg width={W} height={H} role="img" aria-label="Drawdown from the running peak at each month end">
        {ticks.map((v) => (
          <g key={v}>
            <line x1={M.l} x2={W - M.r} y1={y(v)} y2={y(v)} className="grid" />
            <text x={M.l - 8} y={y(v) + 4} textAnchor="end" className="axis">{v === 0 ? "0" : `-${money0(v)}`}</text>
          </g>
        ))}
        <path d={area} className="dd-area" />
        <path d={line} className="dd-line" />
        {hp && (<g><line x1={x(hp.t)} x2={x(hp.t)} y1={M.t} y2={H - M.b} className="cross" /><circle cx={x(hp.t)} cy={y(hp.dd)} r={5} className="dd-dot" /></g>)}
        <rect x={M.l} y={M.t} width={W - M.l - M.r} height={H - M.t - M.b} fill="transparent" onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
      </svg>
      {hp && (
        <div className="tip" style={{ left: Math.min(Math.max(x(hp.t) + 12, 0), W - 190), top: 4 }}>
          <div className="tip-h">{dateLabel(hp.ts)}</div>
          <div>{hp.dd === 0 ? "At a peak" : `Below peak ${money(hp.dd)}`}</div>
          {hp.pc && hp.dd > 0 && <div className="muted">{hp.pc}% of the peak</div>}
        </div>
      )}
    </div>
  );
}
