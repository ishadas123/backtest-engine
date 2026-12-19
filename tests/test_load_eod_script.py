"""End-to-end run of scripts/load_eod_prices.py on synthetic cached files (no network)."""
import os
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

import pytest

from bt.calendar import write_calendar
from bt.store import Store
from test_eod_loader import CE, D1, D2, master, udiff_p

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "load_eod_prices.py"


def make_zip(path: Path, text: str):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("f.csv", text)


def cache_file(tmp_path, d):
    return tmp_path / "cache" / f"BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"


def run(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(SCRIPT), "--start", "2026-09-01", "--end", "2026-09-02",
                           "--cache-dir", str(tmp_path / "cache"), *extra], capture_output=True, text=True, cwd=tmp_path, env=env)


@pytest.fixture
def setup(tmp_path):
    store = Store(tmp_path / "data")
    write_calendar(store, [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in (D1, D2)])
    inst = master()
    store.write_partition("instruments", inst, mode="replace")
    store.write_partition("instrument_seen", [dict(instrument_id=i["instrument_id"], first_seen=D1, last_seen=D2) for i in inst], mode="replace")
    (tmp_path / "cache").mkdir()
    dead = ("IDO", "NIFTY", "2026-09-29", "24650.00", "PE", 75, "0", "0", "0", "0", "72.5", 0, 0)
    for d in (D1, D2):
        make_zip(cache_file(tmp_path, d), udiff_p(d.isoformat(), [CE, dead]))
    return store


def test_script_loads_and_is_repeatable(tmp_path, setup):
    r = run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "days parsed: 2" in r.stdout and "rows in this run: 2" in r.stdout and "no-trade contracts not stored: 2" in r.stdout
    t = Store(tmp_path / "data").read("eod_prices")
    assert t.num_rows == 2 and set(t.column("volume").to_pylist()) == {7500}
    r2 = run(tmp_path)
    assert r2.returncode == 0 and Store(tmp_path / "data").read("eod_prices").num_rows == 2


def test_a_missing_day_is_reported_not_invented(tmp_path, setup):
    cache_file(tmp_path, D2).unlink()
    r = run(tmp_path)
    assert r.returncode == 0 and "days with no cached file: 1" in r.stdout and "2026-09-02" in r.stdout
    assert Store(tmp_path / "data").read("eod_prices").num_rows == 1


def test_a_wrong_file_stops_the_run_and_writes_nothing(tmp_path, setup):
    make_zip(cache_file(tmp_path, D2), udiff_p("2026-09-01", [CE]))
    r = run(tmp_path)
    assert r.returncode == 1 and "wrong file" in r.stdout and "Nothing was written" in r.stdout
    assert Store(tmp_path / "data").read("eod_prices").num_rows == 0


def test_rejected_rows_are_listed_and_not_stored(tmp_path, setup):
    bad = ("IDO", "NIFTY", "2026-09-29", "24650.00", "PE", 75, "100", "90", "95", "92", "92", 10, 75)
    make_zip(cache_file(tmp_path, D1), udiff_p("2026-09-01", [CE, bad]))
    r = run(tmp_path)
    assert r.returncode == 0 and "rejected rows: 1" in r.stdout
    assert "inconsistent" in (tmp_path / "eod_rejects.csv").read_text()
    assert Store(tmp_path / "data").read("eod_prices").num_rows == 2


def test_a_changed_price_for_a_stored_day_is_refused(tmp_path, setup):
    assert run(tmp_path).returncode == 0
    changed = ("IDO", "NIFTY", "2026-09-29", "24650.00", "CE", 75, "101.00", "112.50", "95.00", "110.00", "109.50", 5000, 7500)
    make_zip(cache_file(tmp_path, D1), udiff_p("2026-09-01", [changed]))
    r = run(tmp_path)
    assert r.returncode == 1 and "Refused" in r.stdout


def test_dates_outside_the_calendar_are_refused(tmp_path, setup):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    r = subprocess.run([sys.executable, str(SCRIPT), "--start", "2026-08-01", "--end", "2026-09-02", "--cache-dir", str(tmp_path / "cache")],
                       capture_output=True, text=True, cwd=tmp_path, env=env)
    assert r.returncode == 2 and "calendar covers" in r.stdout
