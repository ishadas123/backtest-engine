"""Build the instrument master from NSE end-of-day F&O files. Writes only to the data folder.

  .\\.venv\\Scripts\\python.exe scripts\\build_instruments.py --start 2026-09-01 --end 2026-11-27 --download
  .\\.venv\\Scripts\\python.exe scripts\\build_instruments.py --start 2021-01-01 --end 2026-11-27 --download --lot-sizes reference\\lot_sizes.csv

Reads the trading calendar (build it first). For each trading day it uses the zip in --cache-dir, or downloads it
with --download (public NSE files, the same addresses the audit used). A day with no file is listed, never invented.
The pre-July-2024 file format has no lot size: fill reference\\lot_sizes.csv (with a source note per row) or those
contracts are reported as LOT_UNKNOWN and left out of the master. Re-running is safe: existing ids are kept.
"""
import argparse
import csv
import http.cookiejar
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.calendar import TradingCalendar  # noqa: E402
from bt.eod_audit import url_for  # noqa: E402
from bt.instruments import InstrumentBuilder, LotSizeTable, ParseError, parse_bhavcopy  # noqa: E402
from bt.store import Store  # noqa: E402

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
           "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/all-reports-derivatives"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--underlying", action="append", default=None, help="repeat for several (default NIFTY)")
    ap.add_argument("--cache-dir", default="bhavcopy_cache")
    ap.add_argument("--download", action="store_true", help="fetch files that are not in the cache")
    ap.add_argument("--lot-sizes", default="reference/lot_sizes.csv")
    ap.add_argument("--pause", type=float, default=0.7)
    ap.add_argument("--problems-out", default="instrument_problems.csv")
    a = ap.parse_args()
    load_dotenv()
    underlyings = [u.upper() for u in (a.underlying or ["NIFTY"])]
    store = Store(os.getenv("BT_DATA_ROOT", "data"))
    cal = TradingCalendar.from_store(store)
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end)
    if not (cal.covers(start) and cal.covers(end)):
        print(f"The calendar covers {cal.first} to {cal.last}; choose dates inside it (or rebuild the calendar).")
        return 2
    cache = Path(a.cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    lots = LotSizeTable.from_csv(a.lot_sizes) if Path(a.lot_sizes).exists() else LotSizeTable()
    print(f"lot-size rules loaded: {len(lots.rules)}")
    existing = store.read("instruments").to_pylist()
    builder = InstrumentBuilder(existing, store.read("instrument_seen").to_pylist(), lots, underlyings)
    opener = None
    if a.download:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        opener.addheaders = list(HEADERS.items())
        try:
            opener.open("https://www.nseindia.com", timeout=20).read(1)
        except Exception as e:                                            # noqa: BLE001
            print("Warm-up request failed (continuing):", e)
    missing, errors, fmts, blocked_run, done = [], [], Counter(), 0, 0
    for d in cal.trading_days(start, end):
        url = url_for(d)
        path = cache / url.rsplit("/", 1)[-1]
        if not path.exists():
            if opener is None:
                missing.append(d)
                continue
            try:
                with opener.open(url, timeout=30) as r:
                    body = r.read()
                if body[:2] != b"PK":
                    raise ValueError("not a zip file")
                path.write_bytes(body)
                blocked_run = 0
            except urllib.error.HTTPError as e:
                missing.append(d)
                blocked_run = blocked_run + 1 if e.code in (401, 403, 429) else 0
                print(d, "HTTP", e.code)
                if blocked_run >= 5:
                    print("NSE is blocking scripted downloads (5 in a row). Download the files by hand into", cache)
                    break
                time.sleep(a.pause)
                continue
            except Exception as e:                                        # noqa: BLE001
                missing.append(d)
                print(d, "download error", repr(e))
                continue
            time.sleep(a.pause)
        try:
            parsed = parse_bhavcopy(path.read_bytes(), d, underlyings)
        except ParseError as e:
            errors.append((d, str(e)))
            continue
        fmts[parsed.fmt] += 1
        if not parsed.rows:
            errors.append((d, f"no {underlyings} index contracts found in {path.name}"))
            continue
        builder.add_day(parsed)
        done += 1
    print(f"days parsed: {done} {dict(fmts)}; days with no file: {len(missing)}; days with errors: {len(errors)}")
    for d, e in errors[:20]:
        print("  ERROR", d, e)
    if errors:
        print("Nothing was written. Fix or remove the files above and re-run (parse errors usually mean a format change I must see).")
        return 1
    res = builder.result()
    store.write_partition("instruments", res.instruments, mode="replace")
    store.write_partition("instrument_seen", res.seen, mode="replace")
    kinds = Counter(p.kind for p in res.problems)
    print(f"instrument master: {len(res.instruments)} instruments ({res.new_ids} new). Problems: {dict(kinds) or 'none'}")
    if res.problems:
        with open(a.problems_out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["kind", "key", "detail"])
            w.writerows([p.kind, p.key, p.detail] for p in res.problems)
        print(f"Contracts with a problem were LEFT OUT of the master; listed in {a.problems_out}")
    if missing:
        print("Days with no file (holiday-like gaps are expected only where the calendar says non-trading):", [str(x) for x in missing][:20])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
