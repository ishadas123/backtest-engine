# Backtest engine: working rules

Deadline: first validated MVP on 20 December 2026. Correctness over deadline.

## Non-negotiables
- No fabricated data. Missing data is reported, never filled. Modelled prices are labelled MODELED and are opt-in.
- No look-ahead: a strategy sees closed bars only; an order created on bar N fills on bar N+1.
- No strategy is complete without tested calculations (golden dataset + independent cross-check).
- Never claim StockMock validation unless the comparison was actually performed.
- No adjustment, slippage or margin rule that the owner has not approved in writing.
- If option data coverage is insufficient, state the limitation and implement only what the data supports.
- No order placement of any kind. `tests/test_guard_no_order_calls.py` enforces this.
- Credentials live in `.env` only. Never in source, never in Git.
- No destructive operation (deleting data or snapshot files), no change to existing NFT_ / AF_ tables, no purchase of data, no external deploy without the owner's approval.

## Architecture
- The data layer is the contract (ADR-0002): Parquet files read through DuckDB, run state in a SQLite registry. Market-data file and query access lives in `src/bt/store.py`, run-state SQL in `src/bt/registry.py`, dataset definitions in `src/bt/schemas.py`. A run is launched with a `run_id` only; its config is a frozen JSON snapshot with the data snapshot id.
- The engine never imports FastAPI or any UI code. Stream F (API/UI) calls the engine; the reverse never happens.
- Contracts in `src/bt/contracts.py` are DRAFT v1 (proposed 27 Nov 2026) and are frozen only when the owner approves; see docs/CONTRACTS_V1_REVIEW.md. Changes need an ADR in `docs/`.
- Timestamps: naive IST in market data. Prices as decimals or integer paise, never floats; volume and OI int64.
- Parquet partitions are written once and never edited in place; a correction rewrites the partition and changes the snapshot id. DuckDB is read-only for queries; only SQLite holds run state.

## Priorities
P0 data integrity, core engine, reproducibility. P1 execution realism, strategy correctness. P2 options, analytics. P3 extra strategies, optimisation. P4 API/UI (stream F; never at the cost of P0-P2).

## Daily
Update `docs/PROJECT_STATUS.md`: completed, in progress, blockers, test results, remaining effort, deadline risks, decisions required.
