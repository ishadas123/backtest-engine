"""Run registry (ADR-0002): one small SQLite file holding run state.

DuckDB allows one writing process, so run state lives here instead. A run is created from a frozen
config (stored as canonical JSON with its hash) and launched by run_id only. Workers claim runs
atomically, so two workers never take the same run.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any, Iterator

from bt.contracts import RunConfig

IST = timezone(timedelta(hours=5, minutes=30))   # India has no DST
STATUSES = ("QUEUED", "RUNNING", "DONE", "FAILED", "CANCELLED")


class RegistryError(Exception):
    pass


def _now() -> str:
    return datetime.now(IST).replace(tzinfo=None).isoformat(timespec="seconds")


def _default(o: Any) -> Any:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    if isinstance(o, Decimal):
        return str(o)
    if isinstance(o, Enum):
        return o.value
    raise TypeError(f"cannot serialise {type(o).__name__} in a run config")


def config_json(cfg: RunConfig) -> str:
    """Canonical JSON: sorted keys, no whitespace, so the same config always gives the same hash."""
    return json.dumps(dataclasses.asdict(cfg), sort_keys=True, separators=(",", ":"), default=_default)


def config_hash(cfg_json: str) -> str:
    return hashlib.sha256(cfg_json.encode("utf-8")).hexdigest()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy          TEXT NOT NULL,
    config_json       TEXT NOT NULL,
    config_hash       TEXT NOT NULL,
    data_snapshot_id  TEXT,
    code_version      TEXT,
    status            TEXT NOT NULL DEFAULT 'QUEUED'
                      CHECK (status IN ('QUEUED','RUNNING','DONE','FAILED','CANCELLED')),
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT,
    worker            TEXT,
    error             TEXT
);
CREATE INDEX IF NOT EXISTS ix_runs_status ON runs (status, run_id);
CREATE TRIGGER IF NOT EXISTS trg_runs_config_frozen
BEFORE UPDATE OF config_json, config_hash, strategy ON runs
BEGIN SELECT RAISE(ABORT, 'run config is frozen'); END;
CREATE TRIGGER IF NOT EXISTS trg_runs_snapshot_once
BEFORE UPDATE OF data_snapshot_id ON runs
WHEN OLD.data_snapshot_id IS NOT NULL AND NEW.data_snapshot_id IS NOT OLD.data_snapshot_id
BEGIN SELECT RAISE(ABORT, 'data snapshot id is set once'); END;
"""


class Registry:
    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        c = sqlite3.connect(self.path, timeout=30, isolation_level=None)   # we manage transactions
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        try:
            yield c
        finally:
            c.close()

    # ------------------------------------------------------------------ create and read
    def create_run(self, cfg: RunConfig, code_version: str | None = None) -> int:
        cj = config_json(cfg)
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO runs (strategy, config_json, config_hash, code_version, created_at) VALUES (?,?,?,?,?)",
                (cfg.strategy, cj, config_hash(cj), code_version, _now()))
            return int(cur.lastrowid)

    def get_run(self, run_id: int) -> dict[str, Any]:
        with self._conn() as c:
            r = c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if r is None:
            raise RegistryError(f"no run {run_id}")
        return dict(r)

    def list_runs(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        q, p = "SELECT * FROM runs", []
        if status:
            if status not in STATUSES:
                raise RegistryError(f"unknown status {status}")
            q += " WHERE status=?"
            p.append(status)
        q += " ORDER BY run_id DESC LIMIT ?"
        p.append(int(limit))
        with self._conn() as c:
            return [dict(r) for r in c.execute(q, p).fetchall()]

    # ------------------------------------------------------------------ worker side
    def claim_next(self, worker: str) -> dict[str, Any] | None:
        """Atomically take the oldest QUEUED run. Returns None if there is none."""
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                r = c.execute("SELECT run_id FROM runs WHERE status='QUEUED' ORDER BY run_id LIMIT 1").fetchone()
                if r is None:
                    c.execute("COMMIT")
                    return None
                c.execute("UPDATE runs SET status='RUNNING', worker=?, started_at=? WHERE run_id=? AND status='QUEUED'",
                          (worker, _now(), r["run_id"]))
                row = c.execute("SELECT * FROM runs WHERE run_id=?", (r["run_id"],)).fetchone()
                c.execute("COMMIT")
                return dict(row)
            except Exception:
                c.execute("ROLLBACK")
                raise

    def set_snapshot(self, run_id: int, snapshot_id: str) -> None:
        with self._conn() as c:
            try:
                c.execute("UPDATE runs SET data_snapshot_id=? WHERE run_id=?", (snapshot_id, run_id))
            except sqlite3.IntegrityError as e:
                raise RegistryError(str(e)) from None

    def finish(self, run_id: int, status: str, error: str | None = None) -> None:
        if status not in ("DONE", "FAILED", "CANCELLED"):
            raise RegistryError("finish status must be DONE, FAILED or CANCELLED")
        with self._conn() as c:
            n = c.execute(
                "UPDATE runs SET status=?, finished_at=?, error=? WHERE run_id=? AND status IN ('RUNNING','QUEUED')",
                (status, _now(), error, run_id)).rowcount
            if n != 1:
                raise RegistryError(f"run {run_id} is not queued or running")

    def cancel_queued(self, run_id: int) -> bool:
        with self._conn() as c:
            return c.execute("UPDATE runs SET status='CANCELLED', finished_at=? WHERE run_id=? AND status='QUEUED'",
                             (_now(), run_id)).rowcount == 1
