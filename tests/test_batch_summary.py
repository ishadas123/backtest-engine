"""Hand-calculated checks of the pure helpers behind the result summary, and of the per-month detail on synthetic data."""
from datetime import date
from decimal import Decimal as D

import pytest

from bt.chain import ChainRow, IronFlySelection
from bt.iron_fly_batch import drawdown_series, longest_streaks, structure_at_entry, yearly


def test_streaks_count_runs_and_a_zero_month_ends_both():
    # + + - - - + 0 -   -> longest win run 2 (the first two), longest loss run 3
    assert longest_streaks([D("1"), D("2"), D("-1"), D("-1"), D("-1"), D("3"), D("0"), D("-2")]) == (2, 3)
    assert longest_streaks([]) == (0, 0)
    assert longest_streaks([D("-1"), D("0"), D("-1")]) == (0, 1)          # the zero breaks the loss run


def test_drawdown_series_is_measured_from_the_running_peak():
    out = drawdown_series([D("100"), D("120"), D("90"), D("110"), D("130")])
    # peaks 100, 120, 120, 120, 130 -> below peak 0, 0, 30, 10, 0 -> percent of peak 0, 0, 25.00, 8.33, 0
    assert out == [(D("0"), D("0.00")), (D("0"), D("0.00")), (D("30"), D("25.00")), (D("10"), D("8.33")), (D("0"), D("0.00"))]
    assert drawdown_series([D("-5"), D("-8")]) == [(D("0"), None), (D("3"), None)]      # a peak at or below zero has no percent


def test_yearly_groups_by_expiry_year():
    rows = [(date(2024, 12, 26), D("100.00"), D("10.00")), (date(2025, 1, 30), D("-50.00"), D("12.00")), (date(2025, 2, 27), D("30.00"), D("8.00"))]
    assert yearly(rows) == [
        {"year": 2024, "months": 1, "profitable": 1, "net_pnl": "100.00", "costs": "10.00", "best": "100.00", "worst": "100.00"},
        {"year": 2025, "months": 2, "profitable": 1, "net_pnl": "-20.00", "costs": "20.00", "best": "30.00", "worst": "-50.00"}]


def _row(i, k, typ, close):
    return ChainRow(i, D(k), typ, date(2025, 3, 27), D(close), D(close), 75)


def test_structure_at_entry_matches_the_hand_calculation_for_march_2025():
    # entry fills of the real Mar 2025 month (hand-checked): SC 290.00, SP 110.10, LC 170.95, LP 70.00; ATM 22500, wing 200, 1 lot of 75.
    sel = IronFlySelection(True, "", D("22500"), _row(1, "22500", "CE", "0"), _row(2, "22500", "PE", "0"), _row(3, "22700", "CE", "0"), _row(4, "22300", "PE", "0"))
    r = structure_at_entry(sel, {1: D("290.00"), 2: D("110.10"), 3: D("170.95"), 4: D("70.00")}, lots=1)
    # credit per unit 290.00 + 110.10 - 170.95 - 70.00 = 159.15 -> x 75 = 11,936.25 (also the maximum profit, at 22500)
    # loss at either wing = (200 - 159.15) x 75 = 3,063.75 ; breakevens 22500 -/+ 159.15 ; reward/risk 11,936.25 / 3,063.75
    assert r == {"net_premium": "11936.25", "max_profit": "11936.25", "max_loss": "-3063.75", "loss_possible": True,
                 "breakevens": ["22340.85", "22659.15"], "reward_risk": "3.8960"}


def test_a_credit_larger_than_the_wing_is_flagged_not_shown_as_a_loss():
    sel = IronFlySelection(True, "", D("100"), _row(1, "100", "CE", "0"), _row(2, "100", "PE", "0"), _row(3, "110", "CE", "0"), _row(4, "90", "PE", "0"))
    r = structure_at_entry(sel, {1: D("8"), 2: D("8"), 3: D("2"), 4: D("2")}, lots=1)       # credit 12 per unit on 10-point wings
    assert r["loss_possible"] is False and r["max_loss"] is None and r["reward_risk"] is None
    assert r["net_premium"] == "900.00"                                                      # 12 x 75


