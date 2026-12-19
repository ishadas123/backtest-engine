"""Run the data-quality checks on stored 1-minute candles. Read-only. Writes quality_report.csv.

  .\\.venv\\Scripts\\python.exe scripts\\check_quality.py --underlying NIFTY
  .\\.venv\\Scripts\\python.exe scripts\\check_quality.py --underlying NIFTY --start 2026-11-01 --end 2026-11-28

Needs BT_DATA_ROOT in .env, a stored calendar (build_calendar.py) and stored candles for the underlying.
Indices and futures are checked as 'every minute should exist'; options are checked more leniently.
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
from bt.quality import check_candles  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--underlying", required=True)
    ap.add_argument("--start", help="YYYY-MM-DD, inclusive")
    ap.add_argument("--end", help="YYYY-MM-DD, exclusive")
    ap.add_argument("--spike-pct", default="5", help="flag a minute-to-minute move larger than this percent")
    ap.add_argument("--out", default="quality_report.csv")
    a = ap.parse_args()
    load_dotenv()
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    kw = {}
    if a.start:
        kw["start"] = date.fromisoformat(a.start)
    if a.end:
        kw["end"] = date.fromisoformat(a.end)
    t = store.read("candles_1m", underlying=a.underlying.upper(), **kw)
    if t.num_rows == 0:
        print("No candles stored for", a.underlying)
        return 1
    meta = {r["instrument_id"]: r for r in store.read("instruments").to_pylist()}
    rows_by_inst: dict[int, list] = {}
    for r in t.to_pylist():
        rows_by_inst.setdefault(r["instrument_id"], []).append(r)
    out_rows, worst = [], 0
    for iid, rows in sorted(rows_by_inst.items()):
        m = meta.get(iid, {})
        complete = m.get("segment") != "OPT"
        rep = check_candles(rows, cal, expect_complete=complete, spike_pct=a.spike_pct)
        label = m.get("tradingsymbol", f"id {iid}")
        print(f"{label}: {rep.rows} rows, {rep.days_with_data} days, severity {rep.by_severity() or 'none'}, codes {rep.counts()}")
        worst = max(worst, 2 if not rep.ok else 1 if rep.issues else 0)
        out_rows += [[iid, label, i.severity, i.code, i.day, i.ts or "", i.detail] for i in rep.issues]
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["instrument_id", "instrument", "severity", "code", "day", "minute", "detail"], *out_rows])
    print("Report written to", a.out, f"({len(out_rows)} findings)")
    return 0 if worst == 0 else 3 if worst == 2 else 0


if __name__ == "__main__":
    raise SystemExit(main())
