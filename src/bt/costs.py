"""Cost models. The simple ones are for tests; DatedCostModel is the real one (NSE index futures and options).

Every model follows contracts.CostModel: quantity is in UNITS (the engine converts lots to units first).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Iterable, Sequence

from bt.contracts import Segment, Side


class ZeroCostModel:
    def cost(self, segment: Segment, side: Side, quantity: int, price: Decimal, on_date: date,
             is_exercise: bool = False) -> Decimal:
        return Decimal("0")


class FixedPerOrderCostModel:
    """A flat amount per fill. For tests: it makes the cost of each fill easy to check by hand."""

    def __init__(self, per_fill: Decimal | str | int):
        self.per_fill = Decimal(str(per_fill))

    def cost(self, segment: Segment, side: Side, quantity: int, price: Decimal, on_date: date,
             is_exercise: bool = False) -> Decimal:
        return self.per_fill


class PctOfTurnoverCostModel:
    """Percent of turnover (units x price). For tests of the lots-to-units conversion."""

    def __init__(self, pct: Decimal | str | int):
        self.pct = Decimal(str(pct))

    def cost(self, segment: Segment, side: Side, quantity: int, price: Decimal, on_date: date,
             is_exercise: bool = False) -> Decimal:
        return Decimal(quantity) * price * self.pct / Decimal(100)


# ----------------------------------------------------------------------------- dated, sourced rates
class CostError(Exception):
    pass


class CostRateMissing(CostError):
    pass


UNVERIFIED = "UNVERIFIED"
UNITS = {"PCT_OF_TURNOVER", "PCT_OF_CHARGES"}
# component -> (segments it is stored under, unit). Exchange charges are stored per exchange: NSE_FUT, NSE_OPT.
COMPONENTS = ("STT_SELL", "STAMP_BUY", "EXCH_TXN", "SEBI_FEE", "GST")


@dataclass(frozen=True)
class RateRow:
    effective_from: date
    effective_to: date | None          # inclusive; None = still in force
    segment: str                       # FUT / OPT, or NSE_FUT / NSE_OPT for exchange charges
    component: str
    rate: Decimal                      # in PERCENT (0.0495 means 0.0495 percent)
    unit: str
    source_note: str

    @property
    def unverified(self) -> bool:
        return self.source_note.strip().upper().startswith(UNVERIFIED)

    def covers(self, d: date) -> bool:
        return self.effective_from <= d and (self.effective_to is None or d <= self.effective_to)


def _d(v) -> date | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v).strip())


def rows_from_dicts(rows: Iterable[dict]) -> list[RateRow]:
    return [RateRow(_d(r["effective_from"]), _d(r.get("effective_to")), r["segment"].strip(), r["component"].strip(),
                    Decimal(str(r["rate"]).strip()), r["unit"].strip(), (r.get("source_note") or "").strip()) for r in rows]


def load_rates_csv(path: str | Path) -> list[RateRow]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        return rows_from_dicts(csv.DictReader(f))


def _validate(rates: Sequence[RateRow]) -> None:
    for r in rates:
        if r.component not in COMPONENTS:
            raise CostError(f"unknown cost component {r.component!r}")
        if r.unit not in UNITS:
            raise CostError(f"unknown unit {r.unit!r} for {r.component}")
        if not r.source_note:
            raise CostError(f"{r.component}/{r.segment} from {r.effective_from} has no source note")
        if r.rate < 0:
            raise CostError(f"negative rate for {r.component}/{r.segment} from {r.effective_from}")
        if r.effective_to is not None and r.effective_to < r.effective_from:
            raise CostError(f"{r.component}/{r.segment}: effective_to before effective_from ({r.effective_from})")
    by: dict[tuple, list[RateRow]] = {}
    for r in rates:
        by.setdefault((r.segment, r.component), []).append(r)
    for key, rs in by.items():
        rs.sort(key=lambda r: r.effective_from)
        for a, b in zip(rs, rs[1:]):
            if a.effective_to is None or a.effective_to >= b.effective_from:
                raise CostError(f"overlapping rates for {key}: from {a.effective_from} and from {b.effective_from}")


def _q2(x: Decimal) -> Decimal:
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class DatedCostModel:
    """Statutory and exchange charges for NSE index futures and options, by date, from a sourced rate table.

    Per fill (quantity in UNITS, turnover = units x price; for options the price is the premium):
        STT          sell side only        stamp duty   buy side only
        exchange txn both sides            SEBI fee     both sides
        brokerage    flat ``brokerage_per_order`` per fill (the owner's assumption; no default on purpose)
        GST          18 percent of (brokerage + SEBI fee + exchange txn)
    The total is rounded to paise (half up) per fill; broker contract notes round per day, so expect differences of a
    few paise. Refuses (raises) instead of guessing when: a rate is missing for the date, the segment is not FUT/OPT,
    the fill is an exercise, or a rate flagged UNVERIFIED would be used while allow_unverified is False.
    Exchange is NSE only: a BSE contract (Sensex) would be charged NSE rates because the cost interface does not
    carry the exchange (contracts v1.1 item).
    """

    def __init__(self, rates: Iterable[RateRow], brokerage_per_order: Decimal | str | int, *, allow_unverified: bool = False):
        self.rates = list(rates)
        _validate(self.rates)
        self.brokerage_per_order = Decimal(str(brokerage_per_order))
        if self.brokerage_per_order < 0:
            raise CostError("brokerage_per_order must not be negative")
        self.allow_unverified = allow_unverified
        self._by: dict[tuple, list[RateRow]] = {}
        for r in sorted(self.rates, key=lambda r: r.effective_from):
            self._by.setdefault((r.segment, r.component), []).append(r)
        self.unverified_used: set[tuple] = set()

    @classmethod
    def from_csv(cls, path: str | Path, brokerage_per_order, **kw) -> "DatedCostModel":
        return cls(load_rates_csv(path), brokerage_per_order, **kw)

    @classmethod
    def from_store(cls, store, brokerage_per_order, **kw) -> "DatedCostModel":
        return cls(rows_from_dicts(store.read("cost_rates").to_pylist()), brokerage_per_order, **kw)

    def _rate(self, segment: str, component: str, on_date: date) -> Decimal:
        for r in self._by.get((segment, component), ()):
            if r.covers(on_date):
                if r.unverified:
                    if not self.allow_unverified:
                        raise CostError(f"{component}/{segment} on {on_date} rests on an UNVERIFIED rate; "
                                        "check it, or build the model with allow_unverified=True and report that in the results")
                    self.unverified_used.add((segment, component, r.effective_from))
                return r.rate
        raise CostRateMissing(f"no {component} rate for {segment} on {on_date}")

    def cost(self, segment: Segment, side: Side, quantity: int, price: Decimal, on_date: date,
             is_exercise: bool = False) -> Decimal:
        if is_exercise:
            raise CostError("exercise costs are not built (settlement is not built yet)")
        if segment not in (Segment.FUT, Segment.OPT):
            raise CostError(f"costs for segment {segment.value} are not built (only FUT and OPT)")
        if quantity <= 0 or price < 0:
            raise CostError(f"bad fill: quantity {quantity} (units), price {price}")
        seg = segment.value
        turnover = Decimal(quantity) * Decimal(price)
        pct = lambda comp, sg: turnover * self._rate(sg, comp, on_date) / Decimal(100)           # noqa: E731
        stt = pct("STT_SELL", seg) if side is Side.SELL else Decimal(0)
        stamp = pct("STAMP_BUY", seg) if side is Side.BUY else Decimal(0)
        exch = pct("EXCH_TXN", f"NSE_{seg}")
        sebi = pct("SEBI_FEE", seg)
        base = self.brokerage_per_order + sebi + exch
        gst = base * self._rate(seg, "GST", on_date) / Decimal(100)
        return _q2(stt + stamp + exch + sebi + self.brokerage_per_order + gst)

    def coverage_report(self, start: date, end: date) -> dict:
        """Which required rates are missing on some day in [start, end], and which stretches rest on UNVERIFIED rates."""
        need = [(s, c) for s in ("FUT", "OPT") for c in ("STT_SELL", "STAMP_BUY", "SEBI_FEE", "GST")] + \
               [("NSE_FUT", "EXCH_TXN"), ("NSE_OPT", "EXCH_TXN")]
        gaps, unverified = [], []
        for seg, comp in need:
            rs = self._by.get((seg, comp), [])
            d = start
            while d <= end:
                hit = next((r for r in rs if r.covers(d)), None)
                if hit is None:
                    nxt = [r.effective_from for r in rs if r.effective_from > d]
                    stop = min(end, (min(nxt) - timedelta(days=1)) if nxt else end)
                    gaps.append((seg, comp, d, stop))
                    d = stop + timedelta(days=1)
                    continue
                stop = end if hit.effective_to is None else min(end, hit.effective_to)
                if hit.unverified:
                    unverified.append((seg, comp, d, stop))
                d = stop + timedelta(days=1)
        return {"gaps": gaps, "unverified": unverified}
