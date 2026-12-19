"""scripts/crosscheck_iron_fly.py: the independent re-derivation must agree with the engine on the synthetic month of test_iron_fly,
must agree with the numbers worked out by hand below, and must SAY so when the engine's file is wrong or a price is missing.

Hand numbers (2 lots x 75 = 150 units, wing 100, entry Thu 24 Sep, expiry Tue 29 Sep, prices from test_iron_fly):
  stop 30 percent (SC 130.00, SP 117.00): SP stopped Mon 28 Sep at 117.00; gross -4,500.00 (worked in test_iron_fly)
  stop 5 percent, exit_all: SC stop 105.00 and SP stop 94.50 are both reached on the entry day (highs 110 and 95);
     the other legs close at the Fri 25 Sep open: LC 38.00, LP 31.00.
     SC (100-105) x 150 = -750 ; SP (90-94.50) x 150 = -675 ; LC (38-40) x 150 = -300 ; LP (31-30) x 150 = +150 ; gross -1,575.00
"""
import csv
import os
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

from test_iron_fly import DAYS, EXP, build, px

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "scripts" / "run_iron_fly.py"
CHECK = ROOT / "scripts" / "crosscheck_iron_fly.py"


def prepare(tmp_path):
    build(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24510.00,test\n", encoding="utf-8")


def engine(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    r = subprocess.run([sys.executable, str(RUN), "--first-month", "2026-09", "--last-month", "2026-09", "--lots", "2", "--wing", "100",
                        "--days-before", "3", "--spot", str(tmp_path / "spot.csv"), "--rates", str(ROOT / "reference" / "cost_rates.csv"), *extra],
                       capture_output=True, text=True, cwd=tmp_path, env=env)
    assert r.returncode == 0, r.stdout + r.stderr


def check(tmp_path, *extra):
    env = dict(os.environ, BT_DATA_ROOT=str(tmp_path / "data"))
    return subprocess.run([sys.executable, str(CHECK), "--first-month", "2026-09", "--last-month", "2026-09", "--lots", "2", "--wing", "100",
                           "--days-before", "3", "--spot", str(tmp_path / "spot.csv"), "--rates", str(ROOT / "reference" / "cost_rates.csv"), *extra],
                          capture_output=True, text=True, cwd=tmp_path, env=env)


def mine(tmp_path):
    with open(tmp_path / "runs" / "crosscheck_iron_fly.csv", newline="", encoding="utf-8") as f:
        return next(csv.DictReader(f))


def test_wing_stays_with_a_30_percent_stop_matches_the_engine_and_the_hand_number(tmp_path):
    prepare(tmp_path)
    engine(tmp_path, "--stop-pct", "30")
    r = check(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    row = mine(tmp_path)
    assert row["verdict"] == "MATCH" and row["my_status"] == "TRADED" and row["my_expiry"] == "2026-09-29"
    assert D(row["my_net"]) + D(row["my_costs"]) == D("-4500.00")             # gross by hand, costs added back
    assert D(row["my_net"]) == D(row["engine_net"]) and D(row["my_costs"]) == D(row["engine_costs"])
    assert "MATCH 1" in r.stdout and "imports nothing from the engine" in r.stdout


def test_exit_all_with_stops_hit_on_the_entry_day_matches_the_hand_number(tmp_path):
    prepare(tmp_path)
    engine(tmp_path, "--stop-pct", "5", "--stop-mode", "exit_all")
    r = check(tmp_path, "--stop-pct", "5", "--stop-mode", "exit_all")
    assert r.returncode == 0, r.stdout + r.stderr
    row = mine(tmp_path)
    assert row["verdict"] == "MATCH"
    assert D(row["my_net"]) + D(row["my_costs"]) == D("-1575.00")
    assert D(row["my_net"]) == D(row["engine_net"])


def test_no_stop_matches(tmp_path):
    prepare(tmp_path)
    engine(tmp_path)
    r = check(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    row = mine(tmp_path)
    # exits at the 29 Sep open: SC 80, SP 0.05, LC 25, LP 22 ; entries SC 100, SP 90, LC 40, LP 30
    # (100-80) x150 = 3000 ; (90-0.05) x150 = 13492.50 ; (25-40) x150 = -2250 ; (22-30) x150 = -1200 ; gross 13,042.50
    assert row["verdict"] == "MATCH" and D(row["my_net"]) + D(row["my_costs"]) == D("13042.50")


def test_it_says_DIFFERENT_when_the_engine_file_is_wrong(tmp_path):
    prepare(tmp_path)
    engine(tmp_path, "--stop-pct", "30")
    p = tmp_path / "runs" / "iron_fly_months.csv"
    rows = list(csv.DictReader(open(p, newline="", encoding="utf-8")))
    rows[0]["net_pnl"] = str(D(rows[0]["net_pnl"]) + D("0.01"))             # one paisa off is enough
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    r = check(tmp_path, "--stop-pct", "30")
    assert r.returncode == 1 and mine(tmp_path)["verdict"] == "DIFFERENT" and "DIFFERENT" in r.stdout


def test_a_missing_exit_price_is_NOT_COMPARABLE_not_a_guess(tmp_path):
    prepare(tmp_path)
    store, _ = build(tmp_path)
    rows = [r for r in store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist() if not (r["instrument_id"] == 3 and r["trade_date"] == EXP)]
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    engine(tmp_path)
    r = check(tmp_path)
    row = mine(tmp_path)
    assert row["verdict"] == "NOT_COMPARABLE" and "LC has no traded open price" in row["my_reason"] and r.returncode == 1


def test_a_changed_price_changes_my_number_by_the_hand_amount(tmp_path):
    prepare(tmp_path)
    store, _ = build(tmp_path)
    rows = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    for x in rows:
        if x["instrument_id"] == 4 and x["trade_date"] == EXP:               # LP exit open 22.00 -> 20.00: loses 2 x 150 = 300.00 more
            x.update(open=D("20.00"), high=D("22.00"), low=D("20.00"), close=D("20.00"), settle=D("20.00"))
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)
    engine(tmp_path, "--stop-pct", "30")
    r = check(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    assert D(mine(tmp_path)["my_net"]) + D(mine(tmp_path)["my_costs"]) == D("-4800.00")


# ---- rules that a plausible slip would change (each pinned by a hand number) --------------------------------------------------------
def edit_prices(tmp_path, instrument_id, day, **cols):
    store, _ = build(tmp_path)
    rows = store.read("eod_prices", underlying="NIFTY", year=2026).to_pylist()
    for x in rows:
        if x["instrument_id"] == instrument_id and x["trade_date"] == day:
            x.update({k: D(v) for k, v in cols.items()})
    store.write_partition("eod_prices", rows, mode="replace", underlying="NIFTY", year=2026)


def test_a_high_exactly_at_the_stop_triggers_it(tmp_path):
    prepare(tmp_path)
    edit_prices(tmp_path, 2, DAYS[5], high="117.00")                       # SP stop is 117.00; high 117.00 reaches it
    engine(tmp_path, "--stop-pct", "30")
    r = check(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    assert D(mine(tmp_path)["my_net"]) + D(mine(tmp_path)["my_costs"]) == D("-4500.00")        # SP bought back at 117.00, as in the base month


def test_a_gap_above_the_stop_fills_at_the_open(tmp_path):
    prepare(tmp_path)
    edit_prices(tmp_path, 2, DAYS[5], open="125.00", high="130.00", low="120.00", close="125.00")   # opens above the 117.00 stop
    engine(tmp_path, "--stop-pct", "30")
    r = check(tmp_path, "--stop-pct", "30")
    assert r.returncode == 0, r.stdout + r.stderr
    # SP bought back at the 125.00 open instead of 117.00: (90-125) x 150 = -5,250 instead of -4,050, so gross -4,500 - 1,200
    assert D(mine(tmp_path)["my_net"]) + D(mine(tmp_path)["my_costs"]) == D("-5700.00")


def test_exit_all_closes_the_other_sold_leg_at_the_open_not_at_its_own_stop(tmp_path):
    prepare(tmp_path)
    engine(tmp_path, "--stop-pct", "10", "--stop-mode", "exit_all")
    r = check(tmp_path, "--stop-pct", "10", "--stop-mode", "exit_all")
    assert r.returncode == 0, r.stdout + r.stderr
    # SC stop 110.00 reached on the entry day (high 110): (100-110) x 150 = -1,500. Others close at the Fri 25 Sep open:
    # SP 92.00 (its own stop 99.00 is NOT used: high 100 that day): (90-92) x 150 = -300 ; LC 38: -300 ; LP 31: +150 ; gross -1,950.00
    assert D(mine(tmp_path)["my_net"]) + D(mine(tmp_path)["my_costs"]) == D("-1950.00")


def test_a_tie_between_two_strikes_goes_to_the_lower_one(tmp_path):
    prepare(tmp_path)
    (tmp_path / "spot.csv").write_text("date,close,source\n2026-09-23,24475.00,test\n", encoding="utf-8")       # halfway between 24450 and 24500
    engine(tmp_path)
    r = check(tmp_path)
    row = mine(tmp_path)
    # lower strike 24450 is chosen, so the put wing would be 24350, which is not listed: the month is skipped, in the engine too.
    # (the higher strike 24500 would have traded)
    assert row["my_status"] == "SKIPPED" and "24350" in row["my_reason"] and row["engine_status"] == "SKIPPED" and row["verdict"] == "MATCH"
