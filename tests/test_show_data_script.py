"""scripts/show_data.py: read-only viewer. Uses the same synthetic loaded data as the loader script test."""
import csv
import os
import subprocess
import sys
from pathlib import Path

from test_load_eod_script import run as run_loader, setup  # noqa: F401  (fixture)

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "show_data.py"


def show(tmp_path, *args):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, cwd=tmp_path, env=env)


def test_overview_and_prices_csv(tmp_path, setup):  # noqa: F811
    assert run_loader(tmp_path).returncode == 0
    r = show(tmp_path)
    assert r.returncode == 0 and "eod_prices" in r.stdout and "rows         2" in r.stdout
    out = tmp_path / "p.csv"
    r = show(tmp_path, "--prices", "--date", "2026-09-01", "--csv", str(out))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "1 rows match" in r.stdout
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert len(rows) == 1 and rows[0]["type"] == "CE" and rows[0]["trade_date"] == "2026-09-01"
    assert rows[0]["volume_as_stored"] == "7500" and rows[0]["lot_size"] == "75"


def test_filter_that_matches_nothing_says_so_and_needs_dates(tmp_path, setup):  # noqa: F811
    assert run_loader(tmp_path).returncode == 0
    r = show(tmp_path, "--prices", "--date", "2026-09-01", "--type", "PE")
    assert r.returncode == 0 and "0 rows match" in r.stdout and "Nothing stored" in r.stdout
    assert show(tmp_path, "--prices").returncode == 2
