# Instrument master, API skeleton and dated costs (built 4 Dec 2026)

Status: built and tested in the drafting environment. Not yet run on the owner's machine, and not yet run on real NSE files.

## Instrument master (`src/bt/instruments.py`, `scripts/build_instruments.py`)
- Parses both NSE end-of-day F&O formats (UDIFF from 8 Jul 2024, older format before). Keeps only the requested index
  underlyings (default NIFTY) and only index futures and options (IDF/IDO new, FUTIDX/OPTIDX old). `NIFTYNXT50` and other
  names that start with NIFTY are not mixed in (exact symbol match).
- The date inside each file must equal the date it was loaded for; otherwise the run stops and writes nothing.
- Natural key: (underlying, segment, expiry, strike, option type). `instrument_id` is assigned once and never renumbered;
  new contracts get the next ids in sorted key order, so day order does not change ids.
- Our own symbol names, not a broker's: `NIFTY`, `NIFTY-29SEP2026-FUT`, `NIFTY-29SEP2026-24650-CE`.
- `instrument_seen` (new dataset): first and last day each contract appeared in the files. `MasterCatalog.expiries(on_date)`
  returns only expiries already seen on or before `on_date` and not yet expired, so a strategy cannot pick an expiry that
  was not listed yet. Limit: a contract listed on a day whose file is missing shows up one trading day late.
- **Lot size.** The new format states it (`NewBrdLotQty`). The old format does not. For old-format contracts the lot size
  must come from `reference/lot_sizes.csv` (by contract EXPIRY range, one source note per row). A contract with no lot size,
  a conflict between file and table, or a lot size that changes is reported in `instrument_problems.csv` and LEFT OUT of the
  master. Nothing is guessed. The shipped `lot_sizes.csv` is empty (header only) on purpose.
- Date and strike formats in real files are not yet confirmed (I have only seen the column names). The parser accepts ISO,
  `YYYYMMDD` and `DD-MON-YYYY` dates and refuses anything else, so a surprise stops the run with the file name.

## API skeleton (`src/bt_api/app.py`, `scripts/run_api.py`)
- Endpoints: `GET /health`, `GET /data/coverage`, `GET /runs`, `GET /runs/{id}`, `POST /runs`, `POST /runs/{id}/cancel`.
- It queues runs in the registry and reads status. It executes nothing: the worker that claims QUEUED runs is not built.
- Local only (127.0.0.1, CORS for localhost:3000 and :5173), no login. Add authentication before any wider use.
- The engine does not import it (a test checks). Needs `pip install fastapi uvicorn httpx`.

## Dated costs (`src/bt/costs.py`, `reference/cost_rates.csv`, `scripts/load_cost_rates.py`)
- `DatedCostModel`: STT (sell side), stamp duty (buy side), NSE transaction charge, SEBI fee, GST 18% on
  (brokerage + SEBI fee + transaction charge), and a flat brokerage per fill that YOU set (no default on purpose).
- Rates are percentages with effective dates and a source note on every row (NSE circulars NSE/FATAX/73524, NSE/FA/73061,
  NSE/FA/56129, and Zerodha's published bulletins and pricing page). They are the retail amounts a broker passes on
  (they exclude the NSE IPFT contribution, which the broker does not charge).
- **UNVERIFIED stretch: 1 Jan 2021 to 26 Jul 2022.** The earliest document I found for those rates is dated Jul 2022. The
  model refuses those dates unless a run says `allow_unverified=True`, and then records which rates were used. Before
  trusting a result that starts in 2021, check that stretch against the exchange circulars of that time.
- Refuses (raises) for: a date with no rate, equity or index segments, exercise of an option (settlement is not built),
  zero or negative quantity, negative price.
- NSE rates only. A Sensex contract (BSE) would be charged NSE rates because the cost interface does not carry the exchange.
  Fix = add the exchange to the cost call (contracts v1.1) and enter BSE rates.
- Rounded to paise per fill (half up). Contract notes round per day, so expect differences of a few paise.
- Brokerage per fill is an assumption, not a statutory rate. Zerodha publishes flat Rs 20 per executed order for options;
  whether that is what you pay and how an adjustment counts as an order is your input (O3).

## Owner inputs still needed
1. Lot-size history for NIFTY by expiry date (with the circular behind each row) for the pre-July-2024 files.
2. Brokerage per order and the broker whose charges you want to model.
3. Run `build_instruments.py` on your machine; it downloads the public NSE files (as the audit did) and reports problems.
