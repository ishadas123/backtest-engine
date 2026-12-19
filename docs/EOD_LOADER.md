# End-of-day price loader (5 Dec 2026)

Files: src/bt/eod_loader.py, scripts/load_eod_prices.py. Tests: tests/test_eod_loader.py, tests/test_load_eod_script.py.

## Run order
1. scripts\build_calendar.py (done), scripts\build_instruments.py with lot sizes (O32; it also downloads the files into bhavcopy_cache).
2. `.\.venv\Scripts\python.exe scripts\load_eod_prices.py --start 2026-09-01 --end 2026-11-27`  (reads the cache, downloads nothing).

## What it stores (dataset eod_prices, one row per contract per day)
open, high, low, close, settle, volume in UNITS, open interest, origin OBSERVED.

## Rules
- A contract with all four prices zero did not trade: counted, not stored. No price is invented.
- Inconsistent rows (high below close, low above open, settle missing, negative volume) are rejected and listed in eod_rejects.csv.
- Contracts missing from the instrument master (for example lot size unknown) are counted and left out.
- Old format volume is CONTRACTS, converted to units with the master's lot size. New format volume is ASSUMED to be units
  (unverified): the script warns if any volume is not a multiple of the lot size.
- A parse error stops the run and writes nothing. Re-running is safe; a changed value for a stored row is refused.

## Daily bars in the engine (EodDataProvider)
- One bar per day stamped 15:29 (last minute of the session), so it closes at 15:30. A strategy sees a day's prices after the
  close; its orders fill at the NEXT day's open. Tested through the engine.
- Stoploss or target inside a day cannot be tested: every result on this tier must say "daily-bar based".
- The engine still refuses a position held to its expiry (settlement is not built), so a strategy must close before the expiry day.
  This matters for the Monthly Iron Fly exit rule.

## Not confirmed
Real-file value formats (only column names seen). The first real run may need a fix.
