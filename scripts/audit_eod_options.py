"""Check which NSE end-of-day F&O files can be fetched. Read-only; saves only a small CSV report.

  .\\.venv\\Scripts\\python.exe scripts\\audit_eod_options.py --start 2026-11-16 --end 2026-11-26     (quick test first)
  .\\.venv\\Scripts\\python.exe scripts\\audit_eod_options.py --start 2025-01-01 --end 2026-08-31     (full audit, ~5-8 minutes)
"""
import argparse
import csv
import http.cookiejar
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from bt.eod_audit import classify, inspect_zip, summarise, url_for, weekdays  # noqa: E402

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
           "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.nseindia.com/all-reports-derivatives"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--pause", type=float, default=0.7)
    ap.add_argument("--out", default="audit_eod_options.csv")
    a = ap.parse_args()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = list(HEADERS.items())
    try:
        opener.open("https://www.nseindia.com", timeout=20).read(1)      # pick up cookies like a browser
    except Exception as e:                                                # noqa: BLE001
        print("Warm-up request failed (continuing):", e)
    results, rows, sample = [], [], None
    blocked_run = 0
    for d in weekdays(date.fromisoformat(a.start), date.fromisoformat(a.end)):
        url, status, head, err, size = url_for(d), None, b"", None, 0
        try:
            with opener.open(url, timeout=30) as r:
                status = r.status
                body = r.read()
                head, size = body[:4], len(body)
                if sample is None and classify(status, head) == "FOUND":
                    sample = (d, body)
        except urllib.error.HTTPError as e:
            status = e.code
        except Exception as e:                                            # noqa: BLE001
            err = repr(e)
        cls = classify(status, head, err)
        results.append((d, cls))
        rows.append([d.isoformat(), url, status, cls, size, err or ""])
        print(d, cls, status or "", size or "")
        blocked_run = blocked_run + 1 if cls == "BLOCKED" else 0
        if blocked_run >= 5:
            print("\nNSE is blocking scripted downloads (5 in a row). Stop here; download a few files by hand "
                  "from nseindia.com/all-reports-derivatives and tell me.")
            break
        time.sleep(a.pause)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["date", "url", "http_status", "result", "bytes", "error"], *rows])
    s = summarise(results)
    print("\nSUMMARY", {k: v for k, v in s.items() if k != "not_found_dates"})
    print("NOT_FOUND weekdays (holidays are expected here):", [d.isoformat() for d in s["not_found_dates"]][:40])
    if sample:
        print("\nContent check on", sample[0], inspect_zip(sample[1]))
    print("Report written to", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
