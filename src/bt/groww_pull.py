"""Read-only Groww historical-data pull (ADR-0003): expiries, contracts and candles.

Only reads data. No order, position or funds calls exist here (a guard test scans the source).
The Groww client is passed in, so tests use a fake one and no network.

Facts taken from Groww's own docs (backtesting page, annexures), not yet confirmed by a live call:
  * methods get_expiries, get_contracts, get_historical_candles; backtesting needs a paid API plan;
  * a candle is [timestamp, open, high, low, close, volume, open_interest]; OI is filled for FNO only;
  * maximum range per request: 30 days for 1/2/3/5-minute candles;
  * symbols: NSE-NIFTY (index), NSE-NIFTY-30Sep25-24650-CE (option), NSE-NIFTY-30Sep25-FUT (future).
Not documented: rate limits for this API, expired-contract coverage, terms for showing data to clients.
The test pull exists to answer exactly those, from a real call on your machine.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Sequence

from bt.kite_pull import DayReport, describe_day

IST = timezone(timedelta(hours=5, minutes=30))
_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
MAX_DAYS_1M = 30
CHUNK_DAYS = 25                    # stay under the 30-day limit with margin
FMT = "%Y-%m-%d %H:%M:%S"


class GrowwPullError(Exception):
    pass


def expiry_code(d: date) -> str:
    return f"{d.day:02d}{_MON[d.month - 1]}{d:%y}"


def index_symbol(name: str, exchange: str = "NSE") -> str:
    return f"{exchange}-{name}"


def option_symbol(underlying: str, expiry: date, strike: int | float, opt_type: str, exchange: str = "NSE") -> str:
    if opt_type not in ("CE", "PE"):
        raise GrowwPullError("opt_type must be CE or PE")
    s = int(strike) if float(strike) == int(strike) else strike
    return f"{exchange}-{underlying}-{expiry_code(expiry)}-{s}-{opt_type}"


def future_symbol(underlying: str, expiry: date, exchange: str = "NSE") -> str:
    return f"{exchange}-{underlying}-{expiry_code(expiry)}-FUT"


def find_contracts(contracts: Sequence[str], strike: int | float, opt_type: str) -> list[str]:
    s = int(strike) if float(strike) == int(strike) else strike
    return [c for c in contracts if c.endswith(f"-{s}-{opt_type}")]


def parse_ts(v: Any) -> datetime:
    """ISO string or epoch seconds -> naive IST datetime."""
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v, tz=IST).replace(tzinfo=None)
    dt = datetime.fromisoformat(str(v))
    if dt.tzinfo is not None:
        dt = dt.astimezone(IST).replace(tzinfo=None)
    return dt


def _candles_of(resp: Any) -> list:
    if isinstance(resp, dict):
        if "candles" in resp:
            return list(resp["candles"] or [])
        if isinstance(resp.get("payload"), dict):
            return list(resp["payload"].get("candles") or [])
    raise GrowwPullError(f"unexpected candle response shape: {type(resp).__name__}")


def windows(start: datetime, end: datetime, chunk_days: int = CHUNK_DAYS) -> list[tuple[datetime, datetime]]:
    """Split [start, end] into consecutive windows of at most chunk_days; no overlap, no gap."""
    if end < start:
        raise GrowwPullError("end before start")
    out, cur = [], start
    while cur < end:
        nxt = min(cur + timedelta(days=chunk_days), end)
        out.append((cur, nxt))
        cur = nxt
    return out or [(start, end)]


def fetch_candles(client: Any, groww_symbol: str, segment: str, start: datetime, end: datetime, *,
                  interval: str = "CANDLE_INTERVAL_MIN_1", sleep: Callable[[float], None] = time.sleep,
                  pause: float = 0.3) -> list[list]:
    """All raw candles for a symbol between start and end, fetched in windows. Duplicates at window edges removed."""
    seg = getattr(client, segment)
    interval_const = getattr(client, interval)
    seen, out = set(), []
    for a, b in windows(start, end):
        resp = client.get_historical_candles(
            exchange=client.EXCHANGE_NSE, segment=seg, groww_symbol=groww_symbol,
            start_time=a.strftime(FMT), end_time=b.strftime(FMT), candle_interval=interval_const)
        for c in _candles_of(resp):
            ts = parse_ts(c[0])
            if ts not in seen:
                seen.add(ts)
                out.append(c)
        sleep(pause)
    out.sort(key=lambda c: parse_ts(c[0]))
    return out


def to_rows(instrument_id: int, candles: Sequence[Sequence], origin: str = "OBSERVED") -> list[dict]:
    rows = []
    for c in candles:
        if len(c) < 6:
            raise GrowwPullError(f"candle has {len(c)} fields, expected at least 6: {c}")
        oi = c[6] if len(c) > 6 else None
        rows.append(dict(instrument_id=instrument_id, ts=parse_ts(c[0]), open=c[1], high=c[2], low=c[3],
                         close=c[4], volume=int(c[5] or 0), oi=None if oi is None else int(oi), origin=origin))
    return rows


def describe_rows(day: date, rows: Sequence[dict]) -> dict:
    """What a test pull must report: bars, session coverage, OI presence, zero-volume bars, OHLC errors."""
    rep: DayReport = describe_day(day, rows)
    return dict(day=day.isoformat(), rows=rep.rows, first=str(rep.first), last=str(rep.last),
                missing_minutes=len(rep.missing_minutes), outside_session=rep.outside_session,
                ohlc_violations=rep.ohlc_violations,
                oi_present=sum(1 for r in rows if r.get("oi") is not None),
                zero_volume_bars=sum(1 for r in rows if not r.get("volume")))
