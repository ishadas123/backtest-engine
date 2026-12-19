"""Shared test helpers for engine tests (not a test file)."""
from datetime import date, datetime, timedelta
from decimal import Decimal

from bt.calendar import TradingCalendar
from bt.contracts import Bar, DataTier, Instrument, Order, OrderType, Segment, Side

D1, D2 = date(2026, 3, 4), date(2026, 3, 5)      # Wednesday, Thursday


def calendar(*days):
    return TradingCalendar([dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="")
                            for d in (days or (D1, D2))])


def make_bar(iid, day, hh, mm, o, h=None, l=None, c=None, vol=10):
    o = Decimal(str(o))
    c = Decimal(str(c)) if c is not None else o
    h = Decimal(str(h)) if h is not None else max(o, c)
    l = Decimal(str(l)) if l is not None else min(o, c)
    return Bar(instrument_id=iid, ts=datetime(day.year, day.month, day.day, hh, mm), open=o, high=h, low=l, close=c, volume=vol)


def flat_day(iid, day, price="100.00", n=375):
    t0 = datetime(day.year, day.month, day.day, 9, 15)
    p = Decimal(price)
    return [Bar(iid, t0 + timedelta(minutes=m), p, p, p, p, 10) for m in range(n)]


def ramp_day(iid, day, start="100.00", step="0.10", n=375):
    """Open of minute m = start + m*step; close = open + step/2. Every bar has a different price."""
    t0 = datetime(day.year, day.month, day.day, 9, 15)
    s, st = Decimal(start), Decimal(step)
    out = []
    for m in range(n):
        o = s + st * m
        c = o + st / 2
        out.append(Bar(iid, t0 + timedelta(minutes=m), o, c + Decimal("0.01"), o - Decimal("0.01"), c, 10))
    return out


class FakeProvider:
    def __init__(self, bars_by_instrument):
        self.data = {i: sorted(b, key=lambda x: x.ts) for i, b in bars_by_instrument.items()}

    def data_tier(self):
        return DataTier.B_1M

    def bars(self, instrument_id, start, end, timeframe_minutes):
        assert timeframe_minutes == 1
        return [b for b in self.data.get(instrument_id, []) if start <= b.ts < end]


def inst(iid=1, lot=1, segment=Segment.INDEX, expiry=None, symbol="X"):
    return Instrument(instrument_id=iid, underlying="NIFTY", segment=segment, expiry=expiry, lot_size=lot, tradingsymbol=symbol)


class Script:
    """A strategy that returns scripted orders at given decision times and records what it was shown."""

    def __init__(self, plan=None):
        self.plan = plan or {}          # datetime -> list[Order]
        self.views = []

    def on_bar(self, view):
        self.views.append(view)
        return self.plan.get(view.now, [])


def order(oid, iid=1, side=Side.BUY, qty=1, typ=OrderType.MARKET, limit=None, stop=None, group=None):
    return Order(order_id=oid, instrument_id=iid, side=side, quantity=qty, order_type=typ,
                 limit_price=None if limit is None else Decimal(str(limit)),
                 stop_price=None if stop is None else Decimal(str(stop)), group_id=group)


def at(day, hh, mm):
    return datetime(day.year, day.month, day.day, hh, mm)
