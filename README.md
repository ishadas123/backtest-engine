# Backtest engine (MVP, 19 Dec 2026)

An in-house backtesting engine for Indian index options and futures, built to run on NSE end-of-day data. It is independent of any UI, and a thin FastAPI + React page sits on top of it.

**Read this first.** Every result is *daily-bar based*: one bar per day, decisions at the 15:30 close, orders filled at the next day's open, stops tested against the day's high. Nothing intraday is tested. No result has been reconciled against StockMock or a broker, and no result is evidence that a strategy works.

## What is in it

| Area | Where |
|---|---|
| Contracts (frozen v1, v1.1 attached stops) | `src/bt/contracts.py`, `docs/ADR-0004-*.md` |
| Storage: Parquet read through DuckDB, SQLite run registry | `src/bt/store.py`, `src/bt/registry.py`, `docs/ADR-0002-*.md` |
| Event engine, order fills, portfolio and mark-to-market | `src/bt/engine.py`, `fills.py`, `portfolio.py` |
| Dated cost model (STT, stamp duty, exchange, SEBI, GST, flat brokerage) | `src/bt/costs.py`, `reference/cost_rates.csv` |
| End-of-day loader, instrument master, calendar, spot table | `eod_loader.py`, `instruments.py`, `calendar.py`, `spot.py` |
| Strategies: Monthly Iron Fly, Iron Condor, NIFTY futures trend sample | `iron_fly.py`, `iron_fly_batch.py`, `futures_trend.py` |
| API and UI | `src/bt_api/`, `ui/` |
| Independent cross-check (imports nothing from `bt`) | `scripts/crosscheck_iron_fly.py` |

## Setup (Windows, Python 3.12)

```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,api]"
copy .env.example .env
```

Edit `.env` and set `BT_DATA_ROOT` to a local folder for your data. Never commit `.env`. The data itself (NSE end-of-day files, Parquet tables, run outputs) is **not** in this repository, and neither is the spot table `reference/spot_NIFTY.csv`, which is derived from NSE files. Build it from your own NSE files with `scripts\extract_spot.py` (see `--help`).

Use `npm.cmd`, not `npm`, for the UI.

## Tests

```
.\.venv\Scripts\python.exe -m pytest
```

Last full run (19 Dec 2026): 382 passed, 2 expected failures.

## Running

Strategies read prices from `BT_DATA_ROOT`. Each script prints its options with `--help`.

```
:: Monthly Iron Fly, 1 lot, wing 200, entry 7 trading days before expiry, 30% stop, exit all legs after a stop
.\.venv\Scripts\python.exe scripts\run_iron_fly.py --first-month 2024-08 --last-month 2026-11 --lots 1 --wing 200 --days-before 7 --stop-pct 30 --stop-mode exit_all

:: Iron Condor: add --short-offset (sold strikes this many points either side of ATM)
:: Independent cross-check of the Iron Fly or Condor run (exit code 1 unless every month matches)
.\.venv\Scripts\python.exe scripts\crosscheck_iron_fly.py --help

:: Futures trend sample
.\.venv\Scripts\python.exe scripts\run_futures_trend.py --first-day 2024-08-12 --last-day 2026-11-19 --sma-days 20

:: Explain one futures trade by hand
.\.venv\Scripts\python.exe scripts\explain_futures_trade.py --first-day 2024-08-12 --last-day 2026-11-19 --sma-days 20 --trade 3

:: UI and API: http://127.0.0.1:8000/ (local only, API docs at /docs)
.\.venv\Scripts\python.exe scripts\run_api.py
```

Brokerage is an assumption set per run (20 per order was used for every reported result). Options `--brokerage`, `--capital`, `--spot` and `--rates` are described in `--help`.

## Data limits

- NSE end-of-day files from 8 Jul 2024 to 27 Nov 2026 (589 trading days). No spot or option data before 8 Jul 2024.
- 518 contracts whose lot size changed during their life are left out of the instrument master, so a month that depends on one is skipped with a reason.
- Volume is stored but not used: its unit is unresolved.
- Some exchange-replaced listings stop trading long before their expiry date. They are detected from the price data and are never used as a month's expiry.
- Margin, funding and slippage are not modelled. BSE contracts would be charged NSE rates.

## Known issues and not done

- Not reconciled against StockMock or a broker.
- Historical ingestion from Kite or Groww is not done. The Groww loader code has never been run against the real service.
- Only 3 of 40 futures trades have been rebuilt by hand. The Iron Fly stop variants other than exit-all (wing-stays, no stop) have not been re-run on the 28-month data.
- The UI is local only, has no login, runs Iron Fly and Iron Condor only (no futures), and a run killed mid-way stays RUNNING.
- Strategy results are single untuned parameter sets with no out-of-sample test.
- Some planned items (candle-based runs, the broader strategy set) are still in progress.

## Rules this project follows

Correctness over deadline. No fabricated data. Modelled prices are opt-in and labelled. No strategy is called complete without tested calculations. Frozen contracts change only through an ADR with owner approval.
