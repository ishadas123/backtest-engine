"""Golden test: a four-leg iron-fly-shaped trade run through the engine with the dated cost model.

Every expected number below was calculated by hand (exact fractions, a separate script that does not import bt) from the
prices written in this file. The data is SYNTHETIC. It tests the engine's arithmetic and order handling. It says nothing
about Nifty prices, the Monthly Iron Fly's rules (spec not approved) or real lot sizes: 75 is a test value, and so is the
brokerage of 20 per order (the owner's real brokerage is not known yet, O33).

Scenario, 4 Mar 2026, 1-minute candles, strategy sees 1-minute bars, 2 lots of 75 units = 150 units per leg:
  09:30 fills at the open of the 09:30 bar: sell call 100.00, sell put 90.00, buy call wing 20.00, buy put wing 15.00
  09:31 strategy places a BUY stop at 130.00 on the sold call (30 percent of its 100.00 premium)
  10:00 the sold call's bar runs 100 -> high 131.00; the stop fills at 130.00 (open 100 is below the stop, so the stop price)
  15:20 strategy closes the other three legs at the open of the 15:20 bar: sold put 70.00, call wing 40.00, put wing 12.00
Costs (NSE options, 4 Mar 2026): STT 0.10 pct sell side, stamp 0.003 pct buy side, exchange 0.03553 pct, SEBI 0.0001 pct,
brokerage 20 per fill, GST 18 pct of (brokerage + SEBI + exchange); each fill rounded to paise half up.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from bt.contracts import Bar, OrderType, Segment, Side
from bt.costs import DatedCostModel
from bt.engine import Engine, EngineConfig
from helpers_engine import FakeProvider, Script, at, calendar, inst, order

DAY = date(2026, 3, 4)
EXPIRY = date(2026, 3, 26)
RATES = Path(__file__).resolve().parents[1] / "reference" / "cost_rates.csv"
SC, SP, LC, LP = 1, 2, 3, 4          # sold call, sold put, long call wing, long put wing
D = Decimal


def series(iid, steps, special=None):
    """One bar per minute 09:15 to 15:29. steps = [(hh, mm, price)] sorted: flat o=h=l=c from that minute on.
    special = {(hh, mm): (o, h, l, c)} overrides one bar."""
    special = special or {}
    out, price = [], None
    t0 = datetime(DAY.year, DAY.month, DAY.day, 9, 15)
    for m in range(375):
        ts = t0 + timedelta(minutes=m)
        for hh, mm, p in steps:
            if (ts.hour, ts.minute) >= (hh, mm):
                price = D(str(p))
        o, h, l, c = (D(str(x)) for x in special[(ts.hour, ts.minute)]) if (ts.hour, ts.minute) in special else (price,) * 4
        out.append(Bar(iid, ts, o, h, l, c, 10))
    return out


def data():
    return {
        SC: series(SC, [(9, 15, "100.00"), (10, 1, "125.00")], {(10, 0): ("100.00", "131.00", "100.00", "125.00")}),
        SP: series(SP, [(9, 15, "90.00"), (11, 0, "70.00")]),
        LC: series(LC, [(9, 15, "20.00"), (10, 0, "40.00")]),
        LP: series(LP, [(9, 15, "15.00"), (14, 0, "12.00")]),
    }


def instruments():
    return {i: inst(i, lot=75, segment=Segment.OPT, expiry=EXPIRY, symbol=s) for i, s in
            ((SC, "SC"), (SP, "SP"), (LC, "LC"), (LP, "LP"))}


def plan():
    return {
        at(DAY, 9, 30): [order(1, SC, Side.SELL, 2), order(2, SP, Side.SELL, 2), order(3, LC, Side.BUY, 2), order(4, LP, Side.BUY, 2)],
        at(DAY, 9, 31): [order(5, SC, Side.BUY, 2, OrderType.STOP, stop="130.00")],
        at(DAY, 15, 20): [order(6, SP, Side.BUY, 2), order(7, LC, Side.SELL, 2), order(8, LP, Side.SELL, 2)],
    }


@pytest.fixture(scope="module")
def result():
    cost = DatedCostModel.from_csv(RATES, brokerage_per_order=20)
    eng = Engine(FakeProvider(data()), instruments(), cost, Script(plan()), calendar(DAY),
                 EngineConfig(timeframe_minutes=1, initial_capital=D("100000")))
    return eng.run(DAY, DAY, [SC, SP, LC, LP])


def test_fill_times_prices_and_sides(result):
    got = {f.order_id: (f.ts, f.instrument_id, f.side, f.quantity, f.price) for f in result.fills}
    assert got == {
        1: (at(DAY, 9, 30), SC, Side.SELL, 2, D("100.00")),
        2: (at(DAY, 9, 30), SP, Side.SELL, 2, D("90.00")),
        3: (at(DAY, 9, 30), LC, Side.BUY, 2, D("20.00")),
        4: (at(DAY, 9, 30), LP, Side.BUY, 2, D("15.00")),
        5: (at(DAY, 10, 0), SC, Side.BUY, 2, D("130.00")),       # stop price, not the bar's high 131 or close 125
        6: (at(DAY, 15, 20), SP, Side.BUY, 2, D("70.00")),
        7: (at(DAY, 15, 20), LC, Side.SELL, 2, D("40.00")),
        8: (at(DAY, 15, 20), LP, Side.SELL, 2, D("12.00")),
    }
    assert len(result.fills) == 8


def test_cost_of_every_fill_matches_the_hand_calculation(result):
    # 150 units x price = turnover; e.g. order 1: turnover 15,000: STT 15.00 + exchange 5.3295 + SEBI 0.015 + brokerage 20.00
    # + GST 0.18 x (20 + 0.015 + 5.3295) = 4.56201 -> 44.90651 -> 44.91
    assert {f.order_id: f.costs for f in result.fills} == {
        1: D("44.91"), 2: D("42.78"), 3: D("24.95"), 4: D("24.61"),
        5: D("32.38"), 6: D("28.33"), 7: D("32.12"), 8: D("26.16"),
    }
    assert result.total_costs == D("256.24")


def test_each_leg_is_a_trade_with_hand_calculated_pnl(result):
    by = {t.instrument_id: t for t in result.trades}
    assert set(by) == {SC, SP, LC, LP} and len(result.trades) == 4
    expect = {                                   # gross = price move x 150 units
        SC: ("SHORT", D("100.00"), D("130.00"), D("-4500.00"), D("77.29"), D("-4577.29")),
        SP: ("SHORT", D("90.00"), D("70.00"), D("3000.00"), D("71.11"), D("2928.89")),
        LC: ("LONG", D("20.00"), D("40.00"), D("3000.00"), D("57.07"), D("2942.93")),
        LP: ("LONG", D("15.00"), D("12.00"), D("-450.00"), D("50.77"), D("-500.77")),
    }
    for iid, (direction, ent, ex, gross, costs, net) in expect.items():
        t = by[iid]
        assert (t.direction, t.entry_price, t.exit_price, t.lots) == (direction, ent, ex, 2)
        assert (t.gross_pnl, t.costs, t.net_pnl) == (gross, costs, net)
    assert by[SC].exit_ts == at(DAY, 10, 0) and by[SP].exit_ts == at(DAY, 15, 20)
    assert sum(t.gross_pnl for t in result.trades) == D("1050.00")
    assert sum(t.net_pnl for t in result.trades) == D("793.76")


def test_book_is_flat_and_equity_ends_at_capital_plus_net_pnl(result):
    assert result.final_positions == {}
    assert all(r.status == "FILLED" for r in result.orders)
    assert result.equity_curve[-1][1] == D("100793.76")      # 100,000 + 1,050.00 gross - 256.24 costs


def test_stop_is_not_active_before_it_is_placed_and_only_the_triggered_bar_fills_it(result):
    # the sold call reaches 131.00 only at 10:00; before that its bars sit at 100.00, so the stop at 130.00 cannot fill earlier
    stop_fill = next(f for f in result.fills if f.order_id == 5)
    assert stop_fill.ts == at(DAY, 10, 0)
