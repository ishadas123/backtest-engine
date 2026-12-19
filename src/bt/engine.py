"""Event-driven backtest engine (MVP items 5, 6, 8).

How a run works (every rule has a test):
  1. For each trading day in the calendar, 1-minute bars are loaded for the run's instruments.
  2. Time moves forward minute by minute. A strategy is called when a bar of ITS timeframe closes
     (every `timeframe_minutes`, anchored at the session start). It is shown closed bars only: BarView.now is the
     end of the last closed bar and no bar that ends after `now` is in the history.
  3. Orders it returns are queued with created_bar_ts = now. They fill on the first 1-minute bar that STARTS at
     or after `now` (the next bar), at the price rules in fills.py. Costs come from the cost model, called in UNITS
     (lots x lot size). Quantity everywhere else is in LOTS.
  4. LIMIT and STOP orders still open at the session end are cancelled (contracts v1). MARKET orders carry over
     to the next session's first bar, because "an order created on bar N fills on bar N+1".
  5. Orders sharing a group_id that starts with "oco:" are one-cancels-other. If a stop and a target are both
     reached inside the same 1-minute bar the real order is unknowable from candles, so `tie_rule` decides:
     STOP_FIRST (default, the less favourable outcome; PROPOSAL awaiting owner approval, O17). Every such bar is
     listed in RunResult.same_bar_ties.
  6. Holding an option or future into its expiry day-end raises an error. Settlement is not built yet, and the
     engine will not guess a PnL.

Not built yet: expiry settlement, margin, the dated cost table, multi-day (GTC) stop orders.
"""
from __future__ import annotations

import dataclasses
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Callable, Mapping, Sequence

from bt.calendar import TradingCalendar
from bt.contracts import (Bar, BarView, CostModel, DataProvider, Fill, Instrument, Order, OrderType,
                          PriceOrigin, Segment, Side, Strategy)
from bt.fills import FillError, fill_price, q2, validate_order
from bt.portfolio import SimplePortfolio, TradeRecord
from bt.resample import ALLOWED_MINUTES, resample


class EngineError(Exception):
    pass


STOP_FIRST, TARGET_FIRST = "STOP_FIRST", "TARGET_FIRST"


@dataclass(frozen=True)
class EngineConfig:
    timeframe_minutes: int = 1
    slippage_pct: Decimal = Decimal("0")
    slippage_points: Decimal = Decimal("0")
    initial_capital: Decimal = Decimal("0")
    history_bars: int = 500
    tie_rule: str = STOP_FIRST
    # End-of-day tier: the only decision time is the session close, so a limit/stop order created AT the close has no chance
    # to act in that session. True lets it live through the NEXT session only (then it is cancelled like any other).
    # False (default) keeps the v1 rule: unfilled limit/stop orders are cancelled at their session's end.
    carry_close_orders: bool = False

    def __post_init__(self) -> None:
        if self.timeframe_minutes not in ALLOWED_MINUTES:
            raise EngineError(f"timeframe_minutes must be one of {ALLOWED_MINUTES}")
        if self.tie_rule not in (STOP_FIRST, TARGET_FIRST):
            raise EngineError("tie_rule must be STOP_FIRST or TARGET_FIRST")
        if self.slippage_pct < 0 or self.slippage_points < 0:
            raise EngineError("slippage cannot be negative")


@dataclass
class OrderRecord:
    order: Order
    status: str                     # FILLED, CANCELLED_SESSION_END, CANCELLED_OCO, UNFILLED_AT_END
    fill_ts: datetime | None = None
    fill_price: Decimal | None = None


@dataclass
class RunResult:
    fills: list[Fill]
    trades: list[TradeRecord]
    equity_curve: list[tuple[datetime, Decimal]]
    orders: list[OrderRecord]
    final_positions: dict[int, int]
    same_bar_ties: list[tuple[datetime, str]]
    days_run: list[date]
    total_costs: Decimal


def _to_bar(iid: int, b: dict) -> Bar:
    return Bar(instrument_id=iid, ts=b["ts"], open=b["open"], high=b["high"], low=b["low"], close=b["close"],
               volume=b["volume"], oi=b["oi"], origin=PriceOrigin(b["origin"]))


def _row(b: Bar) -> dict:
    return dict(ts=b.ts, open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume, oi=b.oi,
                origin=b.origin.value)


