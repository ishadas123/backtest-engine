"""Load reference/cost_rates.csv into the data folder (cost_rates table) and report what it covers.

  .\\.venv\\Scripts\\python.exe scripts\\load_cost_rates.py
  .\\.venv\\Scripts\\python.exe scripts\\load_cost_rates.py --start 2021-01-01 --end 2026-11-27

The CSV is the source of truth: edit it (every row needs a source note), then re-run. Rows whose source note starts
with UNVERIFIED are refused by the cost model unless a run opts in with allow_unverified=True.
"""
import argparse
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.costs import DatedCostModel, load_rates_csv  # noqa: E402
from bt.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="reference/cost_rates.csv")
    ap.add_argument("--start", default="2021-01-01")
    ap.add_argument("--end", default="2026-11-27")
    a = ap.parse_args()
    load_dotenv()
    rates = load_rates_csv(a.csv)
    model = DatedCostModel(rates, 0)                      # validates: units, source notes, overlaps
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    rows = [{"effective_from": r.effective_from, "effective_to": r.effective_to, "segment": r.segment, "component": r.component,
             "rate": r.rate, "unit": r.unit, "source_note": r.source_note} for r in rates]
    res = store.write_partition("cost_rates", rows, mode="replace")
    print(f"cost_rates {res.status}: {res.rows} rows from {a.csv}")
    rep = model.coverage_report(date.fromisoformat(a.start), date.fromisoformat(a.end))
    print(f"Coverage {a.start} to {a.end}: {len(rep['gaps'])} gaps, {len(rep['unverified'])} UNVERIFIED stretches")
    for g in rep["gaps"]:
        print("  GAP       ", *g)
    for u in rep["unverified"]:
        print("  UNVERIFIED", *u)
    return 1 if rep["gaps"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
