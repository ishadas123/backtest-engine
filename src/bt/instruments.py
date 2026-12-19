"""Instrument master derived from NSE end-of-day F&O files (both formats), plus a catalog over it.

What this module does NOT do: guess. Lot size is not in the pre-July-2024 file format, so it must come from
a lot-size table the owner supplies with a source note (reference/lot_sizes.csv). A contract whose lot size
cannot be established is reported as a problem and left OUT of the master.

Natural key of a contract: (underlying, segment, expiry, strike, option_type). instrument_id is assigned once and
kept; new contracts get the next ids in sorted key order, so a rebuild with the same files gives the same ids.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Sequence

from bt.contracts import Instrument, OptionType, Segment

_MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_UDIFF_TYPES = {"IDF": Segment.FUT, "IDO": Segment.OPT}      # index futures / index options (new format)
_OLD_TYPES = {"FUTIDX": Segment.FUT, "OPTIDX": Segment.OPT}  # same, old format


class InstrumentError(Exception):
    pass


class ParseError(InstrumentError):
    pass


# --------------------------------------------------------------------------- parsing
def parse_date(text: str) -> date:
    """ISO (2026-09-29), compact (20260929) or 29-SEP-2026 (any letter case). Anything else is an error."""
    t = (text or "").strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", t)
    if m and m[2].upper() in _MON:
        return date(int(m[3]), _MON[m[2].upper()], int(m[1]))
    raise ParseError(f"unrecognised date value {text!r}")


def _strike(text: str) -> Decimal | None:
    t = (text or "").strip()
    if t == "":
        return None
    try:
        v = Decimal(t)
    except InvalidOperation:
        raise ParseError(f"bad strike {text!r}") from None
    if v == 0:
        return None
    if v != v.quantize(Decimal("0.01")):
        raise ParseError(f"strike {text!r} has more than 2 decimals")
    return v.quantize(Decimal("0.01"))


def _opt_type(text: str) -> OptionType | None:
    t = (text or "").strip().upper()
    if t in ("", "XX"):
        return None
    if t in ("CE", "PE"):
        return OptionType(t)
    raise ParseError(f"bad option type {text!r}")


@dataclass(frozen=True)
class ContractRow:
    trade_date: date
    underlying: str
    segment: Segment                 # FUT or OPT
    expiry: date
    strike: Decimal | None
    option_type: OptionType | None
    lot_size: int | None             # as stated in the file (new format only); None in the old format

    @property
    def key(self) -> tuple:
        return (self.underlying, self.segment.value, self.expiry, self.strike, self.option_type.value if self.option_type else None)


@dataclass
class ParseResult:
    fmt: str                          # "UDIFF" or "OLD"
    trade_date: date
    rows: list[ContractRow]
    other_rows: int                   # rows in the file that are not the requested underlyings' index F&O


def parse_bhavcopy(data: bytes | str, trade_date: date, underlyings: Sequence[str] = ("NIFTY",)) -> ParseResult:
    """Parse one day's file (zip bytes, or CSV text). Checks the date inside the file against ``trade_date``."""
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
        fmt, types = "UDIFF", _UDIFF_TYPES
        c_sym, c_typ, c_exp, c_str, c_opt, c_date, c_lot = (cols.get(k) for k in
            ("TCKRSYMB", "FININSTRMTP", "XPRYDT", "STRKPRIC", "OPTNTP", "TRADDT", "NEWBRDLOTQTY"))
    elif "SYMBOL" in cols and "INSTRUMENT" in cols:
        fmt, types = "OLD", _OLD_TYPES
        c_sym, c_typ, c_exp, c_str, c_opt, c_date, c_lot = (cols.get(k) for k in
            ("SYMBOL", "INSTRUMENT", "EXPIRY_DT", "STRIKE_PR", "OPTION_TYP", "TIMESTAMP", None))
    else:
        raise ParseError(f"unrecognised file layout; columns: {list(cols)[:12]}")
    need = [c_sym, c_typ, c_exp, c_str, c_opt, c_date]
    if any(c is None for c in need):
        raise ParseError(f"missing expected columns in {fmt} file")
    rows, other = [], 0
    for r in reader:
        sym = (r[c_sym] or "").strip().upper()
        seg = types.get((r[c_typ] or "").strip().upper())
        if seg is None or sym not in wanted:
            other += 1
            continue
        file_day = parse_date(r[c_date])
        if file_day != trade_date:
            raise ParseError(f"file says {file_day} but it was loaded as {trade_date}; wrong file?")
        opt = _opt_type(r[c_opt])
        strike = _strike(r[c_str])
        if seg is Segment.OPT and (opt is None or strike is None):
            raise ParseError(f"option row without strike or type: {dict(r)}")
        if seg is Segment.FUT and (opt is not None or strike is not None):
            raise ParseError(f"future row with strike or option type: {dict(r)}")
        lot = None
        if c_lot and (r.get(c_lot) or "").strip():
            try:
                lot = int((r[c_lot] or "").strip())
            except ValueError:
                raise ParseError(f"bad lot size {r[c_lot]!r}") from None
            if lot <= 0:
                raise ParseError(f"non-positive lot size {lot}")
        rows.append(ContractRow(trade_date, sym, seg, parse_date(r[c_exp]), strike, opt, lot))
    return ParseResult(fmt, trade_date, rows, other)


