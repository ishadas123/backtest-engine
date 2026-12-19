"""Look at what is stored. READ-ONLY: changes nothing.

  .\\.venv\\Scripts\\python.exe scripts\\show_data.py                      (overview of every dataset)
  .\\.venv\\Scripts\\python.exe scripts\\show_data.py --prices --date 2026-11-27 --csv prices_27nov.csv
  .\\.venv\\Scripts\\python.exe scripts\\show_data.py --prices --start 2026-11-23 --end 2026-11-28 --expiry 2026-12-30 --csv p.csv

--prices shows end-of-day prices joined to the instrument master (symbol, expiry, strike, CE/PE, lot size) and writes
EVERY matching row to --csv (open it in Excel). The screen shows the first --rows rows only.
Note: 'volume' is shown exactly as stored. Its unit for the new file format is still being verified.
"""
import argparse
import csv
import os
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.store import Store  # noqa: E402


def overview(store: Store) -> None:
    import bt.schemas as S
    print(f"Data folder: {store.root}\n")
    for name in ("instruments", "eod_prices", "candles_1m", "trading_calendar"):
        try:
            t = store.read(name)
        except Exception as e:  # dataset may not exist yet
            print(f"{name:18} -> not available ({str(e)[:60]})")
            continue
        extra = ""
        for col in ("trade_date", "ts", "date"):
            if col in t.schema.names and t.num_rows:
                vals = t.column(col).to_pylist()
                extra = f"  {min(vals)} .. {max(vals)}"
                break
        print(f"{name:18} rows {t.num_rows:>9}{extra}")


def prices(store: Store, a) -> int:
    if a.date:
        start = date.fromisoformat(a.date)
        end = start + timedelta(days=1)
    else:
        start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    px = store.read("eod_prices", start=start, end=end).to_pylist()
    ins = {r["instrument_id"]: r for r in store.read("instruments").to_pylist()}
    rows = []
    for r in px:
        i = ins.get(r["instrument_id"])
        if i is None:
            continue
        if a.underlying and i["underlying"] != a.underlying.upper():
            continue
        if a.expiry and str(i["expiry"]) != a.expiry:
            continue
        if a.type and i["option_type"] != a.type.upper():
            continue
        rows.append({
            "trade_date": r["trade_date"], "symbol": i["tradingsymbol"], "underlying": i["underlying"],
            "segment": i["segment"], "expiry": i["expiry"], "strike": i["strike"], "type": i["option_type"],
            "lot_size": i["lot_size"], "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"],
            "settle": r["settle"], "volume_as_stored": r["volume"], "oi": r["oi"], "origin": r["origin"],
        })
    rows.sort(key=lambda x: (x["trade_date"], str(x["expiry"]), x["segment"], x["strike"] or 0, x["type"] or ""))
    print(f"{len(rows)} rows match ({start} to {end - timedelta(days=1) if a.date else end}, end exclusive for ranges).")
    if not rows:
        print("Nothing stored for that filter.")
        return 0
    cols = list(rows[0])
    print("\n" + " | ".join(cols))
    for r in rows[: a.rows]:
        print(" | ".join(str(r[c]) for c in cols))
    if len(rows) > a.rows:
        print(f"... {len(rows) - a.rows} more rows (all of them are in the CSV)")
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        print(f"\nWrote {len(rows)} rows to {a.csv}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prices", action="store_true")
    ap.add_argument("--date")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--underlying")
    ap.add_argument("--expiry", help="YYYY-MM-DD")
    ap.add_argument("--type", help="CE or PE")
    ap.add_argument("--rows", type=int, default=30)
    ap.add_argument("--csv")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    if not a.prices:
        overview(store)
        return 0
    if not (a.date or (a.start and a.end)):
        print("Give --date YYYY-MM-DD, or --start and --end.")
        return 2
    return prices(store, a)


if __name__ == "__main__":
    raise SystemExit(main())
