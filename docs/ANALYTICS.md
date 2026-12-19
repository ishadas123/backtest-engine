# Core analytics (5 Dec 2026)

src/bt/analytics.py, tests/test_analytics.py. All money is Decimal; ratios are rounded half up to 4 places; percentages are in percent.

## equity_stats(curve)
Start and end equity, total return (money and percent), maximum drawdown (money, percent of the peak, peak and trough times).
Percent is None when the base is zero or not positive. A curve with no fall has drawdown 0 and no peak or trough time.

## trade_stats(trades)
Uses NET PnL (after costs). Win rate = wins / all trades (a breakeven trade is a trade, not a win). Profit factor = gross profit / |gross loss|,
None when there is no losing trade (never infinity). Average win and loss, expectancy per trade, largest win and loss, total costs.
Each TradeRecord is one round trip in ONE instrument, so a four-leg structure is four trades here. A structure-level view needs grouping (open item).

## structure_risk(legs)
Payoff at EXPIRY of option legs on one underlying and expiry, from entry premiums, before costs and slippage:
net premium, max profit, max loss, breakevens, reward/risk. None means unlimited. Exact arithmetic (fractions), results to 2 decimals.
Refuses legs with a zero or negative lot, and payoffs that are zero over a whole stretch (no single breakeven).
Not included: probability of profit, Greeks, margin (Phase 2); futures legs; mixed expiries.
