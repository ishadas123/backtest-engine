"""Load end-of-day prices (NSE F&O files, both formats) into the Parquet store. Writes only to the data folder.

  .\\.venv\\Scripts\\python.exe scripts\\load_eod_prices.py --start 2026-09-01 --end 2026-11-27

Needs: the trading calendar and the instrument master (scripts\\build_instruments.py, which also downloads the files into
--cache-dir; this script reads only that cache and downloads nothing). A day with no cached file is listed, never invented.
Contracts that did not trade are counted and not stored. Rows with inconsistent prices are rejected and listed in
--rejects-out; they are never repaired. Contracts missing from the instrument master are counted and left out.
If a file cannot be parsed, NOTHING is written (a parse error usually means a format change I must see).
Re-running is safe: identical rows change nothing; a different value for a stored row is refused.
"""
import argparse
import csv
import os
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import TradingCalendar  # noqa: E402
from bt.eod_audit import url_for  # noqa: E402
from bt.eod_loader import build_eod_rows, parse_eod_prices  # noqa: E402
from bt.instruments import ParseError  # noqa: E402
from bt.store import Store, StoreError  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--underlying", action="append", default=None)
    ap.add_argument("--cache-dir", default="bhavcopy_cache")
    ap.add_argument("--rejects-out", default="eod_rejects.csv")
    a = ap.parse_args()
    load_dotenv()
    underlyings = [u.upper() for u in (a.underlying or ["NIFTY"])]
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    if not (cal.covers(start) and cal.covers(end)):
        print(f"The calendar covers {cal.first} to {cal.last}; choose dates inside it (or rebuild the calendar).")
        return 2
    instruments = store.read("instruments").to_pylist()
    if not instruments:
        print("The instrument master is empty. Run scripts\\build_instruments.py first.")
        return 2
    underlying_of = {r["instrument_id"]: r["underlying"] for r in instruments}
    cache = Path(a.cache_dir)
    batches: dict[tuple, list[dict]] = defaultdict(list)
    missing, errors, fmts, rejects = [], [], Counter(), []
    no_trade = not_in_master = bad_mult = days = 0
    for d in cal.trading_days(start, end):
        path = cache / url_for(d).rsplit("/", 1)[-1]
        if not path.exists():
            missing.append(d)
            continue
        try:
            parsed = parse_eod_prices(path.read_bytes(), d, underlyings)
        except ParseError as e:
            errors.append((d, str(e)))
            continue
        built = build_eod_rows(parsed, instruments)
        fmts[parsed.fmt] += 1
        no_trade += parsed.no_trade
        not_in_master += built.not_in_master
        bad_mult += built.volume_not_lot_multiple
        rejects += [(d, k, why) for k, why in parsed.rejects]
        for r in built.rows:
            batches[(underlying_of[r["instrument_id"]], d.year)].append(r)
        days += 1
    print(f"days parsed: {days} {dict(fmts)}; days with no cached file: {len(missing)}; days with errors: {len(errors)}")
    for d, e in errors[:20]:
        print("  ERROR", d, e)
    if errors:
        print("Nothing was written. Fix or remove the files above and re-run.")
        return 1
    stored = Counter()
    try:
        for (u, y), rows in sorted(batches.items()):
            res = store.merge_partition("eod_prices", rows, underlying=u, year=y)
            stored[res.status] += 1
            print(f"  {u} {y}: {len(rows)} rows from this run -> partition {res.status}")
    except StoreError as e:
        print("Refused:", e)
        return 1
    total = sum(len(r) for r in batches.values())
    print(f"rows in this run: {total}; no-trade contracts not stored: {no_trade}; rejected rows: {len(rejects)}; "
          f"contracts not in the master: {not_in_master}")
    if bad_mult:
        print(f"WARNING: {bad_mult} new-format rows have a volume that is not a multiple of the lot size. "
              "Either the volume column is not in units, or the lot size is wrong. Do not rely on volume until checked.")
    if rejects:
        with open(a.rejects_out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["date", "contract", "reason"])
            w.writerows(rejects)
        print(f"Rejected rows were NOT stored; listed in {a.rejects_out}")
    if missing:
        print("Days with no cached file:", [str(x) for x in missing][:20])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
