"""INDEPENDENT cross-check of the Monthly Iron Fly / Iron Condor results. Read-only. Writes one CSV.

  .\\.venv\\Scripts\\python.exe scripts\\crosscheck_iron_fly.py --first-month 2024-08 --last-month 2026-11 --lots 1 --wing 200 --days-before 7 --stop-pct 30 --stop-mode exit_all

What "independent" means here: this file imports NOTHING from the engine (no bt.* module). It reads the stored Parquet files
with DuckDB, the spot CSV and the cost-rate CSV, and re-derives every month with its own plain-Python code: the monthly expiry,
the trading days, the strike choice, the daily-bar stop logic, the exits, the P&L and the costs. It then compares month by month
with the engine's own output (runs\\iron_fly_months.csv or runs\\iron_condor_months.csv, written by run_iron_fly.py) and says
MATCH or DIFFERENT for every month. Run the engine first with exactly the same options, then this script.

What it can and cannot prove: it catches mistakes in the engine's wiring (order timing, fill prices, stop handling, costs,
lot sizes, expiry choice). It reads the same stored prices, so it cannot catch a wrong price in the data itself, and it
re-implements the same written rules (docs/SPEC_MONTHLY_IRON_FLY.md): a misunderstanding of the rules would be in both. It is
NOT a reconciliation against StockMock or a broker.

A month it cannot price from stored data (a needed fill price missing or zero) is NOT_COMPARABLE, listed with the reason.
"""
import argparse
import csv
import os
import sys
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import duckdb
from dotenv import load_dotenv

D = Decimal
CENT = D("0.01")


class NotComparable(Exception):
    pass


# --------------------------------------------------------------------------------------------------------- reading
def _glob(root: Path, group: str, name: str) -> str:
    return (root / group / name / "**" / "*.parquet").as_posix()      # forward slashes: DuckDB globs them on Windows too


def load_all(root: Path, underlying: str):
    con = duckdb.connect(":memory:")
    try:
        cal = con.sql(f"SELECT trade_date, is_trading_day FROM read_parquet('{_glob(root, 'reference', 'calendar')}')").fetchall()
        ins = con.sql(f"SELECT instrument_id, underlying, segment, expiry, strike, option_type, lot_size "
                      f"FROM read_parquet('{_glob(root, 'reference', 'instruments')}') "
                      f"WHERE underlying = ? AND segment = 'OPT'", params=[underlying]).fetchall()
        ids = [r[0] for r in ins]
        px = con.sql(f"SELECT instrument_id, trade_date, open, high, low, close "
                     f"FROM read_parquet('{_glob(root, 'market', 'eod_prices')}', hive_partitioning=true) "
                     f"WHERE instrument_id IN (SELECT unnest(?))", params=[ids]).fetchall()
    finally:
        con.close()
    tdays = sorted(d for d, ok in cal if ok)
    contracts = {r[0]: dict(expiry=r[3], strike=D(r[4]), typ=r[5], lot=r[6]) for r in ins}
    bars: dict[int, dict[date, tuple]] = {}
    for iid, d, o, h, l, c in px:
        bars.setdefault(iid, {})[d] = (D(o), D(h), D(l), D(c))
    return tdays, contracts, bars


def load_spot(path: str) -> dict[date, Decimal]:
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out[date.fromisoformat(r["date"].strip())] = D(r["close"].strip())
    return out


def load_rates(path: str):
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            to = r["effective_to"].strip()
            rows.append((date.fromisoformat(r["effective_from"].strip()), date.fromisoformat(to) if to else None,
                         r["segment"].strip(), r["component"].strip(), D(r["rate"].strip())))
    return rows


def rate(rates, segment: str, component: str, d: date) -> Decimal:
    hits = [x[4] for x in rates if x[2] == segment and x[3] == component and x[0] <= d and (x[1] is None or d <= x[1])]
    if len(hits) != 1:
        raise NotComparable(f"{len(hits)} rate rows for {segment}/{component} on {d}")
    return hits[0]


def fill_cost(rates, side: str, units: int, price: Decimal, d: date, brokerage: Decimal) -> Decimal:
    turnover = D(units) * price
    pct = lambda seg, comp: turnover * rate(rates, seg, comp, d) / 100          # noqa: E731
    stt = pct("OPT", "STT_SELL") if side == "SELL" else D(0)
    stamp = pct("OPT", "STAMP_BUY") if side == "BUY" else D(0)
    exch, sebi = pct("NSE_OPT", "EXCH_TXN"), pct("OPT", "SEBI_FEE")
    gst = (brokerage + sebi + exch) * rate(rates, "OPT", "GST", d) / 100
    return (stt + stamp + exch + sebi + brokerage + gst).quantize(CENT, rounding=ROUND_HALF_UP)


