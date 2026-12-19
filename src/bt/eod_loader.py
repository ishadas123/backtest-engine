"""End-of-day option and future prices from NSE F&O files (both formats) into the ``eod_prices`` dataset.

Rules (each has a test):
  * Nothing is invented. A contract that did not trade that day (volume 0 and open, high, low all 0.00; its close is only
    the previous day's carried forward) is counted and NOT stored.
    A row with inconsistent prices is rejected and listed, never repaired.
  * Prices are exact decimals with at most two decimals; more is an error.
  * Volume is stored in UNITS. The old file format gives CONTRACTS, converted with the lot size from the instrument
    master. The new (UDIFF) format's volume column is ASSUMED to be units: this is unverified, so every day is checked
    that volume is a multiple of the lot size, and the count of rows that are not is reported.
  * A contract that is not in the instrument master (for example its lot size was unknown) is counted and left out.
  * The provider serves ONE bar per day, stamped at the LAST minute of the session so it closes at the session end:
    a strategy sees a day's prices only after that day is over, and its orders fill at the NEXT day's open price.
    Intraday stoploss or target cannot be tested on these bars; results must be labelled daily-bar based.
Real-file VALUE formats (as opposed to column names) are not confirmed yet: the first run on real files may need a fix.
"""
from __future__ import annotations

import csv
import io
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping, Sequence

from bt.contracts import Bar, DataTier, PriceOrigin, Segment
from bt.instruments import (ParseError, _OLD_TYPES, _UDIFF_TYPES, _opt_type, _row_key, _strike, parse_date)

_UDIFF_PRICE_COLS = dict(open="OPNPRIC", high="HGHPRIC", low="LWPRIC", close="CLSPRIC", settle="STTLMPRIC",
                         volume="TTLTRADGVOL", oi="OPNINTRST")
_OLD_PRICE_COLS = dict(open="OPEN", high="HIGH", low="LOW", close="CLOSE", settle="SETTLE_PR",
                       volume="CONTRACTS", oi="OPEN_INT")


@dataclass(frozen=True)
class EodRow:
    trade_date: date
    key: tuple                       # (underlying, segment, expiry, strike, option_type) as in the instrument master
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    settle: Decimal
    volume_raw: int                  # contracts (OLD) or as stated (UDIFF)
    oi: int


@dataclass
class EodParse:
    fmt: str
    trade_date: date
    rows: list[EodRow]
    no_trade: int                    # rows with all four prices zero: not stored
    rejects: list[tuple[tuple, str]] # (key, reason): not stored
    other_rows: int


def _price(text: str, name: str) -> Decimal:
    t = (text or "").strip()
    if t == "":
        return Decimal("0")
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise ParseError(f"bad {name} {text!r}") from None
    if v != v.quantize(Decimal("0.01")):
        raise ParseError(f"{name} {text!r} has more than 2 decimals")
    return v.quantize(Decimal("0.01"))


def _int(text: str, name: str) -> int:
    t = (text or "").strip()
    if t == "":
        return 0
    try:
        d = Decimal(t)
    except InvalidOperation:
        raise ParseError(f"bad {name} {text!r}") from None
    if d != d.to_integral_value():
        raise ParseError(f"{name} {text!r} is not a whole number")
    return int(d)


def parse_eod_prices(data: bytes | str, trade_date: date, underlyings: Sequence[str] = ("NIFTY",)) -> EodParse:
    if isinstance(data, bytes):
        if data[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if len(names) != 1:
                    raise ParseError(f"expected one file in the zip, found {names}")
                text = z.read(names[0]).decode("utf-8-sig")
        else:
            text = data.decode("utf-8-sig")
    else:
        text = data
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.strip().upper(): c for c in (reader.fieldnames or [])}
    wanted = {u.upper() for u in underlyings}
    if "TCKRSYMB" in cols:
        fmt, types, pc = "UDIFF", _UDIFF_TYPES, _UDIFF_PRICE_COLS
        c_sym, c_typ, c_exp, c_str, c_opt, c_date = (cols.get(k) for k in
            ("TCKRSYMB", "FININSTRMTP", "XPRYDT", "STRKPRIC", "OPTNTP", "TRADDT"))
    elif "SYMBOL" in cols and "INSTRUMENT" in cols:
        fmt, types, pc = "OLD", _OLD_TYPES, _OLD_PRICE_COLS
        c_sym, c_typ, c_exp, c_str, c_opt, c_date = (cols.get(k) for k in
            ("SYMBOL", "INSTRUMENT", "EXPIRY_DT", "STRIKE_PR", "OPTION_TYP", "TIMESTAMP"))
    else:
        raise ParseError(f"unrecognised file layout; columns: {list(cols)[:12]}")
    if any(c is None for c in (c_sym, c_typ, c_exp, c_str, c_opt, c_date)):
        raise ParseError(f"missing expected contract columns in {fmt} file")
    pcols = {k: cols.get(v) for k, v in pc.items()}
    missing = [pc[k] for k, c in pcols.items() if c is None]
    if missing:
        raise ParseError(f"{fmt} file has no column(s) {missing}; the price columns differ from what this loader expects")
    rows, rejects, no_trade, other, seen = [], [], 0, 0, set()
    for r in reader:
        sym = (r[c_sym] or "").strip().upper()
        seg = types.get((r[c_typ] or "").strip().upper())
        if seg is None or sym not in wanted:
            other += 1
            continue
        if parse_date(r[c_date]) != trade_date:
            raise ParseError(f"file says {parse_date(r[c_date])} but it was loaded as {trade_date}; wrong file?")
        opt, strike = _opt_type(r[c_opt]), _strike(r[c_str])
        if seg is Segment.OPT and (opt is None or strike is None):
            raise ParseError(f"option row without strike or type: {dict(r)}")
        if seg is Segment.FUT and (opt is not None or strike is not None):
            raise ParseError(f"future row with strike or option type: {dict(r)}")
        key = (sym, seg.value, parse_date(r[c_exp]), strike, opt.value if opt else None)
        if key in seen:
            raise ParseError(f"contract {key} appears twice in the file")
        seen.add(key)
        o, h, l, c = (_price(r[pcols[k]], k) for k in ("open", "high", "low", "close"))
        settle = _price(r[pcols["settle"]], "settle")
        vol, oi = _int(r[pcols["volume"]], "volume"), _int(r[pcols["oi"]], "open interest")
        if vol == 0:
            # Real files (seen 27 Nov 2026): an untraded contract has open = high = low = 0.00, volume 0, and a CLOSE carried
            # forward from the previous day. That close is not a traded price, so the row is not stored.
            if o == h == l == 0:
                no_trade += 1
            else:
                rejects.append((key, f"prices without volume: open {o} high {h} low {l} close {c}, volume 0"))
            continue
        if min(o, h, l, c) <= 0:
            rejects.append((key, f"some but not all of open/high/low/close are zero: {o} {h} {l} {c}"))
        elif h < l or h < max(o, c) or l > min(o, c):
            rejects.append((key, f"inconsistent prices: open {o} high {h} low {l} close {c}"))
        elif settle <= 0:
            rejects.append((key, f"traded but settlement price is {settle}"))
        elif vol < 0 or oi < 0:
            rejects.append((key, f"negative volume {vol} or open interest {oi}"))
        else:
            rows.append(EodRow(trade_date, key, o, h, l, c, settle, vol, oi))
    return EodParse(fmt, trade_date, rows, no_trade, rejects, other)


