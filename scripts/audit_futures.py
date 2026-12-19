"""What NIFTY futures data is stored? READ-ONLY (writes one CSV).

  .\\.venv\\Scripts\\python.exe scripts\\audit_futures.py

Prints, per futures expiry in the instrument master: lot size, first and last price date, price rows, and rows where the contract
actually traded (open above zero; untraded days carry a zero open and a carried-forward close). Then, for every trading day, whether the
FRONT contract (the rule the futures strategy uses) has a traded price that day. Lists gaps between expiries larger than 45 days
(a month missing from the master, for example a contract left out because its lot size changed). Writes runs\\futures_audit.csv.
"""
import argparse
import csv
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import TradingCalendar  # noqa: E402
from bt.futures_trend import MAX_FRONT_DAYS, front_contract, usable_contracts  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--out-dir", default="runs")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    ins = [r for r in store.read("instruments").to_pylist()
           if r["underlying"] == a.underlying and r["segment"] == "FUT" and r["expiry"] is not None]
    if not ins:
        print(f"No {a.underlying} futures in the instrument master.")
        return 1
    ids = {r["instrument_id"]: r for r in ins}
    px = [r for r in store.read("eod_prices", instrument_ids=sorted(ids)).to_pylist()]
    by_id: dict[int, list] = {}
    for r in px:
        by_id.setdefault(r["instrument_id"], []).append(r)
    rows = []
    for r in sorted(ins, key=lambda x: x["expiry"]):
        p = by_id.get(r["instrument_id"], [])
        traded = [x for x in p if x["open"] > 0]
        rows.append({"expiry": r["expiry"], "instrument_id": r["instrument_id"], "lot_size": r["lot_size"],
                     "first_date": min((x["trade_date"] for x in p), default=""), "last_date": max((x["trade_date"] for x in p), default=""),
                     "price_rows": len(p), "traded_rows": len(traded)})
    print(f"{a.underlying} futures in the master: {len(rows)}")
    print("expiry      lot  first_date  last_date   price_rows  traded_rows")
    for x in rows:
        print(f"{x['expiry']}  {x['lot_size']:>3}  {x['first_date']}  {x['last_date']}  {x['price_rows']:>10}  {x['traded_rows']:>11}")
    last_traded = {}
    for x in px:
        if x["open"] > 0 and (x["instrument_id"] not in last_traded or x["trade_date"] > last_traded[x["instrument_id"]]):
            last_traded[x["instrument_id"]] = x["trade_date"]
    id_by_exp = {r["expiry"]: r["instrument_id"] for r in ins}
    usable, dropped = usable_contracts(id_by_exp, last_traded, cal, max(last_traded.values()) if last_traded else date.min)
    print("\nContracts that stopped trading before expiry (the strategy does not use them): " + ("none" if not dropped else ""))
    for e, last, why in dropped:
        print(f"  {e}: {why}")
    exps = sorted(usable)
    gaps = [(e1, e2, (e2 - e1).days) for e1, e2 in zip(exps, exps[1:]) if (e2 - e1).days > MAX_FRONT_DAYS]
    print(f"\nGaps between consecutive expiries above {MAX_FRONT_DAYS} days (a month is missing): {gaps if gaps else 'none'}")
    traded_on = {(x["instrument_id"], x["trade_date"]) for x in px if x["open"] > 0}
    id_of = {r["expiry"]: r["instrument_id"] for r in ins}
    first = min(x["trade_date"] for x in px) if px else None
    last = max(x["trade_date"] for x in px) if px else None
    no_front, no_price = [], []
    if first:
        for d in cal.trading_days(first, last):
            e, why = front_contract(exps, d, cal)
            if e is None:
                no_front.append((d, why))
            elif (id_of[e], d) not in traded_on:
                no_price.append((d, e))
    span = f"{first} to {last}" if first else "none"
    print(f"\nTrading days with price data, {span}: front contract missing on {len(no_front)} day(s); "
          f"front contract present but not traded on {len(no_price)} day(s)")
    for d, why in no_front[:10]:
        print(f"  no front contract {d}: {why}")
    for d, e in no_price[:10]:
        print(f"  front {e} has no traded price on {d}")
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "futures_audit.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nWrote {out / 'futures_audit.csv'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
