from datetime import timedelta
from decimal import Decimal

import pytest

from bt.contracts import Bar, OrderType, PriceOrigin, Segment, Side, Strategy
from bt.costs import PctOfTurnoverCostModel, ZeroCostModel
from bt.engine import Engine, EngineConfig, EngineError, STOP_FIRST, TARGET_FIRST
from helpers_engine import (D1, D2, FakeProvider, Script, at, calendar, flat_day, inst, make_bar, order, ramp_day)


def run(strategy, data, *, instruments=None, cfg=None, cost=None, ids=(1,), days=(D1,), cal_days=None):
    eng = Engine(FakeProvider(data), instruments or {1: inst(1)}, cost or ZeroCostModel(), strategy,
                 calendar(*(cal_days or days)), cfg or EngineConfig())
    return eng.run(days[0], days[-1], list(ids))


def test_scripts_satisfy_the_strategy_protocol():
    assert isinstance(Script(), Strategy)


def test_order_fills_at_the_open_of_the_next_bar_not_the_bar_it_was_decided_on():
    s = Script({at(D1, 9, 20): [order(1, qty=1)]})
    res = run(s, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=5))
    (f,) = res.fills
    assert f.ts == at(D1, 9, 20) and f.price == Decimal("100.50")        # open of minute 5 = 100 + 5 x 0.10
    assert f.price != Decimal("100.45")                                    # not the close of the bar that just ended
    assert res.orders[0].status == "FILLED" and res.orders[0].order.created_bar_ts == at(D1, 9, 20)


@pytest.mark.parametrize("tf,decisions", [(1, 375), (5, 75), (15, 25)])
def test_strategy_only_sees_closed_bars(tf, decisions):
    s = Script()
    run(s, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=tf))
    assert len(s.views) == decisions
    for k, v in enumerate(s.views, start=1):
        bars = v.history[1]
        assert len(bars) == k
        assert all(b.ts + timedelta(minutes=tf) <= v.now for b in bars)
        assert bars[-1].ts + timedelta(minutes=tf) == v.now                # the newest bar closed exactly now
    first15 = Script()
    run(first15, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=15))
    b = first15.views[0].history[1][0]
    assert b.open == Decimal("100.00") and b.close == Decimal("101.45")    # close of minute 14 = 101.40 + 0.05


def test_history_window_is_capped():
    s = Script()
    run(s, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=1, history_bars=10))
    assert len(s.views[-1].history[1]) == 10 and s.views[-1].history[1][-1].ts == at(D1, 15, 29)


def test_slippage_through_the_engine():
    s = Script({at(D1, 9, 20): [order(1, side=Side.BUY)], at(D1, 9, 30): [order(2, side=Side.SELL)]})
    res = run(s, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=5, slippage_pct=Decimal("0.1")))
    assert [f.price for f in res.fills] == [Decimal("100.60"), Decimal("101.40")]    # 100.50 + 0.1005 = 100.6005 ; 101.50 - 0.1015 = 101.3985 -> 101.40


class Recorder:
    def __init__(self):
        self.calls = []

    def cost(self, segment, side, quantity, price, on_date, is_exercise=False):
        self.calls.append((segment, side, quantity, price))
        return Decimal(quantity) * price * Decimal("0.001")


def test_lots_become_units_before_costs_and_pnl():
    option = {1: inst(1, lot=25, segment=Segment.OPT, expiry=D2 + timedelta(days=30))}
    s = Script({at(D1, 9, 16): [order(1, qty=2)], at(D1, 9, 30): [order(2, side=Side.SELL, qty=2)]})
    rec = Recorder()
    res = run(s, {1: ramp_day(1, D1)}, instruments=option, cost=rec, cfg=EngineConfig(initial_capital=Decimal("100000")))
    assert [c[2] for c in rec.calls] == [50, 50]                          # 2 lots x 25 = 50 UNITS to the cost model
    assert [f.quantity for f in res.fills] == [2, 2]                      # fills stay in lots
    assert [f.price for f in res.fills] == [Decimal("100.10"), Decimal("101.50")]
    (t,) = res.trades
    assert t.gross_pnl == Decimal("70.00")                                # 1.40 x 50 units
    assert [f.costs for f in res.fills] == [Decimal("5.005"), Decimal("5.075")]
    assert t.net_pnl == Decimal("59.920") and res.total_costs == Decimal("10.080")
    shown = [v.positions for v in s.views]
    assert shown[1] == {1: 2} and shown[-1] == {}                        # BarView positions are in LOTS, not units


