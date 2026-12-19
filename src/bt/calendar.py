"""Trading calendar built from evidence, not from memory (ADR-0002 reference table `calendar`).

Source of truth, in order:
  1. The end-of-day availability audit (audit_eod_options.csv): a weekday whose NSE file is FOUND is a
     trading day; a weekday that is NOT_FOUND is recorded as not a trading day, with a note that it is
     probably a holiday and still unconfirmed. Other results (BLOCKED, ERROR, BAD_CONTENT) are UNKNOWN:
     they are left out and reported, never guessed.
  2. An overrides file you maintain (date, is_trading_day, session_start, session_end, note), for facts the
     audit cannot see: weekend special sessions (Budget day, Muhurat) and confirmed holiday names.
Weekends are not stored: a date that is not in the table and is a Saturday or Sunday is not a trading day
unless an override says it is. A date outside the covered range is an error, not a guess.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Iterator

from bt.store import Store, StoreError

NOT_FOUND_NOTE = "No NSE end-of-day file on this weekday; probably a holiday (unconfirmed)"


class CalendarError(Exception):
    pass


@dataclass(frozen=True)
class AuditResult:
    rows: list[dict]
    unknown: list[tuple[date, str]]          # (date, result) for BLOCKED / ERROR / BAD_CONTENT
    first: date | None
    last: date | None


def rows_from_audit_csv(path: str | Path) -> AuditResult:
    rows, unknown, dates = [], [], []
    with open(path, newline="", encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            d, res = date.fromisoformat(rec["date"]), rec["result"].strip()
            dates.append(d)
            if res == "FOUND":
                rows.append(dict(trade_date=d, is_trading_day=True, session_start="09:15",
                                 session_end="15:30", note="NSE end-of-day file found"))
            elif res == "NOT_FOUND":
                rows.append(dict(trade_date=d, is_trading_day=False, session_start=None,
                                 session_end=None, note=NOT_FOUND_NOTE))
            else:
                unknown.append((d, res))
    return AuditResult(rows, unknown, min(dates) if dates else None, max(dates) if dates else None)


def load_overrides(path: str | Path) -> list[dict]:
    """CSV columns: date, is_trading_day (true/false), session_start, session_end, note."""
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for rec in csv.DictReader(f):
            flag = rec["is_trading_day"].strip().lower()
            if flag not in ("true", "false"):
                raise CalendarError(f"{rec['date']}: is_trading_day must be true or false, got {flag!r}")
            trading = flag == "true"
            out.append(dict(trade_date=date.fromisoformat(rec["date"]), is_trading_day=trading,
                            session_start=(rec.get("session_start") or "09:15") if trading else None,
                            session_end=(rec.get("session_end") or "15:30") if trading else None,
                            note=rec.get("note") or "Override from the owner's file"))
    return out


def apply_overrides(rows: Iterable[dict], overrides: Iterable[dict]) -> list[dict]:
    """Overrides win over audit rows for the same date."""
    by_date = {r["trade_date"]: r for r in rows}
    for o in overrides:
        by_date[o["trade_date"]] = o
    return [by_date[d] for d in sorted(by_date)]


def write_calendar(store: Store, rows: list[dict], *, rebuild: bool = False) -> str:
    """Write the calendar.

    Default: merge into the stored calendar; a date already stored with different values is an error.
    rebuild=True: replace the whole table with `rows` (the calendar is derived data: audits + overrides, so a
    rebuild from all of them is deterministic). Use it when an override corrects a stored date.
    """
    if not rows:
        raise CalendarError("no calendar rows to write")
    try:
        if rebuild:
            return store.write_partition("calendar", rows, mode="replace").status
        return store.merge_partition("calendar", rows).status
    except StoreError as e:
        raise CalendarError(f"calendar conflict: {e}") from None


class TradingCalendar:
    """Look-ups over calendar rows. Covered range = first to last stored date."""

    def __init__(self, rows: Iterable[dict]):
        self._rows = {r["trade_date"]: r for r in rows}
        if not self._rows:
            raise CalendarError("empty calendar")
        self.first, self.last = min(self._rows), max(self._rows)

    @classmethod
    def from_store(cls, store: Store) -> "TradingCalendar":
        return cls(store.read("calendar").to_pylist())

    def covers(self, d: date) -> bool:
        return self.first <= d <= self.last

    def is_trading_day(self, d: date) -> bool:
        if not self.covers(d):
            raise CalendarError(f"{d} is outside the calendar range {self.first} to {self.last}")
        r = self._rows.get(d)
        if r is not None:
            return bool(r["is_trading_day"])
        return False if d.weekday() >= 5 else self._missing_weekday(d)

    def _missing_weekday(self, d: date) -> bool:
        raise CalendarError(f"{d} is a weekday with no calendar row (audit result unknown); fix the data")

    def session(self, d: date) -> tuple[str, str] | None:
        if not self.is_trading_day(d):
            return None
        r = self._rows[d]
        return r["session_start"], r["session_end"]

    def trading_days(self, start: date, end: date) -> Iterator[date]:
        d = start
        while d <= end:
            if self.is_trading_day(d):
                yield d
            d += timedelta(days=1)
