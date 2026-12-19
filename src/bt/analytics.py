"""Core analytics (Phase 1): equity curve and drawdown, trade statistics, and the entry-time payoff of an option structure.

Rules (each has a test):
  * All money is Decimal. Ratios are Decimal rounded half up to 4 places; percentages are in percent units.
  * Nothing is guessed: a ratio with a zero denominator is None (profit factor with no losing trade, return on zero
    capital), never infinity or zero.
  * Payoff figures are AT EXPIRY, per structure, before costs and slippage, from entry prices. They are model-free
    (intrinsic value only): no Greeks, no probability of profit, no margin. Futures legs and mixed expiries are refused.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Iterable, Sequence

from bt.contracts import OptionType, Side
from bt.portfolio import TradeRecord

ZERO = Decimal("0")


class AnalyticsError(Exception):
    pass


def _r4(x: Decimal | Fraction) -> Decimal:
    d = Decimal(x.numerator) / Decimal(x.denominator) if isinstance(x, Fraction) else x
    return d.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _r2(x: Fraction) -> Decimal:
    return (Decimal(x.numerator) / Decimal(x.denominator)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------ equity and drawdown
@dataclass(frozen=True)
class EquityStats:
    start_equity: Decimal
    end_equity: Decimal
    total_return: Decimal                 # end - start, in money
    total_return_pct: Decimal | None      # None if start equity is zero
    max_drawdown: Decimal                 # largest peak-to-trough fall, positive money (0 if none)
    max_drawdown_pct: Decimal | None      # of the peak equity at that peak; None if that peak is not positive
    peak_ts: datetime | None
    trough_ts: datetime | None
    points: int


def equity_stats(curve: Sequence[tuple[datetime, Decimal]]) -> EquityStats:
    if not curve:
        raise AnalyticsError("the equity curve is empty")
    ts_prev = None
    for ts, _ in curve:
        if ts_prev is not None and ts < ts_prev:
            raise AnalyticsError(f"equity curve is not in time order at {ts}")
        ts_prev = ts
    start, end = Decimal(curve[0][1]), Decimal(curve[-1][1])
    peak, peak_ts = start, curve[0][0]
    best = (ZERO, None, None, None)                       # drawdown, peak value, peak ts, trough ts
    for ts, eq in curve:
        eq = Decimal(eq)
        if eq > peak:
            peak, peak_ts = eq, ts
        dd = peak - eq
        if dd > best[0]:
            best = (dd, peak, peak_ts, ts)
    dd, dd_peak, p_ts, t_ts = best
    return EquityStats(
        start_equity=start, end_equity=end, total_return=end - start,
        total_return_pct=_r4((end - start) / start * 100) if start != 0 else None,
        max_drawdown=dd,
        max_drawdown_pct=_r4(dd / dd_peak * 100) if dd_peak is not None and dd_peak > 0 else None,
        peak_ts=p_ts, trough_ts=t_ts, points=len(curve))


# ------------------------------------------------------------------ trades
@dataclass(frozen=True)
class TradeStats:
    trades: int
    wins: int
    losses: int
    breakeven: int
    win_rate_pct: Decimal | None          # wins / all trades; breakeven trades count as trades, not wins
    gross_profit: Decimal                 # sum of winning net PnL
    gross_loss: Decimal                   # sum of losing net PnL (negative or zero)
    profit_factor: Decimal | None         # gross_profit / |gross_loss|; None if there is no losing trade
    net_pnl: Decimal
    avg_win: Decimal | None
    avg_loss: Decimal | None
    expectancy: Decimal | None            # net PnL per trade
    largest_win: Decimal | None
    largest_loss: Decimal | None
    total_costs: Decimal


def trade_stats(trades: Iterable[TradeRecord]) -> TradeStats:
    """Statistics on NET PnL (after costs). Each TradeRecord is one closed round trip in one instrument."""
    ts = list(trades)
    wins = [t.net_pnl for t in ts if t.net_pnl > 0]
    losses = [t.net_pnl for t in ts if t.net_pnl < 0]
    n = len(ts)
    gp, gl = sum(wins, ZERO), sum(losses, ZERO)
    net = sum((t.net_pnl for t in ts), ZERO)
    return TradeStats(
        trades=n, wins=len(wins), losses=len(losses), breakeven=n - len(wins) - len(losses),
        win_rate_pct=_r4(Decimal(len(wins)) / n * 100) if n else None,
        gross_profit=gp, gross_loss=gl,
        profit_factor=_r4(gp / -gl) if gl != 0 else None,
        net_pnl=net,
        avg_win=_r4(gp / len(wins)) if wins else None,
        avg_loss=_r4(gl / len(losses)) if losses else None,
        expectancy=_r4(net / n) if n else None,
        largest_win=max(wins) if wins else None, largest_loss=min(losses) if losses else None,
        total_costs=sum((t.costs for t in ts), ZERO))


# ------------------------------------------------------------------ payoff of an option structure at entry
@dataclass(frozen=True)
class OptionLeg:
    option_type: OptionType
    strike: Decimal
    side: Side
    lots: int
    lot_size: int
    entry_price: Decimal                  # premium per unit


@dataclass(frozen=True)
class StructureRisk:
    net_premium: Decimal                  # money received (+) or paid (-) at entry, before costs
    max_profit: Decimal | None            # None = unlimited
    max_loss: Decimal | None              # negative number; None = unlimited
    breakevens: tuple[Decimal, ...]       # underlying prices at expiry where payoff is zero, ascending, 2 decimals
    reward_risk: Decimal | None           # max_profit / |max_loss|; None if either is unlimited or max_loss is zero


def structure_risk(legs: Sequence[OptionLeg]) -> StructureRisk:
    """Payoff at expiry of a set of option legs on ONE underlying and ONE expiry, from entry premiums."""
    if not legs:
        raise AnalyticsError("no legs")
    for g in legs:
        if g.lots <= 0 or g.lot_size <= 0 or g.strike <= 0 or g.entry_price < 0:
            raise AnalyticsError(f"bad leg {g}")
        if not isinstance(g.option_type, OptionType) or not isinstance(g.side, Side):
            raise AnalyticsError("legs must use OptionType and Side")
    spec = [(g.option_type, Fraction(g.strike), 1 if g.side is Side.BUY else -1, g.lots * g.lot_size, Fraction(g.entry_price))
            for g in legs]

    def payoff(s: Fraction) -> Fraction:
        tot = Fraction(0)
        for ot, k, sign, units, prem in spec:
            intrinsic = max(s - k, Fraction(0)) if ot is OptionType.CE else max(k - s, Fraction(0))
            tot += sign * units * (intrinsic - prem)
        return tot

    pts = sorted({Fraction(0)} | {k for _, k, *_ in spec})
    vals = [payoff(p) for p in pts]
    slope_up = sum(sign * units for ot, _, sign, units, _ in spec if ot is OptionType.CE)   # payoff slope above the top strike
    max_profit = None if slope_up > 0 else max(vals)
    max_loss = None if slope_up < 0 else min(vals)
    roots: set[Fraction] = set()
    for (a, va), (b, vb) in zip(zip(pts, vals), zip(pts[1:], vals[1:])):
        if va == 0 and vb == 0:
            raise AnalyticsError(f"payoff is zero all the way from {a} to {b}: no single breakeven; refusing to guess")
        if va == 0:
            roots.add(a)
        elif vb == 0:
            roots.add(b)
        elif (va < 0) != (vb < 0):
            roots.add(a + (b - a) * (-va) / (vb - va))
    if slope_up == 0 and vals[-1] == 0:
        raise AnalyticsError("payoff is zero everywhere above the top strike: no single breakeven; refusing to guess")
    if slope_up != 0:                                      # beyond the top strike the payoff keeps rising or falling
        top, vtop = pts[-1], vals[-1]
        if vtop != 0 and (vtop < 0) != (slope_up < 0):
            roots.add(top - vtop / slope_up)
    net_prem = sum((-sign * units * prem for _, _, sign, units, prem in spec), Fraction(0))
    mp = _r2(max_profit) if max_profit is not None else None
    ml = _r2(max_loss) if max_loss is not None else None
    rr = _r4(Fraction(max_profit) / -max_loss) if (max_profit is not None and max_loss is not None and max_loss != 0) else None
    return StructureRisk(net_premium=_r2(net_prem), max_profit=mp, max_loss=ml,
                         breakevens=tuple(sorted({_r2(r) for r in roots})), reward_risk=rr)
