import copy
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from bt.contracts import CostModel, Segment, Side
from bt.costs import (CostError, CostRateMissing, DatedCostModel, RateRow, load_rates_csv, rows_from_dicts)
from bt.engine import Engine, EngineConfig
from bt.store import Store
from helpers_engine import D1, FakeProvider, Script, at, calendar, inst, order, ramp_day

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "reference" / "cost_rates.csv"
OPT, FUT = Segment.OPT, Segment.FUT
JUN26, MAR31, APR1 = date(2026, 6, 1), date(2026, 3, 31), date(2026, 4, 1)


def model(brokerage=0, **kw):
    return DatedCostModel.from_csv(CSV, brokerage, **kw)


def test_it_is_a_cost_model():
    assert isinstance(model(), CostModel)


# Hand-calculated (see comments). turnover = units x price.
def test_option_sell_hand_calculation():
    # 75 x 100 = 7500; STT 0.15% = 11.25; NSE 0.03553% = 2.66475; SEBI 0.0001% = 0.0075; brokerage 20;
    # GST 18% x (20 + 0.0075 + 2.66475) = 4.081005; total 38.003255 -> 38.00
    assert model(20).cost(OPT, Side.SELL, 75, Decimal("100"), JUN26) == Decimal("38.00")


def test_option_buy_hand_calculation():
    # stamp 0.003% x 7500 = 0.225 instead of STT: 0.225 + 2.66475 + 0.0075 + 20 + 4.081005 = 26.978255 -> 26.98
    assert model(20).cost(OPT, Side.BUY, 75, Decimal("100"), JUN26) == Decimal("26.98")


def test_future_sell_hand_calculation():
    # 75 x 24000 = 1,800,000; STT 0.05% = 900; NSE 0.00183% = 32.94; SEBI 1.80; brokerage 20; GST 18% x 54.74 = 9.8532
    assert model(20).cost(FUT, Side.SELL, 75, Decimal("24000"), JUN26) == Decimal("964.59")


def test_stt_is_sell_side_only_and_stamp_is_buy_side_only():
    m = model()
    # 100 x 200 = 20000 on 31 Mar 2026. Sell: STT 0.10% 20 + txn 0.03553% 7.106 + sebi 0.02 + gst 18% x 7.126 (1.28268) = 28.40868
    assert m.cost(OPT, Side.SELL, 100, Decimal("200"), MAR31) == Decimal("28.41")
    # Buy: stamp 0.003% 0.6 + 7.106 + 0.02 + 1.28268 = 9.00868 (no STT on a buy)
    assert m.cost(OPT, Side.BUY, 100, Decimal("200"), MAR31) == Decimal("9.01")


def test_rates_change_exactly_on_the_effective_dates():
    m = model()
    s = lambda d: m.cost(OPT, Side.SELL, 100, Decimal("200"), d)               # noqa: E731
    assert s(MAR31) == Decimal("28.41") and s(APR1) == Decimal("38.41")       # STT 0.10% -> 0.15% on 1 Apr 2026
    b = lambda d: m.cost(OPT, Side.BUY, 100, Decimal("200"), d)                # noqa: E731
    assert b(date(2026, 2, 28)) == Decimal("8.89") and b(date(2026, 3, 1)) == Decimal("9.01")   # NSE 0.03503% -> 0.03553%


def test_each_period_uses_its_own_rates():
    m = model(allow_unverified=True)
    sell = lambda d: m.cost(OPT, Side.SELL, 50, Decimal("100"), d)             # noqa: E731
    # 50 x 100 = 5000. 2023-05-02: STT 0.0625 (3.125) + txn 0.05 (2.5) + sebi 0.005 + gst 18% x 2.505 (0.4509) = 6.0809
    assert sell(date(2023, 5, 2)) == Decimal("6.08")
    # 2024-06-03: STT 0.0625 (3.125) + txn 0.0495 (2.475) + sebi 0.005 + gst 0.4464 = 6.0514
    assert sell(date(2024, 6, 3)) == Decimal("6.05")
    # 2025-01-02: STT 0.10 (5) + txn 0.03503 (1.7515) + sebi 0.005 + gst 0.31662 = 7.07267
    assert sell(date(2025, 1, 2)) == Decimal("7.07")
    # 2021-06-01 (UNVERIFIED period): buy: stamp 0.15 + txn 0.053 (2.65) + sebi 0.005 + gst 0.4779 = 3.2829
    assert m.cost(OPT, Side.BUY, 50, Decimal("100"), date(2021, 6, 1)) == Decimal("3.28")