@dataclass
class EodBuild:
    rows: list[dict]                       # ready for Store (instrument_id, trade_date, ... origin)
    not_in_master: int
    volume_not_lot_multiple: int           # UDIFF only: volume that is not a multiple of the lot size
    fmt: str = ""


def build_eod_rows(parsed: EodParse, instruments: Iterable[dict]) -> EodBuild:
    """Match parsed rows to instrument ids and convert volume to units."""
    by_key = {_row_key(r): r for r in instruments}
    out, not_in, bad_mult = [], 0, 0
    for r in parsed.rows:
        ins = by_key.get(r.key)
        if ins is None:
            not_in += 1
            continue
        lot = ins["lot_size"]
        if parsed.fmt == "OLD":
            units = r.volume_raw * lot
        else:
            units = r.volume_raw
            if units % lot:
                bad_mult += 1
        out.append(dict(instrument_id=ins["instrument_id"], trade_date=r.trade_date, open=r.open, high=r.high,
                        low=r.low, close=r.close, settle=r.settle, volume=units, oi=r.oi, origin="OBSERVED"))
    return EodBuild(out, not_in, bad_mult, parsed.fmt)


class ProviderError(Exception):
    pass


class EodDataProvider:
    """DataProvider (contracts.py) over eod_prices: one bar per trading day, stamped at the session's last minute."""

    def __init__(self, store, calendar, snapshot=None):
        self._store, self._cal, self._snap = store, calendar, snapshot
        self._underlying: dict[int, str | None] = {}
        self._rows: dict[int, list[dict]] = {}          # all stored rows of an instrument, read once (the engine asks day by day)

    def data_tier(self) -> DataTier:
        return DataTier.A_EOD

    def _underlying_of(self, instrument_id: int) -> str | None:
        if instrument_id not in self._underlying:
            t = self._store.read("instruments", instrument_ids=[instrument_id], snapshot=self._snap,
                                 columns=["instrument_id", "underlying"])
            self._underlying[instrument_id] = t.column("underlying")[0].as_py() if t.num_rows else None
        return self._underlying[instrument_id]

    def bars(self, instrument_id: int, start: datetime, end: datetime, timeframe_minutes: int) -> list[Bar]:
        if timeframe_minutes != 1:
            raise ProviderError("the end-of-day provider serves its daily bars as 1-minute-stamped bars; ask for timeframe 1")
        u = self._underlying_of(instrument_id)
        if u is None:
            return []
        if instrument_id not in self._rows:
            self._rows[instrument_id] = self._store.read("eod_prices", snapshot=self._snap, instrument_ids=[instrument_id],
                                                          underlying=u).to_pylist()
        out = []
        for r in self._rows[instrument_id]:
            if not (start.date() <= r["trade_date"] <= end.date()):
                continue
            sess = self._cal.session(r["trade_date"])
            if sess is None:
                raise ProviderError(f"{r['trade_date']}: end-of-day prices exist for a day the calendar says is not a trading day")
            s_end = datetime.combine(r["trade_date"], time(*map(int, sess[1].split(":"))))
            ts = s_end - timedelta(minutes=1)
            if start <= ts < end:
                out.append(Bar(instrument_id=instrument_id, ts=ts, open=r["open"], high=r["high"], low=r["low"],
                               close=r["close"], volume=r["volume"], oi=r["oi"], origin=PriceOrigin(r["origin"])))
        return out
