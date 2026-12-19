"""scripts/run_iron_fly.py on the synthetic scenario of test_iron_fly (real dated cost rates, test brokerage 20)."""
import csv
import os
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

from test_iron_fly import build

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "run_iron_fly.py"
ROOT = SCRIPT.parent.parent


def run(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(SCRIPT), "--first-month", "2026-08", "--last-month", "2026-10", "--wing", "100",
                           "--days-before", "3", "--lots", "2", "--spot", str(tmp_path / "spot.csv"),
                           "--rates", str(ROOT / "reference" / "cost_rates.csv"), "--out-dir", str(tmp_path / "out"), *extra],
                          capture_output=True, text=True, cwd=tmp_path, env=env)


def test_script_runs_one_month_and_lists_the_others(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    r = run(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "months: 3  traded: 1  skipped: 2  failed: 0" in r.stdout
    assert "ASSUMPTION" in r.stdout and "daily-bar based" in r.stdout
    assert "no expiry listed" in r.stdout
    trades = list(csv.DictReader(open(tmp_path / "out" / "iron_fly_trades.csv", encoding="utf-8")))
    assert len(trades) == 4
    gross = sum(D(t["gross_pnl"]) for t in trades)
    costs = sum(D(t["costs"]) for t in trades)
    assert gross == D("-4500.00") and costs > 0
    assert sum(D(t["net_pnl"]) for t in trades) == gross - costs
    months = list(csv.DictReader(open(tmp_path / "out" / "iron_fly_months.csv", encoding="utf-8")))
    assert [m["status"] for m in months] == ["SKIPPED", "TRADED", "SKIPPED"] and months[1]["atm"] == "24500.00"
    assert D(months[1]["net_pnl"]) == gross - costs and D(months[1]["costs"]) == costs      # month row is NET of costs


def test_a_missing_spot_file_is_an_error_not_a_silent_run(tmp_path):
    build(tmp_path)
    r = run(tmp_path)
    assert r.returncode != 0


def test_a_month_whose_monthly_expiry_was_left_out_is_skipped_not_guessed(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    (tmp_path / "instrument_problems.csv").write_text(
        "kind,key,detail\nLOT_CHANGED,\"('NIFTY', 'OPT', datetime.date(2026, 9, 30), Decimal('24500.00'), 'CE')\",x\n", encoding="utf-8")
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "traded: 0  skipped: 3" in r.stdout and "left out of the master" in r.stdout and "2026-09-30" in r.stdout
