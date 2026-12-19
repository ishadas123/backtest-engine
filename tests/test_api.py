"""API skeleton tests. Skipped (not failed) when fastapi/httpx are not installed: pip install fastapi uvicorn httpx"""
import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from bt.calendar import write_calendar  # noqa: E402
from bt.store import Store  # noqa: E402
from bt_api.app import create_app  # noqa: E402
from datetime import date  # noqa: E402

BODY = {"strategy": "iron_fly_monthly", "params": {"wing": 200, "days_before": 7}, "start": "2026-01-01", "end": "2026-03-31",
        "data_tier": "A_EOD", "initial_capital": "100000"}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite"))


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_coverage_is_empty_not_invented_when_nothing_is_stored(client):
    j = client.get("/data/coverage").json()
    assert j == {"calendar": None, "instruments": 0, "candle_rows_1m": 0, "eod_rows": 0}


def test_coverage_reports_the_stored_calendar(tmp_path):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=date(2026, 9, d), is_trading_day=d != 2, session_start="09:15", session_end="15:30", note="")
                           for d in (1, 2, 3)])                      # 2 Sep is a non-trading day
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite"))
    assert c.get("/data/coverage").json()["calendar"] == {"first": "2026-09-01", "last": "2026-09-03", "trading_days": 2}


def test_create_then_read_a_run(client):
    r = client.post("/runs", json=BODY)
    assert r.status_code == 201 and r.json() == {"run_id": 1, "status": "QUEUED"}
    run = client.get("/runs/1").json()
    assert run["status"] == "QUEUED" and run["strategy"] == "iron_fly_monthly"
    assert run["config"]["start"] == "2026-01-01" and run["config"]["params"] == {"wing": 200, "days_before": 7}
    assert run["config"]["initial_capital"] == "100000" and "config_json" not in run
    assert [x["run_id"] for x in client.get("/runs").json()] == [1]


def test_identical_requests_give_identical_config_hashes(client):
    client.post("/runs", json=BODY)
    client.post("/runs", json=dict(BODY, params={"wing": 200, "days_before": 7}))
    a, b = client.get("/runs/1").json(), client.get("/runs/2").json()
    assert a["config_hash"] == b["config_hash"] and a["run_id"] != b["run_id"]


@pytest.mark.parametrize("change", [
    {"end": "2025-12-31"},                       # end before start
    {"data_tier": "C_NONSENSE"},
    {"strategy": ""},
    {"strategy": "bad name; drop"},
    {"initial_capital": "-1"},
    {"start": "not-a-date"},
])
def test_bad_requests_are_refused_and_nothing_is_queued(client, change):
    assert client.post("/runs", json=dict(BODY, **change)).status_code == 422
    assert client.get("/runs").json() == []


def test_unknown_run_is_404(client):
    assert client.get("/runs/99").status_code == 404
    assert client.post("/runs/99/cancel").status_code == 404


def test_cancel_only_works_on_queued_runs(client, tmp_path):
    client.post("/runs", json=BODY)
    assert client.post("/runs/1/cancel").json() == {"run_id": 1, "status": "CANCELLED"}
    assert client.post("/runs/1/cancel").status_code == 409
    assert client.get("/runs/1").json()["status"] == "CANCELLED"


def test_status_filter_and_validation(client):
    client.post("/runs", json=BODY)
    client.post("/runs", json=BODY)
    client.post("/runs/1/cancel")
    assert [r["run_id"] for r in client.get("/runs", params={"status": "QUEUED"}).json()] == [2]
    assert client.get("/runs", params={"status": "WHATEVER"}).status_code == 422
    assert client.get("/runs", params={"limit": 0}).status_code == 422


def test_known_strategies_list_is_enforced_when_given(tmp_path):
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", known_strategies=["iron_fly_monthly"]))
    assert c.post("/runs", json=BODY).status_code == 201
    assert c.post("/runs", json=dict(BODY, strategy="other")).status_code == 422