# ------------------------------------------------------------------------------------------------ expiry of a month
def live_expiries(tdays, contracts, bars) -> set[date]:
    """An expiry is live when some contract of it has a traded price (open above zero) on or after
    min(the trading day before the expiry, the last day with any traded option price in the data)."""
    last_traded: dict[date, date] = {}
    data_end = None
    for iid, byday in bars.items():
        e = contracts[iid]["expiry"]
        for d, b in byday.items():
            if b[0] > 0:
                if data_end is None or d > data_end:
                    data_end = d
                if d > last_traded.get(e, date.min):
                    last_traded[e] = d
    live = set()
    for e in {c["expiry"] for c in contracts.values()}:
        before = [d for d in tdays if d < e]
        need = min(before[-1], data_end) if before and data_end else data_end
        if data_end is not None and e in last_traded and last_traded[e] >= need:
            live.add(e)
    return live


# ------------------------------------------------------------------------------------------------------- one month
def one_month(exp: date, tdays, contracts, bars, spots, a, rates):
    """(status, reason, net, costs, fills). status TRADED / SKIPPED / NOT_COMPARABLE."""
    if exp not in tdays:
        return "SKIPPED", f"expiry {exp} is not a trading day", None, None, []
    i = tdays.index(exp)
    if i - a.days_before - 1 < 0:
        return "SKIPPED", "calendar too short", None, None, []
    entry, decision, exit_dec = tdays[i - a.days_before], tdays[i - a.days_before - 1], tdays[i - 1]
    if decision not in spots:
        return "SKIPPED", f"no spot for {decision}", None, None, []
    spot = spots[decision]
    chain = {}                                         # (strike, type) -> instrument id, listed AND with a stored row on the decision day
    listed = set()
    for iid, c in contracts.items():
        if c["expiry"] != exp:
            continue
        listed.add(c["strike"])
        if decision in bars.get(iid, {}):
            chain[(c["strike"], c["typ"])] = iid
    both = {k for (k, t) in chain if (k, "CE") in chain and (k, "PE") in chain}
    if not both:
        return "SKIPPED", "no strike with both call and put priced", None, None, []
    near = lambda ks: min(ks, key=lambda k: (abs(k - spot), k))          # noqa: E731  tie -> lower strike
    atm = near(both)
    if near(listed) != atm:
        return "SKIPPED", "nearest strike has no price for both", None, None, []
    off, wing = a.short_offset, a.wing
    want = {"SC": (atm + off, "CE", "SELL"), "SP": (atm - off, "PE", "SELL"),
            "LC": (atm + off + wing, "CE", "BUY"), "LP": (atm - off - wing, "PE", "BUY")}
    leg = {}
    for role, (k, t, side) in want.items():
        if (k, t) not in chain:
            return "SKIPPED", f"{role} strike {k} {t} not listed or not priced on the decision day", None, None, []
        leg[role] = chain[(k, t)]
    lots_units = {contracts[x]["lot"] for x in leg.values()}
    if len(lots_units) != 1:
        return "SKIPPED", "legs have different lot sizes", None, None, []
    units = a.lots * lots_units.pop()

    def bar(role, d):
        return bars[leg[role]].get(d)

    fills = []                                         # (date, role, side, price)

    def need_open(role, d, what):
        b = bar(role, d)
        if b is None or b[0] <= 0:
            raise NotComparable(f"{role} has no traded open price on {d} ({what})")
        return b[0]

    try:
        entry_px = {r: need_open(r, entry, "entry") for r in want}
        for r, (_, _, side) in want.items():
            fills.append((entry, r, side, entry_px[r]))
        open_legs = set(want)
        stop = {}
        if a.stop_pct is not None:
            for r in ("SC", "SP"):
                stop[r] = (entry_px[r] * (1 + a.stop_pct / 100)).quantize(CENT, rounding=ROUND_HALF_UP)
        first_stop_day = None
        d_all = [d for d in tdays if entry <= d <= exit_dec]
        for d in d_all:
            if a.stop_pct is None:
                break
            if a.stop_mode == "exit_all" and first_stop_day is not None and d > first_stop_day:
                break                                      # no stop is active after the first stop: the others close at next open
            for r in ("SC", "SP"):
                if r in open_legs:
                    b = bar(r, d)
                    if b is not None and b[1] >= stop[r]:
                        px = max(b[0], stop[r])
                        fills.append((d, r, "BUY", px))
                        open_legs.discard(r)
                        if first_stop_day is None:
                            first_stop_day = d
        # exits
        if a.stop_mode == "exit_all" and a.stop_pct is not None and first_stop_day is not None:
            nxt = [d for d in tdays if d > first_stop_day][0]
            close_day = nxt if first_stop_day < exit_dec else exp
        else:
            close_day = exp
        for r in sorted(open_legs):
            side = "SELL" if want[r][2] == "BUY" else "BUY"
            fills.append((close_day, r, side, need_open(r, close_day, "exit")))
    except NotComparable as e:
        return "NOT_COMPARABLE", str(e), None, None, []
    # P&L from the fills
    gross = D(0)
    costs = D(0)
    for d, r, side, px in fills:
        gross += D(units) * px * (1 if side == "SELL" else -1)
        costs += fill_cost(rates, side, units, px, d, a.brokerage)
    return "TRADED", "", gross - costs, costs, fills


