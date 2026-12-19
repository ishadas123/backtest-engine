"""NIFTY futures long-or-flat sample strategy on SYNTHETIC end-of-day data (Parquet store -> engine), hand-calculated.

Calendar: Mon 21 Sep to Thu 1 Oct 2026 trading days (21,22,23,24,25,28,29,30 Sep, 1 Oct). F1 expires Tue 29 Sep, F2 expires Thu 1 Oct.
Lot size 75, 1 lot, sma_days 3, zero costs, last decision day Wed 30 Sep.
Spot closes: 21: 24400, 22: 24420, 23: 24410, 24: 24500, 25: 24520, 28: 24560, 29: 24600, 30: 24650.
Signal (spot strictly above the average of the last 3 closes including the day):
  21, 22: fewer than 3 closes -> flat.   23: average 24410.00 = spot -> NOT above -> flat.
  24: average (24420+24410+24500)/3 = 24443.33 < 24500 -> LONG, front = F1 -> buy F1, fills 25 Sep open.
  25: average 24476.67 < 24520 -> long, already holding F1.
  28: average 24526.67 < 24560 -> long; 28 Sep is the day before F1 expires, so the front is F2: sell F1 and buy F2, both fill 29 Sep open.
  29: average 24560.00 < 24600 -> long, holding F2.   30: last decision day -> flat: sell F2, fills 1 Oct open.
Opens: F1 25 Sep 24530, 29 Sep 24570.  F2 29 Sep 24580, 1 Oct 24640.
PnL (75 units): F1 (24570-24530) x 75 = +3000.00 ; F2 (24640-24580) x 75 = +4500.00 ; total +7500.00
"""
from datetime import date
from decimal import Decimal as D

import pytest

from bt.calendar import TradingCalendar, write_calendar
from bt.costs import ZeroCostModel
from bt.futures_trend import (FuturesTrendError, FuturesTrendParams, front_contract, run_futures_trend, signal_long)
from bt.store import Store

DAYS = [date(2026, 9, d) for d in (21, 22, 23, 24, 25, 28, 29, 30)] + [date(2026, 10, 1)]
F1E, F2E = date(2026, 9, 29), date(2026, 10, 1)
F1, F2, F0 = 11, 12, 13
F0E = date(2026, 9, 28)
SPOT = {date(2026, 9, 21): D("24400"), date(2026, 9, 22): D("24420"), date(2026, 9, 23): D("24410"), date(2026, 9, 24): D("24500"),
        date(2026, 9, 25): D("24520"), date(2026, 9, 28): D("24560"), date(2026, 9, 29): D("24600"), date(2026, 9, 30): D("24650")}
P = FuturesTrendParams(lots=1, sma_days=3)


def ins_row(i, exp):
    return dict(instrument_id=i, underlying="NIFTY", segment="FUT", tradingsymbol=f"NIFTY{exp}FUT", expiry=exp, strike=None,
                option_type=None, lot_size=75)


def px(i, day, o, c=None):
    o = D(o)
    c = D(c) if c is not None else o
    return dict(instrument_id=i, trade_date=day, open=o, high=max(o, c), low=min(o, c), close=c, settle=c, volume=75, oi=10, origin="OBSERVED")


def build(tmp_path, *, with_f2=True, drop_f2_day=None, stale_contract=False):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in DAYS])
    inst = [ins_row(F1, F1E), ins_row(F2, F2E)] + ([ins_row(F0, F0E)] if stale_contract else [])
    store.write_partition("instruments", inst, mode="replace")
    d = {x.day if x.month == 9 else 100 + x.day: x for x in DAYS}
    rows = [px(F1, d[21], "24400"), px(F1, d[22], "24420"), px(F1, d[23], "24410"), px(F1, d[24], "24500"),
            px(F1, d[25], "24530", "24520"), px(F1, d[28], "24550", "24560"), px(F1, d[29], "24570", "24600")]
    if with_f2:
        rows += [px(F2, d[28], "24565"), px(F2, d[29], "24580", "24600"), px(F2, d[30], "24610", "24650"), px(F2, d[101], "24640")]
    if drop_f2_day is not None:
        rows = [r for r in rows if not (r["instrument_id"] == F2 and r["trade_date"] == d[drop_f2_day])]
    if stale_contract:                                  # F0 stops trading on 23 Sep, long before its expiry (like a replaced contract)
        rows += [px(F0, d[21], "24390"), px(F0, d[22], "24410"), px(F0, d[23], "24400")]
        rows += [px(F0, d[24], "0", "24400"), px(F0, d[25], "0", "24400")]      # untraded days: zero open, carried-forward close
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    return store, TradingCalendar.from_store(store)


