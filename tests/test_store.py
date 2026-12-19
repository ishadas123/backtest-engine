from datetime import date, datetime
from decimal import Decimal

import pyarrow as pa
import pytest

from bt.contracts import DataTier, PriceOrigin
from bt.schemas import DATASETS
from bt.store import ParquetDataProvider, Store, StoreError


def candle(i, minute=0, **kw):
    r = dict(instrument_id=i, ts=datetime(2026, 11, 2, 9, 15 + minute), open="100.05", high="101.10",
             low="99.95", close="100.50", volume=1000, oi=None, origin="OBSERVED")
    r.update(kw)
    return r


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def put(store, rows, **kw):
    return store.write_partition("candles_1m", rows, underlying="NIFTY", year=2026, month=11, **kw)


def test_no_float_columns_in_any_schema():
    for ds in DATASETS.values():
        for f in ds.schema:
            assert not pa.types.is_floating(f.type), f"{ds.name}.{f.name} is a float column"


def test_price_round_trip_is_exact(store):
    put(store, [candle(1, open="23456.55", high=23460.0, low=Decimal("23450.05"), close=23455.1)])
    row = store.read("candles_1m")[0:1].to_pylist()[0]
    assert row["open"] == Decimal("23456.55") and row["high"] == Decimal("23460.00")
    assert row["low"] == Decimal("23450.05") and row["close"] == Decimal("23455.10")
    assert all(isinstance(row[k], Decimal) for k in ("open", "high", "low", "close"))


def test_float_with_more_than_two_decimals_is_refused_not_rounded(store):
    with pytest.raises(StoreError, match="more than 2 decimals"):
        put(store, [candle(1, close=100.505)])


def test_nan_price_is_refused(store):
    with pytest.raises(StoreError):
        put(store, [candle(1, close=float("nan"))])


def test_timezone_aware_timestamp_is_refused(store):
    from datetime import timezone
    with pytest.raises(StoreError, match="naive IST"):
        put(store, [candle(1, ts=datetime(2026, 11, 2, 9, 15, tzinfo=timezone.utc))])


def test_missing_required_value_is_refused(store):
    with pytest.raises(StoreError, match="missing"):
        put(store, [candle(1, volume=None)])


def test_duplicate_key_is_refused(store):
    with pytest.raises(StoreError, match="duplicate"):
        put(store, [candle(1, 0), candle(1, 0)])


def test_rows_outside_partition_month_are_refused(store):
    with pytest.raises(StoreError, match="outside month"):
        put(store, [candle(1, ts=datetime(2026, 12, 1, 9, 15))])


def test_bad_origin_is_refused(store):
    with pytest.raises(StoreError, match="origin"):
        put(store, [candle(1, origin="GUESSED")])


def test_existing_partition_is_not_overwritten_by_default(store):
    put(store, [candle(1)])
    with pytest.raises(StoreError, match="already exists"):
        put(store, [candle(1, close="100.60")])


def test_reload_of_identical_data_is_unchanged_and_keeps_snapshot(store):
    put(store, [candle(1, 0), candle(1, 1)])
    before = store.snapshot().id
    r = put(store, [candle(1, 1), candle(1, 0)], mode="replace")      # same rows, different order
    assert r.status == "unchanged"
    assert store.snapshot().id == before


def test_correction_changes_snapshot_and_is_logged(store):
    put(store, [candle(1)])
    before = store.snapshot().id
    r = put(store, [candle(1, close="100.60")], mode="replace")
    assert r.status == "replaced"
    assert store.snapshot().id != before
    log = (store.root / "_log" / "writes.jsonl").read_text().splitlines()
    assert [__import__("json").loads(x)["status"] for x in log] == ["created", "replaced"]


def test_snapshot_is_stable_and_order_independent(store):
    put(store, [candle(1)])
    store.write_partition("candles_1m", [candle(2, ts=datetime(2026, 10, 1, 9, 15))],
                          underlying="NIFTY", year=2026, month=10)
    a = store.snapshot()
    assert a.id == store.snapshot().id
    assert len(a.files) == 2


def test_verify_detects_tampering(store):
    put(store, [candle(1)])
    snap = store.snapshot()
    store.verify(snap)
    f = next(store.root.rglob("part.parquet"))
    with open(f, "ab") as fh:
        fh.write(b"x")
    with pytest.raises(StoreError, match="changed"):
        store.verify(snap)


