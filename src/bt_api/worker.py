"""Run executor for the API: claims QUEUED runs from the registry, runs them, stores a JSON result next to the data.

Strategies known here: ``iron_fly_monthly`` (end-of-day tier only). A run is executed month by month through the same code as
scripts/run_iron_fly.py (bt.iron_fly_batch). The result file holds labels, metrics, month rows, trades and the equity curve; a
run's status in the registry is DONE only when its result file was written.
"""
from __future__ import annotations

import json
import os
import threading
import traceback
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping

from bt.calendar import TradingCalendar
from bt.contracts import DataTier
from bt.costs import DatedCostModel
from bt.iron_fly import IronFlyParams
from bt.iron_fly_batch import excluded_expiries, run_range, summarise
from bt.registry import Registry
from bt.spot import load_spot_csv
from bt.store import Store

STRATEGIES = ("iron_fly_monthly", "iron_condor_monthly")
IRON_FLY_KEYS = {"wing", "days_before", "lots", "stop_pct", "stop_mode", "brokerage", "underlying", "short_offset"}


class ParamError(ValueError):
    pass


def _dec(name: str, v: Any, *, minimum: Decimal | None = None, strictly_above: Decimal | None = None) -> Decimal:
    if isinstance(v, bool) or v is None:
        raise ParamError(f"{name} must be a number")
    try:
        d = Decimal(str(v))
    except InvalidOperation:
        raise ParamError(f"{name} must be a number") from None
    if not d.is_finite():
        raise ParamError(f"{name} must be a finite number")
    if minimum is not None and d < minimum:
        raise ParamError(f"{name} must be at least {minimum}")
    if strictly_above is not None and d <= strictly_above:
        raise ParamError(f"{name} must be above {strictly_above}")
    return d


def _int(name: str, v: Any, minimum: int) -> int:
    d = _dec(name, v)
    if d != d.to_integral_value() or int(d) < minimum:
        raise ParamError(f"{name} must be a whole number of at least {minimum}")
    return int(d)


def validate_params(strategy: str, params: Mapping[str, Any]) -> dict[str, Any]:
    """Checks a run request's params and returns them with defaults filled in. Unknown names are refused, never ignored."""
    if strategy not in STRATEGIES:
        raise ParamError(f"unknown strategy {strategy!r}; known: {list(STRATEGIES)}")
    unknown = sorted(set(params) - IRON_FLY_KEYS)
    if unknown:
        raise ParamError(f"unknown parameter(s) {unknown}; allowed: {sorted(IRON_FLY_KEYS)}")
    for need in ("wing", "days_before"):
        if need not in params:
            raise ParamError(f"{need} is required")
    stop_pct = params.get("stop_pct")
    out = {"wing": _dec("wing", params["wing"], strictly_above=Decimal("0")),
           "days_before": _int("days_before", params["days_before"], 1),
           "lots": _int("lots", params.get("lots", 1), 1),
           "stop_pct": None if stop_pct in (None, "") else _dec("stop_pct", stop_pct, strictly_above=Decimal("0")),
           "stop_mode": params.get("stop_mode", "wing_stays"),
           "brokerage": _dec("brokerage", params.get("brokerage", 20), minimum=Decimal("0")),
           "underlying": str(params.get("underlying", "NIFTY")).upper()}
    offset = params.get("short_offset")
    if strategy == "iron_condor_monthly":
        if offset in (None, ""):
            raise ParamError("short_offset is required for the iron condor (points from the at-the-money strike to the sold strikes)")
        out["short_offset"] = _dec("short_offset", offset, strictly_above=Decimal("0"))
    else:
        if offset not in (None, "") and Decimal(str(offset)) != 0:
            raise ParamError("short_offset applies to iron_condor_monthly only; the Iron Fly sells the at-the-money strikes")
        out["short_offset"] = Decimal(0)
    if out["stop_mode"] not in ("wing_stays", "exit_all"):
        raise ParamError("stop_mode must be wing_stays or exit_all")
    if out["stop_mode"] == "exit_all" and out["stop_pct"] is None:
        raise ParamError("stop_mode exit_all needs a stop_pct")
    if out["underlying"] != "NIFTY":
        raise ParamError("only NIFTY is supported (the spot table is NIFTY only)")
    return out


@dataclass(frozen=True)
class Settings:
    spot_path: Path = Path("reference/spot_NIFTY.csv")
    rates_path: Path = Path("reference/cost_rates.csv")
    problems_path: Path = Path("instrument_problems.csv")
    results_dir: Path = Path("results")
    cost_model_factory: Callable[[Decimal], Any] | None = None     # tests inject a zero-cost model; None = dated rates

    @staticmethod
    def from_env(data_root: Path) -> "Settings":
        g = os.getenv
        return Settings(Path(g("BT_SPOT_PATH", "reference/spot_NIFTY.csv")), Path(g("BT_RATES_PATH", "reference/cost_rates.csv")),
                        Path(g("BT_PROBLEMS_PATH", "instrument_problems.csv")),
                        Path(g("BT_RESULTS_DIR", str(data_root.parent / "results"))))