def test_unverified_rates_are_refused_unless_the_run_opts_in_and_are_then_reported():
    strict = model()
    with pytest.raises(CostError, match="UNVERIFIED"):
        strict.cost(OPT, Side.BUY, 50, Decimal("100"), date(2021, 6, 1))
    assert strict.cost(OPT, Side.BUY, 50, Decimal("100"), date(2023, 5, 2)) > 0       # verified period works
    lenient = model(allow_unverified=True)
    assert lenient.unverified_used == set()
    lenient.cost(OPT, Side.BUY, 50, Decimal("100"), date(2023, 5, 2))
    assert lenient.unverified_used == set()                                            # nothing unverified used yet
    lenient.cost(OPT, Side.BUY, 50, Decimal("100"), date(2021, 6, 1))
    assert {k[1] for k in lenient.unverified_used} == {"STAMP_BUY", "EXCH_TXN", "SEBI_FEE", "GST"}


def test_missing_rates_raise_instead_of_returning_zero():
    with pytest.raises(CostRateMissing):
        model(allow_unverified=True).cost(OPT, Side.BUY, 50, Decimal("100"), date(2020, 12, 31))


@pytest.mark.parametrize("call", [
    lambda m: m.cost(Segment.EQ, Side.BUY, 1, Decimal("100"), JUN26),
    lambda m: m.cost(Segment.INDEX, Side.BUY, 1, Decimal("100"), JUN26),
    lambda m: m.cost(OPT, Side.BUY, 1, Decimal("100"), JUN26, is_exercise=True),
    lambda m: m.cost(OPT, Side.BUY, 0, Decimal("100"), JUN26),
    lambda m: m.cost(OPT, Side.BUY, 1, Decimal("-1"), JUN26),
])
def test_unsupported_or_bad_requests_raise(call):
    with pytest.raises(CostError):
        call(model())


def test_zero_priced_option_still_pays_brokerage_and_gst():
    assert model(20).cost(OPT, Side.SELL, 75, Decimal("0"), JUN26) == Decimal("23.60")     # 20 + 18% x 20


def test_brokerage_must_be_given_and_not_negative():
    with pytest.raises(TypeError):
        DatedCostModel(load_rates_csv(CSV))                                             # no default on purpose
    with pytest.raises(CostError):
        DatedCostModel(load_rates_csv(CSV), -1)


# ------------------------------------------------------------------ the table itself
def row(**kw):
    d = dict(effective_from="2026-01-01", effective_to="", segment="OPT", component="SEBI_FEE", rate="0.0001",
             unit="PCT_OF_TURNOVER", source_note="test source")
    d.update(kw)
    return d


def test_table_validation():
    DatedCostModel(rows_from_dicts([row()]), 0)
    for bad in (dict(source_note=" "), dict(unit="PERCENT"), dict(component="TAX"), dict(rate="-1"),
                dict(effective_to="2025-12-31")):
        with pytest.raises(CostError):
            DatedCostModel(rows_from_dicts([row(**bad)]), 0)
    with pytest.raises(CostError, match="overlapping"):
        DatedCostModel(rows_from_dicts([row(effective_to="2026-06-30"), row(effective_from="2026-06-30")]), 0)
    with pytest.raises(CostError, match="overlapping"):
        DatedCostModel(rows_from_dicts([row(), row(effective_from="2026-06-30")]), 0)        # first one is open-ended


def test_shipped_table_covers_the_whole_data_range_and_flags_the_early_stretch():
    rep = model().coverage_report(date(2021, 1, 1), date(2026, 11, 27))
    assert rep["gaps"] == []
    assert len(rep["unverified"]) == 10 and all(u[3] == date(2022, 7, 26) and u[2] == date(2021, 1, 1) for u in rep["unverified"])
    assert model().coverage_report(date(2022, 7, 27), date(2026, 11, 27))["unverified"] == []


