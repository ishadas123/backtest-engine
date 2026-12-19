# ADR-0004: contracts v1.1, `Order.attached_stop_pct`

Status: accepted 12 Dec 2026 (owner approved in chat). Amends contracts v1 (frozen 29 Nov 2026). Additive only.

## Why
Hand check of two real Iron Fly months (Oct 2024, Apr 2026) showed the end-of-day tier ignored stops on the ENTRY day: a stop
placed at the entry-day close only watches from the next day. Both months had the entry-day high above the stop, so a real stop
would have filled that day at the stop price; the test booked a gap fill the next morning, about 3,300 and 4,300 too much loss.
The stop price depends on the actual fill price, which the strategy cannot know when it places the entry order.

## Change
`Order.attached_stop_pct: Decimal | None = None` (last field, default None; every existing order, test and run is unchanged).
When an order carrying it fills, the engine creates a protective STOP on the opposite side, same lots, same group id, id = minus the
parent's id, at fill price x (1 + pct/100) after a SELL fill or x (1 - pct/100) after a BUY fill, rounded to paise half up.
The stop is watched against the SAME bar that produced the fill, then for the rest of that session, then cancelled at the session
end like any other stop. A strategy that needs it longer re-places stops at each close (and, on the end-of-day tier, runs the
engine with carry_close_orders=True).
Validation: pct above zero; under 100 on a BUY; not allowed on STOP orders.

## Not changed
Fill rules (gap fills at the open, stop price otherwise), tie rule, costs (the stop fill pays costs like any fill), lots.

## Limits
Daily bars cannot say whether the stop was hit before or after other events of the same day; a stop is considered hit if the day's
high (low for a buy-side entry) reaches it, filled at the stop price unless the day opens beyond it.