# -------------------------------------------------------------------------------------------------------- driver
def months(first: str, last: str):
    y, m = map(int, first.split("-"))
    y2, m2 = map(int, last.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def read_engine_csv(path: Path) -> dict[str, dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return {r["month"]: r for r in csv.DictReader(f)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--first-month", required=True)
    ap.add_argument("--last-month", required=True)
    ap.add_argument("--underlying", default="NIFTY")
    ap.add_argument("--lots", type=int, default=1)
    ap.add_argument("--short-offset", type=D, default=D(0))
    ap.add_argument("--wing", type=D, required=True)
    ap.add_argument("--days-before", type=int, required=True)
    ap.add_argument("--stop-pct", type=D, default=None)
    ap.add_argument("--stop-mode", choices=("wing_stays", "exit_all"), default="wing_stays")
    ap.add_argument("--brokerage", type=D, default=D("20"))
    ap.add_argument("--spot", default="reference/spot_NIFTY.csv")
    ap.add_argument("--rates", default="reference/cost_rates.csv")
    ap.add_argument("--data-root", default=None, help="default: BT_DATA_ROOT from .env, else data")
    ap.add_argument("--engine-csv", default=None, help="default: runs/iron_fly_months.csv, or runs/iron_condor_months.csv when --short-offset is above 0")
    ap.add_argument("--out", default=None, help="default: runs/crosscheck_<fly|condor>.csv")
    load_dotenv()                                      # BT_DATA_ROOT from .env, as the other scripts do
    a = ap.parse_args(argv)
    stem = "iron_condor" if a.short_offset > 0 else "iron_fly"
    engine_path = Path(a.engine_csv or f"runs/{stem}_months.csv")
    out_path = Path(a.out or f"runs/crosscheck_{stem}.csv")
    eng = read_engine_csv(engine_path)
    tdays, contracts, bars = load_all(Path(a.data_root or os.getenv("BT_DATA_ROOT", "data")), a.underlying.upper())
    spots, rates = load_spot(a.spot), load_rates(a.rates)
    live = live_expiries(tdays, contracts, bars)
    all_exp = {c["expiry"] for c in contracts.values()}
    rows, ok = [], 0
    for y, m in months(a.first_month, a.last_month):
        label = f"{y}-{m:02d}"
        inside = sorted(e for e in live if (e.year, e.month) == (y, m))
        e = eng.get(label)
        if not inside:
            mine = ("SKIPPED", "no live expiry in this month" if any((x.year, x.month) == (y, m) for x in all_exp) else "no expiry listed",
                    None, None, None)
        else:
            exp = inside[-1]
            st, why, net, cost, _ = one_month(exp, tdays, contracts, bars, spots, a, rates)
            mine = (st, why, net, cost, exp)
        if e is None:
            verdict = "DIFFERENT (engine has no row for this month)"
        elif mine[0] == "NOT_COMPARABLE":
            verdict = "NOT_COMPARABLE"
        elif mine[0] != e["status"]:
            verdict = f"DIFFERENT status (mine {mine[0]}, engine {e['status']})"
        elif mine[0] == "TRADED":
            same = (str(mine[4]) == e["expiry"] and mine[2] == D(e["net_pnl"]) and mine[3] == D(e["costs"]))
            verdict = "MATCH" if same else "DIFFERENT"
        else:
            verdict = "MATCH"
        ok += verdict == "MATCH"
        rows.append([label, mine[4] or "", mine[0], mine[1], mine[2] if mine[2] is not None else "", mine[3] if mine[3] is not None else "",
                     e["expiry"] if e else "", e["status"] if e else "", e["net_pnl"] if e else "", e["costs"] if e else "", verdict])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["month", "my_expiry", "my_status", "my_reason", "my_net", "my_costs", "engine_expiry", "engine_status", "engine_net",
                    "engine_costs", "verdict"])
        w.writerows(rows)
    print(f"Independent cross-check of {engine_path} (this script imports nothing from the engine)")
    print(f"{'month':8} {'my net':>12} {'engine net':>12} {'my costs':>10} {'engine costs':>12}  verdict")
    for r in rows:
        print(f"{r[0]:8} {str(r[4]):>12} {str(r[8]):>12} {str(r[5]):>10} {str(r[9]):>12}  {r[10]}" + (f"   [{r[3]}]" if r[3] else ""))
    mt = sum(D(str(r[4])) for r in rows if r[2] == "TRADED")
    et = sum(D(r[8]) for r in rows if r[7] == "TRADED" and r[8] != "")
    print(f"months {len(rows)}: MATCH {ok}; others {len(rows) - ok}.  Total net: mine {mt}, engine {et}")
    print(f"Wrote {out_path}")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
