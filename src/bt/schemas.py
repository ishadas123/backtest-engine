"""Parquet dataset definitions (ADR-0002).

One place that says what every stored table looks like. Rules:
  * prices are DECIMAL(12,2), never floats (a test enforces "no float columns");
  * volume and open interest are int64;
  * timestamps are naive IST (no timezone), microsecond precision;
  * every dataset has a unique key; duplicates are rejected on write.
Partition keys live in the directory path (underlying=NIFTY/year=2026/month=11), not in the file.
"""
from __future__ import annotations

from dataclasses import dataclass

import pyarrow as pa

PRICE = pa.decimal128(12, 2)
RATE = pa.decimal128(18, 8)
TS = pa.timestamp("us")          # naive IST


@dataclass(frozen=True)
class Dataset:
    name: str
    group: str                    # "market", "reference" (top-level folder)
    schema: pa.Schema
    key: tuple[str, ...]          # unique key; also the sort order
    partition_keys: tuple[str, ...] = ()
    time_column: str | None = None  # column checked against year/month partition keys


CANDLES_1M = Dataset(
    name="candles_1m", group="market",
    schema=pa.schema([
        ("instrument_id", pa.int32()),
        ("ts", TS),                       # bar START time
        ("open", PRICE), ("high", PRICE), ("low", PRICE), ("close", PRICE),
        ("volume", pa.int64()),
        ("oi", pa.int64()),               # nullable: indices have no OI
        ("origin", pa.string()),          # OBSERVED or MODELED
    ]),
    key=("instrument_id", "ts"),
    partition_keys=("underlying", "year", "month"),
    time_column="ts",
)

EOD_PRICES = Dataset(
    name="eod_prices", group="market",
    schema=pa.schema([
        ("instrument_id", pa.int32()),
        ("trade_date", pa.date32()),
        ("open", PRICE), ("high", PRICE), ("low", PRICE), ("close", PRICE),
        ("settle", PRICE),
        ("volume", pa.int64()),
        ("oi", pa.int64()),
        ("origin", pa.string()),
    ]),
    key=("instrument_id", "trade_date"),
    partition_keys=("underlying", "year"),
    time_column="trade_date",
)

INSTRUMENTS = Dataset(
    name="instruments", group="reference",
    schema=pa.schema([
        ("instrument_id", pa.int32()),
        ("underlying", pa.string()),
        ("segment", pa.string()),         # INDEX, EQ, FUT, OPT
        ("tradingsymbol", pa.string()),
        ("expiry", pa.date32()),
        ("strike", PRICE),
        ("option_type", pa.string()),     # CE or PE
        ("lot_size", pa.int32()),
    ]),
    key=("instrument_id",),
)

INSTRUMENT_SEEN = Dataset(
    name="instrument_seen", group="reference",
    schema=pa.schema([
        ("instrument_id", pa.int32()),
        ("first_seen", pa.date32()),      # first trading day the contract appears in the files we processed
        ("last_seen", pa.date32()),
    ]),
    key=("instrument_id",),
)

CALENDAR = Dataset(
    name="calendar", group="reference",
    schema=pa.schema([
        ("trade_date", pa.date32()),
        ("is_trading_day", pa.bool_()),
        ("session_start", pa.string()),   # "09:15"; differs on special sessions
        ("session_end", pa.string()),     # "15:30"
        ("note", pa.string()),
    ]),
    key=("trade_date",),
)

COST_RATES = Dataset(
    name="cost_rates", group="reference",
    schema=pa.schema([
        ("effective_from", pa.date32()),
        ("effective_to", pa.date32()),    # null = still in force
        ("segment", pa.string()),
        ("component", pa.string()),       # e.g. STT, EXCHANGE_TXN, SEBI, GST, STAMP, BROKERAGE
        ("rate", RATE),
        ("unit", pa.string()),            # e.g. PCT_OF_TURNOVER, FLAT_PER_ORDER
        ("source_note", pa.string()),     # where the rate came from; required
    ]),
    key=("effective_from", "segment", "component"),
)

DATASETS: dict[str, Dataset] = {d.name: d for d in
                                (CANDLES_1M, EOD_PRICES, INSTRUMENTS, INSTRUMENT_SEEN, CALENDAR, COST_RATES)}

NON_NULLABLE: dict[str, tuple[str, ...]] = {
    "candles_1m": ("instrument_id", "ts", "open", "high", "low", "close", "volume", "origin"),
    "eod_prices": ("instrument_id", "trade_date", "open", "high", "low", "close", "settle", "origin"),
    "instruments": ("instrument_id", "underlying", "segment", "tradingsymbol", "lot_size"),
    "instrument_seen": ("instrument_id", "first_seen", "last_seen"),
    "calendar": ("trade_date", "is_trading_day"),
    "cost_rates": ("effective_from", "segment", "component", "rate", "unit", "source_note"),
}
VALID_ORIGINS = ("OBSERVED", "MODELED")
