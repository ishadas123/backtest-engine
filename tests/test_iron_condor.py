"""Monthly Iron Condor (IronFlyParams.short_offset above 0) on SYNTHETIC end-of-day data.

Hand-worked scenario (zero costs, 1 lot of 75 units per leg), expiry Tue 29 Sep 2026, days_before 3:
  decision Wed 23 Sep (spot 24510 -> ATM 24500), short_offset 200, wing 100:
    SELL 24700 CE (SC), SELL 24300 PE (SP), BUY 24800 CE (LC), BUY 24200 PE (LP).
  entry opens Thu 24 Sep: SC 50, SP 40, LC 20, LP 15.   exit opens Tue 29 Sep: SC 30, SP 10, LC 12, LP 5.
  No stop: SC (50-30)x75 = +1500 ; SP (40-10)x75 = +2250 ; LC (12-20)x75 = -600 ; LP (5-15)x75 = -750   total = +2400.00
  Structure as entered: net credit (50+40-20-15)x75 = 4125.00 = max profit; max loss (100-55)x75 = -3375.00;
    breakevens 24700+55 = 24755.00 and 24300-55 = 24245.00; reward/risk 4125/3375 = 1.2222.
  With a 30 percent stop: SP stop 40 x 1.3 = 52.00. Mon 28 Sep the SP bar opens 45, high 60: the stop fills at 52.00:
    SP (40-52)x75 = -900 instead of +2250, so total = 1500 - 900 - 600 - 750 = -750.00
"""
from datetime import date
from decimal import Decimal as D

import pytest

from bt.calendar import TradingCalendar, write_calendar
from bt.chain import SelectionError
from bt.costs import ZeroCostModel
from bt.iron_fly import IronFlyParams, plan_month, run_month
from bt.iron_fly_batch import structure_at_entry
from bt.store import Store
from bt_api.worker import ParamError, validate_params

EXP = date(2026, 9, 29)
DAYS = [date(2026, 9, d) for d in (21, 22, 23, 24, 25, 28, 29)]
SC, SP, LC, LP, AC, AP = 1, 2, 3, 4, 5, 6
SPOTS = {date(2026, 9, 23): D("24510.00")}


def ins_row(i, k, typ):
    return dict(instrument_id=i, underlying="NIFTY", segment="OPT", tradingsymbol=f"N{k}{typ}{EXP}", expiry=EXP,
                strike=D(k), option_type=typ, lot_size=75)


def px(i, day, o, h=None, l=None, c=None):
    o = D(o)
    h, l, c = (D(x) if x is not None else o for x in (h, l, c))
    return dict(instrument_id=i, trade_date=day, open=o, high=max(h, o, c), low=min(l, o, c), close=c, settle=c, volume=75, oi=10, origin="OBSERVED")


def build(tmp_path, *, sp_stop_day=False, drop_sp_decision=False):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in DAYS])
    store.write_partition("instruments", [ins_row(SC, "24700", "CE"), ins_row(SP, "24300", "PE"), ins_row(LC, "24800", "CE"),
                                          ins_row(LP, "24200", "PE"), ins_row(AC, "24500", "CE"), ins_row(AP, "24500", "PE")],
                          mode="replace")
    d21, d22, d23, d24, d25, d28, d29 = DAYS
    rows = []
    for d in (d21, d22, d23):
        rows += [px(SC, d, "55"), px(SP, d, "45"), px(LC, d, "22"), px(LP, d, "17"), px(AC, d, "130"), px(AP, d, "120")]
    for d in (d24, d25):
        rows += [px(SC, d, "50", "55", "48", "51"), px(SP, d, "40", "45", "38", "42"), px(LC, d, "20"), px(LP, d, "15")]
    sp28 = px(SP, d28, "45", "60", "40", "44") if sp_stop_day else px(SP, d28, "20", "25", "18", "20")
    rows += [px(SC, d28, "40", "45", "35", "38"), sp28, px(LC, d28, "15"), px(LP, d28, "8"),
             px(SC, d29, "30"), px(SP, d29, "10"), px(LC, d29, "12"), px(LP, d29, "5")]
    if drop_sp_decision:
        rows = [r for r in rows if not (r["instrument_id"] == SP and r["trade_date"] == d23)]
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    return store, TradingCalendar.from_store(store)


def params(**kw):
    base = dict(lots=1, wing_points=D("100"), days_before=3, short_offset=D("200"))
    base.update(kw)
    return IronFlyParams(**base)


def test_the_condor_sells_the_strikes_offset_from_atm_with_wings_beyond_them(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params())
    assert m.ok, m.skip_reason
    s = m.selection
    assert s.atm == D("24500.00")
    assert (s.sell_call.strike, s.sell_put.strike, s.buy_call.strike, s.buy_put.strike) == (D("24700"), D("24300"), D("24800"), D("24200"))
    assert m.leg_ids() == [SC, SP, LC, LP]


