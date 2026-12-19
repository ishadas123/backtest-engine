"""Read-only: find option/future contracts whose scheduled expiry (XpryDt) differs from the actual expiry
(FininstrmActlXpryDt) in the cached new-format files. A holiday moves an expiry to an earlier trading day.

  .\\.venv\\Scripts\\python.exe scripts\\check_actual_expiry.py --underlying NIFTY
"""
import argparse
import csv
import io
import zipfile
from collections import Counter
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache-dir", default="bhavcopy_cache")
    ap.add_argument("--underlying", default="NIFTY")
    a = ap.parse_args()
    pairs: Counter = Counter()
    files = 0
    for p in sorted(Path(a.cache_dir).glob("BhavCopy_NSE_FO_*.zip")):
        with zipfile.ZipFile(p) as z:
            names = z.namelist()
            if len(names) != 1:
                continue
            rd = csv.DictReader(io.StringIO(z.read(names[0]).decode("utf-8-sig")))
            files += 1
            for r in rd:
                if (r.get("TckrSymb") or "").strip().upper() != a.underlying.upper():
                    continue
                sched, actual = (r.get("XpryDt") or "").strip(), (r.get("FininstrmActlXpryDt") or "").strip()
                if sched and actual and sched != actual:
                    pairs[(sched, actual)] += 1
    print(f"files read: {files}")
    if not pairs:
        print("No row where the scheduled and actual expiry differ.")
    for (s, ac), n in sorted(pairs.items()):
        print(f"  scheduled {s}  actual {ac}  rows {n}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
