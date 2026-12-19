"""Monthly Iron Fly, and with short_offset above 0 the Monthly Iron Condor (base, no adjustments) on the end-of-day tier. Rules: docs/SPEC_MONTHLY_IRON_FLY.md, Inputs sheet rev 5.

Legs: SELL ATM call and put, BUY call at ATM + wing and put at ATM - wing; lots per leg set by the client.
Timing: decide at the close of the decision day, fill at the open of the entry day (``days_before`` trading days before
expiry); exit decided at the close of the trading day before expiry, filled at the open of expiry day. The engine refuses
positions held to expiry, so nothing is ever held into settlement.
Stop (optional): BUY stop on each sold leg at fill price x (1 + stop_pct/100). On the entry day the engine attaches it to the
actual fill (contracts v1.1, ADR-0004) and watches it against the entry-day bar itself; from the entry-day close on, the
strategy re-places it at every close up to the day before the exit decision (stops last one session), based on the entry-day
open (the same number when slippage is zero). The stop is checked against the DAILY bar's high, so a result is
"daily-bar based": an intraday stop is not tested. stop_mode says what a stop does to the other legs (STOP_MODES below). Stop prices are rounded to paise, not tick.
A month whose legs cannot be priced is skipped with a reason, never filled from a model. No target exit yet (its base is
not decided).
"""
from dataclasses import dataclass
from datetime import date, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Mapping, Sequence

from bt.calendar import CalendarError, TradingCalendar
from bt.chain import (ChainRow, IronFlySelection, SelectionError, entry_and_decision_day, load_chain,
                      pick_iron_fly)
from bt.contracts import BarView, Order, OrderType, Side
from bt.spot import SpotError, spot_on
from bt.store import Store

D = Decimal

# wing_stays: a stopped sold leg is bought back, every other leg stays until the normal exit (its wing is then left open, so the
#             structure is no longer defined-risk and the month can end as a directional bet).
# exit_all:   when a sold leg has been stopped, the strategy decides at that day's close to exit every remaining leg at the NEXT
#             day's open (real prices only; the engine cannot close the wings at the stop moment on daily bars).
STOP_MODES = ("wing_stays", "exit_all")


@dataclass(frozen=True)
class IronFlyParams:
    lots: int
    wing_points: Decimal
    days_before: int
    stop_pct: Decimal | None = None     # percent of each sold leg's entry premium; None = no stop
    stop_mode: str = "wing_stays"       # what a stop does to the rest of the structure (see STOP_MODES)
    short_offset: Decimal = Decimal(0)  # 0 = Iron Fly (sell ATM). Above 0 = Iron Condor: sell ATM +/- offset, wings wing_points beyond

    def __post_init__(self) -> None:
        if self.short_offset < 0:
            raise SelectionError("short_offset must be zero or more")
        if self.lots < 1:
            raise SelectionError("lots must be 1 or more")
        if self.stop_pct is not None and self.stop_pct <= 0:
            raise SelectionError("stop_pct must be above zero (or None for no stop)")
        if self.stop_mode not in STOP_MODES:
            raise SelectionError(f"stop_mode must be one of {STOP_MODES}")
        if self.stop_mode == "exit_all" and self.stop_pct is None:
            raise SelectionError("stop_mode exit_all needs a stop_pct")


@dataclass(frozen=True)
class MonthPlan:
    expiry: date
    entry_day: date | None
    decision_day: date | None
    exit_decision_day: date | None
    spot: Decimal | None
    selection: IronFlySelection | None
    skip_reason: str                    # empty when the month is tradable

    @property
    def ok(self) -> bool:
        return self.selection is not None and self.selection.ok and not self.skip_reason

    def leg_ids(self) -> list[int]:
        s = self.selection
        return [s.sell_call.instrument_id, s.sell_put.instrument_id, s.buy_call.instrument_id, s.buy_put.instrument_id] if self.ok else []


def plan_month(store: Store, cal: TradingCalendar, spots: Mapping[date, Decimal], underlying: str, expiry: date,
               p: IronFlyParams) -> MonthPlan:
    try:
        entry, decision = entry_and_decision_day(cal, expiry, p.days_before)
        exit_decision = _previous_trading_day(cal, expiry)
    except (SelectionError, CalendarError) as e:       # the month is skipped, with the reason
        return MonthPlan(expiry, None, None, None, None, None, f"days: {e}")
    try:
        spot = spot_on(dict(spots), decision)
    except SpotError as e:
        return MonthPlan(expiry, entry, decision, exit_decision, None, None, str(e))
    chain = load_chain(store, underlying, expiry, decision)
    sel = pick_iron_fly(chain, spot, p.wing_points, p.short_offset)
    return MonthPlan(expiry, entry, decision, exit_decision, spot, sel, "" if sel.ok else sel.reason)


def _previous_trading_day(cal: TradingCalendar, d: date) -> date:
    from datetime import timedelta
    x = d - timedelta(days=1)
    while not cal.is_trading_day(x):
        x -= timedelta(days=1)
    return x


