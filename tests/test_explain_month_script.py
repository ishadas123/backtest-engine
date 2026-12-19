"""scripts/explain_month.py on the synthetic scenario of test_iron_fly."""
import os
import subprocess
import sys
from pathlib import Path

from test_iron_fly import build

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "explain_month.py"
ROOT = SCRIPT.parent.parent


def run(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(SCRIPT), "--expiry", "2026-09-29", "--wing", "100", "--days-before", "3", "--lots", "2",
                           "--spot", str(tmp_path / "spot.csv"), "--rates", str(ROOT / "reference" / "cost_rates.csv"), *extra],
                          capture_output=True, text=True, cwd=tmp_path, env=env)


def test_report_shows_choice_prices_fills_and_the_hand_pnl(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")
    r = run(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    o = r.stdout
    assert "decision day 2026-09-23" in o and "ATM 24500.00" in o
    assert "SELL call" in o and "BUY put wing" in o and "DAILY PRICES" in o
    assert "117.00" in o and "FILLED" in o and "CANCELLED_SESSION_END" in o       # the stop at 117.00 and the cancelled ones are visible
    assert "-4500.00" in o and "MONTH: gross -4500.00" in o


def test_report_says_when_the_month_cannot_be_traded(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-01,24510.00,test\n", encoding="utf-8")
    r = run(tmp_path)
    assert r.returncode == 0 and "NOT TRADABLE" in r.stdout and "no spot close" in r.stdout
