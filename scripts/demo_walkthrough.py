"""End-to-end DEMO of how the backtest engine works, on SYNTHETIC data.

Everything here is illustrative:
  * the price data is invented (seeded random walk) and labelled MODELED, never real market data;
  * the resampler, strategy, fill and portfolio code below are small stand-ins for the real engine
    (due 1-3 Dec); the data store, run registry and contracts are the REAL project code;
  * the cost of 20.00 per order is a placeholder, NOT a real brokerage or tax rate.

Run from the project folder:
  .\\.venv\\Scripts\\python.exe scripts\\demo_walkthrough.py
Output goes to demo_output\\ (data, runs registry, run results). Safe to delete.
"""
from __future__ import annotations

import dataclasses
import json
import random
import shutil
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from bt.contracts import Bar, BarView, DataTier, Order, OrderType, PriceOrigin, RunConfig, Side  # noqa: E402
from bt.kite_pull import describe_day  # noqa: E402
from bt.registry import Registry  # noqa: E402
from bt.store import ParquetDataProvider, Store, StoreError  # noqa: E402

OUT = Path("demo_output")
D = Decimal
TICK = D("0.05")


def head(n: int, title: str) -> None:
    print(f"\n{'=' * 78}\nSTEP {n}: {title}\n{'=' * 78}")


def q05(x: float) -> Decimal:
    return (D(str(x)) / TICK).to_integral_value() * TICK


# --------------------------------------------------------------------------------------------- data
def synthetic_day(day: date, start_price: Decimal, rng: random.Random) -> list[dict]:
    rows, last = [], start_price
    for m in range(375):                                    # 09:15 .. 15:29
        o = last
        c = max(D("100"), o + q05(rng.gauss(0, 3.5)))
        hi = max(o, c) + q05(abs(rng.gauss(0, 1.5)))
        lo = min(o, c) - q05(abs(rng.gauss(0, 1.5)))
        rows.append(dict(instrument_id=1, ts=datetime(day.year, day.month, day.day, 9, 15) + timedelta(minutes=m),
                         open=o, high=hi, low=lo, close=c, volume=rng.randint(1000, 5000), oi=None,
                         origin="MODELED"))                 # MODELED = not real market data
        last = c
    return rows


# ------------------------------------------------------------------- stand-in resampler (closed bars only)
def resample(bars: list[Bar], minutes: int) -> list[Bar]:
    out, i = [], 0
    while i < len(bars):
        start = bars[i].ts
        grp = [b for b in bars[i:i + minutes] if b.ts < start + timedelta(minutes=minutes)]
        if len(grp) < minutes:                              # incomplete bucket: never shown to a strategy
            break
        out.append(Bar(instrument_id=grp[0].instrument_id, ts=start, open=grp[0].open,
                       high=max(b.high for b in grp), low=min(b.low for b in grp), close=grp[-1].close,
                       volume=sum(b.volume for b in grp), oi=None, origin=grp[0].origin))
        i += minutes
    return out


# ---------------------------------------------------------------------------------- stand-in strategy
class SmaCross:
    """Long-only: buy when the 3-bar average crosses above the 8-bar average, sell when it crosses below.
    Flat before the last 15 minutes of the day. It sees ONLY closed bars and the position it holds."""

    def __init__(self, fast: int, slow: int, qty: int):
        self.fast, self.slow, self.qty = fast, slow, qty

    def _sma(self, closes, n):
        return sum(closes[-n:]) / n

    def on_bar(self, view: BarView) -> list[Order]:
        bars = view.history[1]
        if len(bars) < self.slow + 1:
            return []
        closes = [b.close for b in bars]
        f_now, s_now = self._sma(closes, self.fast), self._sma(closes, self.slow)
        f_prev, s_prev = self._sma(closes[:-1], self.fast), self._sma(closes[:-1], self.slow)
        held = view.positions.get(1, 0)
        end_of_day = view.now.hour == 15 and view.now.minute >= 15 or view.now.hour > 15
        if held > 0 and (end_of_day or f_now < s_now):
            return [Order(0, 1, Side.SELL, held, created_bar_ts=bars[-1].ts)]
        if held == 0 and not end_of_day and f_prev <= s_prev and f_now > s_now:
            return [Order(0, 1, Side.BUY, self.qty, created_bar_ts=bars[-1].ts)]
        return []