def test_the_engine_does_not_import_the_api():
    import pathlib
    for p in pathlib.Path(__file__).resolve().parent.parent.joinpath("src", "bt").rglob("*.py"):
        assert "bt_api" not in p.read_text(encoding="utf-8"), p
        assert "fastapi" not in p.read_text(encoding="utf-8"), p


# ---------------------------------------------------------------- launch validation, worker and results (synthetic data)
import json  # noqa: E402
from decimal import Decimal as D  # noqa: E402

from bt.costs import ZeroCostModel  # noqa: E402
from bt.registry import Registry  # noqa: E402
from bt_api.worker import Settings, process_one  # noqa: E402
from test_iron_fly import SP, _replace_row, build  # noqa: E402

GOOD = {"strategy": "iron_fly_monthly", "start": "2026-09-01", "end": "2026-09-30", "data_tier": "A_EOD", "initial_capital": "1000000",
        "params": {"wing": 100, "days_before": 3, "lots": 2, "stop_pct": 30}}


@pytest.mark.parametrize("params", [
    {"days_before": 3}, {"wing": 100}, {"wing": 0, "days_before": 3}, {"wing": 100, "days_before": 0},
    {"wing": 100, "days_before": 3, "lots": 1.5}, {"wing": 100, "days_before": 3, "stop_pct": 0},
    {"wing": 100, "days_before": 3, "stop_mode": "exit_all"},               # exit_all needs a stop
    {"wing": 100, "days_before": 3, "stop_mode": "sideways", "stop_pct": 30},
    {"wing": 100, "days_before": 3, "colour": "red"},                         # unknown names are refused, not ignored
    {"wing": "abc", "days_before": 3}, {"wing": True, "days_before": 3}, {"wing": 100, "days_before": 3, "underlying": "BANKNIFTY"},
])
def test_bad_params_are_refused_at_launch(client, params):
    r = client.post("/runs", json=dict(GOOD, params=params))
    assert r.status_code == 422, r.text
    assert client.get("/runs").json() == []


def test_a_queued_run_has_no_result_yet(client):
    client.post("/runs", json=GOOD)
    r = client.get("/runs/1/result")
    assert r.status_code == 409 and "QUEUED" in r.text
    assert client.get("/runs/99/result").status_code == 404


def _setup(tmp_path):
    build(tmp_path)                                                           # synthetic store at tmp_path/data (Sep 2026 month)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    settings = Settings(spot_path=tmp_path / "spot.csv", problems_path=tmp_path / "none.csv", results_dir=tmp_path / "results",
                        cost_model_factory=lambda brokerage: ZeroCostModel())
    return settings, Registry(tmp_path / "registry.sqlite"), Store(tmp_path / "data")


def test_worker_runs_a_queued_run_and_the_result_matches_the_hand_calculation(tmp_path):
    settings, reg, store = _setup(tmp_path)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    assert c.post("/runs", json=GOOD).status_code == 201
    assert process_one(reg, store, settings) == 1 and process_one(reg, store, settings) is None
    run = c.get("/runs/1").json()
    assert run["status"] == "DONE" and run["data_snapshot_id"] and run["error"] is None
    res = c.get("/runs/1/result").json()
    assert res["data_snapshot_id"] == run["data_snapshot_id"]
    assert res["data_tier"] == "A_EOD" and "daily-bar based" in res["data_tier_label"]
    assert any("ASSUMPTION" in x for x in res["labels"]) and any("Not validated" in x for x in res["labels"])
    assert res["counts"] == {"TRADED": 1, "SKIPPED": 0, "FAILED": 0}
    m = res["metrics"]
    assert (m["net_pnl"], m["total_costs"], m["months_profitable"], m["worst_month"]) == ("-4500.00", "0", 0, "-4500.00")
    assert (m["start_equity"], m["end_equity"]) == ("1000000", "995500.00")
    assert m["max_drawdown"] == "4500.00"                                      # peak 1,000,000 (starting capital) to 995,500
    assert [(e["ts"], e["equity"]) for e in res["equity"]] == [("2026-09-23", "1000000"), ("2026-09-29", "995500.00")]
    assert [(e["drawdown"], e["drawdown_pct"]) for e in res["equity"]] == [("0", "0.00"), ("4500.00", "0.45")]      # 4,500 below the 1,000,000 peak
    assert len(res["trades"]) == 4
    by_leg = {t["leg"]: (t["strike"], t["option_type"], t["gross_pnl"]) for t in res["trades"]}
    assert by_leg == {"SELL call": ("24500.00", "CE", "3000.00"), "SELL put": ("24500.00", "PE", "-4050.00"),
                      "BUY call wing": ("24600.00", "CE", "-2250.00"), "BUY put wing": ("24400.00", "PE", "-1200.00")}
    assert res["months"][0]["status"] == "TRADED" and res["months"][0]["atm"] == "24500.00"