def test_equity_curve_marks_at_decisions_and_at_session_end():
    s = Script({at(D1, 9, 16): [order(1, qty=2)]})
    option = {1: inst(1, lot=25, segment=Segment.OPT, expiry=D2 + timedelta(days=30))}
    res = run(s, {1: ramp_day(1, D1)}, instruments=option, cost=PctOfTurnoverCostModel("0.1"),
              cfg=EngineConfig(initial_capital=Decimal("100000")))
    curve = dict(res.equity_curve)
    # at 09:17 the position (2 lots, bought at 100.10) is marked at the last close, 100.15
    assert curve[at(D1, 9, 17)] == Decimal("100000") - Decimal("5.005") + Decimal("0.05") * 50
    last_close = Decimal("100") + Decimal("0.10") * 374 + Decimal("0.05")
    assert curve[at(D1, 15, 30)] == Decimal("100000") - Decimal("5.005") + (last_close - Decimal("100.10")) * 50


def _stop_target_data(extra):
    bars = flat_day(1, D1, "100.00")
    for b in extra:
        bars = [b if x.ts == b.ts else x for x in bars]
    return {1: bars}


def _oco_script():
    return Script({at(D1, 9, 16): [order(1, qty=1)],
                   at(D1, 9, 20): [order(2, side=Side.SELL, typ=OrderType.STOP, stop="98", group="oco:a"),
                                   order(3, side=Side.SELL, typ=OrderType.LIMIT, limit="102", group="oco:a")]})


def test_stop_and_target_in_the_same_bar_stop_first_by_default():
    data = _stop_target_data([make_bar(1, D1, 9, 30, "100", h="103", l="97")])
    res = run(_oco_script(), data)
    exit_fill = res.fills[-1]
    assert exit_fill.order_id == 2 and exit_fill.price == Decimal("98.00") and res.trades[0].gross_pnl == Decimal("-2.00")
    assert res.same_bar_ties == [(at(D1, 9, 30), "oco:a")]
    assert {r.order.order_id: r.status for r in res.orders} == {1: "FILLED", 2: "FILLED", 3: "CANCELLED_OCO"}


def test_target_first_is_available_as_a_sensitivity_switch():
    data = _stop_target_data([make_bar(1, D1, 9, 30, "100", h="103", l="97")])
    res = run(_oco_script(), data, cfg=EngineConfig(tie_rule=TARGET_FIRST))
    assert res.fills[-1].order_id == 3 and res.fills[-1].price == Decimal("102.00") and res.trades[0].gross_pnl == Decimal("2.00")


def test_no_tie_when_only_one_leg_is_reached_in_a_bar():
    data = _stop_target_data([make_bar(1, D1, 9, 25, "100", h="102.5", l="99.9")])
    res = run(_oco_script(), data)
    assert res.fills[-1].order_id == 3 and res.same_bar_ties == []
    assert {r.order.order_id: r.status for r in res.orders}[2] == "CANCELLED_OCO"


