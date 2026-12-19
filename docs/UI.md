# Thin UI (FastAPI + React)

Run it (from the repo folder, the same one you run pytest in):

    .\.venv\Scripts\python.exe scripts\run_api.py

then open http://127.0.0.1:8000/ . The API, the run worker and the prebuilt UI (ui\dist) all run in that one process; stop it
with Ctrl+C. Node.js is NOT needed to use the UI, only to change it.

What it does: queue a Monthly Iron Fly run from a form, watch its status, open a finished run (labels, metrics, equity curve,
net P&L by month, months table, trades table). Every result carries the data tier ("End-of-day, daily-bar based") and the list of
what the result is not (brokerage is an assumption, volume unused, no target, not validated against StockMock).

Where things are read and written (relative to the folder you start it in, unless the environment variable is set):
- data: BT_DATA_ROOT from .env; run registry: registry.sqlite next to the data folder (BT_REGISTRY_PATH)
- spot table reference\spot_NIFTY.csv (BT_SPOT_PATH); cost rates reference\cost_rates.csv (BT_RATES_PATH);
  instrument_problems.csv (BT_PROBLEMS_PATH)
- finished results: results\run_<id>.json next to the data folder (BT_RESULTS_DIR)

Run window: "First expiry on or after" and "Last expiry on or before". A month whose expiry is outside it is not run.
A run is executed one at a time; the 27-month range takes about as long as scripts\run_iron_fly.py.
Equity curve and max drawdown: starting capital, then each traded month end. The drawdown is month-end only and includes a loss
in the first month (scripts\run_iron_fly.py now prints the same number).

Change the UI (needs Node.js):

    cd ui
    npm.cmd install
    npm.cmd run dev        # http://localhost:5173, talks to the API on port 8000
    npm.cmd run build      # rewrites ui\dist, which run_api.py serves

Limits: one strategy (iron_fly_monthly, NIFTY), end-of-day tier only, local single user, no login (bound to 127.0.0.1).
The API refuses unknown parameter names and bad values at launch (HTTP 422); a run that cannot execute is marked FAILED with
the reason shown on the run page.
