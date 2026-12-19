from datetime import datetime
from decimal import Decimal

import pytest

from bt.contracts import Fill, Side
from bt.portfolio import PortfolioError, SimplePortfolio
from helpers_engine import D1, at, inst

T = lambda m: at(D1, 9, m)          # noqa: E731


def fill(oid, side, lots, price, costs="0", ts=None, iid=1):
    return Fill(order_id=oid, instrument_id=iid, ts=ts or T(20), side=side, quantity=lots, price=Decimal(price), costs=Decimal(costs))


def pf(lot=25, capital="100000"):
    return SimplePortfolio({1: inst(1, lot=lot), 2: inst(2, lot=1)}, capital)


def test_long_round_trip_hand_calculation_in_lots_and_units():
    p = pf(lot=25)
    p.apply_fill(fill(1, Side.BUY, 2, "100.00", "5.00", T(20)))
    p.apply_fill(fill(2, Side.SELL, 2, "101.50", "5.075", T(30)))
    (t,) = p.trades
    assert t.gross_pnl == Decimal("75.00")                       # (101.5 - 100) x 2 lots x 25 units
    assert t.costs == Decimal("10.075") and t.net_pnl == Decimal("64.925")
    assert t.direction == "LONG" and t.lots == 2 and t.entry_ts == T(20) and t.exit_ts == T(30)
    assert p.positions() == {} and p.equity({}) == Decimal("100064.925")


def test_short_round_trip_profits_when_price_falls():
    p = pf(lot=75)
    p.apply_fill(fill(1, Side.SELL, 1, "200.00"))
    p.apply_fill(fill(2, Side.BUY, 1, "180.00"))
    (t,) = p.trades
    assert t.direction == "SHORT" and t.gross_pnl == Decimal("1500.00")        # 20 x 75


def test_average_price_across_two_entries_and_partial_close():
    p = pf(lot=10)
    p.apply_fill(fill(1, Side.BUY, 1, "100.00", "2.00"))
    p.apply_fill(fill(2, Side.BUY, 3, "104.00", "6.00"))
    assert p.positions() == {1: 4}
    p.apply_fill(fill(3, Side.SELL, 2, "110.00", "4.00"))                      # avg = (10*100 + 30*104)/40 = 103
    (t,) = p.trades
    assert t.entry_price == Decimal("103") and t.gross_pnl == Decimal("140.00")    # (110-103) x 2 x 10
    assert t.costs == Decimal("8.00") * Decimal("0.5") + Decimal("4.00")           # half of entry costs 8, plus exit 4
    assert p.positions() == {1: 2}
    p.apply_fill(fill(4, Side.SELL, 2, "100.00", "1.00"))
    assert p.positions() == {} and len(p.trades) == 2
    assert p.trades[1].gross_pnl == Decimal("-60.00")                           # (100-103) x 2 x 10
    assert p.trades[1].costs == Decimal("4.00") + Decimal("1.00")               # remaining half of entry costs + exit


def test_flip_closes_then_opens_the_other_way():
    p = pf(lot=1)
    p.apply_fill(fill(1, Side.BUY, 2, "100.00", "2.00"))
    p.apply_fill(fill(2, Side.SELL, 5, "110.00", "5.00"))
    assert p.positions() == {1: -3}
    (t,) = p.trades
    assert t.lots == 2 and t.gross_pnl == Decimal("20.00") and t.costs == Decimal("2.00") + Decimal("2.00")   # 2/5 of 5.00 exit costs
    assert p.unrealised({1: Decimal("105.00")}) == Decimal("15.00")             # short 3 at 110, price 105
    p.apply_fill(fill(3, Side.BUY, 3, "108.00", "3.00"))
    assert p.positions() == {} and p.trades[1].direction == "SHORT"
    assert p.trades[1].gross_pnl == Decimal("6.00") and p.trades[1].costs == Decimal("3.00") + Decimal("3.00")   # 3/5 of 5.00 + 3.00


def test_equity_is_capital_plus_realised_minus_costs_plus_unrealised():
    p = pf(lot=25, capital="50000")
    p.apply_fill(fill(1, Side.BUY, 2, "100.00", "5.00"))
    assert p.mark(T(25), {1: Decimal("101.00")}) == Decimal("50000") - Decimal("5.00") + Decimal("50.00")
    assert p.curve == [(T(25), Decimal("50045.00"))]


def test_errors():
    p = pf()
    with pytest.raises(PortfolioError):
        p.apply_fill(fill(1, Side.BUY, 1, "1", iid=99))
    p.apply_fill(fill(2, Side.BUY, 1, "100"))
    with pytest.raises(PortfolioError):
        p.unrealised({})                                       # open position but no price to mark it
    with pytest.raises(PortfolioError):
        p.apply_fill(fill(3, Side.BUY, 0, "100"))
