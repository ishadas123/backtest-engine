"""Reproducibility: the same config on the same data gives the identical result and the same data snapshot id; changed data gives a new
snapshot id and a different result; the engine and the futures strategy repeat exactly. SYNTHETIC data (test_iron_fly scenario)."""
import json
from datetime import date
from decimal import Decimal as D

from fastapi.testclient import TestClient

from bt.costs import ZeroCostModel
from bt.iron_fly import IronFlyParams, plan_month, run_month
from bt.registry import Registry
from bt.store import Store
from bt_api.app import create_app
from bt_api.worker import Settings, process_one
from test_futures_trend import SPOT as FSPOT, build as fbuild, go as fgo
from test_iron_fly import EXP, PARAMS, SC, SPOTS, _replace_row, build

BODY = {"strategy": "iron_fly_monthly", "start": "2026-09-01", "end": "2026-09-30", "data_tier": "A_EOD", "initial_capital": "1000000",
        "params": {"wing": 100, "days_before": 3, "lots": 2, "stop_pct": 30}}


def _api(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    settings = Settings(spot_path=tmp_path / "spot.csv", problems_path=tmp_path / "none.csv", results_dir=tmp_path / "results",
                        cost_model_factory=lambda brokerage: ZeroCostModel())
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    return c, settings, Registry(tmp_path / "registry.sqlite"), Store(tmp_path / "data")


def _result(c, rid):
    doc = c.get(f"/runs/{rid}/result").json()
    return {k: v for k, v in doc.items() if k != "run_id"}            # everything except the run's own number


def test_two_runs_of_the_same_config_on_the_same_data_are_identical_and_share_a_snapshot_id(tmp_path):
    c, settings, reg, store = _api(tmp_path)
    assert c.post("/runs", json=BODY).status_code == 201 and c.post("/runs", json=BODY).status_code == 201
    assert process_one(reg, store, settings) == 1 and process_one(reg, store, settings) == 2
    r1, r2 = c.get("/runs/1").json(), c.get("/runs/2").json()
    assert r1["status"] == r2["status"] == "DONE"
    assert r1["config_hash"] == r2["config_hash"] and r1["data_snapshot_id"] == r2["data_snapshot_id"] and r1["data_snapshot_id"]
    a, b = _result(c, 1), _result(c, 2)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)          # identical down to every trade and equity point
    assert a["metrics"]["net_pnl"] == "-4500.00"                                    # and it is the hand-calculated number, not just "the same"


def test_changed_data_gives_a_new_snapshot_id_and_a_different_result(tmp_path):
    c, settings, reg, store = _api(tmp_path)
    c.post("/runs", json=BODY)
    process_one(reg, store, settings)
    # one price edited: the sold call's exit open on 29 Sep goes from 80 to 90, so its P&L falls from +3000 to +1500 (10 x 150 units)
    _replace_row(store, SC, date(2026, 9, 29), open="90", high="90", low="90", close="90")
    c.post("/runs", json=BODY)
    process_one(reg, store, settings)
    r1, r2 = c.get("/runs/1").json(), c.get("/runs/2").json()
    assert r1["config_hash"] == r2["config_hash"] and r1["data_snapshot_id"] != r2["data_snapshot_id"]
    assert _result(c, 1)["metrics"]["net_pnl"] == "-4500.00" and _result(c, 2)["metrics"]["net_pnl"] == "-6000.00"


def test_a_different_config_has_a_different_config_hash(tmp_path):
    c, settings, reg, store = _api(tmp_path)
    c.post("/runs", json=BODY)
    c.post("/runs", json=dict(BODY, params=dict(BODY["params"], stop_pct=40)))
    assert c.get("/runs/1").json()["config_hash"] != c.get("/runs/2").json()["config_hash"]


def test_the_engine_repeats_exactly(tmp_path):
    store, cal = build(tmp_path)
    m = plan_month(store, cal, SPOTS, "NIFTY", EXP, PARAMS)
    a = run_month(store, cal, m, PARAMS, ZeroCostModel(), D("1000000"))
    b = run_month(store, cal, m, PARAMS, ZeroCostModel(), D("1000000"))
    assert (a.trades, a.fills, a.net_pnl) == (b.trades, b.fills, b.net_pnl) and a.status == "TRADED"
    assert [(o.order.order_id, o.status, o.fill_price) for o in a.orders] == [(o.order.order_id, o.status, o.fill_price) for o in b.orders]


def test_the_futures_strategy_repeats_exactly(tmp_path):
    store, cal = fbuild(tmp_path)
    a, b = fgo(store, cal), fgo(store, cal)
    assert a.status == b.status == "DONE"
    assert (a.trades, a.equity_curve, a.fills, a.log) == (b.trades, b.equity_curve, b.fills, b.log)
    assert sum((t.net_pnl for t in a.trades), D(0)) == D("7500.00")