def test_no_stop_month_matches_the_hand_calculation(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params())
    r = run_month(store, cal, m, params(), ZeroCostModel(), D("100000"))
    assert r.status == "TRADED", r.reason
    assert r.net_pnl == D("2400.00")
    by = {t.instrument_id: t.net_pnl for t in r.trades}
    assert by == {SC: D("1500.00"), SP: D("2250.00"), LC: D("-600.00"), LP: D("-750.00")}


def test_structure_as_entered_has_the_hand_calculated_risk_numbers(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params())
    r = run_month(store, cal, m, params(), ZeroCostModel(), D("100000"))
    st = structure_at_entry(m.selection, {t.instrument_id: t.entry_price for t in r.trades}, 1)
    assert st["net_premium"] == "4125.00" and st["max_profit"] == "4125.00" and st["max_loss"] == "-3375.00"
    assert st["breakevens"] == ["24245.00", "24755.00"] and st["reward_risk"] == "1.2222" and st["loss_possible"] is True


@pytest.mark.parametrize("mode", ["wing_stays", "exit_all"])
def test_a_stop_on_the_put_side_matches_the_hand_calculation(tmp_path, mode):
    store, cal = build(tmp_path, sp_stop_day=True)
    p = params(stop_pct=D("30"), stop_mode=mode)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, p)
    r = run_month(store, cal, m, p, ZeroCostModel(), D("100000"))
    assert r.status == "TRADED", r.reason
    assert r.net_pnl == D("-750.00")
    assert {t.instrument_id: t.net_pnl for t in r.trades}[SP] == D("-900.00")


def test_a_sold_strike_that_is_not_listed_skips_the_month_with_the_reason(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params(short_offset=D("150")))   # 24650 CE is not listed
    assert not m.ok and "sold CE strike 24650" in m.skip_reason and "not listed" in m.skip_reason


def test_a_sold_strike_with_no_price_on_the_decision_day_skips_the_month(tmp_path):
    store, cal = build(tmp_path, drop_sp_decision=True)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params())
    assert not m.ok and "sold PE strike 24300" in m.skip_reason and "no price" in m.skip_reason


def test_offset_zero_is_still_the_iron_fly(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, params(short_offset=D("0"), wing_points=D("100")))
    assert not m.ok                                      # ATM 24500 sold legs exist but 24600/24400 wings do not in this data
    assert "wing" in m.skip_reason and m.selection.atm == D("24500.00")


def test_params_refuse_a_negative_offset():
    with pytest.raises(SelectionError):
        IronFlyParams(1, D("100"), 3, short_offset=D("-1"))


def test_api_params_condor_needs_an_offset_and_fly_refuses_one():
    ok = validate_params("iron_condor_monthly", {"wing": 100, "days_before": 7, "short_offset": 300})
    assert ok["short_offset"] == D("300")
    with pytest.raises(ParamError):
        validate_params("iron_condor_monthly", {"wing": 100, "days_before": 7})  # message: short_offset is required
    with pytest.raises(ParamError):
        validate_params("iron_condor_monthly", {"wing": 100, "days_before": 7, "short_offset": 0})
    with pytest.raises(ParamError):
        validate_params("iron_fly_monthly", {"wing": 100, "days_before": 7, "short_offset": 300})
    assert validate_params("iron_fly_monthly", {"wing": 100, "days_before": 7})["short_offset"] == D("0")


def test_a_queued_condor_run_goes_through_the_worker_and_matches_the_hand_calculation(tmp_path):
    from fastapi.testclient import TestClient
    from bt_api.app import create_app
    from bt_api.worker import Settings, process_one
    from bt.registry import Registry
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    settings = Settings(spot_path=tmp_path / "spot.csv", problems_path=tmp_path / "none.csv", results_dir=tmp_path / "results",
                        cost_model_factory=lambda brokerage: ZeroCostModel())
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    body = {"strategy": "iron_condor_monthly", "start": "2026-09-01", "end": "2026-09-30", "data_tier": "A_EOD", "initial_capital": "1000000",
            "params": {"wing": 100, "days_before": 3, "short_offset": 200}}
    assert c.post("/runs", json=dict(body, params={"wing": 100, "days_before": 3})).status_code == 422      # offset missing
    assert c.post("/runs", json=body).status_code == 201
    assert process_one(Registry(tmp_path / "registry.sqlite"), Store(tmp_path / "data"), settings) == 1
    res = c.get("/runs/1/result").json()
    assert res["strategy"] == "iron_condor_monthly" and res["counts"] == {"TRADED": 1, "SKIPPED": 0, "FAILED": 0}
    assert res["metrics"]["net_pnl"] == "2400.00"
    assert {t["leg"]: t["strike"] for t in res["trades"]} == {"SELL call": "24700.00", "SELL put": "24300.00",
                                                             "BUY call wing": "24800.00", "BUY put wing": "24200.00"}
    assert any("Iron Condor: sold strikes 200" in x for x in res["labels"])
    st = res["months"][0]["structure"]
    assert (st["net_premium"], st["max_loss"], st["breakevens"]) == ("4125.00", "-3375.00", ["24245.00", "24755.00"])
