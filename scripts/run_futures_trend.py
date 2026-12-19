"""Run the NIFTY futures long-or-flat sample strategy over stored end-of-day data. Reads the data folder; writes CSVs only.

  .\\.venv\\Scripts\\python.exe scripts\\run_futures_trend.py --first-day 2024-08-12 --last-day 2026-11-26 --lots 1 --sma-days 20

Rule (see src\\bt\\futures_trend.py): long 1 lot of the front monthly future while the spot close is above its simple average of the last
--sma-days closes, otherwise flat; rolls the day before expiry; orders decided at the close fill at the next open. Daily-bar based.
Margin and funding are NOT modelled. Brokerage per order is an ASSUMPTION. Needs: calendar, instrument master, eod_prices, spot table.
"""
import argparse
import csv
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.analytics import equity_stats, trade_stats  # noqa: E402
from bt.calendar import TradingCalendar  # noqa: E402
from bt.costs import DatedCostModel  # noqa: E402
from bt.futures_trend import FuturesTrendParams, run_futures_trend  # noqa: E402
from bt.spot import load_spot_csv  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-day", required=True, help="first decision day, YYYY-MM-DD")
    ap.add_argument("--last-day", required=True, help="last decision day; the final exit fills at the next trading day's open")
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--sma-days", type=int, default=20)
    ap.add_argument("--brokerage", type=Decimal, default=Decimal("20"), help="flat brokerage per order (ASSUMPTION)")
    ap.add_argument("--capital", type=Decimal, default=Decimal("1000000"))
    ap.add_argument("--spot", default="reference/spot_NIFTY.csv")
    ap.add_argument("--rates", default="reference/cost_rates.csv")
    ap.add_argument("--out-dir", default="runs")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    spots = load_spot_csv(a.spot)
    cost = DatedCostModel.from_csv(a.rates, brokerage_per_order=a.brokerage)
    r = run_futures_trend(store, cal, spots, a.underlying, date.fromisoformat(a.first_day), date.fromisoformat(a.last_day),
                          FuturesTrendParams(a.lots, a.sma_days), cost, a.capital)
    print(f"Futures trend {a.first_day} to {a.last_day}: {a.underlying} front monthly future, long {a.lots} lot(s) when spot is above its "
          f"{a.sma_days}-day average, else flat. DATA: end-of-day prices (daily-bar based). COSTS: dated rates; brokerage {a.brokerage} per order "
          "is an ASSUMPTION. Margin and funding are NOT modelled.")
    for e, last, why in r.excluded:
        print(f"CONTRACT EXCLUDED: expiry {e} ({why}); it never traded to expiry, so it is not used.")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "futures_trend_days.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["day", "long_signal", "note", "wanted_expiry", "held_expiries"])
        for x in r.log:
            w.writerow([x.day, x.long_signal, x.note, x.wanted_expiry or "", " ".join(str(e) for e in x.held_expiries)])
    if r.status != "DONE":
        print(f"RUN FAILED: {r.reason}\nNo results are reported for a failed run. Daily decisions are in {out / 'futures_trend_days.csv'}")
        return 2
    with open(out / "futures_trend_trades.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["instrument_id", "direction", "entry_ts", "exit_ts", "lots", "entry_price", "exit_price", "gross_pnl", "costs", "net_pnl"])
        for t in r.trades:
            w.writerow([t.instrument_id, t.direction, t.entry_ts, t.exit_ts, t.lots, t.entry_price, t.exit_price, t.gross_pnl, t.costs, t.net_pnl])
    ts = trade_stats(r.trades)
    es = equity_stats(list(r.equity_curve))
    long_days = sum(1 for x in r.log if x.long_signal)
    print(f"decision days: {len(r.log)}; long signal on {long_days}; trades (one per contract held): {ts.trades}; wins {ts.wins}, losses {ts.losses}")
    print(f"net PnL {ts.net_pnl}; costs {ts.total_costs}; profit factor {ts.profit_factor}; win rate {ts.win_rate_pct}%")
    print(f"equity {es.start_equity} -> {es.end_equity} ({es.total_return_pct}%); max drawdown {es.max_drawdown} "
          f"({es.max_drawdown_pct}%) from {es.peak_ts} to {es.trough_ts}; curve points {es.points}")
    print(f"largest win {ts.largest_win}; largest loss {ts.largest_loss}")
    print(f"Wrote {out / 'futures_trend_trades.csv'} and {out / 'futures_trend_days.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