# ------------------------------------------------------------------------------- stand-in engine loop
def run_engine(bars15: list[Bar], strategy, cfg: RunConfig) -> dict:
    slip = D(cfg.params["slippage_bps"]) / D(10000)
    fee = D(cfg.params["brokerage_per_order"])              # PLACEHOLDER cost
    cash, qty = cfg.initial_capital, 0
    pending: list[Order] = []
    orders, fills, equity, log, next_id = [], [], [], [], 1
    seen: list[Bar] = []
    for bar in bars15:
        # 1. orders created on the PREVIOUS bar fill at THIS bar's open, moved against us by slippage
        for o in pending:
            px = bar.open * (1 + slip) if o.side == Side.BUY else bar.open * (1 - slip)
            px = px.quantize(D("0.01"))
            cash += (-1 if o.side == Side.BUY else 1) * px * o.quantity - fee
            qty += o.quantity if o.side == Side.BUY else -o.quantity
            fills.append(dict(order_id=o.order_id, ts=bar.ts, side=o.side.value, quantity=o.quantity,
                              bar_open=bar.open, price=px, costs=fee))
            log.append(f"  {bar.ts:%d-%b %H:%M} FILL  {o.side.value:4} {o.quantity} @ {px}  (bar open {bar.open}, slippage {abs(px - bar.open)}, cost {fee})")
        pending = []
        # 2. the bar closes: mark the portfolio at its close
        seen.append(bar)
        equity.append(dict(ts=bar.ts + timedelta(minutes=15), equity=(cash + qty * bar.close).quantize(D("0.01")),
                           position=qty))
        # 3. the strategy now sees closed bars only, and decides
        view = BarView(now=bar.ts + timedelta(minutes=15), history={1: tuple(seen)}, positions={1: qty})
        for o in strategy.on_bar(view):
            o = dataclasses.replace(o, order_id=next_id)
            next_id += 1
            is_last_bar_of_day = (bar.ts.hour, bar.ts.minute) == (15, 15)
            orders.append(dict(order_id=o.order_id, created_bar_ts=o.created_bar_ts, side=o.side.value,
                               quantity=o.quantity, status="CANCELLED_NO_NEXT_BAR" if is_last_bar_of_day else "FILLED"))
            log.append(f"  {view.now:%d-%b %H:%M} ORDER {o.side.value:4} {o.quantity}  (decided after the {bar.ts:%H:%M} bar closed)"
                       + ("  -> no next bar today, cancelled" if is_last_bar_of_day else ""))
            if not is_last_bar_of_day:
                pending.append(o)
    return dict(orders=orders, fills=fills, equity=equity, log=log, final_position=qty)


def trades_and_metrics(fills, equity, capital: Decimal) -> tuple[list[dict], dict]:
    trades, entry = [], None
    for f in fills:
        if f["side"] == "BUY":
            entry = f
        elif entry:
            gross = (f["price"] - entry["price"]) * f["quantity"]
            costs = f["costs"] + entry["costs"]
            trades.append(dict(entry_ts=entry["ts"], exit_ts=f["ts"], quantity=f["quantity"], entry_price=entry["price"],
                               exit_price=f["price"], gross_pnl=gross, costs=costs, net_pnl=gross - costs))
            entry = None
    eq = [e["equity"] for e in equity]
    peak, mdd, mdd_pct = eq[0], D(0), D(0)
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, peak - v)
        mdd_pct = max(mdd_pct, (peak - v) / peak * 100)
    wins = sum(1 for t in trades if t["net_pnl"] > 0)
    m = dict(trades=len(trades), win_rate_pct=round(wins / len(trades) * 100, 1) if trades else 0.0,
             gross_pnl=str(sum((t["gross_pnl"] for t in trades), D(0))), total_costs=str(sum((t["costs"] for t in trades), D(0))),
             net_pnl=str(sum((t["net_pnl"] for t in trades), D(0))), final_equity=str(eq[-1]),
             return_pct=str(((eq[-1] - capital) / capital * 100).quantize(D("0.0001"))),
             max_drawdown=str(mdd.quantize(D("0.01"))), max_drawdown_pct=str(mdd_pct.quantize(D("0.0001"))))
    return trades, m


