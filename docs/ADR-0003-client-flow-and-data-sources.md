# ADR-0003: Client flow, data sources and output scope

Status: PROPOSED (29 Nov 2026). Parts marked "to verify" are not yet confirmed.

## Client flow
The client chooses a strategy, a date range and a candle size (1, 5 or 15 minutes), plus stoploss, target, lots, slippage and costs. The engine replays history and returns trades, an equity curve and metrics. Only 1-minute data is stored; 5 and 15 minute candles are built from it.

## Stoploss and target
Checked on 1-minute bars whatever the strategy candle size. If both are touched in the same minute, the proposal is that the stop is taken first. The rule is shown in every result. Needs owner approval.

## Data sources
- Kite: trial and testing. It does not provide historical data for expired option contracts.
- Groww: planned production source. Its docs list a backtesting API with 1 minute to 1 month candles, FNO expiries and contracts endpoints, from 2020. To verify by one test pull: expired option candles with OI, history depth, rate limits. To verify by reading the terms: whether derived results may be shown to clients.
- Each loader writes the same Parquet schema and records its source on every row. The engine reads only the Parquet store.
- The end-of-day tier stays as fallback.

## Output scope
Phase 1: per-trade max profit, max loss, breakeven, reward/risk, expiry payoff, run metrics (exact arithmetic or direct from fills).
Phase 2, labelled MODELED: probability of profit, Greeks, strikewise IV, target-date payoff. Margin needs a source decision. None of these is in the 14 agreed items.

## Consequences
- If the Groww test pull passes: one extra loader inside the 4 Dec slot (estimate: about one day).
- If it fails: option history stays on the end-of-day tier; 1-minute option work is limited to the recorder period.
- Contracts v1 gains fields (see CONTRACTS_V1_REVIEW.md, section "29 Nov additions").
