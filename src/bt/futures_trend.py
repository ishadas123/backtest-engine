"""Sample index-futures strategy: NIFTY monthly futures, long-or-flat on a simple moving average of the spot close.

RULE (end-of-day tier, daily bars): at the close of every trading day d (the 15:30 decision) compute the simple average of the spot
closes of the last ``sma_days`` trading days INCLUDING d (spot table only, nothing after d). Signal is LONG when spot(d) is strictly above
that average, otherwise FLAT (also FLAT when fewer than ``sma_days`` closes exist or spot(d) is missing). The wanted position is
``lots`` long in the FRONT contract: the earliest monthly expiry e with d strictly before the day before e (so a contract is never held
into its expiry day; on that earlier day the position rolls to the next contract). Orders decided at the close fill at the next open.
On the last decision day the strategy asks for flat, so the run ends with no open position.
A month with no usable contract (the front expiry is more than ``MAX_FRONT_DAYS`` calendar days away, which means a monthly contract is
missing from the master) is NOT traded: the strategy stays flat there and the day is logged with that reason.
Not modelled: margin, funding, intraday moves, slippage beyond the engine setting. Results are daily-bar based.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Mapping, Sequence

from bt.calendar import CalendarError, TradingCalendar
from bt.contracts import BarView, Instrument, Order, Segment, Side

D = Decimal
MAX_FRONT_DAYS = 45


class FuturesTrendError(Exception):
    pass


@dataclass(frozen=True)
class FuturesTrendParams:
    lots: int
    sma_days: int

    def __post_init__(self) -> None:
        if self.lots < 1:
            raise FuturesTrendError("lots must be 1 or more")
        if self.sma_days < 2:
            raise FuturesTrendError("sma_days must be 2 or more")


def previous_trading_day(cal: TradingCalendar, d: date) -> date:
    x = d - timedelta(days=1)
    while not cal.is_trading_day(x):
        x -= timedelta(days=1)
    return x


def front_contract(expiries: Sequence[date], day: date, cal: TradingCalendar) -> tuple[date | None, str]:
    """The contract to hold on ``day``: the earliest expiry e with day < previous trading day of e. (None, reason) when there is none or
    when it is more than MAX_FRONT_DAYS away (a monthly contract is then missing from the master)."""
    for e in sorted(expiries):
        if e <= day:
            continue
        try:
            exit_decision = previous_trading_day(cal, e)
        except CalendarError as ex:
            return None, f"calendar cannot place expiry {e}: {ex}"
        if day < exit_decision:
            if (e - day).days > MAX_FRONT_DAYS:
                return None, f"front expiry {e} is {(e - day).days} days away: a monthly contract is missing from the master"
            return e, ""
    return None, "no futures contract listed for a later expiry"


def signal_long(spots: Mapping[date, Decimal], day: date, sma_days: int) -> tuple[bool, str]:
    """LONG when spot(day) is strictly above the simple average of the last ``sma_days`` closes up to and including ``day``."""
    if day not in spots:
        return False, "no spot close for the day"
    dates = sorted(d for d in spots if d <= day)[-sma_days:]
    if len(dates) < sma_days:
        return False, f"only {len(dates)} spot closes so far (need {sma_days})"
    avg = sum((spots[d] for d in dates), D(0)) / sma_days
    return spots[day] > avg, f"spot {spots[day]} vs average {avg.quantize(D('0.01'))}"


def usable_contracts(expiry_to_id: Mapping[date, int], last_price_date: Mapping[int, date], cal: TradingCalendar,
                     data_end: date) -> tuple[dict[date, int], list[tuple[date, date | None, str]]]:
    """Drops contracts that cannot be traded. A contract that has no price rows, or whose last price row is before the day before its
    expiry (and before the end of the stored data), stopped trading early: its orders would never fill. The data shows this for the
    NIFTY 25 Sep 2025 contract, which stops on 31 Jul 2025 while the 30 Sep 2025 contract starts on 1 Aug 2025 (consistent with the
    monthly expiry moving from Thursday to Tuesday). Returns (usable expiry -> id, [(expiry, last price date, reason)])."""
    usable: dict[date, int] = {}
    dropped: list[tuple[date, date | None, str]] = []
    for e, iid in sorted(expiry_to_id.items()):
        last = last_price_date.get(iid)
        if last is None:
            dropped.append((e, None, "no price rows"))
            continue
        try:
            need = min(previous_trading_day(cal, e), data_end)
        except CalendarError:
            need = data_end
        if last < need:
            dropped.append((e, last, f"stopped trading on {last}, before {need}"))
        else:
            usable[e] = iid
    return usable, dropped


@dataclass
class DayLog:
    day: date
    long_signal: bool
    note: str
    wanted_expiry: date | None
    held_expiries: tuple


class FuturesTrend:
    def __init__(self, contracts: Mapping[date, int], spots: Mapping[date, Decimal], params: FuturesTrendParams,
                 cal: TradingCalendar, last_decision_day: date, decision_time: time = time(15, 30)):
        self.contracts = dict(contracts)               # expiry -> instrument id
        self.spots, self.p, self.cal = dict(spots), params, cal
        self.last_decision_day, self.decision_time = last_decision_day, decision_time
        self.by_id = {i: e for e, i in self.contracts.items()}
        self._next_id = 1
        self._inflight: list[tuple[int, int, int]] = []    # (instrument, position when the order was issued, signed lots ordered)
        self.log: list[DayLog] = []

    def _oid(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def on_bar(self, view: BarView) -> Sequence[Order]:
        if view.now.time() != self.decision_time:
            return []
        day = view.now.date()
        if day > self.last_decision_day:
            return []
        is_long, note = signal_long(self.spots, day, self.p.sma_days)
        wanted: int | None = None
        wanted_exp: date | None = None
        if is_long and day < self.last_decision_day:
            wanted_exp, why = front_contract(list(self.contracts), day, self.cal)
            if wanted_exp is None:
                note += f"; no trade: {why}"
            else:
                wanted = self.contracts[wanted_exp]
        # Orders issued earlier whose fill is not visible yet still count as held (never issue the same order twice).
        self._inflight = [(i, base, d) for i, base, d in self._inflight if view.positions.get(i, 0) != base + d]
        eff = {i: lots for i, lots in view.positions.items() if i in self.by_id}
        for i, _, d in self._inflight:
            eff[i] = eff.get(i, 0) + d
        held = {i: lots for i, lots in eff.items() if lots != 0}
        out: list[Order] = []
        for iid, lots in sorted(held.items()):
            if iid != wanted:
                out.append(Order(self._oid(), iid, Side.SELL if lots > 0 else Side.BUY, abs(lots)))
                self._inflight.append((iid, view.positions.get(iid, 0), -lots))
        if wanted is not None and wanted not in held:
            out.append(Order(self._oid(), wanted, Side.BUY, self.p.lots))
            self._inflight.append((wanted, view.positions.get(wanted, 0), self.p.lots))
        self.log.append(DayLog(day, is_long, note, wanted_exp, tuple(sorted(self.by_id[i] for i in held))))
        return out


@dataclass(frozen=True)
class FuturesTrendResult:
    status: str                 # DONE or FAILED
    reason: str
    trades: tuple = ()
    equity_curve: tuple = ()
    total_costs: Decimal = D(0)
    log: tuple = ()
    orders: tuple = ()
    fills: tuple = ()
    excluded: tuple = ()        # contracts dropped because they stopped trading early: (expiry, last price date, reason)


def run_futures_trend(store, cal: TradingCalendar, spots: Mapping[date, Decimal], underlying: str, first_day: date, last_day: date,
                      params: FuturesTrendParams, cost_model, capital: Decimal) -> FuturesTrendResult:
    """Runs the strategy over [first_day, last_day] (the last DECISION day; the final exit fills at the next trading day's open).
    The run FAILS (and its trades are not to be used) if a position is left open or an order never filled."""
    from bt.eod_loader import EodDataProvider
    from bt.engine import Engine, EngineConfig, EngineError
    rows = [r for r in store.read("instruments").to_pylist()
            if r["underlying"] == underlying and r["segment"] == Segment.FUT.value and r["expiry"] is not None and r["expiry"] > first_day]
    contracts: dict[date, int] = {}
    for r in rows:
        if r["expiry"] in contracts:
            return FuturesTrendResult("FAILED", f"two futures contracts for expiry {r['expiry']}")
        contracts[r["expiry"]] = r["instrument_id"]
    if not contracts:
        return FuturesTrendResult("FAILED", "no futures contracts in the instrument master for this period")
    last_date: dict[int, date] = {}
    for r in store.read("eod_prices", instrument_ids=sorted(contracts.values()), columns=["instrument_id", "trade_date", "open"]).to_pylist():
        if r["open"] > 0 and (r["instrument_id"] not in last_date or r["trade_date"] > last_date[r["instrument_id"]]):
            last_date[r["instrument_id"]] = r["trade_date"]
    if not last_date:
        return FuturesTrendResult("FAILED", "no futures prices stored for this period")
    contracts, dropped = usable_contracts(contracts, last_date, cal, max(last_date.values()))
    excluded = tuple(dropped)
    if not contracts:
        return FuturesTrendResult("FAILED", "no tradable futures contract", excluded=excluded)
    end_run = next(iter(_days_after(cal, last_day, 1)), None)
    if end_run is None:
        return FuturesTrendResult("FAILED", f"the calendar has no trading day after {last_day}")
    cat = {r["instrument_id"]: Instrument(r["instrument_id"], r["underlying"], Segment.FUT, r["expiry"], None, None, r["lot_size"],
                                          r["tradingsymbol"]) for r in rows if r["instrument_id"] in set(contracts.values())}
    strat = FuturesTrend(contracts, spots, params, cal, last_day)
    eng = Engine(EodDataProvider(store, cal), cat, cost_model, strat, cal, EngineConfig(initial_capital=capital))
    try:
        res = eng.run(first_day, end_run, sorted(cat))
    except EngineError as e:
        return FuturesTrendResult("FAILED", f"engine refused the run: {e}", log=tuple(strat.log), excluded=excluded)
    if any(v != 0 for v in res.final_positions.values()):
        return FuturesTrendResult("FAILED", f"positions left open: {dict(res.final_positions)}", log=tuple(strat.log), excluded=excluded)
    bad = [o for o in res.orders if o.status in ("PENDING", "UNFILLED_AT_END")]
    if bad:
        return FuturesTrendResult("FAILED", f"{len(bad)} order(s) never filled (no price on the next day?): first is order {bad[0].order.order_id}",
                                  log=tuple(strat.log), excluded=excluded)
    late = [o for o in res.orders if o.fill_ts is not None and o.order.created_bar_ts is not None
            and o.fill_ts.date() != next(iter(_days_after(cal, o.order.created_bar_ts.date(), 1)), None)]
    if late:
        o = late[0]
        return FuturesTrendResult("FAILED", f"order {o.order.order_id} was decided on {o.order.created_bar_ts.date()} but filled on "
                                  f"{o.fill_ts.date()}, not the next trading day (the contract had no price on the next day); "
                                  f"{len(late)} order(s) affected", log=tuple(strat.log), orders=tuple(res.orders), excluded=excluded)
    return FuturesTrendResult("DONE", "", tuple(res.trades), tuple(res.equity_curve), res.total_costs, tuple(strat.log),
                              tuple(res.orders), tuple(res.fills), excluded)


def _days_after(cal: TradingCalendar, d: date, n: int):
    out = []
    x = d
    for _ in range(40):
        x += timedelta(days=1)
        if cal.covers(x) and cal.is_trading_day(x):
            out.append(x)
            if len(out) == n:
                break
    return out
