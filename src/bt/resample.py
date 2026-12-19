"""Resample 1-minute candles into 5m, 15m, 1h and daily bars (ADR-0001, ADR-0003).

Rules (each has a test):
  * Candle timestamps are the bar START time, naive IST (same as the candles_1m table).
  * Buckets are anchored to the session start (09:15), not to the clock hour: a 15-minute bar covers
    09:15-09:30, an hourly bar covers 09:15-10:15, and the last hourly bar of a normal session is the
    15-minute bar 15:15-15:30. Bars never span two days.
  * open = first minute's open, close = last minute's close, high/low = max/min, volume = sum,
    oi = the last known open interest in the bar (None if no minute had it). Prices stay Decimal.
  * origin is MODELED if any minute in the bar is MODELED, else OBSERVED.
  * A bar is built from the minutes that exist. It carries `minutes` (how many were present) and
    `expected_minutes`; `complete` is False when minutes are missing. Nothing is filled in or invented.
  * `close_time` is when the bar is known. `closed_only(bars, as_of)` returns only bars with
    close_time <= as_of. That is the look-ahead guard the engine uses.
  * A minute outside the session, or two rows with the same timestamp, is an error (data-quality stage).
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Iterable, Sequence

ALLOWED_MINUTES = (1, 2, 3, 5, 10, 15, 30, 60)
SESSION_START = time(9, 15)
SESSION_END = time(15, 30)


class ResampleError(Exception):
    pass


def _dt(day: date, t: time) -> datetime:
    return datetime.combine(day, t)


def _prepare(rows: Iterable[dict], session_start: time, session_end: time) -> list[dict]:
    out = sorted(rows, key=lambda r: r["ts"])
    prev = None
    for r in out:
        ts = r["ts"]
        if ts.tzinfo is not None:
            raise ResampleError(f"{ts}: timestamps must be naive IST")
        if not (_dt(ts.date(), session_start) <= ts < _dt(ts.date(), session_end)):
            raise ResampleError(f"{ts}: outside the session {session_start:%H:%M}-{session_end:%H:%M}")
        if ts.second or ts.microsecond:
            raise ResampleError(f"{ts}: 1-minute bars must start on a whole minute")
        if prev is not None and ts == prev:
            raise ResampleError(f"{ts}: duplicate timestamp")
        prev = ts
    return out


def _build(group: list[dict], start: datetime, close_time: datetime, expected: int) -> dict:
    oi = None
    for r in reversed(group):
        if r.get("oi") is not None:
            oi = r["oi"]
            break
    return dict(
        ts=start, close_time=close_time,
        open=group[0]["open"], high=max(r["high"] for r in group),
        low=min(r["low"] for r in group), close=group[-1]["close"],
        volume=sum(int(r.get("volume") or 0) for r in group), oi=oi,
        minutes=len(group), expected_minutes=expected, complete=len(group) == expected,
        origin="MODELED" if any(r.get("origin") == "MODELED" for r in group) else "OBSERVED",
    )


def resample(rows: Iterable[dict], minutes: int, *, session_start: time = SESSION_START,
             session_end: time = SESSION_END) -> list[dict]:
    """Resample 1-minute rows (one instrument) to `minutes`-minute bars, anchored at the session start."""
    if minutes not in ALLOWED_MINUTES:
        raise ResampleError(f"minutes must be one of {ALLOWED_MINUTES}, got {minutes}")
    data = _prepare(rows, session_start, session_end)
    buckets: dict[datetime, list[dict]] = {}
    for r in data:
        day = r["ts"].date()
        anchor = _dt(day, session_start)
        k = int((r["ts"] - anchor).total_seconds() // 60) // minutes
        buckets.setdefault(anchor + timedelta(minutes=k * minutes), []).append(r)
    bars = []
    for start in sorted(buckets):
        end_of_session = _dt(start.date(), session_end)
        close_time = min(start + timedelta(minutes=minutes), end_of_session)
        expected = int((close_time - start).total_seconds() // 60)
        bars.append(_build(buckets[start], start, close_time, expected))
    return bars


def resample_daily(rows: Iterable[dict], *, session_start: time = SESSION_START,
                   session_end: time = SESSION_END) -> list[dict]:
    """One bar per trading day. ts = session start, close_time = session end."""
    data = _prepare(rows, session_start, session_end)
    days: dict[date, list[dict]] = {}
    for r in data:
        days.setdefault(r["ts"].date(), []).append(r)
    expected = int((_dt(date(2000, 1, 3), session_end) - _dt(date(2000, 1, 3), session_start)).total_seconds() // 60)
    return [_build(days[d], _dt(d, session_start), _dt(d, session_end), expected) for d in sorted(days)]


def closed_only(bars: Sequence[dict], as_of: datetime) -> list[dict]:
    """Bars that are fully closed at `as_of`. A bar closing exactly at as_of counts as closed."""
    return [b for b in bars if b["close_time"] <= as_of]


def to_candle_rows(instrument_id: int, bars: Sequence[dict], origin: str = "OBSERVED") -> list[dict[str, Any]]:
    """Strip the bar metadata, leaving rows shaped like candles_1m (for tests and exports)."""
    return [dict(instrument_id=instrument_id, ts=b["ts"], open=b["open"], high=b["high"], low=b["low"],
                 close=b["close"], volume=b["volume"], oi=b["oi"], origin=origin) for b in bars]