def test_coverage_report_finds_a_gap():
    rows = [r for r in load_rates_csv(CSV) if not (r.component == "GST" and r.segment == "OPT" and r.effective_from == date(2022, 7, 27))]
    rep = DatedCostModel(rows, 0).coverage_report(date(2021, 1, 1), date(2026, 11, 27))
    assert [(g[0], g[1], g[2]) for g in rep["gaps"]] == [("OPT", "GST", date(2022, 7, 27))]
    assert rep["gaps"][0][3] == date(2026, 11, 27)


def test_every_row_in_the_shipped_table_has_a_source_and_percent_units():
    rows = load_rates_csv(CSV)
    assert len(rows) == 34 and all(r.source_note for r in rows)
    assert {r.unit for r in rows} == {"PCT_OF_TURNOVER", "PCT_OF_CHARGES"}


def test_table_round_trips_through_the_store(tmp_path):
    store = Store(tmp_path / "data")
    rows = load_rates_csv(CSV)
    store.write_partition("cost_rates", [{"effective_from": r.effective_from, "effective_to": r.effective_to, "segment": r.segment,
                                          "component": r.component, "rate": r.rate, "unit": r.unit, "source_note": r.source_note}
                                         for r in rows], mode="replace")
    from_store = DatedCostModel.from_store(store, 20)
    assert from_store.cost(OPT, Side.SELL, 75, Decimal("100"), JUN26) == Decimal("38.00")
    assert from_store.coverage_report(date(2022, 7, 27), date(2026, 11, 27))["gaps"] == []


def test_loader_script_runs_and_reports(tmp_path):
    import os
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "load_cost_rates.py"), "--csv", str(CSV)],
                       capture_output=True, text=True, cwd=tmp_path, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "34 rows" in r.stdout and "0 gaps, 10 UNVERIFIED" in r.stdout


# ------------------------------------------------------------------ through the engine
def test_engine_charges_lots_as_units_with_the_dated_model():
    option = {1: inst(1, lot=75, segment=OPT, expiry=D1 + timedelta(days=30))}
    s = Script({at(D1, 9, 16): [order(1, qty=1)], at(D1, 9, 30): [order(2, side=Side.SELL, qty=1)]})
    eng = Engine(FakeProvider({1: ramp_day(1, D1)}), option, model(20), s, calendar(D1), EngineConfig(initial_capital=Decimal("100000")))
    res = eng.run(D1, D1, [1])
    assert [f.price for f in res.fills] == [Decimal("100.10"), Decimal("101.50")]
    # D1 = 2026-03-04. buy 75 x 100.10 = 7507.50: stamp 0.2252 + txn 2.6674 + sebi 0.0075 + brokerage 20 + gst 4.0815 = 26.9816
    # sell 75 x 101.50 = 7612.50: STT 0.10% 7.6125 + txn 2.7047 + sebi 0.0076 + brokerage 20 + gst 4.0882 = 34.4131
    assert [f.costs for f in res.fills] == [Decimal("26.98"), Decimal("34.41")]
    assert res.total_costs == Decimal("61.39")


def test_rounding_is_half_up_to_paise():
    zero = [row(component=c, segment=sg, rate="0") for c in ("STT_SELL", "STAMP_BUY", "SEBI_FEE", "GST") for sg in ("FUT", "OPT")]
    zero += [row(component="EXCH_TXN", segment=sg, rate="0") for sg in ("NSE_FUT", "NSE_OPT")]
    m = DatedCostModel(rows_from_dicts(zero), "0.025")
    assert m.cost(OPT, Side.BUY, 1, Decimal("100"), JUN26) == Decimal("0.03")          # 0.025 -> 0.03 (half up, not half even)
    assert DatedCostModel(rows_from_dicts(zero), "0.024").cost(OPT, Side.BUY, 1, Decimal("100"), JUN26) == Decimal("0.02")
