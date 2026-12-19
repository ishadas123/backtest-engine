"""FastAPI (ADR-0003: thin adapter). Reads the run registry and the stored data summary, queues runs, and serves a finished
run's stored result. Runs are executed by bt_api.worker (a background thread when start_worker=True, as in scripts/run_api.py).
If ui/dist exists it is served at / (the prebuilt React UI).

Local single-user use: no login, bound to 127.0.0.1 by scripts/run_api.py. Add authentication before any wider exposure.
"""
from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Sequence

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator, model_validator

from bt.calendar import CalendarError, TradingCalendar
from bt.contracts import DataTier, RunConfig
from bt.registry import STATUSES, Registry, RegistryError
from bt.store import Store
from bt_api.worker import STRATEGIES, ParamError, Settings, WorkerThread, result_path, validate_params

API_VERSION = "0.3.0"
LOCAL_ORIGINS = [f"http://{h}:{p}" for h in ("localhost", "127.0.0.1") for p in (3000, 5173)]


class RunRequest(BaseModel):
    strategy: str = Field(min_length=1, max_length=100)
    params: dict[str, Any] = Field(default_factory=dict)
    start: date
    end: date
    data_tier: DataTier
    initial_capital: Decimal = Field(default=Decimal("0"), ge=0)
    seed: int = 0
    allow_modeled_prices: bool = False

    @field_validator("strategy")
    @classmethod
    def _strategy_is_a_name(cls, v: str) -> str:
        v = v.strip()
        if not v or not all(c.isalnum() or c in "_-." for c in v):
            raise ValueError("strategy must be a plain name (letters, digits, _ - .)")
        return v

    @model_validator(mode="after")
    def _dates_in_order(self) -> "RunRequest":
        if self.end < self.start:
            raise ValueError("end must not be before start")
        return self


def _public_run(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["config"] = json.loads(out.pop("config_json"))
    return out


def create_app(data_root: str | os.PathLike[str] | None = None, registry_path: str | os.PathLike[str] | None = None,
               known_strategies: Sequence[str] | None = None, settings: Settings | None = None, start_worker: bool = False,
               ui_dist: str | os.PathLike[str] | None = None) -> FastAPI:
    """``known_strategies``: if given, POST /runs refuses any other strategy name (no strategy registry exists yet)."""
    root = Path(data_root or os.getenv("BT_DATA_ROOT", "data"))
    reg_path = Path(registry_path or os.getenv("BT_REGISTRY_PATH") or (root.parent / "registry.sqlite"))
    registry = Registry(reg_path)
    store = Store(root)
    settings = settings or Settings.from_env(root)
    app = FastAPI(title="Backtest engine API", version=API_VERSION)
    app.add_middleware(CORSMiddleware, allow_origins=LOCAL_ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": API_VERSION}

    @app.get("/data/coverage")
    def coverage() -> dict[str, Any]:
        """What the stored data covers. Empty values mean nothing is stored yet; nothing is guessed."""
        try:
            cal = TradingCalendar.from_store(store)
            days = sum(1 for r in store.read("calendar").to_pylist() if r["is_trading_day"])
            calendar = {"first": cal.first.isoformat(), "last": cal.last.isoformat(), "trading_days": days}
        except CalendarError:
            calendar = None
        return {"calendar": calendar,
                "instruments": store.read("instruments", columns=["instrument_id"]).num_rows,
                "candle_rows_1m": store.read("candles_1m", columns=["instrument_id"]).num_rows,
                "eod_rows": store.read("eod_prices", columns=["instrument_id"]).num_rows}

    @app.get("/runs")
    def list_runs(status: str | None = None, limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
        if status is not None and status not in STATUSES:
            raise HTTPException(422, f"status must be one of {list(STATUSES)}")
        return [_public_run(r) for r in registry.list_runs(status, limit)]

    @app.get("/runs/{run_id}")
    def get_run(run_id: int) -> dict[str, Any]:
        try:
            return _public_run(registry.get_run(run_id))
        except RegistryError:
            raise HTTPException(404, f"no run {run_id}") from None

    @app.post("/runs", status_code=201)
    def create_run(req: RunRequest) -> dict[str, Any]:
        if known_strategies is not None and req.strategy not in known_strategies:
            raise HTTPException(422, f"unknown strategy {req.strategy!r}; known: {sorted(known_strategies)}")
        try:
            validate_params(req.strategy, req.params) if req.strategy in STRATEGIES else None
        except ParamError as e:
            raise HTTPException(422, str(e)) from None
        cfg = RunConfig(strategy=req.strategy, params=req.params, start=req.start, end=req.end, data_tier=req.data_tier,
                        seed=req.seed, initial_capital=req.initial_capital, allow_modeled_prices=req.allow_modeled_prices)
        run_id = registry.create_run(cfg)              # params are JSON from the request, so they always serialise
        return {"run_id": run_id, "status": "QUEUED"}

    @app.get("/runs/{run_id}/result")
    def get_result(run_id: int) -> dict[str, Any]:
        try:
            run = registry.get_run(run_id)
        except RegistryError:
            raise HTTPException(404, f"no run {run_id}") from None
        if run["status"] != "DONE":
            raise HTTPException(409, f"run {run_id} is {run['status']}" + (f": {run['error']}" if run.get("error") else ""))
        path = result_path(settings, run_id)
        if not path.exists():
            raise HTTPException(500, f"run {run_id} is DONE but its result file is missing: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.post("/runs/{run_id}/cancel")
    def cancel_run(run_id: int) -> dict[str, Any]:
        try:
            registry.get_run(run_id)
        except RegistryError:
            raise HTTPException(404, f"no run {run_id}") from None
        if not registry.cancel_queued(run_id):
            raise HTTPException(409, "only a QUEUED run can be cancelled here")
        return {"run_id": run_id, "status": "CANCELLED"}

    if start_worker:
        worker = WorkerThread(registry, store, settings).start()
        app.state.worker = worker
    dist = Path(ui_dist) if ui_dist else None
    if dist is not None and (dist / "index.html").exists():      # last: API routes above take precedence
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="ui")
    return app
