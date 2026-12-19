"""Read-only Kite historical pull for one index and one day (ADR-0002).

Only reads data. No order, position or funds calls exist here (a guard test scans the source).
The Kite client is passed in, so tests use a fake one and no network.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Sequence

from bt.store import Store, StoreError

IST = timezone(timedelta(hours=5, minutes=30))
SESSION_START, SESSION_END = dtime(9, 15), dtime(15, 30)
EXPECTED_BARS = 375                         # 09:15 .. 15:29 inclusive, normal session


class PullError(Exception):
    pass


def find_index(instruments: Sequence[dict], name: str) -> dict:
    """Find an index (segment INDICES) by its exact trading symbol, e.g. 'NIFTY 50'."""
    hits = [i for i in instruments if i.get("segment") == "INDICES"
            and str(i.get("tradingsymbol", "")).upper() == name.upper()]
    if len(hits) != 1:
        raise PullError(f"expected one index named {name!r}, found {len(hits)}")
    return hits[0]


def _naive_ist(ts: datetime) -> datetime:
    if ts.tzinfo is not None:
        ts = ts.astimezone(IST).replace(tzinfo=None)
    return ts


def fetch_day(client: Any, token: int, day: date, *, sleep: Callable[[float], None] = time.sleep) -> list[dict]:
    start = datetime.combine(day, dtime(9, 0))
    end = datetime.combine(day, dtime(15, 35))
    rows = client.historical_data(token, start, end, "minute")
    sleep(0.4)                              # Kite allows about 3 historical requests per second
    return list(rows)


def to_rows(instrument_id: int, kite_rows: Sequence[dict]) -> list[dict]:
    out = []
    for r in kite_rows:
        out.append(dict(instrument_id=instrument_id, ts=_naive_ist(r["date"]),
                        open=r["open"], high=r["high"], low=r["low"], close=r["close"],
                        volume=int(r.get("volume") or 0), oi=None, origin="OBSERVED"))
    return out


@dataclass(frozen=True)
class DayReport:
    day: date
    rows: int
    first: datetime | None
    last: datetime | None
    missing_minutes: tuple[str, ...]
    outside_session: int
    ohlc_violations: int                    # reported, not rejected: data-quality stage decides


def describe_day(day: date, rows: Sequence[dict]) -> DayReport:
    if not rows:
        return DayReport(day, 0, None, None, (), 0, 0)
    have = {r["ts"] for r in rows}
    expected = [datetime.combine(day, SESSION_START) + timedelta(minutes=m) for m in range(EXPECTED_BARS)]
    missing = tuple(t.strftime("%H:%M") for t in expected if t not in have)
    outside = sum(1 for t in have if not (SESSION_START <= t.time() < SESSION_END))
    bad = 0
    for r in rows:
        o, h, l, c = (Decimal(str(r[k])) for k in ("open", "high", "low", "close"))
        if not (l <= min(o, c) and max(o, c) <= h):
            bad += 1
    return DayReport(day, len(rows), min(have), max(have), missing, outside, bad)


def ensure_instrument(store: Store, instrument_id: int, underlying: str, tradingsymbol: str) -> None:
    """Add the instrument row if missing. Never changes an existing row."""
    existing = store.read("instruments").to_pylist()
    for r in existing:
        if r["instrument_id"] == instrument_id:
            if r["tradingsymbol"] != tradingsymbol:
                raise StoreError(f"instrument_id {instrument_id} already belongs to {r['tradingsymbol']}")
            return
    rows = [dict(r) for r in existing]
    rows.append(dict(instrument_id=instrument_id, underlying=underlying, segment="INDEX",
                     tradingsymbol=tradingsymbol, expiry=None, strike=None, option_type=None, lot_size=1))
    store.write_partition("instruments", rows, mode="replace")


def pull_index_day(client: Any, store: Store, index_name: str, day: date, *, instrument_id: int = 1,
                   sleep: Callable[[float], None] = time.sleep) -> DayReport:
    token = find_index(client.instruments("NSE"), index_name)["instrument_token"]
    kite_rows = fetch_day(client, token, day, sleep=sleep)
    rows = to_rows(instrument_id, kite_rows)
    report = describe_day(day, rows)
    if not rows:
        return report                       # holiday or no data: write nothing
    ensure_instrument(store, instrument_id, index_name.split()[0].upper(), index_name)
    store.merge_partition("candles_1m", rows, underlying=index_name.split()[0].upper(),
                          year=day.year, month=day.month)
    return report
