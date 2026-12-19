# ADR-0001: Foundations

Status: ACCEPTED 29 Nov 2026. Decisions 1, 2 (column types) and 3 are superseded by ADR-0002 (25 Nov 2026). Decision 6 is under review: ADR-0003 may allow 1-minute option data if the Groww test pull passes.
Date: 2026-11-23

## Decisions
1. ~~**MySQL 8** in a separate database from the live NFT_/AF_ tables. Prefixes MKT_ (market data), BT_ (runs), OPS_ (operations). A read-only account is used to inspect NFT_ tables. No NFT_/AF_ table is modified.~~ Superseded by ADR-0002: Parquet + DuckDB + SQLite. The rule that no NFT_/AF_ table is modified still holds.
2. **Time**: naive IST timestamps in market data (kept in ADR-0002). Prices as decimals, never floats; volume and OI as 64-bit integers.
3. ~~**SQL is the contract**: all SQL in `src/bt/db.py`.~~ Superseded by ADR-0002 (data layer in `src/bt/store.py`). Still true: runs start from a `run_id`; config is a frozen JSON snapshot with a hash.
4. **No look-ahead**: strategies see closed bars only; an order created on bar N fills on bar N+1; if a stop and a limit trigger in the same bar, the less favourable outcome is applied.
5. **Data tiers**: Tier A end-of-day exchange files (options, futures), Tier B 1-minute candles. Each run records the tier used. A modelled price is labelled MODELED and used only if the owner opts in.
6. **MVP options scope**: end-of-day prices only; no intraday option stops or fills.
7. **No order placement**: enforced by `tests/test_guard_no_order_calls.py`.
8. **Costs**: dated, versioned rate table (cost-rate reference table), seeded empty. Rates are entered from published schedules with a source note; none is assumed.
9. **Thin UI (stream F)** calls the engine and reads run results; the engine never imports it.

## Not decided here
Adjustment rules, slippage rules, margin model: need the owner's written approval before implementation.