def test_open_limit_and_stop_orders_are_cancelled_at_session_end_but_market_orders_carry_over():
    s = Script({at(D1, 9, 30): [order(1, typ=OrderType.LIMIT, limit="50"),
                                order(2, side=Side.SELL, typ=OrderType.STOP, stop="10")],
                at(D1, 15, 30): [order(3)]})
    data = {1: flat_day(1, D1, "100.00") + flat_day(1, D2, "105.00")}
    data[1] = [b if not (b.ts.date() == D2 and b.ts.hour >= 10) else Bar(1, b.ts, *(Decimal("49"),) * 4, 10) for b in data[1]]
    res = run(s, data, days=(D1, D2), cfg=EngineConfig(timeframe_minutes=15))
    status = {r.order.order_id: r.status for r in res.orders}
    assert status[1] == "CANCELLED_SESSION_END" and status[2] == "CANCELLED_SESSION_END"    # day 2 at 49 does not revive them
    (f,) = res.fills
    assert f.order_id == 3 and f.ts == at(D2, 9, 15) and f.price == Decimal("105.00")


def test_market_order_decided_on_the_last_bar_of_the_run_is_reported_unfilled():
    s = Script({at(D1, 15, 30): [order(1)]})
    res = run(s, {1: flat_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=15))
    assert res.fills == [] and res.orders[0].status == "UNFILLED_AT_END"


def test_order_waits_for_the_first_available_bar_of_a_thin_instrument():
    thin = [b for b in flat_day(2, D1, "50.00") if b.ts >= at(D1, 9, 40)]
    s = Script({at(D1, 9, 20): [order(1, iid=2)]})
    res = run(s, {1: flat_day(1, D1), 2: thin}, instruments={1: inst(1), 2: inst(2)}, ids=(1, 2))
    (f,) = res.fills
    assert f.instrument_id == 2 and f.ts == at(D1, 9, 40) and f.price == Decimal("50.00")


def test_holding_to_expiry_is_refused_not_guessed():
    opt = {1: inst(1, lot=25, segment=Segment.OPT, expiry=D1)}
    s = Script({at(D1, 9, 16): [order(1)]})
    with pytest.raises(EngineError, match="expiry settlement is not implemented"):
        run(s, {1: flat_day(1, D1)}, instruments=opt)
    s2 = Script({at(D1, 9, 16): [order(1)], at(D1, 15, 0): [order(2, side=Side.SELL)]})
    res = run(s2, {1: flat_day(1, D1)}, instruments=opt)                    # flat before the day ends: fine
    assert res.final_positions == {}


def test_bad_orders_stop_the_run():
    base = {1: flat_day(1, D1)}
    with pytest.raises(EngineError, match="duplicate order_id"):
        run(Script({at(D1, 9, 16): [order(1)], at(D1, 9, 17): [order(1)]}), base)
    with pytest.raises(EngineError, match="not part of this run"):
        run(Script({at(D1, 9, 16): [order(1, iid=7)]}), base)
    with pytest.raises(EngineError, match="positive whole number"):
        run(Script({at(D1, 9, 16): [order(1, qty=0)]}), base)
    with pytest.raises(EngineError, match="LIMIT order needs"):
        run(Script({at(D1, 9, 16): [order(1, typ=OrderType.LIMIT)]}), base)
    with pytest.raises(EngineError, match="not in the instrument catalog"):
        run(Script(), base, ids=(1, 9))


def test_config_is_validated():
    with pytest.raises(EngineError):
        EngineConfig(timeframe_minutes=7)
    with pytest.raises(EngineError):
        EngineConfig(tie_rule="LUCKY")
    with pytest.raises(EngineError):
        EngineConfig(slippage_pct=Decimal("-1"))


def test_same_inputs_give_the_same_results():
    def go():
        s = Script({at(D1, 9, 20): [order(1)], at(D1, 10, 0): [order(2, side=Side.SELL)]})
        return run(s, {1: ramp_day(1, D1)}, cfg=EngineConfig(timeframe_minutes=5, slippage_pct=Decimal("0.05")),
                   cost=PctOfTurnoverCostModel("0.1"))
    a, b = go(), go()
    assert a.fills == b.fills and a.trades == b.trades and a.equity_curve == b.equity_curve


