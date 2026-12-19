"""Analytics tests. Every expected number is hand-calculated from the inputs written in the test. Data is synthetic."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from bt.analytics import (AnalyticsError, OptionLeg, equity_stats, structure_risk, trade_stats)
from bt.contracts import OptionType, Side
from bt.portfolio import TradeRecord

D = Decimal
T0 = datetime(2026, 3, 4, 9, 15)


def curve(*vals):
    return [(T0 + timedelta(days=i), D(str(v))) for i, v in enumerate(vals)]


# ------------------------------------------------------------------ equity
def test_drawdown_return_and_timestamps():
    # 100, 110, 105, 90, 95, 120: the worst fall is from the 110 peak (day 1) to 90 (day 3): 20 money, 20/110 = 18.1818 percent
    s = equity_stats(curve(100, 110, 105, 90, 95, 120))
    assert (s.start_equity, s.end_equity, s.total_return, s.total_return_pct) == (D("100"), D("120"), D("20"), D("20.0000"))
    assert s.max_drawdown == D("20") and s.max_drawdown_pct == D("18.1818")
    assert s.peak_ts == T0 + timedelta(days=1) and s.trough_ts == T0 + timedelta(days=3) and s.points == 6


def test_the_deepest_drawdown_is_chosen_when_there_are_two():
    # first fall 100 -> 95 (5), second fall 130 -> 104 (26): the second is the maximum
    s = equity_stats(curve(100, 95, 130, 104, 120))
    assert s.max_drawdown == D("26") and s.peak_ts == T0 + timedelta(days=2) and s.trough_ts == T0 + timedelta(days=3)
    assert s.max_drawdown_pct == D("20.0000")                  # 26 / 130


def test_a_rising_curve_has_no_drawdown_and_a_zero_start_gives_no_percentage():
    s = equity_stats(curve(100, 101, 105))
    assert s.max_drawdown == 0 and s.peak_ts is None and s.trough_ts is None and s.max_drawdown_pct is None
    z = equity_stats(curve(0, 50, 20))
    assert z.total_return == 20 and z.total_return_pct is None
    assert z.max_drawdown == 30 and z.max_drawdown_pct == D("60.0000")      # 30 / 50


def test_a_curve_that_stays_at_or_below_zero_gives_no_drawdown_percentage():
    s = equity_stats(curve(-10, -30, -20))                          # peak -10, trough -30: 20 money, but no percentage of a negative peak
    assert s.max_drawdown == 20 and s.max_drawdown_pct is None


def test_empty_or_unordered_curves_are_refused():
    with pytest.raises(AnalyticsError):
        equity_stats([])
    with pytest.raises(AnalyticsError, match="time order"):
        equity_stats([(T0 + timedelta(days=1), D(1)), (T0, D(2))])


# ------------------------------------------------------------------ trades
def trade(net, costs="0", i=0):
    net, costs = D(str(net)), D(str(costs))
    return TradeRecord(1, "LONG", T0, T0 + timedelta(hours=1 + i), 1, D(100), D(100), net + costs, costs, net)


def test_trade_statistics_by_hand():
    # net PnL: +100, -50, +200, -100, 0.  wins 2, losses 2, breakeven 1.
    # win rate 2/5 = 40; gross profit 300; gross loss -150; profit factor 300/150 = 2; avg win 150; avg loss -75; expectancy 150/5 = 30
    s = trade_stats([trade(100, "10"), trade(-50, "5"), trade(200, "10"), trade(-100, "5"), trade(0, "2")])
    assert (s.trades, s.wins, s.losses, s.breakeven) == (5, 2, 2, 1)
    assert s.win_rate_pct == D("40.0000") and s.gross_profit == 300 and s.gross_loss == -150
    assert s.profit_factor == D("2.0000") and s.net_pnl == 150
    assert s.avg_win == D("150.0000") and s.avg_loss == D("-75.0000") and s.expectancy == D("30.0000")
    assert s.largest_win == 200 and s.largest_loss == -100 and s.total_costs == 32


def test_no_losing_trade_means_no_profit_factor_not_infinity():
    s = trade_stats([trade(10), trade(20)])
    assert s.profit_factor is None and s.avg_loss is None and s.largest_loss is None and s.win_rate_pct == D("100.0000")


def test_no_trades_gives_empty_statistics_without_dividing_by_zero():
    s = trade_stats([])
    assert s.trades == 0 and s.win_rate_pct is None and s.expectancy is None and s.profit_factor is None and s.net_pnl == 0


def test_rounding_is_half_up_to_four_places():
    s = trade_stats([trade(10), trade(10), trade(-30)])         # win rate 2/3 = 66.6667 ; profit factor 20/30 = 0.6667 ; expectancy -10/3 = -3.3333
    assert s.win_rate_pct == D("66.6667") and s.profit_factor == D("0.6667") and s.expectancy == D("-3.3333")


# ------------------------------------------------------------------ payoff of a structure
CE, PE, BUY, SELL = OptionType.CE, OptionType.PE, Side.BUY, Side.SELL


def leg(ot, k, side, price, lots=1):
    return OptionLeg(ot, D(str(k)), side, lots, 75, D(str(price)))


def test_iron_fly_by_hand():
    # sell 24650 CE @100 and PE @90; buy 24850 CE @40 and 24450 PE @35. Net credit per unit 100+90-40-35 = 115; units 75.
    # max profit 115 x 75 = 8,625. Wing width 200, max loss (200-115) x 75 = 6,375. Breakevens 24650 -/+ 115.
    # reward/risk 8625/6375 = 1.352941... -> 1.3529
    r = structure_risk([leg(CE, 24650, SELL, 100), leg(PE, 24650, SELL, 90), leg(CE, 24850, BUY, 40), leg(PE, 24450, BUY, 35)])
    assert r.net_premium == D("8625.00") and r.max_profit == D("8625.00") and r.max_loss == D("-6375.00")
    assert r.breakevens == (D("24535.00"), D("24765.00")) and r.reward_risk == D("1.3529")


def test_two_lots_double_the_money_but_not_the_breakevens_or_ratio():
    legs = [leg(CE, 24650, SELL, 100, 2), leg(PE, 24650, SELL, 90, 2), leg(CE, 24850, BUY, 40, 2), leg(PE, 24450, BUY, 35, 2)]
    r = structure_risk(legs)
    assert r.max_profit == D("17250.00") and r.max_loss == D("-12750.00")
    assert r.breakevens == (D("24535.00"), D("24765.00")) and r.reward_risk == D("1.3529")


def test_short_strangle_has_unlimited_loss():
    # sell 24800 CE @50 and 24500 PE @45: credit 95 x 75 = 7,125 max profit; breakevens 24500-95 and 24800+95; loss is unlimited upward
    r = structure_risk([leg(CE, 24800, SELL, 50), leg(PE, 24500, SELL, 45)])
    assert r.max_profit == D("7125.00") and r.max_loss is None and r.reward_risk is None
    assert r.breakevens == (D("24405.00"), D("24895.00"))
    # the loss is not unlimited downward: the underlying cannot go below 0 (put loss is bounded) but it is unlimited upward, so None is right


def test_long_call_has_unlimited_profit_and_bounded_loss():
    r = structure_risk([leg(CE, 24650, BUY, 100)])
    assert r.max_profit is None and r.max_loss == D("-7500.00") and r.breakevens == (D("24750.00"),) and r.reward_risk is None
    assert r.net_premium == D("-7500.00")


def test_bull_call_spread_by_hand():
    # buy 24650 CE @100, sell 24750 CE @60: debit 40 -> max loss 40 x 75 = 3,000; max profit (100-40) x 75 = 4,500; breakeven 24650+40; ratio 1.5
    r = structure_risk([leg(CE, 24650, BUY, 100), leg(CE, 24750, SELL, 60)])
    assert r.max_profit == D("4500.00") and r.max_loss == D("-3000.00") and r.breakevens == (D("24690.00"),) and r.reward_risk == D("1.5000")


def test_long_put_loss_is_the_premium_and_profit_stops_at_zero_underlying():
    # buy 24650 PE @90: max loss 90 x 75 = 6,750; best case underlying 0: (24650-90) x 75 = 1,842,000; breakeven 24560
    r = structure_risk([leg(PE, 24650, BUY, 90)])
    assert r.max_loss == D("-6750.00") and r.max_profit == D("1842000.00") and r.breakevens == (D("24560.00"),)


def test_a_breakeven_that_lands_on_a_strike_is_reported_once():
    # buy 1 lot 24650 CE @120, sell 2 lots 24750 CE @10: payoff is 0 exactly at 24750, -100 x 75 below 24650..., unlimited loss above
    r = structure_risk([leg(CE, 24650, BUY, 120), leg(CE, 24750, SELL, 10, 2)])
    assert r.breakevens == (D("24750.00"),) and r.max_loss is None and r.max_profit == D("0.00")


def test_a_payoff_that_is_zero_at_underlying_zero_and_positive_after_has_that_breakeven():
    # contrived: sell a 100 put at premium 100. Payoff is 0 at underlying 0 and rises to 100 x 75 at 100 (then stays there)
    r = structure_risk([leg(PE, 100, SELL, 100)])
    assert r.breakevens == (D("0.00"),) and r.max_profit == D("7500.00") and r.max_loss == D("0.00")


@pytest.mark.parametrize("legs", [
    [],
    [leg(CE, 24650, BUY, 100, 0)],
    [leg(CE, 24650, BUY, -1)],
    [leg(CE, 0, BUY, 100)],
])
def test_bad_legs_are_refused(legs):
    with pytest.raises(AnalyticsError):
        structure_risk(legs)


def test_a_payoff_that_is_zero_over_a_stretch_has_no_single_breakeven_and_is_refused():
    with pytest.raises(AnalyticsError, match="no single breakeven"):
        structure_risk([leg(CE, 24650, BUY, 0)])                 # a free call: zero payoff everywhere below the strike
    with pytest.raises(AnalyticsError, match="no single breakeven"):
        structure_risk([leg(CE, 24650, BUY, 100), leg(CE, 24750, SELL, 0)])    # zero everywhere above the top strike
