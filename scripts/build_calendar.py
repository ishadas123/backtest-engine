"""Build the trading calendar table from the end-of-day audit CSV(s). Writes only to the data folder.

  .\\.venv\\Scripts\\python.exe scripts\\build_calendar.py --audit audit_eod_options.csv
  .\\.venv\\Scripts\\python.exe scripts\\build_calendar.py --audit audit_eod_options.csv --audit audit_eod_2021_2024.csv --overrides calendar_overrides.csv --rebuild

--overrides is optional: a CSV with columns date,is_trading_day,session_start,session_end,note for facts the audit
cannot see (weekend special sessions, confirmed holiday names). Dates the audit could not decide (BLOCKED, ERROR)
are listed and left out. Needs BT_DATA_ROOT in .env (default: data).
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import (TradingCalendar, apply_overrides, load_overrides, rows_from_audit_csv,  # noqa: E402
                         write_calendar)
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--audit", action="append", required=True, help="audit CSV; repeat for several files")
    ap.add_argument("--overrides")
    ap.add_argument("--rebuild", action="store_true",
                    help="replace the stored calendar with audits + overrides (needed when an override corrects a stored date)")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    rows, unknown = [], []
    for p in a.audit:
        r = rows_from_audit_csv(p)
        print(f"{p}: {len(r.rows)} dated rows, range {r.first} to {r.last}, undecided {len(r.unknown)}")
        rows += r.rows
        unknown += r.unknown
    if a.overrides:
        ov = load_overrides(a.overrides)
        rows = apply_overrides(rows, ov)
        print(f"{a.overrides}: {len(ov)} overrides applied")
    status = write_calendar(store, rows, rebuild=a.rebuild)
    cal = TradingCalendar.from_store(store)
    n_trading = sum(1 for r in store.read("calendar").to_pylist() if r["is_trading_day"])
    print(f"calendar {status}: {cal.first} to {cal.last}, {n_trading} trading days stored")
    if unknown:
        print("UNDECIDED dates (not stored, re-run the audit for them):", [(str(d), s) for d, s in unknown][:20])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
