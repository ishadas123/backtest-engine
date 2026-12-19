# Contracts v1 review (proposed 27 Nov 2026)

Status: PROPOSED. Nothing is frozen until the owner approves. All changes are additive with defaults, so no existing code or test breaks.
Changing a contract after the freeze needs an ADR.

## Changes from v0
| Change | Why |
|---|---|
| `Instrument.tradingsymbol` | The stored instrument table has it; the engine and reports need to show readable names. |
| `Order.group_id` | An iron fly is four legs that open and close together. Without a group, adjustments, margin and reporting cannot treat them as one structure. |
| `CostModel.cost(..., is_exercise=False)` | Index options held to expiry and exercised in the money carry different charges from a normal sell. A wing that expires in the money in an iron fly needs this. Rates stay unfilled until you confirm them. |
| `Portfolio.positions()` | Strategies and the engine need current positions, not only the marked value. |
| `RunConfig.initial_capital` | Returns, drawdown percentages and position sizing need a starting capital. |
| `RunConfig.allow_modeled_prices` | Makes the "MODELED prices are opt-in" rule an explicit, recorded setting, so a run cannot use modelled prices by accident. |
| `BarView.positions` | Found while building the demo: a strategy cannot decide to enter or exit without knowing what it already holds, and the view had no way to show it. |
| Docstring rules | Intervals are half-open `[start, end)`; `BarView.now` is the end time of the last closed bar. These were implicit before. |

## Not in the contracts, but decided here
- Expiry settlement (closing positions at the settlement price on expiry day) is engine behaviour, specified with the options work on 8 Dec, not a contract.
- Special-session days (different open and close times) are stored in the `calendar` table; a `session(on_date)` call can be added when the engine needs it.

## Owner answers (29 Nov) and freeze
1. v1 approved and FROZEN on 29 Nov.
2. Quantity is in LOTS in the engine (not units). Units = lots x `Instrument.lot_size`, read per instrument because lot sizes changed over the years. The engine converts to units before calling the cost model. Risk to watch: mixing lots and units; tests will check fills, positions and costs.
3. An unfilled limit order stays open until the session ends, then is cancelled.

The 29 Nov additions below are NOT frozen; they need separate approval.

## Questions for the owner (answered above)
1. Approve v1 as the frozen contract set? (Approve, or list changes.)
2. Is quantity always in units, with lots handled by the strategy through `Instrument.lot_size`? (Current rule: yes.)
3. For a limit order that is not touched on the next bar: cancel at the end of that bar, or stay open until filled? (Proposed: stay open for the session, never carry over a day.)


## 29 Nov additions (proposed, not yet in code)
| Field | Where | Why |
| --- | --- | --- |
| candle_minutes (1, 5 or 15) | RunConfig | Client chooses the candle size |
| stoploss, target (type and value) | RunConfig | Client parameters; checked on 1-minute bars |
| lots | RunConfig | Client parameter; the engine works in lots (answer 2 above) |
| tie_rule ("stop_first" proposed) | RunConfig | Same-minute stop and target |
| data_source | Dataset rows | Kite or Groww recorded on every row |

Owner approval needed before these enter the frozen contracts.
