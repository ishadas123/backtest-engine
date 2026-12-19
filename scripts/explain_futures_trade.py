"""Hand-check report for ONE futures trade of the futures strategy: the contract, every stored daily price around the trade, the spot closes and
moving average on the decision days, the fills with costs, and the P&L rebuilt from the prices. Read-only; reruns the strategy (seconds).

  .\\.venv\\Scripts\\python.exe scripts\\explain_futures_trade.py --first-day 2024-08-12 --last-day 2026-11-19 --sma-days 20 --trade 1
  (omit --trade to list all trades; use --trade largest-win or largest-loss)
"""
import argparse
import os
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import TradingCalendar  # noqa: E402
from bt.costs import DatedCostModel  # noqa: E402
from bt.futures_trend import FuturesTrendParams, previous_trading_day, run_futures_trend, signal_long  # noqa: E402
from bt.spot import load_spot_csv  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-day", required=True)
    ap.add_argument("--last-day", required=True)
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--sma-days", type=int, default=20)
    ap.add_argument("--brokerage", type=Decimal, default=Decimal("20"))
    ap.add_argument("--trade", default=None, help="trade number (1 = first), largest-win or largest-loss; omit to list")
    ap.add_argument("--spot", default="reference/spot_NIFTY.csv")
    ap.add_argument("--rates", default="reference/cost_rates.csv")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    spots = load_spot_csv(a.spot)
    cost = DatedCostModel.from_csv(a.rates, brokerage_per_order=a.brokerage)
    r = run_futures_trend(store, cal, spots, a.underlying, date.fromisoformat(a.first_day), date.fromisoformat(a.last_day),
                          FuturesTrendParams(a.lots, a.sma_days), cost, Decimal("1000000"))
    if r.status != "DONE":
        print(f"RUN FAILED: {r.reason}")
        return 2
    ins = {x["instrument_id"]: x for x in store.read("instruments").to_pylist()}
    if a.trade is None:
        print("# | contract expiry | entry | exit | entry price | exit price | net PnL")
        for n, t in enumerate(r.trades, 1):
            print(f"{n:>2} | {ins[t.instrument_id]['expiry']} | {t.entry_ts.date()} | {t.exit_ts.date()} | {t.entry_price} | {t.exit_price} | {t.net_pnl}")
        return 0
    if a.trade == "largest-win":
        t = max(r.trades, key=lambda x: x.net_pnl)
    elif a.trade == "largest-loss":
        t = min(r.trades, key=lambda x: x.net_pnl)
    else:
        t = r.trades[int(a.trade) - 1]
    row = ins[t.instrument_id]
    lot = row["lot_size"]
    e_day, x_day = t.entry_ts.date(), t.exit_ts.date()
    print(f"TRADE: {t.direction} {t.lots} lot(s) of NIFTY future expiring {row['expiry']} (instrument {t.instrument_id}), lot size {lot}")
    print(f"entry {t.entry_ts} at {t.entry_price}; exit {t.exit_ts} at {t.exit_price}")
    print("\\nDAILY PRICES of this contract (stored rows): date | open | high | low | close")
    lo, hi = e_day - timedelta(days=5), x_day + timedelta(days=3)
    for p in store.read("eod_prices", instrument_ids=[t.instrument_id]).to_pylist():
        if lo <= p["trade_date"] <= hi:
            mark = "  <- entry open" if p["trade_date"] == e_day else ("  <- exit open" if p["trade_date"] == x_day else "")
            print(f"  {p['trade_date']} {p['open']:>10} {p['high']:>10} {p['low']:>10} {p['close']:>10}{mark}")
    print("\\nDECISION DAYS (the signal is read at the close and the order fills at the next open):")
    for label, fill_day in (("entry", e_day), ("exit", x_day)):
        d = previous_trading_day(cal, fill_day)
        ok, note = signal_long(spots, d, a.sma_days)
        print(f"  {label}: decided {d} close; long signal {ok}; {note}")
    print("\\nFILLS: time | side | lots | price | costs")
    own = [f for f in r.fills if f.instrument_id == t.instrument_id and e_day <= f.ts.date() <= x_day]
    for f in own:
        print(f"  {f.ts}  {f.side.value:4} {f.quantity} {f.price:>10} {f.costs}")
    gross = (t.exit_price - t.entry_price) * lot * t.lots * (1 if t.direction == "LONG" else -1)
    print(f"\\nREBUILT: ({t.exit_price} - {t.entry_price}) x {lot} x {t.lots} = {gross}   engine gross {t.gross_pnl}")
    print(f"TRADE: gross {t.gross_pnl}  costs {t.costs}  net {t.net_pnl}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
