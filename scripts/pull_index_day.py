"""One-day Kite index pull. Read-only. Usage (from the project folder):

  .\\.venv\\Scripts\\python.exe scripts\\pull_index_day.py --date 2026-11-26 --index "NIFTY 50"

Needs .env with KITE_API_KEY and KITE_ACCESS_TOKEN (today's token, entered by you) and BT_DATA_ROOT.
"""
import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.kite_pull import pull_index_day  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="trading day, YYYY-MM-DD (a past day)")
    ap.add_argument("--index", default="NIFTY 50")
    args = ap.parse_args()
    load_dotenv()
    key, token = os.getenv("KITE_API_KEY"), os.getenv("KITE_ACCESS_TOKEN")
    root = os.getenv("BT_DATA_ROOT", "data")
    if not key or not token:
        print("Set KITE_API_KEY and KITE_ACCESS_TOKEN in .env first.")
        return 2
    try:
        from kiteconnect import KiteConnect
    except ImportError:
        print("Run: .\\.venv\\Scripts\\python.exe -m pip install kiteconnect")
        return 2
    kite = KiteConnect(api_key=key)
    kite.set_access_token(token)
    day = date.fromisoformat(args.date)
    store = Store(root)
    t0 = time.perf_counter()
    rep = pull_index_day(kite, store, args.index, day)
    secs = time.perf_counter() - t0
    print(f"day {rep.day}  rows {rep.rows}  first {rep.first}  last {rep.last}")
    print(f"missing minutes: {len(rep.missing_minutes)} {list(rep.missing_minutes)[:10]}")
    print(f"outside session: {rep.outside_session}   OHLC violations: {rep.ohlc_violations}   pull took {secs:.1f}s")
    if rep.rows == 0:
        print("No rows returned: holiday, or data not available for this day.")
        return 1
    files = [p for p in Path(root).rglob("part.parquet")]
    size = sum(p.stat().st_size for p in files)
    t1 = time.perf_counter()
    n = store.read("candles_1m", underlying=args.index.split()[0].upper()).num_rows
    print(f"stored: {len(files)} files, {size/1024:.1f} KB; read back {n} rows in {time.perf_counter()-t1:.3f}s")
    print("Snapshot id:", store.snapshot().id[:16])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
