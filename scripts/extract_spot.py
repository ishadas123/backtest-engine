"""Write the daily spot table from the cached NSE new-format files (from 8 Jul 2024). Reads files only.

  .\\.venv\\Scripts\\python.exe scripts\\extract_spot.py --start 2024-07-08 --end 2026-11-27 --out reference\\spot_NIFTY.csv

A day is written only if every NIFTY option row carries the same UndrlygPric. Ambiguous or old-format days are listed, not
written. CHECK ONE DAY against the index close you can see elsewhere (for example 27 Nov 2026 closed at 25607.20 on
TradingView) before relying on this table.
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
from bt.eod_audit import url_for  # noqa: E402
from bt.instruments import ParseError  # noqa: E402
from bt.spot import HEADER, extract_udiff_spot  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--cache-dir", default="bhavcopy_cache")
    ap.add_argument("--out", default="reference/spot_NIFTY.csv")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    rows, bad, missing = [], [], []
    for d in cal.trading_days(date.fromisoformat(a.start), date.fromisoformat(a.end)):
        p = Path(a.cache_dir) / url_for(d).rsplit("/", 1)[-1]
        if not p.exists():
            missing.append(d)
            continue
        try:
            v, why = extract_udiff_spot(p.read_bytes(), d, a.underlying)
        except ParseError as e:
            v, why = None, str(e)
        if v is None:
            bad.append((d, why))
        else:
            rows.append((d.isoformat(), str(v), "UDIFF UndrlygPric"))
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f"days written: {len(rows)}; days not written: {len(bad)}; days with no cached file: {len(missing)}")
    for d, why in bad[:10]:
        print("  not written", d, why)
    if len(bad) > 10:
        print(f"  ... {len(bad) - 10} more")
    for r in rows[-3:]:
        print("  last rows:", r[0], r[1])
    print(f"Wrote {a.out}. Compare one date with the real index close before use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
