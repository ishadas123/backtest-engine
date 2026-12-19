import subprocess
import sys
import zipfile
from pathlib import Path

from test_instruments import UDIFF_HEAD

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_actual_expiry.py"


def row(day, sched, actual, sym="NIFTY"):
    return f"{day},{day},FO,NSE,IDO,1,,{sym},,{sched},{actual},24650.00,CE,X,100,110,95,105,105,100,0,104,5000,0,7500,0,0,F1,75,,,,,"


def test_reports_only_rows_whose_actual_expiry_differs(tmp_path):
    c = tmp_path / "cache"
    c.mkdir()
    text = "\n".join([UDIFF_HEAD, row("2026-03-20", "2026-03-31", "2026-03-30"), row("2026-03-20", "2026-03-24", "2026-03-24"),
                      row("2026-03-20", "2026-03-31", "2026-03-30", sym="BANKNIFTY")]) + "\n"
    with zipfile.ZipFile(c / "BhavCopy_NSE_FO_0_0_0_20260320_F_0000.csv.zip", "w") as z:
        z.writestr("f.csv", text)
    r = subprocess.run([sys.executable, str(SCRIPT), "--cache-dir", str(c)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "scheduled 2026-03-31  actual 2026-03-30  rows 1" in r.stdout and "2026-03-24" not in r.stdout and "files read: 1" in r.stdout
