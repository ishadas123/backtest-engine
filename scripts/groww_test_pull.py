"""Groww test pull. Read-only. Answers: do expired Nifty options exist, how far back, do candles carry OI.

Example (from the project folder):
  .\\.venv\\Scripts\\python.exe scripts\\groww_test_pull.py --expiry 2025-09-30 --strike 24650 --type CE --day 2025-09-24

Needs .env with EITHER GROWW_ACCESS_TOKEN, OR GROWW_API_KEY and GROWW_API_SECRET (typed only into the file).
Install first:  .\\.venv\\Scripts\\python.exe -m pip install growwapi
Writes groww_test_report.json (no secrets). Nothing is stored in the data folder.
Backtesting APIs need a paid Groww API plan; with the free trial the calls are refused and the report says so.
"""
import argparse
import json
import os
import sys
import time
from datetime import date, datetime, time as dtime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from dotenv import load_dotenv  # noqa: E402

from bt.groww_pull import (describe_rows, fetch_candles, find_contracts, index_symbol,  # noqa: E402
                           option_symbol, to_rows)


def attempt(report: dict, name: str, fn):
    """Run one step; record the result or the exact error. A failed step never stops the others."""
    t0 = time.perf_counter()
    try:
        out = fn()
        report[name] = {"ok": True, "seconds": round(time.perf_counter() - t0, 2), **out}
    except Exception as e:  # noqa: BLE001
        report[name] = {"ok": False, "seconds": round(time.perf_counter() - t0, 2),
                        "error_type": type(e).__name__, "error": str(e)[:500]}
    print(name, "->", json.dumps(report[name], default=str)[:600])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--expiry", required=True, help="a PAST expiry, YYYY-MM-DD")
    ap.add_argument("--strike", required=True, type=float)
    ap.add_argument("--type", required=True, choices=["CE", "PE"])
    ap.add_argument("--day", required=True, help="a trading day on or before the expiry, YYYY-MM-DD")
    ap.add_argument("--probe-years", default="2020-2025", help="range of years for the history-depth probe")
    ap.add_argument("--out", default="groww_test_report.json")
    a = ap.parse_args()
    load_dotenv()
    try:
        from growwapi import GrowwAPI
    except ImportError:
        print("Run: .\\.venv\\Scripts\\python.exe -m pip install growwapi")
        return 2
    token = os.getenv("GROWW_ACCESS_TOKEN")
    if not token:
        key, secret = os.getenv("GROWW_API_KEY"), os.getenv("GROWW_API_SECRET")
        if not key or not secret:
            print("Set GROWW_ACCESS_TOKEN, or GROWW_API_KEY and GROWW_API_SECRET, in .env first.")
            return 2
        token = GrowwAPI.get_access_token(api_key=key, secret=secret)
    g = GrowwAPI(token)
    expiry, day = date.fromisoformat(a.expiry), date.fromisoformat(a.day)
    y0, y1 = (int(x) for x in a.probe_years.split("-"))
    report: dict = {"asked": vars(a), "run_at": datetime.now().isoformat(timespec="seconds")}

    def expiries_by_year():
        res = {}
        for y in range(y0, y1 + 1):
            ex = g.get_expiries(exchange=g.EXCHANGE_NSE, underlying_symbol=a.underlying, year=y)
            lst = ex.get("expiries", []) if isinstance(ex, dict) else []
            res[str(y)] = {"expiries": len(lst), "first": lst[0] if lst else None, "last": lst[-1] if lst else None}
            time.sleep(0.3)
        return {"by_year": res}

    def contracts_for_expiry():
        c = g.get_contracts(exchange=g.EXCHANGE_NSE, underlying_symbol=a.underlying, expiry_date=a.expiry)
        lst = c.get("contracts", []) if isinstance(c, dict) else []
        hit = find_contracts(lst, a.strike, a.type)
        return {"contracts_total": len(lst), "asked_strike_found": hit, "sample": lst[:3]}

    def option_day():
        sym = option_symbol(a.underlying, expiry, a.strike, a.type)
        raw = fetch_candles(g, sym, "SEGMENT_FNO", datetime.combine(day, dtime(9, 0)), datetime.combine(day, dtime(15, 35)))
        rows = to_rows(0, raw)
        return {"symbol": sym, "raw_first_candle": raw[0] if raw else None, **describe_rows(day, rows)}

    def index_day():
        sym = index_symbol(a.underlying)
        raw = fetch_candles(g, sym, "SEGMENT_CASH", datetime.combine(day, dtime(9, 0)), datetime.combine(day, dtime(15, 35)))
        rows = to_rows(0, raw)
        return {"symbol": sym, "raw_first_candle": raw[0] if raw else None, **describe_rows(day, rows)}

    attempt(report, "1_expiries_by_year", expiries_by_year)
    attempt(report, "2_contracts_for_expiry", contracts_for_expiry)
    attempt(report, "3_option_1min_one_day", option_day)
    attempt(report, "4_index_1min_one_day", index_day)
    Path(a.out).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print("\nReport written to", a.out, "- send me the file or the printed lines above.")
    return 0 if all(v.get("ok") for k, v in report.items() if k[0].isdigit()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
