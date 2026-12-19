"""Monthly Iron Fly end to end on SYNTHETIC end-of-day data (Parquet store -> chain -> plan -> engine).

Hand-worked scenario (zero costs; 2 lots of 75 = 150 units per leg), expiry Tue 29 Sep 2026, days_before 3:
  decision Wed 23 Sep (spot 24510 -> ATM 24500, wing 100), entry Thu 24 Sep open, exit decided Mon 28 Sep close,
  exit fills Tue 29 Sep open.  Legs: SC 24500CE, SP 24500PE, LC 24600CE, LP 24400PE.
  entry opens: SC 100, SP 90, LC 40, LP 30.   stop 30 percent on each SOLD leg: SC 130.00, SP 117.00.
  Mon 28 Sep: SP bar open 95 high 120 -> its stop (placed Fri 25 Sep close) fills at 117.00 (open 95 is below the stop).
  exit opens 29 Sep: SC 80, LC 25, LP 22.
  PnL (units 150): SC (100-80)=+20 -> 3000 ; SP (90-117)=-27 -> -4050 ; LC (25-40)=-15 -> -2250 ; LP (22-30)=-8 -> -1200
  total = -4500.00
"""
from datetime import date
from decimal import Decimal as D

import pytest

from bt.calendar import TradingCalendar, write_calendar
from bt.contracts import Instrument, OptionType, Segment, Side
from bt.costs import ZeroCostModel
from bt.eod_loader import EodDataProvider
from bt.engine import Engine, EngineConfig
from bt.iron_fly import IronFlyParams, PlannedIronFly, plan_month
from bt.store import Store

EXP = date(2026, 9, 29)
DAYS = [date(2026, 9, d) for d in (21, 22, 23, 24, 25, 28, 29)]
SC, SP, LC, LP = 1, 2, 3, 4


def ins_row(i, k, typ, exp=EXP):
    return dict(instrument_id=i, underlying="NIFTY", segment="OPT", tradingsymbol=f"N{k}{typ}{exp}", expiry=exp,
                strike=D(k), option_type=typ, lot_size=75)


def px(i, day, o, h=None, l=None, c=None):
    o = D(o)
    h, l, c = (D(x) if x is not None else o for x in (h, l, c))
    return dict(instrument_id=i, trade_date=day, open=o, high=max(h, o, c), low=min(l, o, c), close=c, settle=c, volume=75, oi=10, origin="OBSERVED")


def build(tmp_path, *, extra_untraded_wing=False):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in DAYS])
    ins = [ins_row(SC, "24500", "CE"), ins_row(SP, "24500", "PE"), ins_row(LC, "24600", "CE"), ins_row(LP, "24400", "PE"),
           ins_row(5, "24450", "CE"), ins_row(6, "24450", "PE"), ins_row(7, "24550", "CE"), ins_row(8, "24550", "PE")]
    store.write_partition("instruments", ins, mode="replace")
    d21, d22, d23, d24, d25, d28, d29 = DAYS
    rows = []
    for d in DAYS:                                     # flat default prices
        rows += [px(SC, d, "120"), px(SP, d, "100"), px(LC, d, "45"), px(LP, d, "35")]
    rows = [r for r in rows if not (r["trade_date"] in (d24, d25, d28, d29))]
    rows += [px(SC, d24, "100", "110", "95", "105"), px(SP, d24, "90", "95", "85", "92"), px(LC, d24, "40"), px(LP, d24, "30"),
             px(SC, d25, "105", "108", "100", "102"), px(SP, d25, "92", "100", "90", "95"), px(LC, d25, "38"), px(LP, d25, "31"),
             px(SC, d28, "90", "95", "85", "88"), px(SP, d28, "95", "120", "90", "100"), px(LC, d28, "30"), px(LP, d28, "26"),
             px(SC, d29, "80"), px(SP, d29, "0.05"), px(LC, d29, "25"), px(LP, d29, "22")]
    rows += [px(5, d23, "130"), px(6, d23, "80"), px(7, d23, "90"), px(8, d23, "115")]
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    return store, TradingCalendar.from_store(store)


SPOTS = {date(2026, 9, 23): D("24510.00")}
PARAMS = IronFlyParams(lots=2, wing_points=D("100"), days_before=3, stop_pct=D("30"))


def test_the_month_is_planned_from_the_decision_day_only(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS)
    assert m.ok, m.skip_reason
    assert (m.decision_day, m.entry_day, m.exit_decision_day) == (date(2026, 9, 23), date(2026, 9, 24), date(2026, 9, 28))
    assert m.selection.atm == D("24500.00") and m.leg_ids() == [SC, SP, LC, LP]


