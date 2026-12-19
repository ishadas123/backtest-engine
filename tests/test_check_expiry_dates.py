"""scripts/check_expiry_dates.py: a master expiry that is a holiday, with prices that end on the previous trading day."""
import os
import subprocess
import sys
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from bt.calendar import write_calendar
from bt.store import Store

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_expiry_dates.py"
DAYS = [date(2026, 3, d) for d in (25, 26, 27, 30)]            # 31 Mar is NOT a trading day here (holiday)


def row(i, seg, exp):
    return dict(instrument_id=i, underlying="NIFTY", segment=seg, tradingsymbol=f"N{i}", expiry=exp, strike=D("24500") if seg == "OPT" else None,
                option_type="CE" if seg == "OPT" else None, lot_size=65)


def px(i, d, o):
    o = D(o)
    return dict(instrument_id=i, trade_date=d, open=o, high=o, low=o, close=o, settle=o, volume=65, oi=1, origin="OBSERVED")


def test_a_holiday_expiry_is_reported_with_where_its_prices_end(tmp_path):
    store = Store(tmp_path / "data")
    cal_rows = [dict(trade_date=d, is_trading_day=True, session_start="09:15", session_end="15:30", note="") for d in DAYS]
    cal_rows.append(dict(trade_date=date(2026, 3, 31), is_trading_day=False, session_start="", session_end="", note="holiday"))
    cal_rows.append(dict(trade_date=date(2026, 4, 1), is_trading_day=True, session_start="09:15", session_end="15:30", note=""))
    write_calendar(store, cal_rows)
    store.write_partition("instruments", [row(1, "OPT", date(2026, 3, 31)), row(2, "OPT", date(2026, 3, 31)), row(3, "FUT", date(2026, 3, 30)),
                                          row(4, "OPT", date(2026, 3, 30))], mode="replace")
    rows = [px(1, d, "10") for d in DAYS] + [px(2, d, "0") for d in DAYS[:2]] + [px(3, d, "24500") for d in DAYS] + [px(4, d, "5") for d in DAYS]
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    r = subprocess.run([sys.executable, str(SCRIPT), "--out-dir", str(tmp_path / "out")], capture_output=True, text=True, cwd=tmp_path,
                       env=dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data")))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "2026-03-31 OPT: 2 contracts, 1 with prices; last traded price on 2026-03-30; previous trading day 2026-03-30; last traded = previous" in r.stdout
    assert "2026-03-30" not in r.stdout.replace("last traded price on 2026-03-30", "").replace("previous trading day 2026-03-30", "")   # trading-day expiries are not listed
    assert (tmp_path / "out" / "expiry_date_check.csv").exists()
