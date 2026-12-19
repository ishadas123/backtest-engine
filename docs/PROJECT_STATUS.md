# PROJECT_STATUS

Deadline: 20 Dec 2026 (Sunday). Last updated: Fri 4 Dec 2026.

## Completed
- Plan approved (MVP scope incl. thin UI), kickoff 23 Nov.
- Repo skeleton, CLAUDE.md, ADR-0001 (proposed), contracts draft v0.
- Schema drafts V001-V003 (MySQL; retired 26 Nov, never executed).
- Guard test (no order placement) and contract tests. pytest on 24 Nov: 6 passed, 2 xfailed.
- 25 Nov: storage decision accepted, Parquet + DuckDB + SQLite (ADR-0002). Plan document, timeline, review tracker updated; daily tracker started.

## In progress
- 26 Nov: schemas.py, store.py, registry.py and tests written; 36 passed, 2 xfailed in the drafting environment (duckdb 2.0.1, pyarrow 26.0.1). Not yet run on the owner's machine.
- 27 Nov: no owner time available; the 27 Nov gate (data audit, strategy rules, contracts frozen) is moved to Sat 28 Nov.
- 27 Nov night (prepared, not yet run against real data): Kite one-day index pull (src/bt/kite_pull.py, scripts/pull_index_day.py), end-of-day option file audit (src/bt/eod_audit.py, scripts/audit_eod_options.py), Store.merge_partition, contracts v1 proposal (docs/CONTRACTS_V1_REVIEW.md). 51 passed, 2 xfailed in the drafting environment.

- 28 Nov: delivered the Kite pull, end-of-day audit, merge function, contracts v1 proposal and a worked demo (demo_walkthrough.py, synthetic data). Owner steps not confirmed.
- 29 Nov: decisions recorded in ADR-0003 (client flow, Kite for trial, Groww for production, stoploss on 1-minute bars, output scope). Trackers and plan updated.

- 29 Nov: contracts v1 FROZEN (owner approved). Quantity in lots; unfilled limit orders stay open until session end. ADR-0001 marked accepted.

- 4 Dec: built the instrument master (both NSE file formats, lot-size checks, stable ids, expiry visibility), the FastAPI skeleton (queues runs, executes nothing) and the dated cost model with a sourced rate table (see docs/INSTRUMENTS_AND_COSTS.md). 194 passed, 2 xfailed in the drafting environment. Owner machine: 129 passed, 2 xfailed after the quality and engine updates (4 Dec).

## Blockers (need owner)
- Groww API access for a test pull (30 Nov), and a read of the Groww data terms.
- Phase 1 output scope and the same-minute tie rule (ADR-0003).
- Decisions: Kite access, subagents, second strategy, recorder approval.
- Run `pip install duckdb pyarrow` in the venv, extract the 26 Nov update zip over the project, run pytest.
- Live NFT MySQL was uninstalled on 24 Nov; reinstall and restore from backup is a separate task, not on the backtest critical path. The MySQL installer is paused at a port 3306 conflict.

## Test results
- 24 Nov on the owner's machine: 6 passed, 2 xfailed. The MySQL migrations were never executed and are retired.

## Remaining effort
- Everything from ingestion onward.

## Deadline risks
1. End-of-day option file availability unverified (report by 27 Nov).
2. Kite historical access unconfirmed.
3. Iron Fly and second-strategy rules not yet written.
4. StockMock exports needed by 4 Dec.

## Decisions required
- 24 Nov: decisions 1-6. 27 Nov: strategy rules, costs and slippage. 4 Dec: StockMock exports.

## Golden test (5 Dec 2026)
- tests/test_golden_iron_fly_shape.py: four option legs, 2 lots of 75 units, stop-loss fill, dated cost model; every expected fill, cost, PnL and the final equity (100,793.76) was hand-calculated with a separate script. Synthetic data; lot size 75 and brokerage 20 per order are TEST values.
- Drafting environment: 199 passed, 2 xfailed. 7 deliberate bugs (stop fill price, lots vs units in costs, STT side, stamp side, GST base, fill before order creation) all caught.
- Not validated: real prices, the Monthly Iron Fly rules (spec draft not approved), StockMock, the Zerodha calculator.

