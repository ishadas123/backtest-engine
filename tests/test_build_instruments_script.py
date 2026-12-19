"""End-to-end run of scripts/build_instruments.py on synthetic cached files (no network)."""
import os
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

from bt.calendar import write_calendar
from bt.store import Store
from test_instruments import udiff

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "build_instruments.py"
D1, D2 = date(2026, 9, 1), date(2026, 9, 2)


def make_zip(path: Path, text: str):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("f.csv", text)


def cal_rows():
    return [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in (D1, D2)]


def run(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(SCRIPT), "--start", "2026-09-01", "--end", "2026-09-02",
                           "--cache-dir", str(tmp_path / "cache"), "--lot-sizes", str(tmp_path / "none.csv"), *extra],
                          capture_output=True, text=True, cwd=tmp_path, env=env)


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / "data")
    write_calendar(store, cal_rows())
    (tmp_path / "cache").mkdir()
    for d in (D1, D2):
        make_zip(tmp_path / "cache" / f"BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip",
                 udiff(d.isoformat(), [("IDF", "NIFTY", "2026-09-29", "", "", 75), ("IDO", "NIFTY", "2026-09-29", "24650", "CE", 75)]))
    return store


def test_script_builds_and_is_repeatable(tmp_path, setup):
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "days parsed: 2" in r.stdout and "3 instruments" in r.stdout          # index + future + one option
    inst = Store(tmp_path / "data").read("instruments").to_pylist()
    assert sorted(x["tradingsymbol"] for x in inst) == ["NIFTY", "NIFTY-29SEP2026-24650-CE", "NIFTY-29SEP2026-FUT"]
    ids = {x["tradingsymbol"]: x["instrument_id"] for x in inst}
    r2 = run(tmp_path)
    assert r2.returncode == 0 and "(0 new)" in r2.stdout
    again = {x["tradingsymbol"]: x["instrument_id"] for x in Store(tmp_path / "data").read("instruments").to_pylist()}
    assert again == ids


def test_a_missing_day_is_reported_not_invented(tmp_path, setup):
    (tmp_path / "cache" / "BhavCopy_NSE_FO_0_0_0_20260902_F_0000.csv.zip").unlink()
    r = run(tmp_path)
    assert r.returncode == 0 and "days with no file: 1" in r.stdout and "2026-09-02" in r.stdout


def test_a_wrong_file_stops_the_run_and_writes_nothing(tmp_path, setup):
    make_zip(tmp_path / "cache" / "BhavCopy_NSE_FO_0_0_0_20260902_F_0000.csv.zip",
             udiff("2026-09-01", [("IDF", "NIFTY", "2026-09-29", "", "", 75)]))     # day 1's content under day 2's name
    r = run(tmp_path)
    assert r.returncode == 1 and "wrong file" in r.stdout and "Nothing was written" in r.stdout
    assert Store(tmp_path / "data").read("instruments").num_rows == 0


def test_dates_outside_the_calendar_are_refused(tmp_path, setup):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    r = subprocess.run([sys.executable, str(SCRIPT), "--start", "2026-08-01", "--end", "2026-09-02", "--cache-dir", str(tmp_path / "cache")],
                       capture_output=True, text=True, cwd=tmp_path, env=env)
    assert r.returncode == 2 and "calendar covers" in r.stdout