# ---- stale expiries: a listing that stopped trading long before its date can never be the month's monthly expiry -----------------------
def _with_stale_listing(tmp_path, stale_expiry, last_day=date(2026, 9, 23)):
    from test_iron_fly import DAYS, build, ins_row, px
    store, cal = build(tmp_path)
    t = store.read("instruments").to_pylist()
    t.append(ins_row(99, "24500", "CE", stale_expiry))
    store.write_partition("instruments", t, mode="replace")
    rows = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    rows += [px(99, d, "10") for d in DAYS if d <= last_day]
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    return store, cal


def test_a_stale_later_expiry_does_not_hide_the_real_monthly_expiry(tmp_path):
    from decimal import Decimal as D
    from bt.costs import ZeroCostModel
    from bt.iron_fly_batch import live_option_expiries, run_range
    from test_iron_fly import EXP, PARAMS, SPOTS
    store, cal = _with_stale_listing(tmp_path, date(2026, 9, 30))           # 30 Sep is listed later in the month but stopped trading on 23 Sep
    live, stale = live_option_expiries(store, cal, "NIFTY")
    assert live == {EXP} and stale == {date(2026, 9, 30): date(2026, 9, 23)}
    rows = run_range(store, cal, SPOTS, "NIFTY", "2026-09", "2026-09", PARAMS, ZeroCostModel(), D("1000000"))
    assert [(r.label, r.status) for r in rows] == [("2026-09", "TRADED")]
    assert rows[0].result.net_pnl == D("-4500.00")                          # the hand-calculated month of test_iron_fly, expiry 29 Sep


def test_a_month_whose_only_listings_are_stale_is_skipped_with_the_reason(tmp_path):
    from decimal import Decimal as D
    from bt.costs import ZeroCostModel
    from bt.iron_fly_batch import run_range
    from test_iron_fly import PARAMS, SPOTS
    store, cal = _with_stale_listing(tmp_path, date(2026, 10, 20))
    rows = run_range(store, cal, SPOTS, "NIFTY", "2026-10", "2026-10", PARAMS, ZeroCostModel(), D("1000000"))
    assert len(rows) == 1 and rows[0].status == "SKIPPED"
    assert "2026-10-20" in rows[0].reason and "stopped trading before its expiry date" in rows[0].reason


def test_an_expiry_beyond_the_end_of_the_stored_data_is_live_if_it_traded_to_the_end(tmp_path):
    from bt.iron_fly_batch import live_option_expiries
    store, cal = _with_stale_listing(tmp_path, date(2026, 10, 20), last_day=date(2026, 9, 29))   # still trading on the last stored day
    live, stale = live_option_expiries(store, cal, "NIFTY")
    assert date(2026, 10, 20) in live and not stale


def test_carried_forward_rows_of_an_untraded_contract_do_not_keep_a_stale_listing_alive(tmp_path):
    from bt.iron_fly_batch import live_option_expiries
    from test_iron_fly import DAYS, px
    store, cal = _with_stale_listing(tmp_path, date(2026, 9, 30))
    rows = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    rows += [px(99, d, "0", c="10") for d in DAYS if d > date(2026, 9, 23)]      # zero open: the contract did not trade, close carried forward
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    live, stale = live_option_expiries(store, cal, "NIFTY")
    assert date(2026, 9, 30) in stale and stale[date(2026, 9, 30)] == date(2026, 9, 23)


def test_data_that_ends_before_an_expiry_does_not_make_it_stale(tmp_path):
    from bt.calendar import write_calendar
    from bt.iron_fly_batch import live_option_expiries
    from test_iron_fly import DAYS
    store, cal = _with_stale_listing(tmp_path, date(2026, 10, 1), last_day=date(2026, 9, 29))     # trades to the last stored day (29 Sep)
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="")
                           for d in DAYS + [date(2026, 9, 30), date(2026, 10, 1)]])             # the calendar runs past the data
    from bt.calendar import TradingCalendar
    live, stale = live_option_expiries(store, TradingCalendar.from_store(store), "NIFTY")
    assert date(2026, 10, 1) in live and not stale
