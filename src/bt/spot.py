"""Daily spot (index close) table for ATM selection. Never invented: a missing date is an error.

CSV layout (header required, exact): date,close,source      e.g.  2026-11-27,25607.20,UDIFF UndrlygPric
``extract_udiff_spot`` reads the underlying price that the NSE new-format file (from 8 Jul 2024) carries on each option
row. It is used only when every option row of the underlying that day carries the SAME value; otherwise the day is
reported as ambiguous and left out. For older files (before 8 Jul 2024) there is no such column: a spot source for those
years is still to be decided.
"""
import csv
import io
import zipfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from bt.instruments import _UDIFF_TYPES, ParseError, parse_date
from bt.contracts import Segment

HEADER = ["date", "close", "source"]


class SpotError(Exception):
    pass


def load_spot_csv(path: str | Path) -> dict[date, Decimal]:
    out: dict[date, Decimal] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        head = next(reader, None)
        if head is None or [h.strip().lower() for h in head] != HEADER:
            raise SpotError(f"{path}: header must be exactly {','.join(HEADER)}; found {head}")
        for n, row in enumerate(reader, start=2):
            if not row:
                continue
            if len(row) != 3:
                raise SpotError(f"{path} line {n}: expected 3 columns, found {len(row)}")
            try:
                d = date.fromisoformat(row[0].strip())
                v = Decimal(row[1].strip())
            except (ValueError, InvalidOperation):
                raise SpotError(f"{path} line {n}: bad date or close {row[:2]}") from None
            if v <= 0 or v != v.quantize(Decimal("0.01")):
                raise SpotError(f"{path} line {n}: close {row[1]!r} must be above zero with at most 2 decimals")
            if d in out:
                raise SpotError(f"{path} line {n}: date {d} appears twice")
            out[d] = v
    return out


def spot_on(spots: dict[date, Decimal], d: date) -> Decimal:
    if d not in spots:
        raise SpotError(f"no spot close stored for {d}")
    return spots[d]


def extract_udiff_spot(data: bytes, trade_date: date, underlying: str = "NIFTY") -> tuple[Decimal | None, str]:
    """(value, "") if every option row of the underlying carries one UndrlygPric; else (None, reason)."""
    if data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            if len(names) != 1:
                raise ParseError(f"expected one file in the zip, found {names}")
            text = z.read(names[0]).decode("utf-8-sig")
    else:
        text = data.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    cols = {c.strip().upper(): c for c in (reader.fieldnames or [])}
    need = ("TCKRSYMB", "FININSTRMTP", "UNDRLYGPRIC", "TRADDT")
    if any(k not in cols for k in need):
        return None, "not a new-format file (no UndrlygPric column)"
    vals: set[Decimal] = set()
    for r in reader:
        if (r[cols["TCKRSYMB"]] or "").strip().upper() != underlying.upper():
            continue
        if _UDIFF_TYPES.get((r[cols["FININSTRMTP"]] or "").strip().upper()) is not Segment.OPT:
            continue
        if parse_date(r[cols["TRADDT"]]) != trade_date:
            raise ParseError(f"file says {parse_date(r[cols['TRADDT']])} but it was loaded as {trade_date}; wrong file?")
        t = (r[cols["UNDRLYGPRIC"]] or "").strip()
        if t == "":
            continue
        try:
            vals.add(Decimal(t).quantize(Decimal("0.01")))
        except InvalidOperation:
            return None, f"bad UndrlygPric {t!r}"
    if not vals:
        return None, "no option rows with an underlying price"
    if len(vals) > 1:
        return None, f"{len(vals)} different underlying prices on option rows: {sorted(vals)[:4]}"
    v = vals.pop()
    if v <= 0:
        return None, f"underlying price {v}"
    return v, ""