def result_path(settings: Settings, run_id: int) -> Path:
    return settings.results_dir / f"run_{run_id}.json"


def labels(p: Mapping[str, Any], strategy: str = "iron_fly_monthly") -> list[str]:
    out = ["End-of-day data: daily-bar based. Stops are checked against the day's high; nothing intraday is tested.",
           f"Brokerage {p['brokerage']} per order is an ASSUMPTION. Other charges use the dated rate table.",
           "Volume is not used. No target exit. No adjustments.",
           "A stop order fills at the stop price, or at the open if the day opened beyond it. The order of events inside a day is unknown."]
    if p["stop_pct"] is None:
        out.append("No stop: a defined-risk " + ("Iron Condor" if strategy == "iron_condor_monthly" else "Iron Fly") + " held to the close before expiry.")
    elif p["stop_mode"] == "wing_stays":
        out.append("Stop mode wing_stays: when a sold leg is stopped its wing stays open, so the structure is no longer defined-risk "
                   "and the month can end as a directional bet.")
    else:
        out.append("Stop mode exit_all: when a sold leg is stopped, every other leg is closed at the next day's open.")
    if strategy == "iron_condor_monthly":
        out.append(f"Iron Condor: sold strikes {p['short_offset']} points either side of the at-the-money strike, wings {p['wing']} points beyond them. "
                   "Not hand-checked on a real month yet.")
    out.append("Not validated against StockMock or any outside source.")
    return out


def execute(run: Mapping[str, Any], store: Store, settings: Settings) -> dict[str, Any]:
    """Runs one claimed registry row and returns the result document. Raises on anything wrong: the caller marks the run FAILED."""
    cfg = json.loads(run["config_json"])
    if cfg["data_tier"] != DataTier.A_EOD.value:
        raise ParamError(f"only the end-of-day tier {DataTier.A_EOD.value} is supported, not {cfg['data_tier']}")
    if cfg.get("allow_modeled_prices"):
        raise ParamError("modeled prices are not supported for this strategy")
    p = validate_params(cfg["strategy"], cfg["params"])
    start, end = date.fromisoformat(cfg["start"]), date.fromisoformat(cfg["end"])
    capital = Decimal(cfg["initial_capital"])
    if capital <= 0:
        raise ParamError("initial_capital must be above zero")
    cal = TradingCalendar.from_store(store)
    spots = load_spot_csv(settings.spot_path)
    cost = settings.cost_model_factory(p["brokerage"]) if settings.cost_model_factory else \
        DatedCostModel.from_csv(settings.rates_path, brokerage_per_order=p["brokerage"])
    params = IronFlyParams(p["lots"], p["wing"], p["days_before"], p["stop_pct"], p["stop_mode"], p["short_offset"])
    rows = run_range(store, cal, spots, p["underlying"], f"{start.year}-{start.month:02d}", f"{end.year}-{end.month:02d}", params, cost,
                     capital, excluded_expiries(settings.problems_path), window=(start, end))
    sm = summarise(rows, capital, p["stop_mode"], p["stop_pct"])
    return {"run_id": run["run_id"], "strategy": cfg["strategy"], "data_tier": cfg["data_tier"],
            "data_tier_label": "End-of-day (daily-bar based)", "config": cfg, "params_used": {k: (None if v is None else str(v)) for k, v in p.items()},
            "data_snapshot_id": None, "labels": labels(p, cfg["strategy"]), **sm}


def write_result(settings: Settings, run_id: int, doc: Mapping[str, Any]) -> Path:
    settings.results_dir.mkdir(parents=True, exist_ok=True)
    path = result_path(settings, run_id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    os.replace(tmp, path)                      # atomic: a reader never sees half a file
    return path


def process_one(registry: Registry, store: Store, settings: Settings, worker: str = "worker-1") -> int | None:
    """Claims and runs the oldest QUEUED run. Returns its run_id, or None if nothing was queued."""
    run = registry.claim_next(worker)
    if run is None:
        return None
    rid = int(run["run_id"])
    try:
        snap = store.snapshot()
        registry.set_snapshot(rid, snap.id)
        doc = execute(run, store, settings)
        doc["data_snapshot_id"] = snap.id
        write_result(settings, rid, doc)
        registry.finish(rid, "DONE")
    except Exception as e:                     # any failure is recorded on the run, never swallowed
        registry.finish(rid, "FAILED", error=f"{type(e).__name__}: {e}"[:2000])
        traceback.print_exc()
    return rid


class WorkerThread:
    """Polls the registry in a background thread (used by scripts/run_api.py). One run at a time."""

    def __init__(self, registry: Registry, store: Store, settings: Settings, poll_seconds: float = 2.0):
        self._args = (registry, store, settings)
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, name="bt-worker", daemon=True)

    def start(self) -> "WorkerThread":
        self._t.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                if process_one(*self._args) is None:
                    self._stop.wait(self._poll)
            except Exception:                  # keep polling; the failure is printed
                traceback.print_exc()
                self._stop.wait(self._poll)
