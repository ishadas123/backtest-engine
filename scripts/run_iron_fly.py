"""Run the Monthly Iron Fly (base) over stored end-of-day data, month by month. Reads the data folder; writes CSVs only.

  .\\.venv\\Scripts\\python.exe scripts\\run_iron_fly.py --first-month 2024-08 --last-month 2026-11 --lots 1 --wing 200 --days-before 7

Needs: calendar, instrument master, eod_prices (scripts\\load_eod_prices.py) and the spot table (scripts\\extract_spot.py).
Every month ends as TRADED, SKIPPED (could not be priced at selection) or FAILED (ran but not cleanly, for example a leg with
no price on entry or expiry day). Only TRADED months count in the statistics; SKIPPED and FAILED months are listed with reasons.
LABELS that go with every result: end-of-day data (daily-bar based: stops are checked on the day's high, nothing intraday),
brokerage per order is an ASSUMPTION (--brokerage), volume is not used, no target exit, no adjustments.
"""
import argparse
import csv
import os
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import TradingCalendar  # noqa: E402
from bt.costs import DatedCostModel  # noqa: E402
from bt.iron_fly import IronFlyParams, MonthPlan  # noqa: E402
from bt.iron_fly_batch import excluded_expiries, run_range, summarise  # noqa: E402
from bt.spot import load_spot_csv  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-month", required=True, help="YYYY-MM, by expiry month")
    ap.add_argument("--last-month", required=True)
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--short-offset", type=Decimal, default=Decimal(0),
                    help="0 = Iron Fly (default). Above 0 = Iron Condor: sold strikes this many points either side of ATM")
    ap.add_argument("--wing", type=Decimal, required=True, help="wing distance in index points")
    ap.add_argument("--days-before", type=int, required=True, help="entry this many trading days before expiry")
    ap.add_argument("--stop-pct", type=Decimal, default=None, help="stop as percent of each sold leg's entry premium; omit for no stop")
    ap.add_argument("--stop-mode", choices=("wing_stays", "exit_all"), default="wing_stays",
                    help="wing_stays: only the stopped leg is bought back (default); exit_all: close every remaining leg at the next open")
    ap.add_argument("--brokerage", type=Decimal, default=Decimal("20"), help="flat brokerage per order (ASSUMPTION)")
    ap.add_argument("--capital", type=Decimal, default=Decimal("1000000"))
    ap.add_argument("--spot", default="reference/spot_NIFTY.csv")
    ap.add_argument("--rates", default="reference/cost_rates.csv")
    ap.add_argument("--problems", default="instrument_problems.csv", help="contracts left out of the master (by build_instruments.py)")
    ap.add_argument("--out-dir", default="runs")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    spots = load_spot_csv(a.spot)
    params = IronFlyParams(a.lots, a.wing, a.days_before, a.stop_pct, a.stop_mode, a.short_offset)
    cost = DatedCostModel.from_csv(a.rates, brokerage_per_order=a.brokerage)
    rows = run_range(store, cal, spots, a.underlying, a.first_month, a.last_month, params, cost, a.capital,
                     excluded_expiries(a.problems))
    results = [(r.label, r.result, r.status, r.reason) for r in rows]
    out = Path(a.out_dir)
    condor = a.short_offset > 0
    stem = "iron_condor" if condor else "iron_fly"
    name = "Iron Condor" if condor else "Iron Fly"
    shape = f"sold strikes {a.short_offset} points either side of ATM, " if condor else ""
    out.mkdir(parents=True, exist_ok=True)
    traded = [r for _, r, s, _ in results if s == "TRADED"]
    with open(out / f"{stem}_months.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["month", "expiry", "status", "reason", "spot_at_decision", "atm", "net_pnl", "costs"])
        for mon, r, s, why in results:
            p: MonthPlan | None = r.plan if r else None
            w.writerow([mon, r.expiry if r else "", s, why, p.spot if p else "", p.selection.atm if p and p.selection else "",
                        r.net_pnl if r else "", r.costs if r else ""])
    with open(out / f"{stem}_trades.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["expiry", "instrument_id", "direction", "entry_ts", "exit_ts", "lots", "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl"])
        for r in traded:
            for t in r.trades:
                w.writerow([r.expiry, t.instrument_id, t.direction, t.entry_ts, t.exit_ts, t.lots, t.entry_price, t.exit_price, t.gross_pnl, t.costs, t.net_pnl])
    cnt = {s: sum(1 for x in results if x[2] == s) for s in ("TRADED", "SKIPPED", "FAILED")}
    print(f"{name} {a.first_month} to {a.last_month}: {shape}wing {a.wing} points, entry {a.days_before} trading days before expiry, "
          f"{a.lots} lot(s), stop {'none' if a.stop_pct is None else str(a.stop_pct) + '% of sold-leg premium, mode ' + a.stop_mode}")
    print("DATA: end-of-day prices (daily-bar based, no intraday test). COSTS: dated rates; brokerage "
          f"{a.brokerage} per order is an ASSUMPTION. Volume not used. No target, no adjustments.")
    print(f"months: {len(results)}  traded: {cnt['TRADED']}  skipped: {cnt['SKIPPED']}  failed: {cnt['FAILED']}")
    for mon, r, s, why in results:
        if s != "TRADED":
            print(f"  {s:7} {mon}: {why}")
    if traded:
        sm = summarise(rows, a.capital, a.stop_mode, a.stop_pct)["metrics"]
        print(f"months with profit: {sm['months_profitable']} of {sm['months_traded']}; net PnL {sm['net_pnl']}; costs {sm['total_costs']}; "
              f"max drawdown (month ends, from starting capital) {sm['max_drawdown']}")
        print(f"best month {sm['best_month']}; worst month {sm['worst_month']}")
    print(f"Wrote {out / (stem + '_months.csv')} and {out / (stem + '_trades.csv')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
