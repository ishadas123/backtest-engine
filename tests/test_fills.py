from decimal import Decimal

import pytest

from bt.contracts import OrderType, Side
from bt.fills import FillError, fill_price, slipped, validate_order
from helpers_engine import D1, make_bar, order

Z = Decimal("0")


def test_market_fills_at_open_and_slippage_is_against_the_order():
    bar = make_bar(1, D1, 9, 20, "100.00", h="101", l="99", c="100.50")
    assert fill_price(order(1, side=Side.BUY), bar) == Decimal("100.00")
    assert fill_price(order(1, side=Side.BUY), bar, Decimal("0.1"), Z) == Decimal("100.10")
    assert fill_price(order(1, side=Side.SELL), bar, Decimal("0.1"), Z) == Decimal("99.90")
    assert fill_price(order(1, side=Side.BUY), bar, Z, Decimal("0.5")) == Decimal("100.50")
    assert fill_price(order(1, side=Side.SELL), bar, Decimal("0.1"), Decimal("0.5")) == Decimal("99.40")


def test_slippage_rounds_half_up_to_two_decimals():
    assert slipped(Decimal("100.05"), Side.BUY, Decimal("0.05"), Z) == Decimal("100.10")      # 100.05 + 0.05002.. -> 100.10
    assert slipped(Decimal("33.33"), Side.BUY, Decimal("0.15"), Z) == Decimal("33.38")        # +0.049995 -> 33.379995 -> 33.38


def test_limit_buy_fills_at_limit_or_better_and_only_if_touched():
    touch = make_bar(1, D1, 9, 20, "100.00", h="100.5", l="99.40")
    assert fill_price(order(1, typ=OrderType.LIMIT, limit="99.50"), touch) == Decimal("99.50")
    gap = make_bar(1, D1, 9, 20, "99.00", h="99.5", l="98.5")
    assert fill_price(order(1, typ=OrderType.LIMIT, limit="99.50"), gap) == Decimal("99.00")   # opens below: price improvement
    miss = make_bar(1, D1, 9, 20, "100.00", h="100.5", l="99.60")
    assert fill_price(order(1, typ=OrderType.LIMIT, limit="99.50"), miss) is None
    exact = make_bar(1, D1, 9, 20, "100.00", h="100.5", l="99.50")
    assert fill_price(order(1, typ=OrderType.LIMIT, limit="99.50"), exact) == Decimal("99.50")


def test_limit_sell_mirrors_and_has_no_slippage():
    touch = make_bar(1, D1, 9, 20, "100.00", h="101.10", l="99.9")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.LIMIT, limit="101.00"), touch, Decimal("1"), Decimal("1")) == Decimal("101.00")
    gap = make_bar(1, D1, 9, 20, "102.00", h="102.5", l="101.5")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.LIMIT, limit="101.00"), gap) == Decimal("102.00")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.LIMIT, limit="101.00"), make_bar(1, D1, 9, 20, "100", h="100.9", l="99")) is None


def test_stop_sell_triggers_at_stop_or_gap_open_then_slips():
    hit = make_bar(1, D1, 9, 20, "100.00", h="100.2", l="97.50")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.STOP, stop="98.00"), hit) == Decimal("98.00")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.STOP, stop="98.00"), hit, Decimal("0.5"), Z) == Decimal("97.51")   # 98 - 0.49
    gap = make_bar(1, D1, 9, 20, "96.00", h="96.5", l="95.5")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.STOP, stop="98.00"), gap) == Decimal("96.00")
    assert fill_price(order(1, side=Side.SELL, typ=OrderType.STOP, stop="98.00"), make_bar(1, D1, 9, 20, "100", h="101", l="98.01")) is None


def test_stop_buy_triggers_on_high():
    hit = make_bar(1, D1, 9, 20, "100.00", h="102.50", l="99.9")
    assert fill_price(order(1, typ=OrderType.STOP, stop="102.00"), hit) == Decimal("102.00")
    gap = make_bar(1, D1, 9, 20, "103.00", h="103.5", l="102.5")
    assert fill_price(order(1, typ=OrderType.STOP, stop="102.00"), gap) == Decimal("103.00")
    assert fill_price(order(1, typ=OrderType.STOP, stop="102.00"), make_bar(1, D1, 9, 20, "100", h="101.99", l="99")) is None


def test_validation():
    with pytest.raises(FillError):
        validate_order(order(1, qty=0))
    with pytest.raises(FillError):
        validate_order(order(1, qty=1.5))
    with pytest.raises(FillError):
        validate_order(order(1, typ=OrderType.LIMIT))
    with pytest.raises(FillError):
        validate_order(order(1, typ=OrderType.STOP))
    validate_order(order(1, typ=OrderType.STOP, stop="1"))
