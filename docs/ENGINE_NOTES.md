# Engine notes (1 Dec 2026)

What was built: `engine.py` (event loop), `fills.py` (fill prices), `portfolio.py` (positions, PnL, trades, equity),
`costs.py` (simple cost models for tests). 129 tests pass in the drafting environment, 2 expected failures.

## Rules the code enforces (each has a test)
1. Strategy is called when a bar of ITS timeframe closes. It sees closed bars only; `BarView.now` is the end of the last
   closed bar.
2. An order created at time T fills on the first 1-minute bar that STARTS at or after T, never on the bar that was forming.
3. MARKET: bar open, then slippage against the order. LIMIT: limit price or better, no slippage. STOP: stop price, or the
   open if the bar gapped through it, then slippage against the order. Prices rounded to 2 decimals, half up.
4. Quantity is in LOTS everywhere except the cost model, which receives UNITS (lots x lot size). PnL uses units.
5. LIMIT and STOP orders still open at session end are cancelled. MARKET orders carry over to the next session's first bar.
6. Same-minute stop and target: `tie_rule` STOP_FIRST (default, less favourable) or TARGET_FIRST. Every tied bar is listed
   in the result. This is the proposal awaiting approval (open item O17).
7. Holding an option or future to its expiry day-end raises an error. Expiry settlement is not built.

## Things I changed or decided that need your eyes
- **Contract comment fixed.** `BarView.positions` said "signed units"; the frozen v1 rule says positions are in LOTS.
  The code and tests use lots. Only the comment changed.
- **OCO uses the existing `group_id` field** with the convention `oco:<name>` (one cancels the other). This is an engine
  convention, not a contract change, but it overloads a frozen field. Proposal: approve the convention or add an explicit
  field in contracts v1.1.
- **Stop orders last one session** (same rule the contract gives limit orders). A positional strategy that holds a stop
  across days must re-place it each day. If you want stops that persist across days, that needs a time-in-force field
  (contracts v1.1).
- **No margin.** Cash can go negative. Margin is Phase 2 (O18).
- **A thin instrument's order waits** for its first available bar after the order time. If the instrument never trades
  again in the run, the order is reported UNFILLED_AT_END.

## Not built yet
Expiry settlement (4 Dec options work), the dated cost table (3 Dec), run registry integration, the analytics metrics.