def test_the_run_window_decides_which_months_are_run(tmp_path):
    settings, reg, store = _setup(tmp_path)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    c.post("/runs", json=dict(GOOD, end="2026-09-28"))                         # expiry 29 Sep is outside the window
    process_one(reg, store, settings)
    res = c.get("/runs/1/result").json()
    assert res["months"] == [] and res["metrics"]["months_traded"] == 0 and res["equity"] == [{"ts": None, "equity": "1000000", "drawdown": "0", "drawdown_pct": None}]


def test_a_run_that_cannot_execute_is_marked_failed_with_the_reason(tmp_path):
    settings, reg, store = _setup(tmp_path)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    c.post("/runs", json=dict(GOOD, data_tier="B_1M"))                         # only the end-of-day tier can run
    c.post("/runs", json=dict(GOOD, initial_capital="0"))
    c.post("/runs", json=dict(GOOD, allow_modeled_prices=True))
    for _ in range(3):
        process_one(reg, store, settings)
    runs = {r["run_id"]: r for r in c.get("/runs").json()}
    assert {i: r["status"] for i, r in runs.items()} == {1: "FAILED", 2: "FAILED", 3: "FAILED"}
    assert "only the end-of-day tier" in runs[1]["error"] and "initial_capital" in runs[2]["error"] and "modeled" in runs[3]["error"]
    r = c.get("/runs/1/result")
    assert r.status_code == 409 and "FAILED" in r.text and "end-of-day" in r.text


def test_exit_all_runs_through_the_api_and_is_listed_in_the_labels(tmp_path):
    settings, reg, store = _setup(tmp_path)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    _replace_row(store, SP, date(2026, 9, 24), high="125", close="120")        # sold put stopped on the entry day (stop 117.00)
    c.post("/runs", json=dict(GOOD, params=dict(GOOD["params"], stop_mode="exit_all")))
    c.post("/runs", json=GOOD)
    process_one(reg, store, settings)
    process_one(reg, store, settings)
    res = c.get("/runs/1/result").json()
    assert any("exit_all" in x for x in res["labels"]) and res["params_used"]["stop_mode"] == "exit_all"
    assert res["metrics"]["net_pnl"] == "-4950.00"                              # hand-calculated in test_iron_fly (everything closed at the 25 Sep open)
    assert c.get("/runs/2/result").json()["metrics"]["net_pnl"] == "-4500.00"   # wing_stays on the same data


