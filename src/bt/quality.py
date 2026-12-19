"""Data-quality checks for 1-minute candles (MVP item 3). Reports problems; never repairs or fills anything.

Severity:
  ERROR  the data is wrong or impossible (broken OHLC, price <= 0, negative volume, duplicate minute, a bar
         outside the session, a bar on a day the calendar says is closed, a date the calendar cannot judge).
  WARN   probably a data problem that a person should look at (missing minutes in an instrument that trades every
         minute, a trading day with no data inside the loaded range, a jump larger than the threshold, a frozen
         price run).
  INFO   normal for thin instruments (missing minutes in an option, zero-volume bars).
`expect_complete=True` is for indices and futures (every minute should exist); False is for options.
Every result carries the day and, where it applies, the minute, so a finding can be traced to a row.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Iterable

from bt.calendar import CalendarError, TradingCalendar

PRICE_COLS = ("open", "high", "low", "close")


@dataclass(frozen=True)
class Issue:
    code: str
    severity: str
    day: date
    ts: datetime | None
    detail: str


@dataclass
class QualityReport:
    rows: int = 0
    days_with_data: int = 0
    issues: list[Issue] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return dict(Counter(i.code for i in self.issues))

    def by_severity(self) -> dict[str, int]:
        return dict(Counter(i.severity for i in self.issues))

    @property
    def ok(self) -> bool:
        return not any(i.severity == "ERROR" for i in self.issues)

    def of(self, code: str) -> list[Issue]:
        return [i for i in self.issues if i.code == code]


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def check_candles(rows: Iterable[dict], calendar: TradingCalendar, *, expect_complete: bool = True,
                  spike_pct: Decimal | int | str = Decimal("5"), stale_run: int = 30) -> QualityReport:
    """Check the 1-minute rows of ONE instrument. `rows` need ts, open, high, low, close, volume, oi."""
    data = sorted(rows, key=lambda r: r["ts"])
    rep = QualityReport(rows=len(data))
    add = lambda code, sev, day, ts, detail: rep.issues.append(Issue(code, sev, day, ts, detail))  # noqa: E731
    spike = Decimal(str(spike_pct)) / 100
    by_day: dict[date, list[dict]] = defaultdict(list)
    for r in data:
        by_day[r["ts"].date()].append(r)
    rep.days_with_data = len(by_day)
    miss_sev = "WARN" if expect_complete else "INFO"

    for day, day_rows in sorted(by_day.items()):
        try:
            session = calendar.session(day)
        except CalendarError as e:
            add("DAY_NOT_JUDGEABLE", "ERROR", day, None, str(e))
            continue
        if session is None:
            add("DATA_ON_NON_TRADING_DAY", "ERROR", day, None,
                f"{len(day_rows)} rows on a day the calendar says is closed")
            continue
        s0, s1 = _hm(session[0]), _hm(session[1])
        seen: set[datetime] = set()
        prev = None
        run, run_start = 0, None
        for r in day_rows:
            ts = r["ts"]
            if ts in seen:
                add("DUPLICATE_MINUTE", "ERROR", day, ts, "two rows for the same minute")
            seen.add(ts)
            if not (datetime.combine(day, s0) <= ts < datetime.combine(day, s1)):
                add("OUTSIDE_SESSION", "ERROR", day, ts, f"bar outside {session[0]}-{session[1]}")
            o, h, l, c = (r[k] for k in PRICE_COLS)
            if min(o, h, l, c) <= 0:
                add("NON_POSITIVE_PRICE", "ERROR", day, ts, f"open {o} high {h} low {l} close {c}")
            if not (l <= min(o, c) and max(o, c) <= h):
                add("OHLC_INCONSISTENT", "ERROR", day, ts, f"open {o} high {h} low {l} close {c}")
            if (r.get("volume") or 0) < 0:
                add("NEGATIVE_VOLUME", "ERROR", day, ts, f"volume {r['volume']}")
            if r.get("oi") is not None and r["oi"] < 0:
                add("NEGATIVE_OI", "ERROR", day, ts, f"oi {r['oi']}")
            if prev is not None and prev["close"] > 0:
                jump = abs(Decimal(c) / Decimal(prev["close"]) - 1)
                if jump > spike:
                    add("SPIKE", "WARN", day, ts, f"close {prev['close']} -> open/close {o}/{c} ({jump * 100:.2f}% move)")
            same = prev is not None and (o, h, l, c) == tuple(prev[k] for k in PRICE_COLS) and not (r.get("volume") or 0)
            if same:
                run += 1
                run_start = run_start or prev["ts"]
                if run + 1 == stale_run:
                    add("STALE_PRICE_RUN", "WARN" if expect_complete else "INFO", day, run_start,
                        f"{stale_run} identical zero-volume bars in a row from {run_start:%H:%M}")
            else:
                run, run_start = 0, None
            prev = r
        expected = int((datetime.combine(day, s1) - datetime.combine(day, s0)).total_seconds() // 60)
        have = {ts for ts in seen if datetime.combine(day, s0) <= ts < datetime.combine(day, s1)}
        missing = [datetime.combine(day, s0) + timedelta(minutes=m) for m in range(expected)]
        missing = [t for t in missing if t not in have]
        if missing:
            ex = ", ".join(t.strftime("%H:%M") for t in missing[:5])
            add("MISSING_MINUTES", miss_sev, day, missing[0], f"{len(missing)} of {expected} minutes missing (first: {ex})")
        zero = sum(1 for r in day_rows if not (r.get("volume") or 0))
        if zero and not expect_complete:
            add("ZERO_VOLUME_BARS", "INFO", day, None, f"{zero} of {len(day_rows)} bars have zero volume")

    if by_day:
        first, last = min(by_day), max(by_day)
        for day in calendar.trading_days(max(first, calendar.first), min(last, calendar.last)):
            if day not in by_day:
                add("TRADING_DAY_NO_DATA", "WARN" if expect_complete else "INFO", day, None,
                    "calendar says trading day; no rows between the first and last loaded day")
    return rep