def go(store, cal, spots=SPOT, params=P, last=date(2026, 9, 30)):
    return run_futures_trend(store, cal, spots, "NIFTY", date(2026, 9, 21), last, params, ZeroCostModel(), D("1000000"))


def test_the_run_matches_the_hand_calculation(tmp_path):
    store, cal = build(tmp_path)
    r = go(store, cal)
    assert r.status == "DONE", r.reason
    got = [(t.instrument_id, t.direction, str(t.entry_ts.date()), str(t.exit_ts.date()), t.entry_price, t.exit_price, t.net_pnl) for t in r.trades]
    assert got == [(F1, "LONG", "2026-09-25", "2026-09-29", D("24530"), D("24570"), D("3000.00")),
                   (F2, "LONG", "2026-09-29", "2026-10-01", D("24580"), D("24640"), D("4500.00"))]
    assert sum((t.net_pnl for t in r.trades), D(0)) == D("7500.00")


def test_the_decision_log_shows_why_each_day_was_flat_or_long(tmp_path):
    store, cal = build(tmp_path)
    r = go(store, cal)
    by = {str(x.day): (x.long_signal, x.wanted_expiry) for x in r.log}
    assert by["2026-09-22"] == (False, None) and by["2026-09-23"] == (False, None)       # equal to the average is not above it
    assert by["2026-09-24"] == (True, F1E) and by["2026-09-25"] == (True, F1E)
    assert by["2026-09-28"] == (True, F2E)                                                # the day before F1 expires: roll to F2
    assert by["2026-09-30"] == (True, None)                                               # last decision day: flat


def test_signal_needs_enough_history_and_is_strict():
    assert signal_long(SPOT, date(2026, 9, 22), 3)[0] is False                            # only 2 closes
    assert signal_long(SPOT, date(2026, 9, 23), 3)[0] is False                            # average equals spot
    assert signal_long(SPOT, date(2026, 9, 24), 3)[0] is True
    assert signal_long(SPOT, date(2026, 9, 27), 3)[0] is False                            # no spot for the day
    future = dict(SPOT)
    future[date(2026, 9, 30)] = D("1")                                                    # a later close must not change an earlier day
    assert signal_long(future, date(2026, 9, 24), 3)[0] is True


def test_front_contract_rolls_the_day_before_expiry_and_refuses_a_missing_month(tmp_path):
    _, cal = build(tmp_path)
    exp = [F1E, F2E]
    assert front_contract(exp, date(2026, 9, 25), cal) == (F1E, "")
    assert front_contract(exp, date(2026, 9, 28), cal) == (F2E, "")                      # 28 Sep is the day before F1's expiry
    assert front_contract(exp, date(2026, 9, 30), cal)[0] is None                         # nothing later than F2's roll day
    far = [date(2026, 12, 29)]
    # a month more than 45 days away means a monthly contract is missing: refuse, never take the next one
    assert front_contract(far, date(2026, 9, 24), cal)[0] is None


def test_a_contract_with_no_prices_is_excluded_and_the_strategy_stays_flat_instead_of_guessing(tmp_path):
    store, cal = build(tmp_path, with_f2=False)                                         # F2 has no price rows at all
    r = go(store, cal)
    assert r.status == "DONE", r.reason
    assert [(e, why) for e, _, why in r.excluded] == [(F2E, "no price rows")]
    assert [(t.instrument_id, t.net_pnl) for t in r.trades] == [(F1, D("3000.00"))]     # F1 only; after the roll day there is no contract to hold


def test_a_contract_that_stopped_trading_before_its_expiry_is_never_picked_as_the_front(tmp_path):
    # F0 expires Mon 28 Sep and would be the front on 24 Sep, but its prices stop on 23 Sep. Without the exclusion the buy never fills.
    store, cal = build(tmp_path, stale_contract=True)
    r = go(store, cal)
    assert r.status == "DONE", r.reason
    assert [(e, last) for e, last, _ in r.excluded] == [(F0E, date(2026, 9, 23))]
    assert sum((t.net_pnl for t in r.trades), D(0)) == D("7500.00")                       # identical to the scenario without F0


