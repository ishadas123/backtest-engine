from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from bt.kite_pull import PullError, describe_day, find_index, pull_index_day, to_rows
from bt.store import Store, StoreError

IST = timezone(timedelta(hours=5, minutes=30))
NO_SLEEP = lambda s: None


class FakeKite:
    def __init__(self, days=None, bars=375):
        self.days = days or {}
        self.calls = []

    def instruments(self, exchange):
        return [dict(segment="INDICES", tradingsymbol="NIFTY 50", instrument_token=256265),
                dict(segment="INDICES", tradingsymbol="NIFTY BANK", instrument_token=260105),
                dict(segment="NSE", tradingsymbol="NIFTY 50", instrument_token=1)]

    def historical_data(self, token, start, end, interval):
        self.calls.append((token, start, end, interval))
        return self.days.get(start.date(), [])


def day_rows(day, n=375, base="23000.05"):
    out = []
    for m in range(n):
        out.append(dict(date=datetime(day.year, day.month, day.day, 9, 15, tzinfo=IST) + timedelta(minutes=m),
                        open=23000.05, high=23010.5, low=22995.0, close=23005.25, volume=0))
    return out


def test_find_index_uses_indices_segment_only():
    assert find_index(FakeKite().instruments("NSE"), "NIFTY 50")["instrument_token"] == 256265
    with pytest.raises(PullError):
        find_index(FakeKite().instruments("NSE"), "NIFTY NOPE")


def test_timestamps_become_naive_ist_and_prices_stay_exact():
    rows = to_rows(1, day_rows(date(2026, 11, 26), n=1))
    assert rows[0]["ts"] == datetime(2026, 11, 26, 9, 15) and rows[0]["ts"].tzinfo is None


def test_full_day_pull_stores_375_bars_and_reports_clean(tmp_path):
    store, d = Store(tmp_path), date(2026, 11, 26)
    kite = FakeKite({d: day_rows(d)})
    rep = pull_index_day(kite, store, "NIFTY 50", d, sleep=NO_SLEEP)
    assert rep.rows == 375 and rep.missing_minutes == () and rep.outside_session == 0 and rep.ohlc_violations == 0
    t = store.read("candles_1m")
    assert t.num_rows == 375 and t.to_pylist()[0]["close"] == Decimal("23005.25")
    assert store.read("instruments").to_pylist()[0]["tradingsymbol"] == "NIFTY 50"
    assert kite.calls[0][0] == 256265 and kite.calls[0][3] == "minute"


def test_two_days_in_same_month_accumulate_and_rerun_changes_nothing(tmp_path):
    store, d1, d2 = Store(tmp_path), date(2026, 11, 25), date(2026, 11, 26)
    kite = FakeKite({d1: day_rows(d1), d2: day_rows(d2)})
    pull_index_day(kite, store, "NIFTY 50", d1, sleep=NO_SLEEP)
    pull_index_day(kite, store, "NIFTY 50", d2, sleep=NO_SLEEP)
    before = store.snapshot().id
    pull_index_day(kite, store, "NIFTY 50", d2, sleep=NO_SLEEP)
    assert store.read("candles_1m").num_rows == 750 and store.snapshot().id == before


def test_changed_values_on_repull_are_refused(tmp_path):
    store, d = Store(tmp_path), date(2026, 11, 26)
    pull_index_day(FakeKite({d: day_rows(d)}), store, "NIFTY 50", d, sleep=NO_SLEEP)
    changed = day_rows(d)
    changed[10]["close"] = 23001.0
    with pytest.raises(StoreError, match="conflict"):
        pull_index_day(FakeKite({d: changed}), store, "NIFTY 50", d, sleep=NO_SLEEP)


def test_holiday_returns_zero_rows_and_writes_nothing(tmp_path):
    store, d = Store(tmp_path), date(2026, 11, 26)
    rep = pull_index_day(FakeKite(), store, "NIFTY 50", d, sleep=NO_SLEEP)
    assert rep.rows == 0 and store.snapshot().files == ()


def test_report_flags_missing_minutes_and_bad_ohlc():
    d = date(2026, 11, 26)
    rows = to_rows(1, day_rows(d))
    del rows[5]
    rows[7]["high"] = Decimal("22000.00")
    rep = describe_day(d, rows)
    assert rep.rows == 374 and rep.missing_minutes == ("09:20",) and rep.ohlc_violations == 1
