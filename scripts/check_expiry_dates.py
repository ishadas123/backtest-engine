"""Read-only: option and futures expiries in the master that are NOT trading days in the calendar, with where their prices really end.

  .\\.venv\\Scripts\\python.exe scripts\\check_expiry_dates.py

A holiday moves an exchange expiry to the previous trading day, but the master stores the SCHEDULED date (XPRYDT). For every expiry date that
is not a trading day this prints how many contracts carry it, the last date any of them has a traded price, and the previous trading day.
If the last traded date equals the previous trading day, the contracts really expired then and the master's date is only a label.
Nothing is changed. Writes runs\\expiry_date_check.csv.
"""
import argparse
import csv
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import CalendarError, TradingCalendar  # noqa: E402
from bt.store import Store  # noqa: E402


def check(store: Store, cal: TradingCalendar, underlying: str) -> list[dict]:
    ins = [r for r in store.read("instruments").to_pylist() if r["underlying"] == underlying and r["expiry"] is not None]
    groups: dict[tuple[date, str], list[int]] = defaultdict(list)
    for r in ins:
        groups[(r["expiry"], r["segment"])].append(r["instrument_id"])
    ids = sorted({i for v in groups.values() for i in v})
    last: dict[int, date] = {}
    for r in store.read("eod_prices", instrument_ids=ids, columns=["instrument_id", "trade_date", "open"]).to_pylist():
        if r["open"] > 0 and r["trade_date"] > last.get(r["instrument_id"], date.min):
            last[r["instrument_id"]] = r["trade_date"]
    out = []
    for (exp, seg), members in sorted(groups.items()):
        try:
            is_td = cal.is_trading_day(exp)
        except CalendarError:
            continue                                    # beyond the calendar: cannot say
        if is_td:
            continue
        prev = exp - timedelta(days=1)
        while not cal.is_trading_day(prev):
            prev -= timedelta(days=1)
        lasts = [last[i] for i in members if i in last]
        out.append({"expiry_in_master": exp, "segment": seg, "contracts": len(members), "contracts_with_prices": len(lasts),
                    "last_traded_date": max(lasts) if lasts else "", "previous_trading_day": prev,
                    "last_traded_is_previous_trading_day": bool(lasts) and max(lasts) == prev})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--out-dir", default="runs")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    rows = check(store, cal, a.underlying)
    if not rows:
        print("Every expiry date in the master is a trading day.")
    for r in rows:
        print(f"{r['expiry_in_master']} {r['segment']}: {r['contracts']} contracts, {r['contracts_with_prices']} with prices; last traded price on "
              f"{r['last_traded_date']}; previous trading day {r['previous_trading_day']}; "
              f"{'last traded = previous trading day (really expired then)' if r['last_traded_is_previous_trading_day'] else 'DOES NOT MATCH the previous trading day'}")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if rows:
        with open(out / "expiry_date_check.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {out / 'expiry_date_check.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
