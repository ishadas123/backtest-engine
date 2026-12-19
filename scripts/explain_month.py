"""Hand-check report for ONE month of the Iron Fly: the choice, every daily price of the four legs, every order and fill.

  .\\.venv\\Scripts\\python.exe scripts\\explain_month.py --expiry 2025-03-27 --wing 200 --days-before 7 --stop-pct 30 --lots 1

Read-only. Compare the daily open/high/low/close and the fills with the exchange file or your own charts, and redo the PnL
by hand: for each leg, units x (exit - entry) for a bought leg, units x (entry - exit) for a sold leg; units = lots x lot size.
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
from bt.iron_fly import IronFlyParams, plan_month, run_month  # noqa: E402
from bt.spot import load_spot_csv  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--expiry", required=True, help="YYYY-MM-DD, the monthly expiry date")
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--short-offset", type=Decimal, default=Decimal(0),
                    help="0 = Iron Fly (default). Above 0 = Iron Condor: sold strikes this many points either side of ATM")
    ap.add_argument("--wing", type=Decimal, required=True)
    ap.add_argument("--days-before", type=int, required=True)
    ap.add_argument("--stop-pct", type=Decimal, default=None)
    ap.add_argument("--stop-mode", choices=("wing_stays", "exit_all"), default="wing_stays",
                    help="wing_stays: only the stopped leg is bought back (default); exit_all: close every remaining leg at the next open")
    ap.add_argument("--brokerage", type=Decimal, default=Decimal("20"))
    ap.add_argument("--spot", default="reference/spot_NIFTY.csv")
    ap.add_argument("--rates", default="reference/cost_rates.csv")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    exp = date.fromisoformat(a.expiry)
    params = IronFlyParams(a.lots, a.wing, a.days_before, a.stop_pct, a.stop_mode, a.short_offset)
    plan = plan_month(store, cal, load_spot_csv(a.spot), a.underlying, exp, params)
    print(f"expiry {exp}; decision day {plan.decision_day}; entry day {plan.entry_day}; exit decided {plan.exit_decision_day}; spot at decision {plan.spot}")
    if not plan.ok:
        print("NOT TRADABLE:", plan.skip_reason)
        return 0
    s = plan.selection
    legs = [("SELL call", s.sell_call), ("SELL put", s.sell_put), ("BUY call wing", s.buy_call), ("BUY put wing", s.buy_put)]
    print(f"ATM {s.atm}\\n")
    print("LEGS: role | instrument_id | strike | type | lot size")
    for role, c in legs:
        print(f"  {role:14} {c.instrument_id:>7} {c.strike:>9} {c.option_type} lot {c.lot_size}")
    print("\\nDAILY PRICES (stored end-of-day rows): date | open | high | low | close")
    for role, c in legs:
        print(f"  {role} (id {c.instrument_id}, strike {c.strike} {c.option_type})")
        rows = store.read("eod_prices", instrument_ids=[c.instrument_id], start=plan.decision_day, end=exp + timedelta(days=1),
                          underlying=a.underlying.upper()).to_pylist()
        for r in rows:
            print(f"    {r['trade_date']}  {r['open']:>9} {r['high']:>9} {r['low']:>9} {r['close']:>9}")
    res = run_month(store, cal, plan, params, DatedCostModel.from_csv(a.rates, brokerage_per_order=a.brokerage), Decimal("1000000"))
    print(f"\\nRESULT: {res.status} {res.reason}")
    name = {c.instrument_id: role for role, c in legs}
    if res.orders:
        print("\\nORDERS: id | leg | side | type | stop price | created | status | fill price")
        for o in res.orders:
            x = o.order
            print(f"  {x.order_id:>3} {name.get(x.instrument_id, x.instrument_id):14} {x.side.value:4} {x.order_type.value:6} {str(x.stop_price or ''):>8} "
                  f"{x.created_bar_ts} {o.status} {o.fill_price if o.fill_price is not None else ''}")
    if res.fills:
        print("\\nFILLS: time | leg | side | lots | price | costs")
        for f in res.fills:
            print(f"  {f.ts}  {name.get(f.instrument_id, f.instrument_id):14} {f.side.value:4} {f.quantity} {f.price:>9} {f.costs}")
    if res.trades:
        print("\\nTRADES: leg | direction | entry | exit | gross | costs | net")
        for t in res.trades:
            print(f"  {name.get(t.instrument_id, t.instrument_id):14} {t.direction:5} {t.entry_price:>9} {t.exit_price:>9} {t.gross_pnl:>11} {t.costs:>9} {t.net_pnl:>11}")
        print(f"\\nMONTH: gross {sum(t.gross_pnl for t in res.trades)}  costs {res.costs}  net {res.net_pnl}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