## End-of-day loader (5 Dec 2026)
- eod_loader.py, load_eod_prices.py, EodDataProvider (tier A_EOD, one daily bar stamped at the session's last minute). See docs/EOD_LOADER.md.
- Drafting environment: 223 passed, 2 xfailed. 13 of 14 deliberate bugs caught; the survivor is an equivalent mutant (high below low is implied by the other two price checks).
- Not validated: any real file (value formats unconfirmed); UDIFF volume unit assumed; no expiry settlement.

## Analytics (5 Dec 2026)
- analytics.py: equity and drawdown, trade statistics, structure payoff at expiry. See docs/ANALYTICS.md. Hand-calculated tests (iron fly: max profit 8,625, max loss -6,375, breakevens 24,535 and 24,765 on synthetic prices).
- Drafting environment: 245 passed, 2 xfailed. 20 deliberate bugs, all caught.
- Not done: trade grouping by structure, Sharpe and other ratios (not in the Phase 1 scope), cross-check against an independent vectorised calculation (planned 15 Dec).

## Option chain and Iron Fly strike selection (11 Dec 2026)
- `src/bt/chain.py`: monthly expiry (last expiry in the month), entry/decision day (N trading days before expiry; decide at the previous day's close, fill at the entry day's open), chain loader (listed contracts with their day close, or None if untraded), nearest-strike ATM (tie goes to the lower strike), Iron Fly legs at ATM +/- wing points.
- Owner decisions used (Inputs sheet rev 5): wing distance client-chosen (validation test value 200), ATM = nearest strike to spot, entry 7 trading days before expiry (test value), a month with a missing wing or untraded leg is SKIPPED with a reason.
- Spot is an input; its source (index close) is not built yet. No price is ever filled from a model.
- Tests: tests/test_chain.py, 12 tests, 7 deliberate bugs all caught. Suite here: 261 passed, 2 xfailed (includes the held loader fix).
- Not done: the strategy that places the orders, exit handling, a month-by-month run, and the spot source.

## Monthly Iron Fly strategy, spot table, close-order carry (12 Dec 2026)
- `src/bt/iron_fly.py`: plans each month from decision-day data only (chain + spot), then `PlannedIronFly` places the four legs, optional per-leg stops (percent of the sold leg's entry-day open), and the exit at the close before expiry. A month that cannot be priced is skipped with a reason. No target exit yet (base undecided).
- `src/bt/spot.py` + `scripts/extract_spot.py`: daily spot table (`date,close,source`). Extractor reads UndrlygPric from new-format files (from 8 Jul 2024) only when every NIFTY option row agrees; unverified against the real index close until you compare one day (27 Nov 2026 closed 25607.20 on TradingView). Before 8 Jul 2024 there is NO spot source yet.
- Engine: new `EngineConfig.carry_close_orders` (default False, v1 behaviour). With True, a limit/stop order created at the session close lives through the next session only. Needed because on the daily tier the only decision time is the close; without it stops were cancelled the moment they were placed (found by the first end-to-end test).
- Hand-worked end-to-end test (tests/test_iron_fly.py): net -4500.00, equity 995,500.00, stop fills at 117.00.
- Loader fix included: a contract with volume 0 and open = high = low = 0 is "did not trade" (real files carry the old close forward). UDIFF volume UNIT is still unverified.
- Not done: real-data run, target exit, spot before Jul 2024, volume-unit fix and a replace path for the stored partition, margin, expiry settlement.

## Real-data runner (12 Dec 2026)
- `run_month` (src/bt/iron_fly.py): one engine run per month. TRADED / SKIPPED (not priced at selection) / FAILED (ran but not cleanly: a leg with no price on entry or expiry day). FAILED months' trades are NOT used and are listed with the reason. This is a data-coverage rule; the validation report must state how many months failed.
- `scripts/run_iron_fly.py`: months CSV, trades CSV, summary with the labels (end-of-day, daily-bar based; brokerage per order is an ASSUMPTION; volume not used; no target; no adjustments).
- Spot source check: the exchange-file spot matched TradingView NIFTY closes for 23, 25, 26 and 27 Nov 2026 (four of four).

## Hand check of two real months, and contracts v1.1 (12 Dec 2026)
- Oct 2024 and Apr 2026 (explain_month.py): every fill, stop, exit and gross PnL matches the stored daily prices by hand; two costs rebuilt from the rate table to the paisa.
- Found: stops were not watched on the entry day (placed at the entry-day close). Both months had the entry-day high above the stop; the test booked a next-day gap fill (about 3,300 and 4,300 too much loss). The first 27-month result (-49,055.50) was therefore biased and is NOT to be quoted.
- Fixed with `Order.attached_stop_pct` (docs/ADR-0004, owner approved): the engine attaches the stop to the actual fill and watches it on the fill bar. 12 new engine and iron fly tests, 11 deliberate bugs caught (one more mutation was a no-op).
- Open design point (not a bug): once a sold leg is stopped, its wing stays on and decays or runs, so the structure is no longer defined-risk. On daily bars the wings cannot be closed at the stop moment without inventing an intraday price.
