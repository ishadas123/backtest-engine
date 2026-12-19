import random
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from bt.resample import ResampleError, closed_only, resample, resample_daily

D1, D2 = date(2026, 11, 25), date(2026, 11, 26)


def minute_rows(day, n=375, start=(9, 15), base=Decimal("100.00"), oi=None, seed=1):
    rnd = random.Random(seed)
    t0 = datetime(day.year, day.month, day.day, *start)
    rows, px = [], base
    for m in range(n):
        o = px
        c = o + Decimal(rnd.randint(-50, 50)) / 100
        h = max(o, c) + Decimal(rnd.randint(0, 30)) / 100
        l = min(o, c) - Decimal(rnd.randint(0, 30)) / 100
        rows.append(dict(ts=t0 + timedelta(minutes=m), open=o, high=h, low=l, close=c,
                         volume=rnd.randint(0, 1000), oi=None if oi is None else oi + m))
        px = c
    return rows


def test_five_minute_bar_values_are_exact():
    rows = minute_rows(D1)
    bars = resample(rows, 5)
    assert len(bars) == 75
    first = bars[0]
    chunk = rows[:5]
    assert first["ts"] == datetime(2026, 11, 25, 9, 15) and first["close_time"] == datetime(2026, 11, 25, 9, 20)
    assert first["open"] == chunk[0]["open"] and first["close"] == chunk[-1]["close"]
    assert first["high"] == max(r["high"] for r in chunk) and first["low"] == min(r["low"] for r in chunk)
    assert first["volume"] == sum(r["volume"] for r in chunk)
    assert isinstance(first["high"], Decimal) and first["minutes"] == 5 and first["complete"]


def test_buckets_anchor_to_session_start_not_clock_hour():
    bars = resample(minute_rows(D1), 15)
    assert len(bars) == 25 and bars[0]["ts"].time().strftime("%H:%M") == "09:15"
    assert bars[1]["ts"].time().strftime("%H:%M") == "09:30" and bars[-1]["ts"].time().strftime("%H:%M") == "15:15"


def test_hourly_bars_end_with_a_short_last_bar():
    bars = resample(minute_rows(D1), 60)
    assert [b["ts"].strftime("%H:%M") for b in bars] == ["09:15", "10:15", "11:15", "12:15", "13:15", "14:15", "15:15"]
    last = bars[-1]
    assert last["expected_minutes"] == 15 and last["minutes"] == 15 and last["complete"]
    assert last["close_time"] == datetime(2026, 11, 25, 15, 30)
    assert all(b["expected_minutes"] == 60 for b in bars[:-1])


def test_missing_minute_gives_incomplete_bar_and_nothing_is_invented():
    rows = minute_rows(D1)
    del rows[2]                                              # drop 09:17
    bars = resample(rows, 5)
    assert bars[0]["minutes"] == 4 and bars[0]["expected_minutes"] == 5 and not bars[0]["complete"]
    assert bars[0]["volume"] == sum(r["volume"] for r in rows[:4])
    assert len(bars) == 75 and all(b["complete"] for b in bars[1:])


def test_a_bucket_with_no_minutes_produces_no_bar():
    rows = [r for r in minute_rows(D1) if not (datetime(2026, 11, 25, 9, 20) <= r["ts"] < datetime(2026, 11, 25, 9, 25))]
    bars = resample(rows, 5)
    assert len(bars) == 74 and datetime(2026, 11, 25, 9, 20) not in [b["ts"] for b in bars]


def test_oi_is_last_known_in_bar_and_none_for_indices():
    assert all(b["oi"] is None for b in resample(minute_rows(D1), 5))
    rows = minute_rows(D1, oi=1000)
    assert resample(rows, 5)[0]["oi"] == 1004
    rows[4]["oi"] = None                                     # last minute has no OI: use the last known one
    assert resample(rows, 5)[0]["oi"] == 1003


def test_bars_never_span_two_days_and_days_are_independent():
    rows = minute_rows(D1, seed=1) + minute_rows(D2, seed=2)
    bars = resample(rows, 60)
    assert len(bars) == 14
    assert {b["ts"].date() for b in bars[:7]} == {D1} and {b["ts"].date() for b in bars[7:]} == {D2}
    assert resample(rows, 60)[7:] == resample(minute_rows(D2, seed=2), 60)


def test_one_minute_resample_is_identity_on_prices():
    rows = minute_rows(D1)
    bars = resample(rows, 1)
    assert [(b["open"], b["high"], b["low"], b["close"], b["volume"]) for b in bars] == \
           [(r["open"], r["high"], r["low"], r["close"], r["volume"]) for r in rows]


def test_daily_bar():
    rows = minute_rows(D1) + minute_rows(D2, seed=2)
    bars = resample_daily(rows)
    assert len(bars) == 2
    d = bars[0]
    day_rows = rows[:375]
    assert d["open"] == day_rows[0]["open"] and d["close"] == day_rows[-1]["close"]
    assert d["high"] == max(r["high"] for r in day_rows) and d["minutes"] == 375 and d["complete"]
    assert d["ts"] == datetime(2026, 11, 25, 9, 15) and d["close_time"] == datetime(2026, 11, 25, 15, 30)


def test_closed_only_hides_the_forming_bar():
    bars = resample(minute_rows(D1), 15)
    now = datetime(2026, 11, 25, 9, 44)                      # 09:30 bar is still forming until 09:45
    got = closed_only(bars, now)
    assert [b["ts"].strftime("%H:%M") for b in got] == ["09:15"]
    assert len(closed_only(bars, datetime(2026, 11, 25, 9, 45))) == 2   # closes exactly at 09:45


def test_no_look_ahead_bars_from_truncated_data_match_bars_from_full_data():
    rows = minute_rows(D1)
    full = resample(rows, 15)
    for cut in (30, 100, 217, 374):
        as_of = rows[cut]["ts"] + timedelta(minutes=1)       # data known up to and including that minute
        known = [r for r in rows if r["ts"] < as_of]
        assert closed_only(resample(known, 15), as_of) == closed_only(full, as_of)


def test_bad_input_is_rejected():
    rows = minute_rows(D1)
    with pytest.raises(ResampleError):
        resample(rows, 7)
    with pytest.raises(ResampleError):
        resample(rows + [rows[10]], 5)                       # duplicate timestamp
    bad = dict(rows[0], ts=datetime(2026, 11, 25, 15, 30))
    with pytest.raises(ResampleError):
        resample(rows + [bad], 5)                            # 15:30 is outside [09:15, 15:30)
    with pytest.raises(ResampleError):
        resample([dict(rows[0], ts=datetime(2026, 11, 25, 9, 15, 30))], 5)
    from datetime import timezone
    with pytest.raises(ResampleError):
        resample([dict(rows[0], ts=rows[0]["ts"].replace(tzinfo=timezone.utc))], 5)


def test_unsorted_input_is_sorted():
    rows = minute_rows(D1)
    shuffled = rows[:]
    random.Random(3).shuffle(shuffled)
    assert resample(shuffled, 15) == resample(rows, 15)
