"""Option chain and Iron Fly selection. Hand-worked expectations; synthetic data only (prices are made up)."""
from datetime import date
from decimal import Decimal as D

import pytest

from bt.calendar import TradingCalendar, write_calendar
from bt.chain import (ChainRow, SelectionError, entry_and_decision_day, load_chain, monthly_expiry, nearest_strike,
                      pick_iron_fly)
from bt.store import Store

EXP = date(2026, 9, 29)          # Tuesday


def row(iid, strike, typ, close="50.00", exp=EXP):
    return ChainRow(iid, D(strike), typ, exp, None if close is None else D(close), None if close is None else D(close), 75)


def full_chain(missing=None):
    """24400..24800 step 50, CE and PE; ids: CE = 100+i, PE = 200+i. missing = {(strike, type): None (untraded) or 'drop' (not listed)}"""
    missing = missing or {}
    out = []
    for i, k in enumerate(range(24400, 24801, 50)):
        for typ, base in (("CE", 100), ("PE", 200)):
            m = missing.get((k, typ), "keep")
            if m == "drop":
                continue
            out.append(row(base + i, str(k), typ, None if m is None else "50.00"))
    return out


# ------------------------------------------------------------------ expiry and days
def test_monthly_expiry_is_the_last_one_in_the_month():
    ex = [date(2026, 9, 8), date(2026, 9, 15), date(2026, 9, 22), date(2026, 9, 29), date(2026, 10, 6)]
    assert monthly_expiry(ex, 2026, 9) == date(2026, 9, 29)
    assert monthly_expiry(ex, 2026, 10) == date(2026, 10, 6)
    assert monthly_expiry(ex, 2026, 11) is None


def cal_sep(holiday=None):
    rows = []
    for dd in range(21, 30):
        d = date(2026, 9, dd)
        if d.weekday() < 5:
            rows.append(dict(trade_date=d, is_trading_day=d != holiday, session_start="09:15", session_end="15:30", note=""))
    return TradingCalendar(rows)


def test_entry_and_decision_days_skip_weekends():
    # trading days before Tue 29 Sep: Mon 28 (1), Fri 25 (2), Thu 24 (3), Wed 23 (4)
    assert entry_and_decision_day(cal_sep(), EXP, 1) == (date(2026, 9, 28), date(2026, 9, 25))
    assert entry_and_decision_day(cal_sep(), EXP, 3) == (date(2026, 9, 24), date(2026, 9, 23))


def test_a_holiday_is_not_counted():
    # Fri 25 closed: Mon 28 (1), Thu 24 (2), Wed 23 (3), Tue 22 (4)
    assert entry_and_decision_day(cal_sep(holiday=date(2026, 9, 25)), EXP, 2) == (date(2026, 9, 24), date(2026, 9, 23))


def test_days_that_run_off_the_calendar_or_bad_inputs_raise():
    with pytest.raises(SelectionError):
        entry_and_decision_day(cal_sep(), EXP, 30)
    with pytest.raises(SelectionError):
        entry_and_decision_day(cal_sep(), EXP, 0)
    with pytest.raises(SelectionError):
        entry_and_decision_day(cal_sep(holiday=EXP), EXP, 1)


# ------------------------------------------------------------------ ATM
def test_nearest_strike_and_tie_goes_lower():
    ks = [D(k) for k in range(24400, 24801, 50)]
    assert nearest_strike(ks, D("24512")) == D("24500")
    assert nearest_strike(ks, D("24538")) == D("24550")
    assert nearest_strike(ks, D("24525")) == D("24500")      # exactly between: lower
    assert nearest_strike(ks, D("20000")) == D("24400")      # outside the listed range: the edge strike
    with pytest.raises(SelectionError):
        nearest_strike([], D("1"))


# ------------------------------------------------------------------ Iron Fly
def test_iron_fly_legs_by_hand():
    s = pick_iron_fly(full_chain(), D("24512"), D("100"))
    assert s.ok and s.atm == D("24500")
    assert (s.sell_call.strike, s.sell_call.option_type) == (D("24500"), "CE")
    assert (s.sell_put.strike, s.sell_put.option_type) == (D("24500"), "PE")
    assert (s.buy_call.strike, s.buy_call.option_type) == (D("24600"), "CE")
    assert (s.buy_put.strike, s.buy_put.option_type) == (D("24400"), "PE")
    # ids: index of 24500 is 2, 24600 is 4, 24400 is 0
    assert (s.sell_call.instrument_id, s.sell_put.instrument_id, s.buy_call.instrument_id, s.buy_put.instrument_id) == (102, 202, 104, 200)


def test_wing_not_listed_skips_with_reason():
    s = pick_iron_fly(full_chain(), D("24512"), D("150"))        # 24650 and 24350 are not listed
    assert not s.ok and "PE strike 24350" in s.reason and "not listed" in s.reason and s.atm == D("24500")
    s2 = pick_iron_fly(full_chain(), D("24512"), D("125"))       # 24625 never listed
    assert not s2.ok and "24625" in s2.reason