def run(store, cal, plans, params=PARAMS):
    ids = sorted({i for m in plans for i in m.leg_ids()})
    cat = {r["instrument_id"]: Instrument(r["instrument_id"], "NIFTY", Segment.OPT, r["expiry"], r["strike"], OptionType(r["option_type"]), 75, r["tradingsymbol"])
           for r in store.read("instruments").to_pylist()}
    eng = Engine(EodDataProvider(store, cal), cat, ZeroCostModel(), PlannedIronFly(plans, params), cal, EngineConfig(initial_capital=D("1000000"), carry_close_orders=True))
    return eng.run(DAYS[0], DAYS[-1], ids)


def test_full_run_matches_the_hand_calculation(tmp_path):
    store, cal = build(tmp_path)
    res = run(store, cal, [plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS)])
    got = {(f.instrument_id, f.ts.date().day, f.side.value): (f.price, f.quantity) for f in res.fills}
    assert got == {
        (SC, 24, "SELL"): (D("100.00"), 2), (SP, 24, "SELL"): (D("90.00"), 2),
        (LC, 24, "BUY"): (D("40.00"), 2), (LP, 24, "BUY"): (D("30.00"), 2),
        (SP, 28, "BUY"): (D("117.00"), 2),                                  # stop fills at the stop price
        (SC, 29, "BUY"): (D("80.00"), 2), (LC, 29, "SELL"): (D("25.00"), 2), (LP, 29, "SELL"): (D("22.00"), 2),
    }
    assert len(res.fills) == 8
    assert all(v == 0 for v in res.final_positions.values())
    assert res.total_costs == 0
    assert {t.instrument_id: t.net_pnl for t in res.trades} == {SC: D("3000.00"), SP: D("-4050.00"), LC: D("-2250.00"), LP: D("-1200.00")}
    assert sum(t.net_pnl for t in res.trades) == D("-4500.00")
    assert res.equity_curve[-1][1] == D("995500.00")                       # 1,000,000 - 4,500
    assert [o.status for o in res.orders if o.order.order_type.value == "STOP" and o.fill_price is not None] == ["FILLED"]


def test_stop_never_fires_when_the_high_stays_below_it(tmp_path):
    store, cal = build(tmp_path)
    p = IronFlyParams(lots=2, wing_points=D("100"), days_before=3, stop_pct=D("60"))       # SP stop 144.00, SC 160.00
    res = run(store, cal, [plan_month(store, cal, SPOTS, "NIFTY", EXP, p)], p)
    assert len(res.fills) == 8
    assert {(f.instrument_id, f.ts.day) for f in res.fills if f.side == Side.BUY and f.instrument_id == SP} == {(SP, 29)}
    sp_exit = [f for f in res.fills if f.instrument_id == SP and f.side == Side.BUY][0]
    assert sp_exit.price == D("0.05")


def test_no_stop_means_no_stop_orders(tmp_path):
    store, cal = build(tmp_path)
    p = IronFlyParams(lots=2, wing_points=D("100"), days_before=3, stop_pct=None)
    res = run(store, cal, [plan_month(store, cal, SPOTS, "NIFTY", EXP, p)], p)
    assert all(o.order.order_type.value == "MARKET" for o in res.orders) and len(res.orders) == 8


def test_a_month_without_spot_or_with_an_unlisted_wing_is_skipped_with_a_reason(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, {}, "NIFTY", EXP, PARAMS)
    assert not m.ok and "no spot close stored for 2026-09-23" in m.skip_reason
    wide = IronFlyParams(lots=2, wing_points=D("500"), days_before=3, stop_pct=None)
    m2 = plan_month(store, cal, SPOTS, "NIFTY", EXP, wide)
    assert not m2.ok and "not listed" in m2.skip_reason
    far = IronFlyParams(lots=1, wing_points=D("100"), days_before=40, stop_pct=None)
    m3 = plan_month(store, cal, SPOTS, "NIFTY", EXP, far)
    assert not m3.ok and m3.skip_reason.startswith("days:")


def test_skipped_months_place_no_orders(tmp_path):
    store, cal = build(tmp_path)
    skipped = plan_month(store, cal, {}, "NIFTY", EXP, PARAMS)
    strat = PlannedIronFly([skipped], PARAMS)
    assert strat.plans == []
    with pytest.raises(Exception):
        IronFlyParams(lots=0, wing_points=D("100"), days_before=3)
    with pytest.raises(Exception):
        IronFlyParams(lots=1, wing_points=D("100"), days_before=3, stop_pct=D("0"))


