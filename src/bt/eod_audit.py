"""Availability audit for NSE end-of-day F&O files (read-only).

The download addresses below are NOT verified from this side: NSE changed the format in July 2024 and
blocks some scripted requests. The audit reports exactly what happened on your machine (found, not found,
blocked, error) and never guesses. Nothing is stored by the audit itself.
"""
from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter
from datetime import date, timedelta
from typing import Iterator

UDIFF_FROM = date(2024, 7, 8)             # old format discontinued from this date (NSE circular, June 2024)
_MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
BASE = "https://nsearchives.nseindia.com/content"


def url_for(d: date) -> str:
    if d >= UDIFF_FROM:
        return f"{BASE}/fo/BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
    m = _MON[d.month - 1]
    return f"{BASE}/historical/DERIVATIVES/{d.year}/{m}/fo{d.day:02d}{m}{d.year}bhav.csv.zip"


def weekdays(start: date, end: date) -> Iterator[date]:
    d = start
    while d <= end:
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)


def classify(http_status: int | None, first_bytes: bytes, error: str | None = None) -> str:
    """FOUND, NOT_FOUND (normal on holidays), BLOCKED, BAD_CONTENT or ERROR."""
    if error:
        return "ERROR"
    if http_status == 200:
        return "FOUND" if first_bytes[:2] == b"PK" else "BAD_CONTENT"
    if http_status == 404:
        return "NOT_FOUND"
    if http_status in (401, 403, 429):
        return "BLOCKED"
    return "ERROR"


def inspect_zip(data: bytes, underlying: str = "NIFTY") -> dict:
    """Open a downloaded file and report what is in it: columns, row count, and counts by instrument type."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        with z.open(names[0]) as f:
            reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))
            cols = reader.fieldnames or []
            sym = next((c for c in cols if c.strip().upper() in ("TCKRSYMB", "SYMBOL")), None)
            typ = next((c for c in cols if c.strip().upper() in ("FININSTRMTP", "INSTRUMENT")), None)
            total, by_type = 0, Counter()
            for row in reader:
                total += 1
                if sym and row.get(sym, "").strip().upper() == underlying:
                    by_type[row.get(typ, "?").strip() if typ else "?"] += 1
    return {"file": names[0], "columns": cols, "rows": total,
            "symbol_column": sym, "type_column": typ, f"{underlying}_rows_by_type": dict(by_type)}


def summarise(results: list[tuple[date, str]]) -> dict:
    c = Counter(s for _, s in results)
    found = sorted(d for d, s in results if s == "FOUND")
    return {"checked": len(results), "counts": dict(c),
            "first_found": found[0] if found else None, "last_found": found[-1] if found else None,
            "not_found_dates": sorted(d for d, s in results if s == "NOT_FOUND")}