# --------------------------------------------------------------------------- lot sizes
@dataclass(frozen=True)
class LotRule:
    underlying: str
    expiry_from: date
    expiry_to: date | None
    lot_size: int
    source_note: str


class LotSizeTable:
    """Lot size by contract EXPIRY date range, from a table the owner can check against NSE circulars."""

    def __init__(self, rules: Iterable[LotRule] = ()):
        self.rules = sorted(rules, key=lambda r: (r.underlying, r.expiry_from))
        for r in self.rules:
            if not r.source_note.strip():
                raise InstrumentError(f"lot rule for {r.underlying} from {r.expiry_from} has no source note")
            if r.lot_size <= 0 or (r.expiry_to and r.expiry_to < r.expiry_from):
                raise InstrumentError(f"bad lot rule {r}")
        for a, b in zip(self.rules, self.rules[1:]):
            if a.underlying == b.underlying and (a.expiry_to is None or a.expiry_to >= b.expiry_from):
                raise InstrumentError(f"overlapping lot rules for {a.underlying}: {a.expiry_from} and {b.expiry_from}")

    @classmethod
    def from_csv(cls, path: str | Path) -> "LotSizeTable":
        rules = []
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if not any((v or "").strip() for v in r.values()):
                    continue
                rules.append(LotRule(r["underlying"].strip().upper(), parse_date(r["expiry_from"]),
                                     parse_date(r["expiry_to"]) if (r.get("expiry_to") or "").strip() else None,
                                     int(r["lot_size"]), (r.get("source_note") or "").strip()))
        return cls(rules)

    def lookup(self, underlying: str, expiry: date) -> int | None:
        for r in self.rules:
            if r.underlying == underlying and r.expiry_from <= expiry and (r.expiry_to is None or expiry <= r.expiry_to):
                return r.lot_size
        return None


# --------------------------------------------------------------------------- building the master
@dataclass(frozen=True)
class Problem:
    kind: str          # LOT_UNKNOWN, LOT_CONFLICT, LOT_CHANGED
    key: tuple
    detail: str


@dataclass
class BuildResult:
    instruments: list[dict]
    seen: list[dict]
    problems: list[Problem]
    new_ids: int
    skipped_keys: int