def test_wing_listed_but_untraded_skips_and_says_so():
    s = pick_iron_fly(full_chain({(24600, "CE"): None}), D("24512"), D("100"))
    assert not s.ok and "24600" in s.reason and "did not trade" in s.reason
    s = pick_iron_fly(full_chain({(24400, "PE"): None}), D("24512"), D("100"))
    assert not s.ok and "24400" in s.reason and "did not trade" in s.reason


def test_put_wing_missing_is_caught_even_when_call_wing_exists():
    s = pick_iron_fly(full_chain({(24400, "PE"): "drop"}), D("24512"), D("100"))
    assert not s.ok and "PE strike 24400" in s.reason and "not listed" in s.reason


def test_untraded_atm_is_reported_not_moved_to_the_next_strike():
    s = pick_iron_fly(full_chain({(24500, "PE"): None}), D("24512"), D("100"))
    assert not s.ok and "nearest strike 24500" in s.reason          # does NOT quietly use 24550


def test_empty_or_unpriced_chain_and_bad_inputs():
    assert not pick_iron_fly([], D("24500"), D("100")).ok
    assert not pick_iron_fly([row(1, "24500", "CE", None), row(2, "24500", "PE", None)], D("24500"), D("100")).ok
    with pytest.raises(SelectionError):
        pick_iron_fly(full_chain(), D("24500"), D("0"))
    with pytest.raises(SelectionError):
        pick_iron_fly(full_chain(), D("0"), D("100"))


# ------------------------------------------------------------------ from the store
def test_load_chain_joins_prices_and_marks_untraded(tmp_path):
    store = Store(tmp_path / "data")
    ins, iid = [], 1
    for k in ("24400", "24500", "24600"):
        for typ in ("CE", "PE"):
            ins.append(dict(instrument_id=iid, underlying="NIFTY", segment="OPT", tradingsymbol=f"N{k}{typ}", expiry=EXP,
                            strike=D(k), option_type=typ, lot_size=75))
            iid += 1
    ins.append(dict(instrument_id=99, underlying="NIFTY", segment="OPT", tradingsymbol="OTHER", expiry=date(2026, 10, 27),
                    strike=D("24500"), option_type="CE", lot_size=75))
    store.write_partition("instruments", ins, mode="replace")
    day = date(2026, 9, 23)

    def px(i, c):
        return dict(instrument_id=i, trade_date=day, open=D(c), high=D(c), low=D(c), close=D(c), settle=D(c) + D("1"),
                    volume=75, oi=10, origin="OBSERVED")
    store.write_partition("eod_prices", [px(1, "30.00"), px(2, "150.00"), px(3, "120.00"), px(4, "110.00"), px(6, "160.00")], mode="replace",
                          underlying="NIFTY", year=2026)
    ch = load_chain(store, "nifty", EXP, day)
    assert [(c.strike, c.option_type) for c in ch] == [(D(k), t) for k in ("24400", "24500", "24600") for t in ("CE", "PE")]
    assert [c.close for c in ch] == [D("30.00"), D("150.00"), D("120.00"), D("110.00"), None, D("160.00")]   # other expiry excluded; CE 24600 untraded
    assert ch[2].settle == D("121.00") and ch[2].lot_size == 75
    s = pick_iron_fly(ch, D("24500"), D("100"))
    assert not s.ok and "24600" in s.reason and "did not trade" in s.reason
    assert load_chain(store, "NIFTY", date(2027, 1, 1), day) == []


# ---------------------------------------------------------------- monthly expiry when contracts were left out of the master
from bt.chain import monthly_expiry_checked  # noqa: E402


def test_checked_monthly_expiry():
    ex = [date(2024, 12, 5), date(2024, 12, 12), date(2024, 12, 19)]
    assert monthly_expiry_checked(ex, [], 2024, 12) == (date(2024, 12, 19), "")
    # the real monthly (26 Dec) was left out: do NOT fall back to the weekly 19 Dec
    d, why = monthly_expiry_checked(ex, [date(2024, 12, 26)], 2024, 12)
    assert d is None and "26" in why and "cannot be taken" in why
    d, why = monthly_expiry_checked([], [date(2024, 12, 26)], 2024, 12)
    assert d is None and "every contract" in why
    assert monthly_expiry_checked([], [], 2024, 12)[0] is None
    assert monthly_expiry_checked(ex, [date(2024, 12, 12)], 2024, 12) == (date(2024, 12, 19), "")     # an earlier excluded one is harmless
    assert monthly_expiry_checked(ex, [date(2025, 1, 30)], 2024, 12)[0] == date(2024, 12, 19)         # other months do not matter