# ---------------------------------------------------------------- run_month
from bt.iron_fly import run_month  # noqa: E402


def test_run_month_traded_and_skipped(tmp_path):
    store, cal = build(tmp_path)
    r = run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r.status == "TRADED" and r.net_pnl == D("-4500.00") and r.costs == 0 and len(r.trades) == 4
    r2 = run_month(store, cal, plan_month(store, cal, {}, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r2.status == "SKIPPED" and "no spot close" in r2.reason and r2.trades == ()


def _drop(store, iid, day):
    t = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    store.write_partition("eod_prices", [r for r in t if not (r["instrument_id"] == iid and r["trade_date"] == day)],
                          mode="replace", underlying="NIFTY", year=2026)


def test_a_leg_with_no_price_on_the_entry_day_fails_the_month_instead_of_filling_it_later(tmp_path):
    store, cal = build(tmp_path)
    _drop(store, LP, date(2026, 9, 24))                      # the put wing did not trade on entry day (it trades on the 25th)
    r = run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r.status == "FAILED" and "entry was not complete" in r.reason and r.trades == ()


def test_a_leg_with_no_price_on_expiry_day_fails_the_month_not_the_whole_run(tmp_path):
    store, cal = build(tmp_path)
    _drop(store, LC, date(2026, 9, 29))                      # the call wing cannot be closed on expiry day
    r = run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r.status == "FAILED" and r.trades == () and r.net_pnl == 0


# ---------------------------------------------------------------- entry-day stop (contracts v1.1)
def _replace_row(store, iid, day, **vals):
    t = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    for r in t:
        if r["instrument_id"] == iid and r["trade_date"] == day:
            r.update({k: D(v) for k, v in vals.items()})
    store.write_partition("eod_prices", t, mode="replace", underlying="NIFTY", year=2026)


def test_a_stop_hit_during_the_entry_day_fills_at_the_stop_price_that_day(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")        # entry-day bar: open 90 high 125 -> stop 117.00 hit
    res = run(store, cal, [plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS)])
    sp_buys = [(f.ts.day, f.price) for f in res.fills if f.instrument_id == SP and f.side == Side.BUY]
    assert sp_buys == [(24, D("117.00"))]                                       # that same day, at the stop, not the next morning
    sp_orders = [o for o in res.orders if o.order.instrument_id == SP and o.order.order_type.value == "STOP"]
    assert [(o.order.order_id < 0, o.status) for o in sp_orders] == [(True, "FILLED")]      # no daily stop is placed for a flat leg
    assert {t.instrument_id: t.net_pnl for t in res.trades}[SP] == D("-4050.00")


def test_an_entry_day_stop_that_is_not_hit_is_cancelled_and_the_daily_stop_takes_over(tmp_path):
    store, cal = build(tmp_path)                                               # base scenario: SP stop is hit on 28 Sep
    res = run(store, cal, [plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS)])
    attached = [o for o in res.orders if o.order.order_id < 0]
    assert len(attached) == 2 and all(o.status == "CANCELLED_SESSION_END" for o in attached)
    assert {o.order.stop_price for o in attached} == {D("130.00"), D("117.00")}


def test_a_month_with_a_stop_hit_on_the_entry_day_is_still_a_complete_entry_and_is_traded(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")        # attached stop fires on the entry day (5th fill)
    r = run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r.status == "TRADED", r.reason
    assert r.net_pnl == D("-4500.00") and len(r.fills) == 8 and len(r.trades) == 4
    assert sorted(f.order_id for f in r.fills if f.order_id < 0) == [-2]       # the attached stop on the sold put (order 2)


def test_two_stops_on_the_entry_day_are_both_traded(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")
    _replace_row(store, SC, date(2026, 9, 24), high="140", close="130")        # SC stop 130.00 also hit on the entry day
    r = run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS), PARAMS, ZeroCostModel(), D("1000000"))
    assert r.status == "TRADED", r.reason
    # SC (100->130) -4500, SP (90->117) -4050, LC 40->25 -2250, LP 30->22 -1200
    assert r.net_pnl == D("-12000.00")


# ---------------------------------------------------------------- stop modes (wing_stays / exit_all)
def _p(mode, pct="30"):
    return IronFlyParams(lots=2, wing_points=D("100"), days_before=3, stop_pct=D(pct), stop_mode=mode)


def _month(store, cal, params):
    return run_month(store, cal, plan_month(store, cal, SPOTS, "NIFTY", EXP, params), params, ZeroCostModel(), D("1000000"))


def test_stop_mode_is_validated():
    with pytest.raises(Exception):
        IronFlyParams(lots=1, wing_points=D("100"), days_before=3, stop_pct=D("30"), stop_mode="sideways")
    with pytest.raises(Exception):
        IronFlyParams(lots=1, wing_points=D("100"), days_before=3, stop_pct=None, stop_mode="exit_all")


def test_wing_stays_leaves_the_wings_open_after_an_entry_day_stop(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")
    r = _month(store, cal, _p("wing_stays"))
    assert r.status == "TRADED" and r.net_pnl == D("-4500.00")                       # the existing hand-worked number
    assert sorted((f.instrument_id, f.ts.day) for f in r.fills if f.ts.day == 29) == [(SC, 29), (LC, 29), (LP, 29)]


def test_exit_all_after_an_entry_day_stop_closes_everything_at_the_next_open(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")        # SP stop 117.00 hit on 24 Sep
    r = _month(store, cal, _p("exit_all"))
    assert r.status == "TRADED", r.reason
    got = {(f.instrument_id, f.ts.day, f.side.value): f.price for f in r.fills}
    assert got == {
        (SC, 24, "SELL"): D("100.00"), (SP, 24, "SELL"): D("90.00"), (LC, 24, "BUY"): D("40.00"), (LP, 24, "BUY"): D("30.00"),
        (SP, 24, "BUY"): D("117.00"),
        (SC, 25, "BUY"): D("105.00"), (LC, 25, "SELL"): D("38.00"), (LP, 25, "SELL"): D("31.00"),     # 25 Sep opens
    }
    # units 150: SP (90-117) -4050 ; SC (100-105) -750 ; LC (38-40) -300 ; LP (31-30) +150
    assert {t.instrument_id: t.net_pnl for t in r.trades} == {SP: D("-4050.00"), SC: D("-750.00"), LC: D("-300.00"), LP: D("150.00")}
    assert r.net_pnl == D("-4950.00")


def test_exit_all_after_a_stop_on_a_later_day(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 25), high="125", close="100")        # daily stop 117.00 (placed 24 Sep close) hit on 25 Sep
    r = _month(store, cal, _p("exit_all"))
    assert r.status == "TRADED", r.reason
    got = {(f.instrument_id, f.ts.day, f.side.value): f.price for f in r.fills}
    assert got[(SP, 25, "BUY")] == D("117.00")
    assert {k: v for k, v in got.items() if k[1] == 28} == {(SC, 28, "BUY"): D("90.00"), (LC, 28, "SELL"): D("30.00"), (LP, 28, "SELL"): D("26.00")}
    # units 150: SP -4050 ; SC (100-90) +1500 ; LC (30-40) -1500 ; LP (26-30) -600
    assert r.net_pnl == D("-4650.00")
    assert not any(o.order.order_type.value == "STOP" and o.order.created_bar_ts.day == 28 for o in r.orders)     # no stops after the exit decision


def test_exit_all_changes_nothing_when_no_stop_is_hit(tmp_path):
    store, cal = build(tmp_path)
    a = _month(store, cal, _p("exit_all", "60"))                                  # stops 160.00 and 144.00 are never reached
    b = _month(store, cal, _p("wing_stays", "60"))
    # units 150: SC (100-80) +3000 ; SP (90-0.05) +13492.50 ; LC (25-40) -2250 ; LP (22-30) -1200
    assert a.status == b.status == "TRADED"
    assert a.net_pnl == b.net_pnl == D("13042.50")
    assert len(a.fills) == len(b.fills) == 8


def test_exit_all_places_no_stop_on_the_leg_it_is_closing(tmp_path):
    store, cal = build(tmp_path)
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")        # SP stopped on 24 Sep -> exit_all
    _replace_row(store, SC, date(2026, 9, 25), high="140", close="102")        # SC trades up to 140 on 25 Sep: a stray stop (130.00) would be hit
    r = _month(store, cal, _p("exit_all"))
    assert r.status == "TRADED", r.reason                                         # no position opened by a stray stop
    assert [(f.ts.day, f.price) for f in r.fills if f.instrument_id == SC and f.side == Side.BUY] == [(25, D("105.00"))]
    assert r.net_pnl == D("-4950.00")