class InstrumentBuilder:
    """Feed it one parsed day at a time; ``result()`` gives rows ready for Store.write_partition(mode='replace')."""

    def __init__(self, existing: Iterable[dict] = (), existing_seen: Iterable[dict] = (),
                 lot_table: LotSizeTable | None = None, index_names: Iterable[str] = ()):
        self.lot_table = lot_table or LotSizeTable()
        self._rows: dict[int, dict] = {r["instrument_id"]: dict(r) for r in existing}
        self._ids: dict[tuple, int] = {_row_key(r): i for i, r in self._rows.items()}
        self._seen: dict[int, list[date]] = {r["instrument_id"]: [r["first_seen"], r["last_seen"]] for r in existing_seen}
        self._pending: dict[tuple, dict] = {}        # key -> {"lot": int|None, "first": date, "last": date, "file_lots": set}
        self._problems: list[Problem] = []
        self._index_names = [n.upper() for n in index_names]

    def add_day(self, parsed: ParseResult) -> None:
        for r in parsed.rows:
            p = self._pending.setdefault(r.key, {"first": r.trade_date, "last": r.trade_date, "file_lots": set(),
                                                 "expiry": r.expiry})
            p["first"] = min(p["first"], r.trade_date)
            p["last"] = max(p["last"], r.trade_date)
            if r.lot_size is not None:
                p["file_lots"].add(r.lot_size)

    def result(self) -> BuildResult:
        rows = {i: dict(r) for i, r in self._rows.items()}
        ids = dict(self._ids)
        seen = {i: list(v) for i, v in self._seen.items()}
        problems = list(self._problems)
        next_id = max(rows, default=0) + 1
        new, skipped = 0, 0
        for name in self._index_names:                     # index instruments (spot series), lot size 1
            key = (name, Segment.INDEX.value, None, None, None)
            if key not in ids:
                ids[key] = next_id
                rows[next_id] = _instrument_row(next_id, key, 1)
                next_id += 1
                new += 1
        for key in sorted(self._pending, key=_sort_key):
            p = self._pending[key]
            underlying, _, expiry = key[0], key[1], p["expiry"]
            table_lot = self.lot_table.lookup(underlying, expiry)
            file_lots = p["file_lots"]
            if len(file_lots) > 1:
                problems.append(Problem("LOT_CHANGED", key, f"the file states several lot sizes for one contract: {sorted(file_lots)}"))
                skipped += 1
                continue
            file_lot = next(iter(file_lots)) if file_lots else None
            if file_lot is not None and table_lot is not None and file_lot != table_lot:
                problems.append(Problem("LOT_CONFLICT", key, f"file says {file_lot}, lot-size table says {table_lot}"))
                skipped += 1
                continue
            lot = file_lot if file_lot is not None else table_lot
            if lot is None:
                problems.append(Problem("LOT_UNKNOWN", key, "no lot size in the file and none in the lot-size table"))
                skipped += 1
                continue
            if key in ids:
                iid = ids[key]
                if rows[iid]["lot_size"] != lot:
                    problems.append(Problem("LOT_CHANGED", key, f"stored lot size {rows[iid]['lot_size']}, now {lot}"))
                    continue
            else:
                iid = next_id
                next_id += 1
                ids[key] = iid
                rows[iid] = _instrument_row(iid, key, lot)
                new += 1
            s = seen.setdefault(iid, [p["first"], p["last"]])
            s[0], s[1] = min(s[0], p["first"]), max(s[1], p["last"])
        inst = [rows[i] for i in sorted(rows)]
        seen_rows = [{"instrument_id": i, "first_seen": v[0], "last_seen": v[1]} for i, v in sorted(seen.items())]
        return BuildResult(inst, seen_rows, problems, new, skipped)


def _sort_key(key: tuple) -> tuple:
    u, seg, exp, strike, ot = key
    return (u, seg, exp or date.min, strike if strike is not None else Decimal(-1), ot or "")


def _row_key(r: dict) -> tuple:
    return (r["underlying"], r["segment"], r["expiry"], r["strike"], r["option_type"])


