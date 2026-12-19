"""Month-by-month Iron Fly runs over a range of months, plus the summary of such a run.

Shared by scripts/run_iron_fly.py (prints and writes CSV) and the API worker (stores a JSON result). One code path, so the
numbers on screen and in the CSV files are the same numbers.

Every month ends as TRADED, SKIPPED (could not be priced at selection) or FAILED (ran but not cleanly). Only TRADED months
count in the statistics; the others are listed with their reasons.

Equity curve: starting capital, then one point per traded month at its expiry date (capital + running net PnL). Max drawdown
is measured on this curve, so it includes a loss in the first month, and it is a MONTH-END drawdown: the fall inside a month
is not seen.
"""
from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Iterator, Sequence

from bt.analytics import OptionLeg, equity_stats, structure_risk, trade_stats
from bt.calendar import TradingCalendar
from bt.calendar import CalendarError
from bt.chain import IronFlySelection, monthly_expiry_checked
from bt.futures_trend import previous_trading_day
from bt.contracts import OptionType, Side
from bt.iron_fly import IronFlyParams, MonthResult, plan_month, run_month
from bt.store import Store

ZERO = Decimal("0")


def months(first: str, last: str) -> Iterator[tuple[int, int]]:
    y, m = (int(x) for x in first.split("-"))
    y2, m2 = (int(x) for x in last.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def excluded_expiries(path: str | Path) -> list[date]:
    """Expiry dates of contracts left out of the master (instrument_problems.csv written by build_instruments.py)."""
    p = Path(path)
    if not p.exists():
        return []
    out = []
    with open(p, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            m = re.search(r"date\((\d+), (\d+), (\d+)\)", row.get("key", ""))
            if m:
                out.append(date(int(m[1]), int(m[2]), int(m[3])))
    return out


def live_option_expiries(store: Store, cal: TradingCalendar, underlying: str) -> tuple[set[date], dict[date, date | None]]:
    """(live expiries, last traded date of each stale expiry). An expiry is STALE when none of its contracts has a traded price (open above
    zero) on or after the day before the expiry, unless the stored data itself ends before then. Such listings were replaced by the
    exchange (for example NIFTY 31 Mar 2026, a holiday: its contracts stop on 26 Dec 2025 and the month really expired on 30 Mar) and cannot
    be the month's monthly expiry."""
    rows = [r for r in store.read("instruments", columns=["instrument_id", "underlying", "segment", "expiry"]).to_pylist()
            if r["underlying"] == underlying.upper() and r["segment"] == "OPT" and r["expiry"] is not None]
    exp_of = {r["instrument_id"]: r["expiry"] for r in rows}
    last_by_exp: dict[date, date] = {}
    data_end: date | None = None
    for r in store.read("eod_prices", columns=["instrument_id", "trade_date", "open"]).to_pylist():
        e = exp_of.get(r["instrument_id"])
        if e is None or not r["open"] > 0:
            continue
        if data_end is None or r["trade_date"] > data_end:
            data_end = r["trade_date"]
        if r["trade_date"] > last_by_exp.get(e, date.min):
            last_by_exp[e] = r["trade_date"]
    live: set[date] = set()
    stale: dict[date, date | None] = {}
    for e in {r["expiry"] for r in rows}:
        if data_end is None:
            stale[e] = None
            continue
        try:
            need = min(previous_trading_day(cal, e), data_end)
        except CalendarError:
            need = data_end
        last = last_by_exp.get(e)
        if last is not None and last >= need:
            live.add(e)
        else:
            stale[e] = last
    return live, stale


@dataclass(frozen=True)
class MonthRow:
    label: str                       # YYYY-MM
    result: MonthResult | None       # None when the month's expiry could not be determined
    status: str
    reason: str


def run_range(store: Store, cal: TradingCalendar, spots, underlying: str, first_month: str, last_month: str,
              params: IronFlyParams, cost_model, capital: Decimal, left_out: Sequence[date] = (),
              window: tuple[date, date] | None = None) -> list[MonthRow]:
    """``window`` (start, end): a month whose expiry lies outside it is left out of the run altogether (not listed)."""
    expiries, stale = live_option_expiries(store, cal, underlying)
    rows: list[MonthRow] = []
    for y, m in months(first_month, last_month):
        label = f"{y}-{m:02d}"
        stale_here = sorted(e for e in stale if (e.year, e.month) == (y, m))
        if stale_here and not any((e.year, e.month) == (y, m) for e in expiries):
            rows.append(MonthRow(label, None, "SKIPPED", f"every expiry listed for this month ({', '.join(map(str, stale_here))}) stopped trading "
                                                          "before its expiry date, so none can be the monthly expiry"))
            continue
        exp, why = monthly_expiry_checked(expiries, list(left_out), y, m)
        if exp is None:
            rows.append(MonthRow(label, None, "SKIPPED", why))
            continue
        if window is not None and not (window[0] <= exp <= window[1]):
            continue
        res = run_month(store, cal, plan_month(store, cal, spots, underlying, exp, params), params, cost_model, capital)
        rows.append(MonthRow(label, res, res.status, res.reason))
    return rows


# ------------------------------------------------------------------------------------------------ pure helpers (hand-tested)
def longest_streaks(values: Sequence[Decimal]) -> tuple[int, int]:
    """(longest run of months above zero, longest run of months below zero). A month at exactly zero ends both runs."""
    win = loss = best_w = best_l = 0
    for v in values:
        win = win + 1 if v > 0 else 0
        loss = loss + 1 if v < 0 else 0
        best_w, best_l = max(best_w, win), max(best_l, loss)
    return best_w, best_l


def drawdown_series(equity: Sequence[Decimal]) -> list[tuple[Decimal, Decimal | None]]:
    """Per point: (money below the running peak, that as percent of the peak or None if the peak is not above zero)."""
    out, peak = [], None
    for e in equity:
        peak = e if peak is None or e > peak else peak
        dd = peak - e
        out.append((dd, (dd * 100 / peak).quantize(Decimal("0.01")) if peak > 0 else None))
    return out


def yearly(rows: Sequence[tuple[date, Decimal, Decimal]]) -> list[dict]:
    """rows = (expiry, net pnl, costs) of traded months -> one dict per calendar year of expiry, in year order."""
    by: dict[int, list[tuple[Decimal, Decimal]]] = {}
    for exp, net, cost in rows:
        by.setdefault(exp.year, []).append((net, cost))
    return [{"year": y, "months": len(v), "profitable": sum(1 for n, _ in v if n > 0), "net_pnl": str(sum((n for n, _ in v), ZERO)),
             "costs": str(sum((c for _, c in v), ZERO)), "best": str(max(n for n, _ in v)), "worst": str(min(n for n, _ in v))}
            for y, v in sorted(by.items())]


def structure_at_entry(sel: IronFlySelection, entry_prices: dict[int, Decimal], lots: int) -> dict:
    """Payoff at expiry of the four legs as ENTERED (actual fill prices, before costs). It describes the structure at entry only:
    a stop or an early exit changes what the month actually earns."""
    legs = [OptionLeg(OptionType(c.option_type), c.strike, side, lots, c.lot_size, entry_prices[c.instrument_id])
            for c, side in ((sel.sell_call, Side.SELL), (sel.sell_put, Side.SELL), (sel.buy_call, Side.BUY), (sel.buy_put, Side.BUY))]
    r = structure_risk(legs)
    loss_possible = r.max_loss is not None and r.max_loss < 0
    return {"net_premium": _s(r.net_premium), "max_profit": _s(r.max_profit), "max_loss": _s(r.max_loss) if loss_possible else None,
            "loss_possible": loss_possible, "breakevens": [str(b) for b in r.breakevens],
            "reward_risk": _s(r.reward_risk) if loss_possible else None}


def _outcome(stops: int, stop_mode: str | None, stop_pct) -> str:
    if stop_pct is None:
        return "held to the close before expiry (no stop)"
    if stops == 0:
        return "no stop hit; held to the close before expiry"
    return "stop hit; every other leg closed at the next open" if stop_mode == "exit_all" else "stop hit; the wing of a stopped leg stayed open"


def _s(x) -> str | None:
    return None if x is None else str(x)


def summarise(rows: Sequence[MonthRow], capital: Decimal, stop_mode: str | None = None, stop_pct: Decimal | None = None) -> dict:
    """Plain-data summary (decimals as strings) of a run: counts, metrics, month rows with their detail, trades, equity curve
    with drawdown, and a yearly table."""
    traded = [r.result for r in rows if r.status == "TRADED" and r.result is not None]
    counts = {s: sum(1 for r in rows if r.status == s) for s in ("TRADED", "SKIPPED", "FAILED")}
    month_rows = []
    for r in rows:
        p = r.result.plan if r.result else None
        row = {"month": r.label, "expiry": r.result.expiry.isoformat() if r.result else None, "status": r.status, "reason": r.reason,
               "spot_at_decision": _s(p.spot) if p else None, "atm": _s(p.selection.atm) if p and p.selection else None,
               "net_pnl": None, "costs": None, "gross_pnl": None, "decision_day": None, "entry_day": None, "exit_day": None,
               "stops_hit": None, "stopped_legs": [], "outcome": None, "structure": None}
        if r.result and r.status == "TRADED":
            res, sel = r.result, r.result.plan.selection
            roles = {sel.sell_call.instrument_id: "SELL call", sel.sell_put.instrument_id: "SELL put",
                     sel.buy_call.instrument_id: "BUY call wing", sel.buy_put.instrument_id: "BUY put wing"}
            stopped = [roles[o.order.instrument_id] for o in res.orders
                       if o.order.order_type.value == "STOP" and o.fill_price is not None and o.order.instrument_id in roles]
            entry_prices = {t.instrument_id: t.entry_price for t in res.trades}
            row.update({"net_pnl": _s(res.net_pnl), "costs": _s(res.costs), "gross_pnl": _s(sum((t.gross_pnl for t in res.trades), ZERO)),
                        "decision_day": res.plan.decision_day.isoformat(), "entry_day": res.plan.entry_day.isoformat(),
                        "exit_day": max(t.exit_ts for t in res.trades).date().isoformat(),
                        "stops_hit": len(stopped), "stopped_legs": stopped, "outcome": _outcome(len(stopped), stop_mode, stop_pct),
                        "structure": structure_at_entry(sel, entry_prices, res.trades[0].lots)})
        month_rows.append(row)
    trade_rows = []
    for res in traded:
        s = res.plan.selection
        legs = {s.sell_call.instrument_id: ("SELL call", s.sell_call), s.sell_put.instrument_id: ("SELL put", s.sell_put),
                s.buy_call.instrument_id: ("BUY call wing", s.buy_call), s.buy_put.instrument_id: ("BUY put wing", s.buy_put)}
        for t in res.trades:
            role, c = legs.get(t.instrument_id, (str(t.instrument_id), None))
            trade_rows.append({
                "expiry": res.expiry.isoformat(), "leg": role, "strike": _s(c.strike) if c else None,
                "option_type": c.option_type if c else None, "instrument_id": t.instrument_id, "direction": t.direction,
                "entry_ts": t.entry_ts.isoformat(), "exit_ts": t.exit_ts.isoformat(), "lots": t.lots,
                "entry_price": _s(t.entry_price), "exit_price": _s(t.exit_price),
                "gross_pnl": _s(t.gross_pnl), "costs": _s(t.costs), "net_pnl": _s(t.net_pnl)})
    metrics: dict = {"months_traded": counts["TRADED"], "months_skipped": counts["SKIPPED"], "months_failed": counts["FAILED"]}
    equity: list[dict] = [{"ts": None, "equity": _s(capital), "drawdown": "0", "drawdown_pct": None}]
    years: list[dict] = []
    if traded:
        month_pnl = [(r.expiry, r.net_pnl) for r in traded]
        first = traded[0].plan.decision_day
        start_ts = datetime.combine(first, datetime.min.time())
        curve = [(start_ts, capital)]
        cum = capital
        for exp, pnl in month_pnl:
            cum += pnl
            curve.append((datetime.combine(exp, datetime.min.time()), cum))
        es = equity_stats(curve)
        ts = trade_stats([t for r in traded for t in r.trades])
        pnls = [p for _, p in month_pnl]
        wins = [p for p in pnls if p > 0]
        losses = [p for p in pnls if p < 0]
        sw, sl = longest_streaks(pnls)
        gross = sum((t.gross_pnl for r in traded for t in r.trades), ZERO)
        avg_win = (sum(wins, ZERO) / len(wins)).quantize(Decimal("0.01")) if wins else None
        avg_loss = (sum(losses, ZERO) / len(losses)).quantize(Decimal("0.01")) if losses else None
        stopped_months = sum(1 for m in month_rows if m["stops_hit"])
        metrics.update({
            "net_pnl": _s(ts.net_pnl), "gross_pnl": _s(gross), "total_costs": _s(ts.total_costs),
            "months_profitable": len(wins), "months_losing": len(losses), "month_win_rate_pct": _s((Decimal(len(wins)) * 100 / len(pnls)).quantize(Decimal("0.01"))),
            "best_month": _s(max(pnls)), "worst_month": _s(min(pnls)),
            "avg_month": _s((sum(pnls, ZERO) / len(pnls)).quantize(Decimal("0.01"))),
            "avg_win_month": _s(avg_win), "avg_loss_month": _s(avg_loss),
            "win_loss_ratio": _s((avg_win / -avg_loss).quantize(Decimal("0.01"))) if avg_win is not None and avg_loss else None,
            "month_profit_factor": _s((sum(wins, ZERO) / -sum(losses, ZERO)).quantize(Decimal("0.01"))) if losses else None,
            "longest_win_streak": sw, "longest_loss_streak": sl,
            "months_with_stop": stopped_months, "stops_hit_total": sum(m["stops_hit"] or 0 for m in month_rows),
            "start_equity": _s(es.start_equity), "end_equity": _s(es.end_equity),
            "total_return_pct": _s(es.total_return_pct), "max_drawdown": _s(es.max_drawdown), "max_drawdown_pct": _s(es.max_drawdown_pct),
            "drawdown_peak_date": es.peak_ts.date().isoformat() if es.peak_ts else None,
            "drawdown_trough_date": es.trough_ts.date().isoformat() if es.trough_ts else None,
            "legs_traded": ts.trades, "leg_wins": ts.wins, "leg_losses": ts.losses})
        dds = drawdown_series([v for _, v in curve])
        equity = [{"ts": t.date().isoformat(), "equity": _s(v), "drawdown": _s(dd), "drawdown_pct": _s(pc)}
                  for (t, v), (dd, pc) in zip(curve, dds)]
        years = yearly([(r.expiry, r.net_pnl, r.costs) for r in traded])
    return {"counts": counts, "metrics": metrics, "months": month_rows, "trades": trade_rows, "equity": equity, "yearly": years}
