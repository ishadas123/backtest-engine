"""Option chain and Iron Fly strike selection from end-of-day prices (rules: docs/SPEC_MONTHLY_IRON_FLY.md).

Timing (end-of-day tier): the strategy decides after the close of the DECISION day, and the orders fill at the open of
the ENTRY day, the next trading day. The entry day is ``days_before`` trading days before the expiry day (expiry day = 0).
Selection therefore uses the decision day's closing prices and the spot at that day's close.

Rules fixed here (owner-approved defaults, 11 Dec 2026):
  * ATM = the listed strike nearest to the spot; an exact tie goes to the LOWER strike (stated, deterministic).
  * Wings are at exactly ATM +/- wing_points. A wing strike that is not listed, or listed but did not trade on the
    decision day, means the month is SKIPPED with a reason. Nothing is snapped to another strike or filled from a model.
  * Prices used are the day's CLOSE (the day's settlement price is carried too, for reference only).
The spot is an INPUT. Where it comes from (index close) is decided by the caller; no spot is invented here.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable

from bt.calendar import TradingCalendar
from bt.store import Store


class SelectionError(Exception):
    pass


@dataclass(frozen=True)
class ChainRow:
    instrument_id: int
    strike: Decimal
    option_type: str          # CE or PE
    expiry: date
    close: Decimal | None     # None = listed but no stored price that day (did not trade)
    settle: Decimal | None
    lot_size: int


def monthly_expiry(expiries: Iterable[date], year: int, month: int) -> date | None:
    """The monthly expiry = the LAST listed expiry date inside the calendar month. None if the month has none.
    Only correct if ``expiries`` holds every expiry of that month (the master must cover the whole month)."""
    inside = [e for e in set(expiries) if e.year == year and e.month == month]
    return max(inside) if inside else None


def entry_and_decision_day(cal: TradingCalendar, expiry: date, days_before: int) -> tuple[date, date]:
    """(entry_day, decision_day): entry is ``days_before`` trading days before expiry; decision is the trading day before it."""
    if days_before < 1:
        raise SelectionError("days_before must be 1 or more")
    if not cal.is_trading_day(expiry):
        raise SelectionError(f"expiry {expiry} is not a trading day in the calendar")
    found: list[date] = []
    d = expiry
    while len(found) < days_before + 1:
        d -= timedelta(days=1)
        if d < cal.first:
            raise SelectionError(f"calendar starts {cal.first}; cannot go {days_before} trading days before {expiry}")
        if cal.is_trading_day(d):
            found.append(d)
    return found[days_before - 1], found[days_before]


def load_chain(store: Store, underlying: str, expiry: date, trade_date: date) -> list[ChainRow]:
    """Every listed option of (underlying, expiry) with its price on trade_date (None if no stored price)."""
    ins = [r for r in store.read("instruments").to_pylist()
           if r["underlying"] == underlying.upper() and r["segment"] == "OPT" and r["expiry"] == expiry]
    if not ins:
        return []
    px = {r["instrument_id"]: r for r in store.read(
        "eod_prices", instrument_ids=[r["instrument_id"] for r in ins],
        start=trade_date, end=trade_date + timedelta(days=1), underlying=underlying.upper()).to_pylist()}
    out = []
    for r in ins:
        p = px.get(r["instrument_id"])
        out.append(ChainRow(r["instrument_id"], r["strike"], r["option_type"], expiry,
                            p["close"] if p else None, p["settle"] if p else None, r["lot_size"]))
    out.sort(key=lambda c: (c.strike, c.option_type))
    return out


def nearest_strike(strikes: Iterable[Decimal], spot: Decimal) -> Decimal:
    s = sorted(set(strikes))
    if not s:
        raise SelectionError("no strikes to choose from")
    return min(s, key=lambda k: (abs(k - spot), k))      # tie -> lower strike


@dataclass(frozen=True)
class IronFlySelection:
    ok: bool
    reason: str                       # empty when ok
    atm: Decimal | None = None
    sell_call: ChainRow | None = None
    sell_put: ChainRow | None = None
    buy_call: ChainRow | None = None
    buy_put: ChainRow | None = None


def _skip(reason: str, atm: Decimal | None = None) -> IronFlySelection:
    return IronFlySelection(False, reason, atm)


def pick_iron_fly(chain: list[ChainRow], spot: Decimal, wing_points: Decimal, short_offset: Decimal = Decimal(0)) -> IronFlySelection:
    """Iron Fly (short_offset 0: sell the ATM call and put) or Iron Condor (short_offset above 0: sell the call at ATM + offset and the
    put at ATM - offset). The wings sit ``wing_points`` beyond the SOLD strikes. Every leg must be listed and have a real price on the
    decision day, otherwise the month is skipped with the reason."""
    if wing_points <= 0:
        raise SelectionError("wing_points must be above zero")
    if short_offset < 0:
        raise SelectionError("short_offset must be zero or more")
    if spot <= 0:
        raise SelectionError("spot must be above zero")
    if not chain:
        return _skip("no options listed for this expiry")
    # ATM is chosen among strikes where BOTH the call and the put traded, so the sold legs have real prices.
    by = {(c.strike, c.option_type): c for c in chain}
    both = [k for k in {c.strike for c in chain}
            if by.get((k, "CE")) and by[(k, "CE")].close is not None and by.get((k, "PE")) and by[(k, "PE")].close is not None]
    if not both:
        return _skip("no strike has both a call and a put price on the decision day")
    atm = nearest_strike(both, spot)
    # if a nearer strike exists but lacks a price, that is reported, not hidden
    nearest_listed = nearest_strike({c.strike for c in chain}, spot)
    if nearest_listed != atm:
        return _skip(f"nearest strike {nearest_listed} to spot {spot} has no price for both call and put", atm)
    legs = {}
    sold = {"sell_call": (atm + short_offset, "CE"), "sell_put": (atm - short_offset, "PE")}
    if short_offset == 0:
        legs["sell_call"], legs["sell_put"] = by[(atm, "CE")], by[(atm, "PE")]
    else:
        for name, (strike, typ) in sold.items():
            c = by.get((strike, typ))
            if c is None:
                return _skip(f"sold {typ} strike {strike} is not listed", atm)
            if c.close is None:
                return _skip(f"sold {typ} strike {strike} is listed but has no price on the decision day (did not trade)", atm)
            legs[name] = c
    for name, strike, typ in (("buy_call", sold["sell_call"][0] + wing_points, "CE"), ("buy_put", sold["sell_put"][0] - wing_points, "PE")):
        c = by.get((strike, typ))
        if c is None:
            return _skip(f"wing {typ} strike {strike} is not listed", atm)
        if c.close is None:
            return _skip(f"wing {typ} strike {strike} is listed but has no price on the decision day (did not trade)", atm)
        legs[name] = c
    return IronFlySelection(True, "", atm, legs["sell_call"], legs["sell_put"], legs["buy_call"], legs["buy_put"])


def monthly_expiry_checked(expiries: Iterable[date], excluded: Iterable[date], year: int, month: int) -> tuple[date | None, str]:
    """Like monthly_expiry, but refuses to guess when contracts of the month were LEFT OUT of the master (``excluded`` holds
    their expiry dates, from instrument_problems.csv). Returns (expiry, "") or (None, reason)."""
    inside = {e for e in expiries if (e.year, e.month) == (year, month)}
    left_out = {e for e in excluded if (e.year, e.month) == (year, month)}
    if not inside and not left_out:
        return None, "no expiry listed in the instrument master for this month"
    if not inside:
        return None, f"every contract of this month's expiries was left out of the master (lot size changed during its life): {sorted(left_out)[-1]}"
    last = max(inside)
    if left_out and max(left_out) > last:
        return None, (f"the month's last expiry {max(left_out)} was left out of the master (lot size changed during its life), "
                      f"so {last} cannot be taken as the monthly expiry")
    return last, ""