def canonical_symbol(underlying: str, segment: str, expiry: date | None, strike: Decimal | None, option_type: str | None) -> str:
    """Our own neutral name (brokers differ): NIFTY, NIFTY-29SEP2026-FUT, NIFTY-29SEP2026-24650-CE."""
    if segment == Segment.INDEX.value:
        return underlying
    mon = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"][expiry.month - 1]
    stem = f"{underlying}-{expiry.day:02d}{mon}{expiry.year}"
    if segment == Segment.FUT.value:
        return f"{stem}-FUT"
    s = f"{strike:f}"
    s = s[:-3] if s.endswith(".00") else s
    return f"{stem}-{s}-{option_type}"


def _instrument_row(iid: int, key: tuple, lot: int) -> dict:
    u, seg, exp, strike, ot = key
    return {"instrument_id": iid, "underlying": u, "segment": seg,
            "tradingsymbol": canonical_symbol(u, seg, exp, strike, ot),
            "expiry": exp, "strike": strike, "option_type": ot, "lot_size": lot}


# --------------------------------------------------------------------------- catalog
class MasterCatalog:
    """InstrumentCatalog (contracts.py) over the stored master. Read-only, in memory."""

    def __init__(self, instruments: Iterable[dict], seen: Iterable[dict], calendar):
        self._by_key: dict[tuple, Instrument] = {}
        self._by_id: dict[int, Instrument] = {}
        for r in instruments:
            ins = Instrument(instrument_id=r["instrument_id"], underlying=r["underlying"], segment=Segment(r["segment"]),
                             expiry=r["expiry"], strike=r["strike"],
                             option_type=OptionType(r["option_type"]) if r["option_type"] else None,
                             lot_size=r["lot_size"], tradingsymbol=r["tradingsymbol"])
            self._by_key[_row_key(r)] = ins
            self._by_id[ins.instrument_id] = ins
        self._seen = {r["instrument_id"]: (r["first_seen"], r["last_seen"]) for r in seen}
        self._calendar = calendar

    @classmethod
    def from_store(cls, store, calendar) -> "MasterCatalog":
        return cls(store.read("instruments").to_pylist(), store.read("instrument_seen").to_pylist(), calendar)

    def get(self, instrument_id: int) -> Instrument:
        return self._by_id[instrument_id]

    def instruments(self) -> dict[int, Instrument]:
        return dict(self._by_id)

    def resolve(self, underlying: str, segment: Segment, expiry: date | None = None, strike: Decimal | None = None,
                option_type: OptionType | None = None) -> Instrument | None:
        q = Decimal(str(strike)).quantize(Decimal("0.01")) if strike is not None else None
        return self._by_key.get((underlying.upper(), segment.value, expiry, q, option_type.value if option_type else None))

    def expiries(self, underlying: str, on_date: date) -> list[date]:
        """Expiries that existed on ``on_date``: first seen on or before it, not yet expired.

        Limit: 'first seen' is the first day in the files we processed, so a contract listed on a day whose file
        is missing shows up one trading day late.
        """
        out = set()
        for ins in self._by_id.values():
            if ins.underlying != underlying.upper() or ins.expiry is None or ins.expiry < on_date:
                continue
            seen = self._seen.get(ins.instrument_id)
            if seen and seen[0] <= on_date:
                out.add(ins.expiry)
        return sorted(out)

    def trading_days(self, start: date, end: date) -> list[date]:
        return list(self._calendar.trading_days(start, end))


# --------------------------------------------------------------------------- file names
def date_from_filename(name: str) -> date:
    """UDIFF: BhavCopy_NSE_FO_0_0_0_20260901_F_0000.csv.zip   OLD: fo01JAN2021bhav.csv.zip"""
    m = re.search(r"_(\d{8})_F_0000", name)
    if m:
        return parse_date(m[1])
    m = re.search(r"fo(\d{2})([A-Za-z]{3})(\d{4})bhav", name)
    if m and m[2].upper() in _MON:
        return date(int(m[3]), _MON[m[2].upper()], int(m[1]))
    raise ParseError(f"cannot read a date from file name {name!r}")