class Engine:
    def __init__(self, provider: DataProvider, instruments: Mapping[int, Instrument], cost_model: CostModel,
                 strategy: Strategy, calendar: TradingCalendar, config: EngineConfig = EngineConfig()):
        self.provider, self.instruments, self.cost_model = provider, dict(instruments), cost_model
        self.strategy, self.calendar, self.cfg = strategy, calendar, config

    # ------------------------------------------------------------------ run
    def run(self, start: date, end: date, instrument_ids: Sequence[int]) -> RunResult:
        for iid in instrument_ids:
            if iid not in self.instruments:
                raise EngineError(f"instrument {iid} is not in the instrument catalog")
        cfg = self.cfg
        pf = SimplePortfolio(self.instruments, cfg.initial_capital)
        fills: list[Fill] = []
        records: list[OrderRecord] = []
        pending: list[OrderRecord] = []
        seen_ids: set[int] = set()
        ties: list[tuple[datetime, str]] = []
        last_close: dict[int, Decimal] = {}
        history: dict[int, deque[Bar]] = {i: deque(maxlen=cfg.history_bars) for i in instrument_ids}
        days = list(self.calendar.trading_days(start, end))

        for day in days:
            sess = self.calendar.session(day)
            s0, s1 = (time(*map(int, x.split(":"))) for x in sess)
            d0, d1 = datetime.combine(day, s0), datetime.combine(day, s1)
            by_inst: dict[int, dict[datetime, Bar]] = {}
            tf_bars: dict[int, list[dict]] = {}
            for iid in instrument_ids:
                bars = list(self.provider.bars(iid, d0, d1, 1))
                by_inst[iid] = {b.ts: b for b in bars}
                rows = [_row(b) for b in bars]
                tf_bars[iid] = resample(rows, cfg.timeframe_minutes, session_start=s0, session_end=s1) if rows else []
            closing: dict[datetime, list[tuple[int, dict]]] = defaultdict(list)
            for iid, bl in tf_bars.items():
                for b in bl:
                    closing[b["close_time"]].append((iid, b))
            events: list[tuple[datetime, int, str]] = []
            minutes = sorted({t for d in by_inst.values() for t in d})
            events += [(t, 1, "bar") for t in minutes] + [(c, 0, "decision") for c in closing]
            events.sort()

            for t, _, kind in events:
                if kind == "bar":
                    self._process_bar(t, by_inst, pending, pf, fills, last_close, ties, records)
                    continue
                for iid, b in closing[t]:
                    history[iid].append(_to_bar(iid, b))
                self._mark(pf, t, last_close)
                view = BarView(now=t, history={i: tuple(h) for i, h in history.items()}, positions=pf.positions())
                for o in self.strategy.on_bar(view) or ():
                    self._accept(o, t, instrument_ids, seen_ids, pending, records)
            # end of the session
            for rec in list(pending):
                if rec.order.order_type in (OrderType.LIMIT, OrderType.STOP):
                    if cfg.carry_close_orders and rec.order.created_bar_ts >= d1:
                        continue
                    rec.status = "CANCELLED_SESSION_END"
                    pending.remove(rec)
            self._expiry_check(day, pf)
            self._mark(pf, d1, last_close)

        for rec in pending:
            rec.status = "UNFILLED_AT_END"
        return RunResult(fills=fills, trades=pf.trades, equity_curve=pf.curve, orders=records,
                         final_positions=pf.positions(), same_bar_ties=ties, days_run=days,
                         total_costs=pf.total_costs)

    # ------------------------------------------------------------------ helpers
    def _accept(self, o: Order, now: datetime, ids: Sequence[int], seen: set[int],
                pending: list[OrderRecord], records: list[OrderRecord]) -> None:
        if o.instrument_id not in ids:
            raise EngineError(f"order {o.order_id}: instrument {o.instrument_id} is not part of this run")
        if o.order_id in seen:
            raise EngineError(f"duplicate order_id {o.order_id}")
        try:
            validate_order(o)
        except FillError as e:
            raise EngineError(str(e)) from None
        seen.add(o.order_id)
        rec = OrderRecord(order=dataclasses.replace(o, created_bar_ts=now), status="PENDING")
        pending.append(rec)
        records.append(rec)

    def _mark(self, pf: SimplePortfolio, ts: datetime, last_close: Mapping[int, Decimal]) -> None:
        held = pf.positions()
        if all(i in last_close for i in held):
            pf.mark(ts, last_close)

    def _order_key(self, rec: OrderRecord) -> tuple[int, int]:
        t = rec.order.order_type
        if t == OrderType.MARKET:
            rank = 0
        elif self.cfg.tie_rule == STOP_FIRST:
            rank = 1 if t == OrderType.STOP else 2
        else:
            rank = 1 if t == OrderType.LIMIT else 2
        return rank, rec.order.order_id

    def _apply_fill(self, rec: OrderRecord, price: Decimal, t: datetime, iid: int, pf: SimplePortfolio,
                    fills: list[Fill], pending: list[OrderRecord]) -> None:
        o = rec.order
        units = o.quantity * self.instruments[iid].lot_size
        costs = self.cost_model.cost(self.instruments[iid].segment, o.side, units, price, t.date())
        fill = Fill(order_id=o.order_id, instrument_id=iid, ts=t, side=o.side, quantity=o.quantity, price=price, costs=costs)
        pf.apply_fill(fill)
        fills.append(fill)
        rec.status, rec.fill_ts, rec.fill_price = "FILLED", t, price
        pending.remove(rec)

    def _process_bar(self, t: datetime, by_inst: Mapping[int, Mapping[datetime, Bar]],
                     pending: list[OrderRecord], pf: SimplePortfolio, fills: list[Fill],
                     last_close: dict[int, Decimal], ties: list[tuple[datetime, str]],
                     records: list[OrderRecord]) -> None:
        for iid, bars in by_inst.items():
            bar = bars.get(t)
            if bar is None:
                continue
            eligible = sorted((r for r in pending if r.order.instrument_id == iid and r.order.created_bar_ts <= t),
                              key=self._order_key)
            triggered_groups: dict[str, int] = defaultdict(int)
            children: list[OrderRecord] = []
            for rec in eligible:
                if rec.status != "PENDING":
                    continue
                o = rec.order
                price = fill_price(o, bar, self.cfg.slippage_pct, self.cfg.slippage_points)
                if price is None:
                    continue
                if o.group_id and o.group_id.startswith("oco:"):
                    triggered_groups[o.group_id] += 1
                self._apply_fill(rec, price, t, iid, pf, fills, pending)
                if o.attached_stop_pct is not None:
                    children.append(self._attach_stop(rec, price, t, pending, records))
                if o.group_id and o.group_id.startswith("oco:"):
                    for other in list(pending):
                        if other.order.group_id == o.group_id and other is not rec:
                            if other.status == "PENDING" and fill_price(other.order, bar) is not None \
                                    and other.order.instrument_id == iid and other.order.created_bar_ts <= t:
                                ties.append((t, o.group_id))
                            other.status = "CANCELLED_OCO"
                            pending.remove(other)
            # protective stops attached to fills on THIS bar are watched against this same bar (v1.1, ADR-0004)
            for child in children:
                price = fill_price(child.order, bar, self.cfg.slippage_pct, self.cfg.slippage_points)
                if price is not None:
                    self._apply_fill(child, price, t, iid, pf, fills, pending)
            last_close[iid] = bar.close

    def _attach_stop(self, rec: OrderRecord, fill: Decimal, t: datetime, pending: list[OrderRecord],
                     records: list[OrderRecord]) -> OrderRecord:
        o = rec.order
        k = o.attached_stop_pct / Decimal(100)
        stop = q2(fill * (1 + k)) if o.side == Side.SELL else q2(fill * (1 - k))
        if stop <= 0:
            raise EngineError(f"order {o.order_id}: attached stop price {stop} is not above zero")
        child = Order(order_id=-o.order_id, instrument_id=o.instrument_id, side=Side.BUY if o.side == Side.SELL else Side.SELL,
                      quantity=o.quantity, order_type=OrderType.STOP, stop_price=stop, created_bar_ts=t, group_id=o.group_id)
        crec = OrderRecord(child, "PENDING")
        pending.append(crec)
        records.append(crec)
        return crec

    def _expiry_check(self, day: date, pf: SimplePortfolio) -> None:
        for iid, lots in pf.positions().items():
            inst = self.instruments[iid]
            if inst.expiry is not None and day >= inst.expiry and inst.segment in (Segment.OPT, Segment.FUT):
                raise EngineError(f"position of {lots} lots in instrument {iid} held to its expiry {inst.expiry}: "
                                  "expiry settlement is not implemented, so the engine refuses to guess a PnL")