def test_modeled_origin_is_carried_into_the_strategy_view():
    bars = flat_day(1, D1)
    bars[3] = Bar(1, bars[3].ts, *(Decimal("100"),) * 4, 10, None, PriceOrigin.MODELED)
    s = Script()
    run(s, {1: bars}, cfg=EngineConfig(timeframe_minutes=5))
    assert s.views[0].history[1][0].origin == PriceOrigin.MODELED and s.views[1].history[1][1].origin == PriceOrigin.OBSERVED


# ---------------------------------------------------------------- carry_close_orders (end-of-day tier)
def _close_stop_run(carry, days=(D1, D2)):
    """A STOP buy created at the 15:30 close of day 1; day 2 trades through it. Flat price 100, day-2 bar spikes to 110."""
    close = at(D1, 15, 30)
    data = {1: flat_day(1, D1) + [make_bar(1, D2, 9, 15, 100, 100, 100, 100)] + [make_bar(1, D2, 9, 16, 100, 110, 100, 105)] + flat_day(1, D2)[2:]}
    s = Script({close: [order(1, 1, Side.BUY, 1, OrderType.STOP, stop="105.00")]})
    return run(s, data, cfg=EngineConfig(carry_close_orders=carry), days=days)


def test_a_stop_created_at_the_close_is_cancelled_by_default():
    res = _close_stop_run(False)
    assert res.orders[0].status == "CANCELLED_SESSION_END" and not res.fills


def test_with_carry_a_close_stop_lives_through_the_next_session_only():
    res = _close_stop_run(True)
    assert res.orders[0].status == "FILLED" and res.fills[0].price == Decimal("105.00") and res.fills[0].ts.date() == D2


def test_with_carry_an_untriggered_close_stop_is_cancelled_at_the_end_of_the_next_session():
    close = at(D1, 15, 30)
    s = Script({close: [order(1, 1, Side.BUY, 1, OrderType.STOP, stop="150.00")]})
    res = run(s, {1: flat_day(1, D1) + flat_day(1, D2)}, cfg=EngineConfig(carry_close_orders=True), days=(D1, D2))
    assert res.orders[0].status == "CANCELLED_SESSION_END" and not res.fills


# ---------------------------------------------------------------- v1.1 attached_stop_pct (ADR-0004)
from bt.contracts import Order  # noqa: E402
from bt.costs import FixedPerOrderCostModel  # noqa: E402
from bt.fills import FillError, validate_order  # noqa: E402


def _bars(spikes):
    """Flat 100.00 for the day, with given minute overrides {(hh, mm): (o, h, l, c)}."""
    out = []
    for b in flat_day(1, D1):
        k = (b.ts.hour, b.ts.minute)
        if k in spikes:
            o, h, l, c = (Decimal(str(x)) for x in spikes[k])
            b = make_bar(1, D1, k[0], k[1], o, h, l, c)
        out.append(b)
    return out


def _entry(side, pct, **kw):
    return Order(order_id=1, instrument_id=1, side=side, quantity=1, attached_stop_pct=Decimal(str(pct)), **kw)


def _run_attached(side, pct, spikes, cost=None):
    s = Script({at(D1, 9, 20): [_entry(side, pct)]})
    return run(s, {1: _bars(spikes)}, cost=cost)


def test_attached_stop_triggered_on_the_same_bar_that_filled_the_entry():
    res = _run_attached(Side.SELL, 30, {(9, 20): (100, 135, 100, 120)})
    assert [(f.ts, f.side, f.price) for f in res.fills] == [(at(D1, 9, 20), Side.SELL, Decimal("100.00")), (at(D1, 9, 20), Side.BUY, Decimal("130.00"))]
    stop = [o for o in res.orders if o.order.order_id == -1][0]
    assert stop.status == "FILLED" and stop.order.stop_price == Decimal("130.00") and res.final_positions == {}
    assert res.trades[0].gross_pnl == Decimal("-30.00")


