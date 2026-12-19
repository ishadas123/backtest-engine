from datetime import date, datetime, timedelta
from decimal import Decimal

from bt.calendar import TradingCalendar
from bt.quality import check_candles

D = date(2026, 3, 4)      # Wednesday


def cal(*closed):
    rows = []
    d = date(2026, 3, 2)
    while d <= date(2026, 3, 13):
        if d.weekday() < 5:
            trading = d not in closed
            rows.append(dict(trade_date=d, is_trading_day=trading, session_start="09:15" if trading else None,
                             session_end="15:30" if trading else None, note=""))
        d += timedelta(days=1)
    return TradingCalendar(rows)


def day_rows(day=D, n=375, px="100.00", vol=10, oi=None, start=(9, 15)):
    t0 = datetime(day.year, day.month, day.day, *start)
    p = Decimal(px)
    return [dict(ts=t0 + timedelta(minutes=m), open=p, high=p + Decimal("0.20"), low=p - Decimal("0.20"), close=p,
                 volume=vol, oi=oi) for m in range(n)]


def codes(rep):
    return set(rep.counts())


def test_clean_day_has_no_issues():
    rep = check_candles(day_rows(), cal())
    assert rep.ok and rep.issues == [] and rep.rows == 375 and rep.days_with_data == 1


def test_missing_minutes_reported_with_count_and_first_minute():
    rows = day_rows()
    del rows[10:13]
    rep = check_candles(rows, cal())
    (i,) = rep.of("MISSING_MINUTES")
    assert i.severity == "WARN" and "3 of 375" in i.detail and i.ts == datetime(2026, 3, 4, 9, 25) and rep.ok


def test_missing_minutes_in_an_option_is_only_info():
    rows = day_rows(vol=0)
    del rows[10:200]
    rep = check_candles(rows, cal(), expect_complete=False)
    assert [i.severity for i in rep.of("MISSING_MINUTES")] == ["INFO"] and rep.ok


def test_broken_ohlc_and_bad_prices_and_volumes_are_errors():
    rows = day_rows()
    rows[5]["high"] = Decimal("99.00")                       # high below open/close
    rows[6]["low"] = Decimal("0")                            # zero price
    rows[7]["volume"] = -5
    rows[8]["oi"] = -1
    rep = check_candles(rows, cal())
    assert {"OHLC_INCONSISTENT", "NON_POSITIVE_PRICE", "NEGATIVE_VOLUME", "NEGATIVE_OI"} <= codes(rep) and not rep.ok


def test_duplicate_minute_and_outside_session():
    rows = day_rows()
    rows.append(dict(rows[3]))
    rows.append(dict(rows[0], ts=datetime(2026, 3, 4, 15, 30)))
    rows.append(dict(rows[0], ts=datetime(2026, 3, 4, 9, 14)))
    rep = check_candles(rows, cal())
    assert len(rep.of("DUPLICATE_MINUTE")) == 1 and len(rep.of("OUTSIDE_SESSION")) == 2 and not rep.ok


def test_spike_flagged_above_threshold_only():
    rows = day_rows()
    rows[100]["close"] = Decimal("106.00"); rows[100]["high"] = Decimal("106.00")      # +6% from 100
    rows[200]["close"] = Decimal("104.00"); rows[200]["high"] = Decimal("104.00")      # +4%
    rep = check_candles(rows, cal(), spike_pct=5)
    spikes = rep.of("SPIKE")
    assert [s.ts for s in spikes][:1] == [rows[100]["ts"]] and all(s.severity == "WARN" for s in spikes)
    assert not any(s.ts == rows[200]["ts"] for s in spikes)


def test_stale_run_flagged_for_a_frozen_index_feed():
    rows = day_rows(vol=0)
    rep = check_candles(rows, cal(), stale_run=30)
    (i,) = rep.of("STALE_PRICE_RUN")
    assert i.severity == "WARN" and i.ts == rows[0]["ts"]
    assert check_candles(day_rows(vol=10), cal(), stale_run=30).of("STALE_PRICE_RUN") == []


def test_data_on_closed_day_and_unknown_date():
    rep = check_candles(day_rows(), cal(D))
    assert [i.code for i in rep.issues] == ["DATA_ON_NON_TRADING_DAY"] and not rep.ok
    rep2 = check_candles(day_rows(day=date(2026, 5, 4)), cal())
    assert [i.code for i in rep2.issues] == ["DAY_NOT_JUDGEABLE"] and not rep2.ok


def test_trading_day_with_no_data_between_loaded_days():
    rows = day_rows(date(2026, 3, 3)) + day_rows(date(2026, 3, 5))      # 4 Mar missing entirely
    rep = check_candles(rows, cal())
    (i,) = rep.of("TRADING_DAY_NO_DATA")
    assert i.day == date(2026, 3, 4) and i.severity == "WARN"
    rows2 = day_rows(date(2026, 3, 3)) + day_rows(date(2026, 3, 5))
    assert check_candles(rows2, cal(date(2026, 3, 4))).of("TRADING_DAY_NO_DATA") == []     # a holiday is not a gap


def test_zero_volume_bars_info_for_options_only():
    rows = day_rows(vol=0)
    assert [i.severity for i in check_candles(rows, cal(), expect_complete=False).of("ZERO_VOLUME_BARS")] == ["INFO"]
    assert check_candles(rows, cal(), expect_complete=True).of("ZERO_VOLUME_BARS") == []


def test_shorter_special_session_is_judged_by_its_own_hours():
    c = TradingCalendar([dict(trade_date=D, is_trading_day=True, session_start="09:15", session_end="10:15", note="short")])
    rep = check_candles(day_rows(n=60), c)
    assert rep.issues == []
    assert "OUTSIDE_SESSION" in codes(check_candles(day_rows(n=75), c))


def test_works_on_rows_read_back_from_the_store(tmp_path):
    from bt.store import Store
    store = Store(tmp_path)
    store.write_partition("candles_1m", [dict(r, instrument_id=1, origin="OBSERVED") for r in day_rows()],
                          underlying="NIFTY", year=2026, month=3)
    rows = store.read("candles_1m").to_pylist()
    assert check_candles(rows, cal()).issues == []


def test_ohlc_check_catches_high_below_close_even_when_low_is_below_high():
    rows = day_rows()
    rows[5]["high"] = Decimal("99.90")                       # low 99.80 <= high 99.90, but close 100.00 is above high
    assert [i.ts for i in check_candles(rows, cal()).of("OHLC_INCONSISTENT")] == [rows[5]["ts"]]
    rows = day_rows()
    rows[5]["low"] = Decimal("100.10")                       # low above open/close
    assert [i.ts for i in check_candles(rows, cal()).of("OHLC_INCONSISTENT")] == [rows[5]["ts"]]


def test_stale_run_threshold_is_exact():
    def frozen(n):
        rows = day_rows(vol=10)
        for k, r in enumerate(rows):                         # break every identical neighbour first
            r["close"] = Decimal("100.00") + (Decimal("0.01") if k % 2 else 0)
            r["high"] = Decimal("100.30")
        for r in rows[100:100 + n]:
            r.update(open=Decimal("100.00"), high=Decimal("100.00"), low=Decimal("100.00"),
                     close=Decimal("100.00"), volume=0)
        return rows
    assert len(check_candles(frozen(30), cal(), stale_run=30).of("STALE_PRICE_RUN")) == 1
    assert check_candles(frozen(29), cal(), stale_run=30).of("STALE_PRICE_RUN") == []