def test_the_run_fails_loudly_when_a_listed_contract_has_no_price_on_the_fill_day(tmp_path):
    store, cal = build(tmp_path, drop_f2_day=29)                                         # F2 trades before and after, but not on its first open
    r = go(store, cal)
    assert r.status == "FAILED" and "not the next trading day" in r.reason and "2026-09-30" in r.reason
    f2_buys = [o for o in r.orders if o.order.instrument_id == F2 and o.order.side.value == "BUY"]
    assert len(f2_buys) == 1                       # the strategy does not issue the roll buy a second time while the first is unfilled


def test_no_contracts_in_the_master_fails(tmp_path):
    store, cal = build(tmp_path)
    r = run_futures_trend(store, cal, SPOT, "BANKNIFTY", date(2026, 9, 21), date(2026, 9, 30), P, ZeroCostModel(), D("1000000"))
    assert r.status == "FAILED" and "no futures contracts" in r.reason


def test_params_are_validated():
    with pytest.raises(FuturesTrendError):
        FuturesTrendParams(0, 3)
    with pytest.raises(FuturesTrendError):
        FuturesTrendParams(1, 1)


def test_the_average_includes_the_decision_day():
    # closes 10, 50, 10 then 25. Including the day: average (50+10+25)/3 = 28.33 > 25 -> flat. Excluding it: average 23.33 < 25 -> would be long.
    s = {date(2026, 9, 21): D("10"), date(2026, 9, 22): D("50"), date(2026, 9, 23): D("10"), date(2026, 9, 24): D("25")}
    assert signal_long(s, date(2026, 9, 24), 3)[0] is False


def test_the_last_decision_day_is_flat_even_when_the_signal_is_long(tmp_path):
    store, cal = build(tmp_path)
    r = go(store, cal, last=date(2026, 9, 25))                      # 25 Sep: signal long and F1 is the front contract
    assert r.status == "DONE", r.reason
    got = [(t.instrument_id, str(t.entry_ts.date()), str(t.exit_ts.date()), t.entry_price, t.exit_price, t.net_pnl) for t in r.trades]
    assert got == [(F1, "2026-09-25", "2026-09-28", D("24530"), D("24550"), D("1500.00"))]      # (24550-24530) x 75


class _Cal:                                                          # every weekday is a trading day, any year
    def is_trading_day(self, d):
        return d.weekday() < 5


def test_a_front_contract_more_than_45_days_away_means_a_missing_month():
    cal = _Cal()
    assert front_contract([date(2026, 11, 26)], date(2026, 9, 24), cal)[0] is None                # 63 days away
    assert "missing from the master" in front_contract([date(2026, 11, 26)], date(2026, 9, 24), cal)[1]
    assert front_contract([date(2026, 10, 29)], date(2026, 9, 24), cal) == (date(2026, 10, 29), "")   # 35 days away is a normal front month


def test_a_position_left_open_at_the_end_fails_the_run(tmp_path, monkeypatch):
    import bt.futures_trend as ft
    store, cal = build(tmp_path)
    orig = ft.FuturesTrend.on_bar
    monkeypatch.setattr(ft.FuturesTrend, "on_bar", lambda self, v: [o for o in orig(self, v) if o.side.value == "BUY"])   # never sells
    r = go(store, cal, last=date(2026, 9, 25))
    assert r.status == "FAILED" and "positions left open" in r.reason


def test_the_provider_reads_each_instrument_once_however_many_days_the_engine_asks(tmp_path):
    from bt.eod_loader import EodDataProvider
    from datetime import datetime
    store, cal = build(tmp_path)
    reads = []
    orig = store.read
    store.read = lambda dataset, **kw: (reads.append((dataset, tuple(kw.get("instrument_ids") or ()))), orig(dataset, **kw))[1]
    prov = EodDataProvider(store, cal)
    got = []
    for d in DAYS:
        got += [(b.ts.date(), b.open) for b in prov.bars(F1, datetime.combine(d, datetime.min.time()), datetime.combine(d, datetime.max.time()), 1)]
    assert [x[0] for x in got] == [d for d in DAYS if d <= date(2026, 9, 29)]                 # one bar per day F1 has a price
    assert got[0] == (date(2026, 9, 21), D("24400")) and got[-1] == (date(2026, 9, 29), D("24570"))
    assert [r for r in reads if r[0] == "eod_prices"] == [("eod_prices", (F1,))]              # a single read for 9 calls
