"""Fill rules: what price an order gets on a given 1-minute bar. Pure functions, no state.

Rules (ADR-0001, ADR-0003; each has a test):
  * An order created at decision time T can fill on bars that START at or after T. Never on a bar that was
    still forming when it was created.
  * MARKET fills at the bar's open, then slippage moves the price against you (BUY up, SELL down).
  * LIMIT BUY fills if the bar's low reaches the limit. If the bar opens at or below the limit it fills at the
    open (price improvement), else at the limit. SELL mirrors this with the high. No slippage on limit fills.
  * STOP BUY triggers when the bar's high reaches the stop; fills at the stop, or at the open if the bar gapped
    through it, then slippage against you. STOP SELL mirrors this with the low.
  * Slippage = price x slippage_pct / 100 + slippage_points, always against the order.
  * Prices are rounded to 2 decimals, half up, after slippage.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from bt.contracts import Bar, Order, OrderType, Side

CENT = Decimal("0.01")


class FillError(Exception):
    pass


def q2(p: Decimal) -> Decimal:
    return p.quantize(CENT, rounding=ROUND_HALF_UP)


def slipped(price: Decimal, side: Side, slippage_pct: Decimal, slippage_points: Decimal) -> Decimal:
    amount = price * slippage_pct / Decimal(100) + slippage_points
    return q2(price + amount if side == Side.BUY else price - amount)


def validate_order(o: Order) -> None:
    if not isinstance(o.quantity, int) or isinstance(o.quantity, bool) or o.quantity <= 0:
        raise FillError(f"order {o.order_id}: quantity must be a positive whole number of lots, got {o.quantity!r}")
    if o.order_type == OrderType.LIMIT and (o.limit_price is None or o.limit_price <= 0):
        raise FillError(f"order {o.order_id}: a LIMIT order needs a positive limit_price")
    if o.order_type == OrderType.STOP and (o.stop_price is None or o.stop_price <= 0):
        raise FillError(f"order {o.order_id}: a STOP order needs a positive stop_price")
    if o.attached_stop_pct is not None:
        if o.attached_stop_pct <= 0:
            raise FillError(f"order {o.order_id}: attached_stop_pct must be above zero")
        if o.side == Side.BUY and o.attached_stop_pct >= 100:
            raise FillError(f"order {o.order_id}: a stop below a BUY fill needs attached_stop_pct under 100")
        if o.order_type == OrderType.STOP:
            raise FillError(f"order {o.order_id}: attached_stop_pct is for MARKET or LIMIT entry orders, not STOP orders")


def fill_price(o: Order, bar: Bar, slippage_pct: Decimal = Decimal("0"),
               slippage_points: Decimal = Decimal("0")) -> Decimal | None:
    """The price this order gets on this bar, or None if the bar does not trigger it."""
    if o.order_type == OrderType.MARKET:
        return slipped(bar.open, o.side, slippage_pct, slippage_points)
    if o.order_type == OrderType.LIMIT:
        lim = o.limit_price
        if o.side == Side.BUY:
            if bar.open <= lim:
                return q2(bar.open)
            return q2(lim) if bar.low <= lim else None
        if bar.open >= lim:
            return q2(bar.open)
        return q2(lim) if bar.high >= lim else None
    stop = o.stop_price
    if o.side == Side.BUY:
        if bar.high < stop:
            return None
        return slipped(max(bar.open, stop), o.side, slippage_pct, slippage_points)
    if bar.low > stop:
        return None
    return slipped(min(bar.open, stop), o.side, slippage_pct, slippage_points)