def write_results(run_dir: Path, orders, fills, equity, trades, metrics) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    P = pa.decimal128(16, 2)

    def tbl(rows, decimals=()):
        cols = {k: [r[k] for r in rows] for k in rows[0]} if rows else {}
        arrays = {k: pa.array(v, type=P) if k in decimals else pa.array(v) for k, v in cols.items()}
        return pa.table(arrays)

    pq.write_table(tbl(orders), run_dir / "orders.parquet")
    pq.write_table(tbl(fills, ("bar_open", "price", "costs")), run_dir / "fills.parquet")
    pq.write_table(tbl(equity, ("equity",)), run_dir / "equity.parquet")
    pq.write_table(tbl(trades, ("entry_price", "exit_price", "gross_pnl", "costs", "net_pnl")), run_dir / "trades.parquet")
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2))


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    store, reg = Store(OUT / "data"), Registry(OUT / "registry.sqlite")
    days = [date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25)]

    head(1, "DATA IN: store 1-minute candles (SYNTHETIC, labelled MODELED) as Parquet")
    rng, price = random.Random(42), D("24000.00")
    store.write_partition("instruments", [dict(instrument_id=1, underlying="DEMO", segment="INDEX",
                                                tradingsymbol="DEMO INDEX", lot_size=1)])
    for d in days:
        rows = synthetic_day(d, price, rng)
        price = rows[-1]["close"]
        r = store.merge_partition("candles_1m", rows, underlying="DEMO", year=d.year, month=d.month)
        rep = describe_day(d, store.conform("candles_1m", rows).to_pylist())
        print(f"  {d}: wrote {len(rows)} minute bars | missing minutes {len(rep.missing_minutes)} | OHLC violations {rep.ohlc_violations} | partition status: {r.status}")
    files = list((OUT / "data").rglob("part.parquet"))
    print(f"  Files on disk: {[str(f.relative_to(OUT / 'data')) for f in files]}")
    print(f"  Size: {sum(f.stat().st_size for f in files) / 1024:.0f} KB for {3 * 375} bars")

    head(2, "DATA RULES: the store refuses bad data instead of fixing it silently")
    for label, bad in [("price with 3 decimals", dict(close=24000.123)), ("missing volume", dict(volume=None)),
                       ("timezone-aware time", dict(ts=datetime(2026, 11, 26, 9, 15).astimezone()))]:
        row = dict(instrument_id=1, ts=datetime(2026, 11, 26, 9, 15), open="100.00", high="101.00", low="99.00",
                   close="100.50", volume=10, oi=None, origin="MODELED")
        row.update(bad)
        try:
            store.merge_partition("candles_1m", [row], underlying="DEMO", year=2026, month=11)
        except StoreError as e:
            print(f"  REFUSED ({label}): {str(e)[:95]}")

    head(3, "RUN REGISTRY: create the run from a frozen config; the run gets a run_id")
    cfg = RunConfig(strategy="demo_sma_cross", params={"fast": 3, "slow": 8, "qty": 75, "slippage_bps": 5,
                                                         "brokerage_per_order": "20.00"},
                    start=days[0], end=days[-1], data_tier=DataTier.B_1M, seed=42,
                    initial_capital=D("1000000"), allow_modeled_prices=True)
    run_id = reg.create_run(cfg)
    row = reg.get_run(run_id)
    print(f"  run_id = {run_id}   status = {row['status']}   config_hash = {row['config_hash'][:16]}...")
    print(f"  frozen config JSON: {row['config_json'][:150]}...")
    claimed = reg.claim_next("worker-1")
    print(f"  worker-1 claims the oldest QUEUED run -> run {claimed['run_id']} is now {claimed['status']}")
    snap = store.snapshot()
    reg.set_snapshot(run_id, snap.id)
    print(f"  data snapshot id (hash of the exact files this run will read) = {snap.id[:16]}...  ({len(snap.files)} files)")

    head(4, "ENGINE: read -> resample -> replay bar by bar -> fills -> portfolio")
    provider = ParquetDataProvider(store, snap)
    bars1: list[Bar] = []
    for d in days:
        bars1 += provider.bars(1, datetime.combine(d, datetime.min.time()), datetime.combine(d + timedelta(days=1), datetime.min.time()), 1)
    if not cfg.allow_modeled_prices and any(b.origin == PriceOrigin.MODELED for b in bars1):
        raise SystemExit("MODELED prices are not allowed in this run")
    print(f"  read {len(bars1)} one-minute bars through the data provider (origin = {bars1[0].origin.value}; allowed because the config says so)")
    bars15: list[Bar] = []
    for d in days:
        bars15 += resample([b for b in bars1 if b.ts.date() == d], 15)
    print(f"  resampled to {len(bars15)} fifteen-minute bars ({len(bars15) // 3} per day). First: {bars15[0].ts:%H:%M} O {bars15[0].open} H {bars15[0].high} L {bars15[0].low} C {bars15[0].close}")
    result = run_engine(bars15, SmaCross(3, 8, 75), cfg)
    print("  What happened (decisions, then fills on the NEXT bar):")
    for line in result["log"][:14]:
        print(line)
    print(f"  ... {len(result['log'])} events in total; position at the end: {result['final_position']}")

    head(5, "OUTPUT: results written per run, run marked DONE")
    trades, metrics = trades_and_metrics(result["fills"], result["equity"], cfg.initial_capital)
    write_results(OUT / "runs" / str(run_id), result["orders"], result["fills"], result["equity"], trades, metrics)
    reg.finish(run_id, "DONE")
    print(f"  files: {sorted(p.name for p in (OUT / 'runs' / str(run_id)).iterdir())}")
    for t in trades[:6]:
        print(f"  trade: in {t['entry_ts']:%d-%b %H:%M} @ {t['entry_price']}  out {t['exit_ts']:%d-%b %H:%M} @ {t['exit_price']}  gross {t['gross_pnl']}  costs {t['costs']}  NET {t['net_pnl']}")
    print("  metrics:", json.dumps(metrics))

    head(6, "WHAT THE CLIENT (UI / API) SEES: the run summary the API would return")
    api = dict(run=dict(run_id=run_id, status=reg.get_run(run_id)["status"], strategy=cfg.strategy,
                        config_hash=row["config_hash"][:16], data_snapshot=snap.id[:16]),
               data_label="MODELED (synthetic) prices, 1-minute tier, NOT market data",
               metrics=metrics, equity_points=len(result["equity"]),
               first_trades=[{k: str(v) for k, v in t.items()} for t in trades[:2]])
    print(json.dumps(api, indent=2))

    head(7, "REPRODUCIBILITY: same config + same data snapshot -> identical results")
    run2 = reg.create_run(cfg)
    reg.claim_next("worker-2")
    reg.set_snapshot(run2, store.snapshot().id)
    result2 = run_engine(bars15, SmaCross(3, 8, 75), cfg)
    _, metrics2 = trades_and_metrics(result2["fills"], result2["equity"], cfg.initial_capital)
    reg.finish(run2, "DONE")
    r1, r2 = reg.get_run(run_id), reg.get_run(run2)
    print(f"  run {run_id}: hash {r1['config_hash'][:12]} snapshot {r1['data_snapshot_id'][:12]}")
    print(f"  run {run2}: hash {r2['config_hash'][:12]} snapshot {r2['data_snapshot_id'][:12]}")
    print(f"  same config hash: {r1['config_hash'] == r2['config_hash']} | same data snapshot: {r1['data_snapshot_id'] == r2['data_snapshot_id']} | identical metrics: {metrics == metrics2}")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(2, 1, figsize=(10, 6.5), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
        idx = {b.ts: i for i, b in enumerate(bars15)}               # x = bar number, so overnight gaps do not draw a line
        xs = [i + 1 for i in range(len(bars15))]                    # a bar is plotted at its close
        for d in days:
            seg = [i for i, b in enumerate(bars15) if b.ts.date() == d]
            ax[0].plot([i + 1 for i in seg], [float(bars15[i].close) for i in seg], lw=1, color="#1f77b4")
            ax[1].plot([i + 1 for i in seg], [float(result["equity"][i]["equity"]) for i in seg], lw=1.2, color="#1f77b4")
            for a_ in ax:
                a_.axvline(seg[0] + 0.5, color="#cccccc", lw=0.8)
        for f in result["fills"]:
            x = idx[f["ts"]] + 0.5                                  # a fill happens at a bar's OPEN
            ax[0].plot(x, float(f["price"]), "^" if f["side"] == "BUY" else "v",
                       color="green" if f["side"] == "BUY" else "red", ms=8)
        ax[0].set_title("Synthetic 15-minute price, with fills (green up = buy, red down = sell)")
        ax[1].set_title("Equity curve (what the UI shows), starting capital 1,000,000")
        ax[1].set_xticks([idx[datetime.combine(d, datetime.min.time().replace(hour=9, minute=15))] + 1 for d in days])
        ax[1].set_xticklabels([f"{d:%d %b}" for d in days])
        fig.tight_layout()
        fig.savefig(OUT / "demo_chart.png", dpi=110)
        print("\n  chart saved to demo_output\\demo_chart.png")
    except ImportError:
        print("\n  (matplotlib not installed; chart skipped. Optional: pip install matplotlib)")


if __name__ == "__main__":
    main()
