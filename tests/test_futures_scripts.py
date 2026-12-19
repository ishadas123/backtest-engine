"""scripts/run_futures_trend.py and scripts/audit_futures.py on the synthetic scenario of test_futures_trend (real dated cost rates)."""
import csv
import os
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

from test_futures_trend import SPOT, build

ROOT = Path(__file__).resolve().parent.parent
RUN, AUDIT = ROOT / "scripts" / "run_futures_trend.py", ROOT / "scripts" / "audit_futures.py"


def _env(tmp_path):
    return dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))


def _spot(tmp_path):
    lines = ["date,close,source"] + [f"{d},{v},test" for d, v in SPOT.items()]
    (tmp_path / "spot.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(tmp_path, *extra):
    return subprocess.run([sys.executable, str(RUN), "--first-day", "2026-09-21", "--last-day", "2026-09-30", "--sma-days", "3",
                           "--spot", str(tmp_path / "spot.csv"), "--rates", str(ROOT / "reference" / "cost_rates.csv"),
                           "--out-dir", str(tmp_path / "out"), *extra], capture_output=True, text=True, cwd=tmp_path, env=_env(tmp_path))


def test_the_run_script_reports_the_hand_calculated_trades_net_of_costs(tmp_path):
    build(tmp_path)
    _spot(tmp_path)
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ASSUMPTION" in r.stdout and "daily-bar based" in r.stdout and "Margin and funding are NOT modelled" in r.stdout
    trades = list(csv.DictReader(open(tmp_path / "out" / "futures_trend_trades.csv", encoding="utf-8")))
    assert len(trades) == 2
    gross = sum(D(t["gross_pnl"]) for t in trades)
    costs = sum(D(t["costs"]) for t in trades)
    assert gross == D("7500.00") and costs > 0
    assert sum(D(t["net_pnl"]) for t in trades) == gross - costs
    assert f"net PnL {gross - costs}" in r.stdout
    days = list(csv.DictReader(open(tmp_path / "out" / "futures_trend_days.csv", encoding="utf-8")))
    assert [d["day"] for d in days][:3] == ["2026-09-21", "2026-09-22", "2026-09-23"] and days[3]["wanted_expiry"] == "2026-09-29"


def test_a_failed_run_reports_no_results_and_a_nonzero_exit(tmp_path):
    build(tmp_path, drop_f2_day=29)
    _spot(tmp_path)
    r = run(tmp_path)
    assert r.returncode == 2 and "RUN FAILED" in r.stdout and "not the next trading day" in r.stdout and "net PnL" not in r.stdout
    assert not (tmp_path / "out" / "futures_trend_trades.csv").exists()


def test_the_run_script_names_an_excluded_contract(tmp_path):
    build(tmp_path, stale_contract=True)
    _spot(tmp_path)
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "CONTRACT EXCLUDED: expiry 2026-09-28" in r.stdout and "stopped trading on 2026-09-23" in r.stdout


def test_the_audit_lists_every_expiry_and_the_days_without_a_traded_front_contract(tmp_path):
    build(tmp_path)
    r = subprocess.run([sys.executable, str(AUDIT), "--out-dir", str(tmp_path / "out")], capture_output=True, text=True, cwd=tmp_path,
                       env=_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "NIFTY futures in the master: 2" in r.stdout and "2026-09-29" in r.stdout and "2026-10-01" in r.stdout
    rows = list(csv.DictReader(open(tmp_path / "out" / "futures_audit.csv", encoding="utf-8")))
    assert [(x["expiry"], x["price_rows"], x["traded_rows"]) for x in rows] == [("2026-09-29", "7", "7"), ("2026-10-01", "4", "4")]
    assert "Gaps between consecutive expiries above 45 days (a month is missing): none" in r.stdout
    # 30 Sep and 1 Oct have no front contract (the last expiry's roll day has passed); 21 to 28 Sep have a traded front price except where noted
    assert "front contract missing on" in r.stdout
    assert "Contracts that stopped trading before expiry (the strategy does not use them): none" in r.stdout


def test_the_audit_names_a_contract_that_stopped_trading_early(tmp_path):
    build(tmp_path, stale_contract=True)
    r = subprocess.run([sys.executable, str(AUDIT), "--out-dir", str(tmp_path / "out")], capture_output=True, text=True, cwd=tmp_path,
                       env=_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "2026-09-28: stopped trading on 2026-09-23" in r.stdout


def test_the_explain_script_lists_trades_and_rebuilds_a_trade_from_the_stored_prices(tmp_path):
    build(tmp_path)
    _spot(tmp_path)
    explain = ROOT / "scripts" / "explain_futures_trade.py"
    base = [sys.executable, str(explain), "--first-day", "2026-09-21", "--last-day", "2026-09-30", "--sma-days", "3",
            "--spot", str(tmp_path / "spot.csv"), "--rates", str(ROOT / "reference" / "cost_rates.csv")]
    r = subprocess.run(base, capture_output=True, text=True, cwd=tmp_path, env=_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert " 1 | 2026-09-29 | 2026-09-25 | 2026-09-29 | 24530.00 | 24570.00 |" in r.stdout and " 2 | 2026-10-01 | 2026-09-29 | 2026-10-01 | 24580.00 | 24640.00 |" in r.stdout
    r = subprocess.run(base + ["--trade", "2"], capture_output=True, text=True, cwd=tmp_path, env=_env(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "REBUILT: (24640.00 - 24580.00) x 75 x 1 = 4500.00" in r.stdout and "engine gross 4500.00" in r.stdout
    assert "decided 2026-09-28 close; long signal True" in r.stdout and "exit: decided 2026-09-30 close; long signal True" in r.stdout
    r = subprocess.run(base + ["--trade", "largest-win"], capture_output=True, text=True, cwd=tmp_path, env=_env(tmp_path))
    assert "expiring 2026-10-01" in r.stdout