class PlannedIronFly:
    """Strategy over pre-selected months. Selection used only data up to each decision day (no look-ahead)."""

    def __init__(self, plans: Sequence[MonthPlan], params: IronFlyParams, decision_time: time = time(15, 30)):
        self.plans = [m for m in plans if m.ok]
        self.p = params
        self.decision_time = decision_time
        self._next_id = 1
        self._premium: dict[tuple[date, int], Decimal] = {}

    def _oid(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def on_bar(self, view: BarView) -> Sequence[Order]:
        if view.now.time() != self.decision_time:
            return []
        day = view.now.date()
        out: list[Order] = []
        for m in self.plans:
            s = m.selection
            grp = f"ironfly:{m.expiry}"
            if day == m.decision_day:
                for leg, side in ((s.sell_call, Side.SELL), (s.sell_put, Side.SELL), (s.buy_call, Side.BUY), (s.buy_put, Side.BUY)):
                    # sold legs carry the stop from the ACTUAL fill price, watched from the entry-day bar itself (contracts v1.1)
                    pct = self.p.stop_pct if side == Side.SELL else None
                    out.append(Order(self._oid(), leg.instrument_id, side, self.p.lots, group_id=grp, attached_stop_pct=pct))
            if m.entry_day is not None and day == m.entry_day:
                for leg in (s.sell_call, s.sell_put):
                    hist = view.history.get(leg.instrument_id, ())
                    if hist and hist[-1].ts.date() == day:
                        self._premium[(m.expiry, leg.instrument_id)] = hist[-1].open
            if day == m.exit_decision_day:
                for leg in (s.sell_call, s.sell_put, s.buy_call, s.buy_put):
                    held = view.positions.get(leg.instrument_id, 0)
                    if held:
                        out.append(Order(self._oid(), leg.instrument_id, Side.SELL if held > 0 else Side.BUY, abs(held), group_id=grp))
            elif self.p.stop_pct is not None and m.entry_day is not None and m.entry_day <= day < m.exit_decision_day:
                if self.p.stop_mode == "exit_all" and any(
                        view.positions.get(leg.instrument_id, 0) == 0 and (m.expiry, leg.instrument_id) in self._premium
                        for leg in (s.sell_call, s.sell_put)):
                    # a sold leg was stopped (entered, premium recorded, now flat): close whatever is left; no new stops this month
                    for leg in (s.sell_call, s.sell_put, s.buy_call, s.buy_put):
                        held = view.positions.get(leg.instrument_id, 0)
                        if held:
                            out.append(Order(self._oid(), leg.instrument_id, Side.SELL if held > 0 else Side.BUY, abs(held), group_id=grp))
                    continue
                for leg in (s.sell_call, s.sell_put):
                    held = view.positions.get(leg.instrument_id, 0)
                    prem = self._premium.get((m.expiry, leg.instrument_id))
                    if held < 0 and prem is not None:
                        stop = (prem * (1 + self.p.stop_pct / 100)).quantize(D("0.01"), rounding=ROUND_HALF_UP)
                        out.append(Order(self._oid(), leg.instrument_id, Side.BUY, -held, OrderType.STOP, stop_price=stop, group_id=grp))
        return out


# ---------------------------------------------------------------------------------------------------- month-by-month runs
@dataclass(frozen=True)
class MonthResult:
    expiry: date
    status: str                 # TRADED, SKIPPED (could not be priced at selection) or FAILED (ran but did not complete cleanly)
    reason: str
    plan: MonthPlan
    trades: tuple = ()
    net_pnl: Decimal = Decimal("0")
    costs: Decimal = Decimal("0")
    fills: tuple = ()          # every fill of the run, for the hand-check report
    orders: tuple = ()


def run_month(store: Store, cal: TradingCalendar, plan: MonthPlan, params: IronFlyParams, cost_model, capital: Decimal) -> MonthResult:
    """One month as its own engine run. A month that ran but did not complete cleanly is FAILED and its trades are NOT used
    (reason given): a leg with no price at entry or exit would otherwise leave a partial structure or a position held into expiry."""
    from bt.contracts import Instrument, OptionType, Segment
    from bt.eod_loader import EodDataProvider
    from bt.engine import Engine, EngineConfig, EngineError
    if not plan.ok:
        return MonthResult(plan.expiry, "SKIPPED", plan.skip_reason or "not tradable", plan)
    ids = plan.leg_ids()
    rows = {r["instrument_id"]: r for r in store.read("instruments", instrument_ids=ids).to_pylist()}
    cat = {i: Instrument(i, r["underlying"], Segment.OPT, r["expiry"], r["strike"], OptionType(r["option_type"]), r["lot_size"], r["tradingsymbol"])
           for i, r in rows.items()}
    eng = Engine(EodDataProvider(store, cal), cat, cost_model, PlannedIronFly([plan], params), cal,
                 EngineConfig(initial_capital=capital, carry_close_orders=True))
    try:
        res = eng.run(plan.decision_day, plan.expiry, ids)
    except EngineError as e:
        return MonthResult(plan.expiry, "FAILED", f"engine refused the run: {e}", plan)
    # entry fills = fills of the strategy's own entry orders (positive ids). A stop attached by the engine (negative id) that fires
    # on the entry day is a normal exit, not part of the entry.
    entry_fills = [f for f in res.fills if f.ts.date() <= plan.entry_day and f.order_id > 0]
    if len(entry_fills) != 4 or {f.ts.date() for f in entry_fills} != {plan.entry_day}:
        have = sorted({(f.instrument_id, str(f.ts.date())) for f in entry_fills})
        return MonthResult(plan.expiry, "FAILED", f"entry was not complete on {plan.entry_day} (a leg had no price that day); fills seen: {have}", plan)
    if any(v != 0 for v in res.final_positions.values()):
        return MonthResult(plan.expiry, "FAILED", f"positions left open: {dict(res.final_positions)}", plan)
    if any(o.status == "PENDING" or o.status == "UNFILLED_AT_END" for o in res.orders):
        return MonthResult(plan.expiry, "FAILED", "an order never filled", plan)
    return MonthResult(plan.expiry, "TRADED", "", plan, tuple(res.trades), sum((t.net_pnl for t in res.trades), Decimal("0")),
                       sum((t.costs for t in res.trades), Decimal("0")), tuple(res.fills), tuple(res.orders))
