from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from bt.groww_pull import (GrowwPullError, describe_rows, expiry_code, fetch_candles, find_contracts,
                           future_symbol, index_symbol, option_symbol, parse_ts, to_rows, windows)

NO_SLEEP = lambda s: None


class FakeGroww:
    EXCHANGE_NSE, SEGMENT_CASH, SEGMENT_FNO = "NSE", "CASH", "FNO"
    CANDLE_INTERVAL_MIN_1 = "1minute"

    def __init__(self, shape="plain", with_oi=True):
        self.calls, self.shape, self.with_oi = [], shape, with_oi

    def get_historical_candles(self, **kw):
        self.calls.append(kw)
        a = datetime.strptime(kw["start_time"], "%Y-%m-%d %H:%M:%S")
        b = datetime.strptime(kw["end_time"], "%Y-%m-%d %H:%M:%S")
        candles, t = [], a.replace(second=0)
        while t <= b:                                           # inclusive ends, so edges repeat across windows
            if 9 * 60 + 15 <= t.hour * 60 + t.minute < 15 * 60 + 30:
                row = [t.isoformat(), 100.5, 101.0, 100.0, 100.75, 10, 500 if self.with_oi else None]
                candles.append(row)
            t += timedelta(minutes=1)
        resp = {"candles": candles, "interval_in_minutes": 1}
        return {"payload": resp} if self.shape == "wrapped" else resp


def test_symbols():
    assert expiry_code(date(2025, 9, 30)) == "30Sep25" and expiry_code(date(2026, 1, 6)) == "06Jan26"
    assert option_symbol("NIFTY", date(2025, 9, 30), 24650, "CE") == "NSE-NIFTY-30Sep25-24650-CE"
    assert option_symbol("NIFTY", date(2025, 9, 30), 24650.0, "PE") == "NSE-NIFTY-30Sep25-24650-PE"
    assert future_symbol("NIFTY", date(2025, 9, 30)) == "NSE-NIFTY-30Sep25-FUT" and index_symbol("NIFTY") == "NSE-NIFTY"
    with pytest.raises(GrowwPullError):
        option_symbol("NIFTY", date(2025, 9, 30), 24650, "XX")


def test_find_contracts_matches_strike_and_type_exactly():
    cs = ["NSE-NIFTY-30Sep25-24650-CE", "NSE-NIFTY-30Sep25-24650-PE", "NSE-NIFTY-30Sep25-124650-CE", "NSE-NIFTY-30Sep25-FUT"]
    assert find_contracts(cs, 24650, "CE") == ["NSE-NIFTY-30Sep25-24650-CE"]


def test_parse_ts_iso_epoch_and_timezone():
    assert parse_ts("2025-09-24T10:30:00") == datetime(2025, 9, 24, 10, 30)
    ist = timezone(timedelta(hours=5, minutes=30))
    epoch = datetime(2025, 9, 24, 10, 30, tzinfo=ist).timestamp()
    assert parse_ts(epoch) == datetime(2025, 9, 24, 10, 30)
    assert parse_ts("2025-09-24T05:00:00+00:00") == datetime(2025, 9, 24, 10, 30)


def test_windows_are_contiguous_and_within_limit():
    a, b = datetime(2025, 1, 1), datetime(2025, 4, 1)
    w = windows(a, b)
    assert w[0][0] == a and w[-1][1] == b
    assert all(x[1] == y[0] for x, y in zip(w, w[1:]))
    assert all((e - s).days <= 30 for s, e in w) and len(w) == 4
    assert windows(a, a) == [(a, a)]


def test_fetch_chunks_requests_and_removes_duplicate_edges():
    g = FakeGroww()
    a, b = datetime(2025, 9, 1, 9, 0), datetime(2025, 9, 1, 15, 35)
    one = fetch_candles(g, "NSE-NIFTY", "SEGMENT_CASH", a, b, sleep=NO_SLEEP)
    assert len(one) == 375 and len(g.calls) == 1
    assert g.calls[0]["groww_symbol"] == "NSE-NIFTY" and g.calls[0]["segment"] == "CASH"
    assert g.calls[0]["candle_interval"] == "1minute" and g.calls[0]["exchange"] == "NSE"
    g2 = FakeGroww()
    many = fetch_candles(g2, "NSE-NIFTY", "SEGMENT_CASH", datetime(2025, 9, 1, 15, 0), datetime(2025, 10, 6, 10, 0), sleep=NO_SLEEP)
    assert len(g2.calls) == 2
    stamps = [parse_ts(c[0]) for c in many]
    assert stamps == sorted(set(stamps))                        # no duplicates at the window edge, sorted
    assert all((datetime.strptime(c["end_time"], "%Y-%m-%d %H:%M:%S") - datetime.strptime(c["start_time"], "%Y-%m-%d %H:%M:%S")).days <= 30 for c in g2.calls)


def test_payload_wrapped_response_is_accepted():
    g = FakeGroww(shape="wrapped")
    assert len(fetch_candles(g, "x", "SEGMENT_FNO", datetime(2025, 9, 1, 9, 15), datetime(2025, 9, 1, 9, 30), sleep=NO_SLEEP)) == 16   # fake treats the end as inclusive


def test_rows_prices_oi_and_report():
    g = FakeGroww()
    raw = fetch_candles(g, "x", "SEGMENT_FNO", datetime(2025, 9, 1, 9, 0), datetime(2025, 9, 1, 15, 35), sleep=NO_SLEEP)
    rows = to_rows(7, raw)
    assert rows[0]["ts"] == datetime(2025, 9, 1, 9, 15) and rows[0]["oi"] == 500 and rows[0]["origin"] == "OBSERVED"
    rep = describe_rows(date(2025, 9, 1), rows)
    assert rep["rows"] == 375 and rep["missing_minutes"] == 0 and rep["oi_present"] == 375 and rep["ohlc_violations"] == 0
    idx = to_rows(7, fetch_candles(FakeGroww(with_oi=False), "x", "SEGMENT_CASH", datetime(2025, 9, 1, 9, 15), datetime(2025, 9, 1, 9, 20), sleep=NO_SLEEP))
    assert all(r["oi"] is None for r in idx)


def test_rows_fit_the_candle_schema(tmp_path):
    from bt.store import Store
    raw = [["2025-09-24T10:30:00", 245.95, 246.15, 245.05, 245.6, 735060, None]]
    store = Store(tmp_path)
    store.write_partition("candles_1m", to_rows(5, raw), underlying="NIFTY", year=2025, month=9)
    got = store.read("candles_1m").to_pylist()[0]
    assert got["open"] == Decimal("245.95") and got["volume"] == 735060 and got["oi"] is None


def test_short_candle_is_an_error():
    with pytest.raises(GrowwPullError):
        to_rows(1, [["2025-09-24T10:30:00", 1, 2, 3, 4]])