def test_attached_stop_triggered_later_in_the_session_fills_at_the_stop_price():
    res = _run_attached(Side.SELL, 30, {(9, 25): (100, 131, 100, 100)})
    assert res.fills[1].ts == at(D1, 9, 25) and res.fills[1].price == Decimal("130.00")


def test_attached_stop_that_gaps_fills_at_the_open():
    res = _run_attached(Side.SELL, 30, {(9, 25): (140, 141, 139, 140)})
    assert res.fills[1].price == Decimal("140.00")


def test_attached_stop_not_triggered_is_cancelled_at_the_session_end_and_the_position_stays():
    res = _run_attached(Side.SELL, 30, {(9, 25): (100, 129.99, 100, 100)})
    stop = [o for o in res.orders if o.order.order_id == -1][0]
    assert stop.status == "CANCELLED_SESSION_END" and len(res.fills) == 1 and res.final_positions == {1: -1}


def test_attached_stop_under_a_buy_entry_sits_below_the_fill():
    res = _run_attached(Side.BUY, 10, {(9, 20): (100, 100, 89, 95)})
    assert [(f.side, f.price) for f in res.fills] == [(Side.BUY, Decimal("100.00")), (Side.SELL, Decimal("90.00"))]


def test_attached_stop_price_is_rounded_half_up_from_the_actual_fill():
    # fill 177.05 x 1.30 = 230.165 -> 230.17 (half up)
    s = Script({at(D1, 9, 20): [_entry(Side.SELL, 30)]})
    data = {1: [make_bar(1, D1, 9, 15 + i, 177.05) for i in range(10)] + [make_bar(1, D1, 9, 25 + i, 177.05) for i in range(5)]}
    res = run(s, data)
    assert [o for o in res.orders if o.order.order_id == -1][0].order.stop_price == Decimal("230.17")


def test_attached_stop_fill_pays_costs_and_is_its_own_fill():
    res = _run_attached(Side.SELL, 30, {(9, 20): (100, 135, 100, 120)}, cost=FixedPerOrderCostModel(5))
    assert res.total_costs == Decimal("10") and len(res.fills) == 2


def test_attached_stop_pct_is_validated():
    base = dict(order_id=1, instrument_id=1, side=Side.SELL, quantity=1)
    for bad in (Decimal("0"), Decimal("-5")):
        with pytest.raises(FillError):
            validate_order(Order(**base, attached_stop_pct=bad))
    with pytest.raises(FillError):
        validate_order(Order(order_id=1, instrument_id=1, side=Side.BUY, quantity=1, attached_stop_pct=Decimal("100")))
    with pytest.raises(FillError):
        validate_order(Order(**base, order_type=OrderType.STOP, stop_price=Decimal("5"), attached_stop_pct=Decimal("10")))
    validate_order(Order(**base, attached_stop_pct=Decimal("30")))
    with pytest.raises(EngineError):
        run(Script({at(D1, 9, 20): [Order(**base, attached_stop_pct=Decimal("0"))]}), {1: flat_day(1, D1)})


def test_orders_without_the_field_are_unchanged():
    res = run(Script({at(D1, 9, 20): [order(1, 1, Side.SELL, 1)]}), {1: _bars({(9, 25): (100, 500, 100, 100)})})
    assert len(res.fills) == 1 and len(res.orders) == 1


def test_attached_stop_is_based_on_the_actual_fill_including_slippage():
    # SELL fills at 100 - 1 point slippage = 99.00; stop = 99.00 x 1.30 = 128.70 (not 130.00 from the bar open)
    s = Script({at(D1, 9, 20): [_entry(Side.SELL, 30)]})
    res = run(s, {1: _bars({(9, 25): (100, 129, 100, 100)})}, cfg=EngineConfig(slippage_points=Decimal("1")))
    assert res.fills[0].price == Decimal("99.00")
    assert [o for o in res.orders if o.order.order_id == -1][0].order.stop_price == Decimal("128.70")
    assert res.fills[1].price == Decimal("128.70") + Decimal("1")      # a BUY stop also pays slippage: 129.70