def test_read_uses_only_snapshot_files(store):
    put(store, [candle(1)])
    snap = store.snapshot()
    store.write_partition("candles_1m", [candle(1, ts=datetime(2026, 10, 1, 9, 15))],
                          underlying="NIFTY", year=2026, month=10)
    assert store.read("candles_1m", snapshot=snap).num_rows == 1
    assert store.read("candles_1m").num_rows == 2


def test_read_filters_half_open_interval_and_instrument(store):
    put(store, [candle(1, m) for m in range(5)] + [candle(2, m) for m in range(5)])
    t = store.read("candles_1m", instrument_ids=[1], start=datetime(2026, 11, 2, 9, 16),
                   end=datetime(2026, 11, 2, 9, 18))
    assert [r["ts"].minute for r in t.to_pylist()] == [16, 17]
    assert {r["instrument_id"] for r in t.to_pylist()} == {1}


def test_read_prunes_months_outside_range(store):
    store.write_partition("candles_1m", [candle(1, ts=datetime(2026, 10, 1, 9, 15))],
                          underlying="NIFTY", year=2026, month=10)
    put(store, [candle(1)])
    files = store._select_files(DATASETS["candles_1m"], None, {}, datetime(2026, 11, 1), datetime(2026, 12, 1))
    assert len(files) == 1 and "month=11" in files[0].as_posix()


def test_reading_empty_store_returns_empty_table_with_schema(store):
    t = store.read("candles_1m")
    assert t.num_rows == 0 and t.schema == DATASETS["candles_1m"].schema


def test_unsafe_partition_value_is_refused(store):
    with pytest.raises(StoreError, match="unsafe"):
        store.write_partition("candles_1m", [candle(1)], underlying="../x", year=2026, month=11)


def test_reference_dataset_with_empty_cost_rates(store):
    store.write_partition("cost_rates", [], mode="create")
    assert store.read("cost_rates").num_rows == 0


def test_cost_rate_requires_source_note(store):
    row = dict(effective_from=date(2025, 4, 1), effective_to=None, segment="OPT", component="STT",
               rate="0.001", unit="PCT_OF_TURNOVER", source_note=None)
    with pytest.raises(StoreError, match="missing"):
        store.write_partition("cost_rates", [row])


def test_provider_returns_bars_with_decimals_and_origin(store):
    store.write_partition("instruments", [dict(instrument_id=1, underlying="NIFTY", segment="INDEX",
                                               tradingsymbol="NIFTY 50", lot_size=1)])
    put(store, [candle(1, m) for m in range(3)])
    p = ParquetDataProvider(store, store.snapshot())
    bars = p.bars(1, datetime(2026, 11, 2, 9, 15), datetime(2026, 11, 2, 9, 17), 1)
    assert [b.ts.minute for b in bars] == [15, 16]
    assert bars[0].close == Decimal("100.50") and bars[0].origin == PriceOrigin.OBSERVED
    assert p.data_tier() == DataTier.B_1M


def test_provider_does_not_serve_other_timeframes(store):
    with pytest.raises(NotImplementedError):
        ParquetDataProvider(store).bars(1, datetime(2026, 11, 2), datetime(2026, 11, 3), 15)


def test_merge_adds_days_and_is_idempotent(store):
    put(store, [candle(1, 0), candle(1, 1)])
    r = store.merge_partition("candles_1m", [candle(1, 1), candle(1, 2)], underlying="NIFTY", year=2026, month=11)
    assert r.rows == 3
    again = store.merge_partition("candles_1m", [candle(1, 2)], underlying="NIFTY", year=2026, month=11)
    assert again.status == "unchanged"
    assert store.read("candles_1m").num_rows == 3


def test_merge_refuses_conflicting_values_for_same_key(store):
    put(store, [candle(1, 0)])
    with pytest.raises(StoreError, match="conflict"):
        store.merge_partition("candles_1m", [candle(1, 0, close="100.60")], underlying="NIFTY", year=2026, month=11)
    assert store.read("candles_1m").to_pylist()[0]["close"] == Decimal("100.50")


def test_merge_creates_partition_when_missing(store):
    r = store.merge_partition("candles_1m", [candle(1, 0)], underlying="NIFTY", year=2026, month=11)
    assert r.status == "created"