def test_the_ui_bundle_is_served_when_present_and_the_api_still_works(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>ui</html>", encoding="utf-8")
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", ui_dist=dist))
    assert c.get("/").text == "<html>ui</html>" and c.get("/health").json()["status"] == "ok" and c.get("/runs").json() == []


def test_a_profitable_month_gives_hand_calculated_rates(tmp_path):
    settings, reg, store = _setup(tmp_path)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    from test_iron_fly import LC
    _replace_row(store, LC, date(2026, 9, 29), open="200", high="200", close="200")       # call wing sells at 200 instead of 25: +175 x 150 units
    c.post("/runs", json=GOOD)
    process_one(reg, store, settings)
    m = c.get("/runs/1/result").json()["metrics"]
    assert m["net_pnl"] == "21750.00"                                                      # -4,500.00 + 26,250.00
    assert (m["months_profitable"], m["month_win_rate_pct"], m["best_month"], m["worst_month"]) == (1, "100.00", "21750.00", "21750.00")
    assert m["month_profit_factor"] is None and m["max_drawdown"] == "0"                   # no losing month, equity never below its peak
    assert m["end_equity"] == "1021750.00" and m["total_return_pct"] == "2.1750"


# ---------------------------------------------------------------- month detail and extra statistics (synthetic, hand-calculated)
def _result(tmp_path, body, edits=()):
    settings, reg, store = _setup(tmp_path)
    for iid, day, vals in edits:
        _replace_row(store, iid, day, **vals)
    c = TestClient(create_app(tmp_path / "data", tmp_path / "registry.sqlite", settings=settings))
    c.post("/runs", json=body)
    process_one(reg, store, settings)
    return c.get("/runs/1/result").json()


def test_month_detail_for_a_stop_on_the_exit_decision_day(tmp_path):
    res = _result(tmp_path, GOOD)                                   # base scenario: sold put stopped on 28 Sep at 117.00, wing_stays
    m = res["months"][0]
    assert (m["decision_day"], m["entry_day"], m["exit_day"]) == ("2026-09-23", "2026-09-24", "2026-09-29")
    assert (m["gross_pnl"], m["net_pnl"], m["costs"]) == ("-4500.00", "-4500.00", "0")
    assert (m["stops_hit"], m["stopped_legs"]) == (1, ["SELL put"]) and "wing of a stopped leg stayed open" in m["outcome"]
    # entry prices SC 100, SP 90, LC 40, LP 30 (x150 units): credit 120 x 150 = 18,000.00 = max profit; the credit exceeds the 100 wing
    assert m["structure"] == {"net_premium": "18000.00", "max_profit": "18000.00", "max_loss": None, "loss_possible": False, "breakevens": [], "reward_risk": None}
    mt = res["metrics"]
    assert (mt["gross_pnl"], mt["months_losing"], mt["longest_win_streak"], mt["longest_loss_streak"]) == ("-4500.00", 1, 0, 1)
    assert (mt["months_with_stop"], mt["stops_hit_total"], mt["avg_win_month"], mt["avg_loss_month"], mt["win_loss_ratio"]) == (1, 1, None, "-4500.00", None)
    assert (mt["drawdown_peak_date"], mt["drawdown_trough_date"]) == ("2026-09-23", "2026-09-29")
    assert res["yearly"] == [{"year": 2026, "months": 1, "profitable": 0, "net_pnl": "-4500.00", "costs": "0", "best": "-4500.00", "worst": "-4500.00"}]


def test_month_detail_for_exit_all_and_for_no_stop(tmp_path):
    ea = dict(GOOD, params=dict(GOOD["params"], stop_mode="exit_all"))
    res = _result(tmp_path, ea, edits=[(SP, date(2026, 9, 24), dict(high="125", close="120"))])
    m = res["months"][0]
    assert (m["exit_day"], m["stops_hit"], m["stopped_legs"]) == ("2026-09-25", 1, ["SELL put"])
    assert m["outcome"] == "stop hit; every other leg closed at the next open" and m["net_pnl"] == "-4950.00"
    nostop = dict(GOOD, params={"wing": 100, "days_before": 3, "lots": 2})
    res2 = _result(tmp_path / "b", nostop)
    m2 = res2["months"][0]
    assert m2["outcome"] == "held to the close before expiry (no stop)" and (m2["stops_hit"], m2["net_pnl"]) == (0, "13042.50")
    assert res2["metrics"]["avg_win_month"] == "13042.50" and res2["metrics"]["month_profit_factor"] is None
