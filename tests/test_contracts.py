"""Contract sanity: types import, are immutable, and carry the rules we froze."""
from dataclasses import FrozenInstanceError
from datetime import datetime
from decimal import Decimal

import pytest

from bt.contracts import (Bar, BarView, DataTier, Fill, Order, PriceOrigin, Side,
                          Strategy)


def _bar():
    return Bar(1, datetime(2026, 1, 5, 9, 15), Decimal("100"), Decimal("101"),
               Decimal("99"), Decimal("100.5"))


def test_bar_is_immutable_and_observed_by_default():
    b = _bar()
    assert b.origin is PriceOrigin.OBSERVED
    with pytest.raises(FrozenInstanceError):
        b.close = Decimal("1")


def test_prices_are_decimal_not_float():
    b = _bar()
    assert all(isinstance(x, Decimal) for x in (b.open, b.high, b.low, b.close))


def test_order_and_fill_construct():
    o = Order(1, 1, Side.BUY, 75, created_bar_ts=datetime(2026, 1, 5, 9, 15))
    f = Fill(1, 1, datetime(2026, 1, 5, 9, 30), Side.BUY, 75, Decimal("100"), Decimal("0"))
    assert o.quantity == f.quantity


def test_strategy_protocol_runtime_check():
    class Noop:
        def on_bar(self, view: BarView):
            return []
    assert isinstance(Noop(), Strategy)


def test_data_tiers_named():
    assert {t.value for t in DataTier} == {"A_EOD", "B_1M"}


@pytest.mark.xfail(reason="engine not built yet: next-bar fill rule test lands with the event loop (stream C)",
                   strict=False)
def test_order_fills_on_next_bar_not_same_bar():
    raise AssertionError("pending engine")


@pytest.mark.xfail(reason="resampler not built yet: no-look-ahead test lands with stream B",
                   strict=False)
def test_resampled_bar_not_visible_before_close():
    raise AssertionError("pending resampler")


def test_quantity_is_in_lots_and_rules_are_documented():
    import bt.contracts as c
    assert "FROZEN" in c.__doc__
    assert "LOTS" in c.__doc__ and "UNITS" in c.__doc__
    assert "stays open until the session ends" in c.__doc__
