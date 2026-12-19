# ADR-0002: Storage is Parquet + DuckDB, with a SQLite run registry

Status: ACCEPTED by the owner on 25 Nov 2026; implemented 26 Nov 2026 ("lets proceed with that"). Supersedes ADR-0001 decisions 1 and 3.
Date: 2026-11-25

## Context
MySQL setup consumed 24-25 Nov (lost root password, uninstall, port 3306 conflict) and the MySQL schema had never been run. The workload is large, append-once, read-many history scanned by a single process, which suits columnar files. The 20 Dec 2026 deadline makes infrastructure risk expensive. The live NFT pipeline keeps using MySQL; nothing here changes it.

## Decision
1. **Market data**: Parquet files under `data/market/`, partitioned by underlying, year and month, sorted by instrument and timestamp. Tier A (end-of-day) and Tier B (1-minute) are separate datasets.
2. **Query engine**: DuckDB reads the Parquet files in place, opened read-only for queries. DuckDB and PyArrow versions are pinned.
3. **Reference data** (instrument master, expiry master, trading calendar, effective-dated cost rates): small Parquet tables under `data/reference/`. The cost-rate table starts empty; rates are entered from published schedules with a source note.
4. **Run registry and control**: one SQLite file (`registry.sqlite`): run id, status, timestamps, config hash, data snapshot id. The API launches a worker with a `run_id` only.
5. **Run outputs**: Parquet per run under `runs/<run_id>/` (orders, fills, equity, metrics, checks) plus the frozen config JSON.
6. **Data snapshot id**: a hash of the Parquet partitions a run read. It is stored with the run, and a rerun must give identical results.
7. **Writes**: one file per instrument-month or day partition, never appended in place. A correction rewrites the partition and changes the snapshot id.
8. **Types and time**: prices as DECIMAL(12,2) or integer paise, never floats; volume and OI as int64; timestamps are naive IST.
9. **Two modules**: all market-data file and query access lives in `src/bt/store.py` (behind the `DataProvider` interface in `contracts.py`); all run-state SQL lives in `src/bt/registry.py`. Dataset definitions are in `src/bt/schemas.py`.
10. **Live system**: the engine does not read or write MySQL. Only the option recorder, once approved, reads NFT tables through a read-only account, outside 09:15-15:30 where possible.

## Consequences
- No database server for the engine; `pip install duckdb pyarrow`.
- DuckDB allows one writing process, so run state never lives in DuckDB.
- Migrations V001-V003 (`migrations/`) are retired. They were never executed.
- If a database is needed later (several users writing at once), only `store.py` and the registry change.

## To measure, not assume
File size and read speed for real option data. This is measured on the 27 Nov Kite sample.
