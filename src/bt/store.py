"""Data layer (ADR-0002): Parquet files read through DuckDB.

All file access and all market-data queries live here. Rules enforced:
  * prices are exact decimals; a float is accepted on input only if it has at most 2 decimals
    (otherwise the write fails; nothing is silently rounded);
  * a partition is written once to a temp file and renamed, never appended to in place;
  * overwriting a partition is an explicit ``mode="replace"`` correction and is logged;
  * unique keys are enforced; duplicates fail the write;
  * a Snapshot is a hash of the exact files a run reads, so a rerun can prove it used the same data;
  * DuckDB is opened in memory and only reads Parquet; it never writes.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Sequence

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from bt.contracts import Bar, DataTier, PriceOrigin
from bt.schemas import DATASETS, NON_NULLABLE, VALID_ORIGINS, Dataset

IST = timezone(timedelta(hours=5, minutes=30))   # India has no DST
_PART_VALUE = re.compile(r"^[A-Za-z0-9_&.\-]+$")
_PART_FILE = "part.parquet"


class StoreError(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    """The exact set of files a run read. ``id`` changes if any file or the file set changes."""
    id: str
    files: tuple[tuple[str, str], ...]          # (path relative to root, sha256)


@dataclass(frozen=True)
class WriteResult:
    path: Path
    rows: int
    sha256: str
    status: str                                  # created, replaced, unchanged


# --------------------------------------------------------------------------- value conversion
def _dec(v: Any, scale: int, name: str) -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, bool):
        raise StoreError(f"{name}: bool is not a price")
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            raise StoreError(f"{name}: NaN or infinite value")
        d = Decimal(repr(v))
    elif isinstance(v, Decimal):
        d = v
    elif isinstance(v, int):
        d = Decimal(v)
    elif isinstance(v, str):
        try:
            d = Decimal(v)
        except InvalidOperation:
            raise StoreError(f"{name}: cannot read {v!r} as a number")
    elif hasattr(v, "item"):                      # numpy scalar
        return _dec(v.item(), scale, name)
    else:
        raise StoreError(f"{name}: unsupported price type {type(v).__name__}")
    if not d.is_finite():
        raise StoreError(f"{name}: NaN or infinite value")
    q = d.quantize(Decimal(1).scaleb(-scale))
    if q != d:
        raise StoreError(f"{name}: {v!r} has more than {scale} decimals; refusing to round")
    return q


def _convert(v: Any, field: pa.Field) -> Any:
    t, name = field.type, field.name
    if v is None or (isinstance(v, float) and v != v and not pa.types.is_decimal(t)):
        return None
    if pa.types.is_decimal(t):
        if isinstance(v, float) and v != v and field.nullable:
            return None
        return _dec(v, t.scale, name)
    if pa.types.is_integer(t):
        if isinstance(v, bool):
            raise StoreError(f"{name}: bool is not an integer")
        if hasattr(v, "item"):
            v = v.item()
        if isinstance(v, float):
            if v != int(v):
                raise StoreError(f"{name}: {v!r} is not a whole number")
            v = int(v)
        if not isinstance(v, int):
            raise StoreError(f"{name}: expected integer, got {type(v).__name__}")
        return v
    if pa.types.is_timestamp(t):
        if hasattr(v, "to_pydatetime"):
            v = v.to_pydatetime()
        if not isinstance(v, datetime):
            raise StoreError(f"{name}: expected datetime")
        if v.tzinfo is not None:
            raise StoreError(f"{name}: timestamps must be naive IST, got a timezone")
        return v
    if pa.types.is_date(t):
        if hasattr(v, "to_pydatetime"):
            v = v.to_pydatetime()
        if isinstance(v, datetime):
            if v.time() != datetime.min.time():
                raise StoreError(f"{name}: expected a date, got a time of day")
            return v.date()
        if not isinstance(v, date):
            raise StoreError(f"{name}: expected date")
        return v
    if pa.types.is_boolean(t):
        return bool(v)
    if pa.types.is_string(t):
        return str(v)
    raise StoreError(f"{name}: unsupported column type {t}")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class Store:
    def __init__(self, root: str | os.PathLike[str]):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ input
    def conform(self, dataset: str, data: Any) -> pa.Table:
        """Turn rows (list of dicts), a pandas DataFrame or an Arrow table into the dataset's exact schema."""
        ds = self._ds(dataset)
        if isinstance(data, pa.Table):
            if data.schema != ds.schema:
                raise StoreError(f"{dataset}: schema mismatch.\n expected {ds.schema}\n got {data.schema}")
            return data
        if hasattr(data, "to_dict") and hasattr(data, "columns"):     # pandas DataFrame
            rows = data.to_dict("records")
        else:
            rows = list(data)
        names = ds.schema.names
        cols: dict[str, list] = {n: [] for n in names}
        for i, r in enumerate(rows):
            extra = set(r) - set(names)
            if extra:
                raise StoreError(f"{dataset}: row {i} has unknown columns {sorted(extra)}")
            for f in ds.schema:
                try:
                    cols[f.name].append(_convert(r.get(f.name), f))
                except StoreError as e:
                    raise StoreError(f"{dataset} row {i}: {e}") from None
        arrays = [pa.array(cols[f.name], type=f.type) for f in ds.schema]
        return pa.Table.from_arrays(arrays, schema=ds.schema)

    # ------------------------------------------------------------------ write
    def write_partition(self, dataset: str, data: Any, *, mode: str = "create",
                        **partition: Any) -> WriteResult:
        if mode not in ("create", "replace"):
            raise StoreError("mode must be 'create' or 'replace'")
        ds = self._ds(dataset)
        table = self.conform(dataset, data)
        self._validate(ds, table, partition)
        table = table.sort_by([(k, "ascending") for k in ds.key])
        final = self._path(ds, partition)
        existed = final.exists()
        if existed and mode == "create":
            raise StoreError(f"{final} already exists. Use mode='replace' for a deliberate correction.")
        final.parent.mkdir(parents=True, exist_ok=True)
        tmp = final.parent / f".tmp-{uuid.uuid4().hex}.parquet"
        try:
            pq.write_table(table, tmp, compression="zstd", compression_level=3)
            sha = _sha256_file(tmp)
            old = self._sidecar_sha(final) if existed else None
            if existed and old == sha:
                tmp.unlink()
                status = "unchanged"
            else:
                os.replace(tmp, final)
                status = "replaced" if existed else "created"
        finally:
            if tmp.exists():
                tmp.unlink()
        self._write_sidecar(final, sha)
        self._log(dataset, partition, table.num_rows, sha, status)
        return WriteResult(final, table.num_rows, sha, status)

    def merge_partition(self, dataset: str, data: Any, **partition: Any) -> WriteResult:
        """Add rows to a partition without overwriting anything (for resumable, day-by-day loads).

        Rows that already exist must be identical; a same-key row with different values raises
        StoreError (that is a correction, and needs write_partition(mode="replace") on purpose).
        """
        ds = self._ds(dataset)
        new = self.conform(dataset, data)
        final = self._path(ds, partition)
        if not final.exists():
            return self.write_partition(dataset, new, mode="create", **partition)
        existing = pq.read_table(final)
        if existing.schema != ds.schema:
            raise StoreError(f"{final}: stored schema differs from the dataset schema")
        combined = pa.concat_tables([existing, new])
        distinct_rows = combined.group_by(ds.schema.names).aggregate([])
        distinct_keys = distinct_rows.group_by(list(ds.key)).aggregate([])
        if distinct_rows.num_rows != distinct_keys.num_rows:
            raise StoreError(f"{ds.name}: new rows conflict with stored rows for the same key; "
                             "use mode='replace' only if this is a deliberate correction")
        res = self.write_partition(dataset, distinct_rows.select(ds.schema.names).cast(ds.schema),
                                   mode="replace", **partition)
        return dataclasses.replace(res, status="merged") if res.status == "replaced" else res

    def _validate(self, ds: Dataset, t: pa.Table, partition: dict) -> None:
        if tuple(sorted(partition)) != tuple(sorted(ds.partition_keys)):
            raise StoreError(f"{ds.name}: partition must be exactly {ds.partition_keys}, got {tuple(partition)}")
        for k, v in partition.items():
            if not _PART_VALUE.match(str(v)):
                raise StoreError(f"{ds.name}: unsafe partition value {k}={v!r}")
        if "month" in partition and not 1 <= int(partition["month"]) <= 12:
            raise StoreError(f"{ds.name}: month must be 1-12")
        for col in NON_NULLABLE[ds.name]:
            if t.column(col).null_count:
                raise StoreError(f"{ds.name}: column {col} has missing values")
        keycols = [t.column(k) for k in ds.key]
        if t.num_rows:
            unique_keys = pa.table({k: c for k, c in zip(ds.key, keycols)}).group_by(list(ds.key)).aggregate([])
            if unique_keys.num_rows != t.num_rows:
                raise StoreError(f"{ds.name}: duplicate rows for key {ds.key}")
        if "origin" in t.schema.names and t.num_rows:
            bad = pc.invert(pc.is_in(t.column("origin"), value_set=pa.array(VALID_ORIGINS)))
            if pc.any(bad).as_py():
                raise StoreError(f"{ds.name}: origin must be one of {VALID_ORIGINS}")
        if ds.time_column and t.num_rows:
            col = t.column(ds.time_column)
            if "year" in partition:
                years = pc.unique(pc.year(col)).to_pylist()
                if years != [int(partition["year"])]:
                    raise StoreError(f"{ds.name}: rows are outside year={partition['year']} (found {years})")
            if "month" in partition:
                months = pc.unique(pc.month(col)).to_pylist()
                if months != [int(partition["month"])]:
                    raise StoreError(f"{ds.name}: rows are outside month={partition['month']} (found {months})")

    # ------------------------------------------------------------------ paths, sidecars, log
    def _ds(self, name: str) -> Dataset:
        if name not in DATASETS:
            raise StoreError(f"unknown dataset {name!r}")
        return DATASETS[name]

    def _dir(self, ds: Dataset) -> Path:
        return self.root / ds.group / ds.name

    def _path(self, ds: Dataset, partition: dict) -> Path:
        p = self._dir(ds)
        for k in ds.partition_keys:
            v = partition[k]
            p = p / f"{k}={int(v) if k in ('year', 'month') else v}"
        return p / _PART_FILE

    @staticmethod
    def _sidecar(path: Path) -> Path:
        return path.with_name(path.name + ".sha256")

    def _write_sidecar(self, path: Path, sha: str) -> None:
        tmp = path.parent / f".tmp-{uuid.uuid4().hex}.sha"
        tmp.write_text(json.dumps({"sha256": sha, "bytes": path.stat().st_size}))
        os.replace(tmp, self._sidecar(path))

    def _sidecar_sha(self, path: Path, deep: bool = False) -> str:
        sc = self._sidecar(path)
        if sc.exists() and not deep:
            try:
                info = json.loads(sc.read_text())
                if info["bytes"] == path.stat().st_size:
                    return info["sha256"]
            except (ValueError, KeyError):
                pass
        sha = _sha256_file(path)
        self._write_sidecar(path, sha)
        return sha

    def _log(self, dataset: str, partition: dict, rows: int, sha: str, status: str) -> None:
        d = self.root / "_log"
        d.mkdir(exist_ok=True)
        rec = {"at": datetime.now(IST).replace(tzinfo=None).isoformat(timespec="seconds"),
               "dataset": dataset, "partition": {k: str(v) for k, v in partition.items()},
               "rows": rows, "sha256": sha, "status": status}
        with open(d / "writes.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    # ------------------------------------------------------------------ snapshots
    def _files(self, dataset: str) -> list[Path]:
        d = self._dir(self._ds(dataset))
        return sorted(p for p in d.rglob(_PART_FILE)) if d.exists() else []

    def snapshot(self, datasets: Iterable[str] | None = None) -> Snapshot:
        names = sorted(datasets) if datasets is not None else sorted(DATASETS)
        entries = []
        for n in names:
            for p in self._files(n):
                entries.append((p.relative_to(self.root).as_posix(), self._sidecar_sha(p)))
        entries.sort()
        h = hashlib.sha256("\n".join(f"{r}\t{s}" for r, s in entries).encode()).hexdigest()
        return Snapshot(id=h, files=tuple(entries))

    def verify(self, snap: Snapshot) -> None:
        """Re-hash every file in the snapshot. Raises if anything changed or went missing."""
        for rel, sha in snap.files:
            p = self.root / rel
            if not p.exists():
                raise StoreError(f"snapshot file missing: {rel}")
            if self._sidecar_sha(p, deep=True) != sha:
                raise StoreError(f"snapshot file changed: {rel}")

    # ------------------------------------------------------------------ read
    def read(self, dataset: str, *, snapshot: Snapshot | None = None,
             instrument_ids: Sequence[int] | None = None,
             start: datetime | date | None = None, end: datetime | date | None = None,
             columns: Sequence[str] | None = None, **partition_filter: Any) -> pa.Table:
        """Rows ordered by the dataset key. ``start`` is inclusive, ``end`` exclusive."""
        ds = self._ds(dataset)
        cols = list(columns) if columns else ds.schema.names
        for c in cols:
            if c not in ds.schema.names:
                raise StoreError(f"{dataset}: unknown column {c!r}")
        files = self._select_files(ds, snapshot, partition_filter, start, end)
        out_schema = pa.schema([ds.schema.field(c) for c in cols])
        if not files:
            return out_schema.empty_table()
        where, params = [], []
        if instrument_ids is not None:
            where.append("instrument_id IN (SELECT unnest(?))")
            params.append([int(i) for i in instrument_ids])
        if (start is not None or end is not None) and not ds.time_column:
            raise StoreError(f"{dataset} has no time column for start/end")
        if start is not None:
            where.append(f'"{ds.time_column}" >= ?')
            params.append(start)
        if end is not None:
            where.append(f'"{ds.time_column}" < ?')
            params.append(end)
        sel = ", ".join(f'"{c}"' for c in cols)
        order = ", ".join(f'"{k}"' for k in ds.key)
        sql = f"SELECT {sel} FROM read_parquet(?) " + (f"WHERE {' AND '.join(where)} " if where else "") + f"ORDER BY {order}"
        con = duckdb.connect(":memory:")
        try:
            rel = con.sql(sql, params=[[str(f) for f in files]] + params)
            # DuckDB 2.x names it to_arrow_table; older versions use arrow(). Support both.
            res = rel.to_arrow_table() if hasattr(rel, "to_arrow_table") else rel.arrow()
        finally:
            con.close()
        return res.cast(out_schema)

    def _select_files(self, ds: Dataset, snapshot: Snapshot | None, pf: dict,
                      start: Any, end: Any) -> list[Path]:
        unknown = set(pf) - set(ds.partition_keys)
        if unknown:
            raise StoreError(f"{ds.name}: not partition keys: {sorted(unknown)}")
        if snapshot is not None:
            prefix = f"{ds.group}/{ds.name}/"
            self.verify_quick(snapshot)
            files = [self.root / rel for rel, _ in snapshot.files if rel.startswith(prefix)]
        else:
            files = self._files(ds.name)
        keep = []
        lo = self._ym(start)
        hi = self._ym(end, is_end=True)
        for f in files:
            vals = self._parts(f)
            if any(str(vals.get(k)) != str(v) for k, v in pf.items()):
                continue
            if "year" in vals and (lo or hi):
                ym = (int(vals["year"]), int(vals.get("month", 0)))
                if lo and (ym[0], ym[1] or 12) < lo:
                    continue
                if hi and (ym[0], ym[1] or 1) > hi:
                    continue
            keep.append(f)
        return keep

    def verify_quick(self, snap: Snapshot) -> None:
        for rel, sha in snap.files:
            p = self.root / rel
            if not p.exists():
                raise StoreError(f"snapshot file missing: {rel}")
            if self._sidecar_sha(p) != sha:
                raise StoreError(f"snapshot file changed: {rel}")

    @staticmethod
    def _ym(v: Any, is_end: bool = False) -> tuple[int, int] | None:
        if v is None:
            return None
        if is_end and isinstance(v, datetime) and v.time() == datetime.min.time():
            v = v - timedelta(microseconds=1)             # end is exclusive
        elif is_end and not isinstance(v, datetime):
            v = v - timedelta(days=1)
        return (v.year, v.month)

    @staticmethod
    def _parts(path: Path) -> dict[str, str]:
        out = {}
        for seg in path.parts:
            if "=" in seg:
                k, v = seg.split("=", 1)
                out[k] = v
        return out


class ParquetDataProvider:
    """DataProvider (contracts.py) over candles_1m. Intervals are [start, end). 1-minute only:
    higher timeframes are the resampler's job, so they are not served from here."""

    def __init__(self, store: Store, snapshot: Snapshot | None = None,
                 tier: DataTier = DataTier.B_1M):
        if tier != DataTier.B_1M:
            raise NotImplementedError("the end-of-day provider arrives with the bhavcopy loader")
        self._store, self._snap, self._tier = store, snapshot, tier
        self._underlying: dict[int, str | None] = {}

    def data_tier(self) -> DataTier:
        return self._tier

    def _underlying_of(self, instrument_id: int) -> str | None:
        if instrument_id not in self._underlying:
            t = self._store.read("instruments", instrument_ids=[instrument_id], snapshot=self._snap,
                                 columns=["instrument_id", "underlying"])
            self._underlying[instrument_id] = t.column("underlying")[0].as_py() if t.num_rows else None
        return self._underlying[instrument_id]

    def bars(self, instrument_id: int, start: datetime, end: datetime,
             timeframe_minutes: int) -> list[Bar]:
        if timeframe_minutes != 1:
            raise NotImplementedError("only 1-minute bars are stored; use the resampler for other timeframes")
        pf = {}
        u = self._underlying_of(instrument_id)
        if u is not None:
            pf["underlying"] = u
        t = self._store.read("candles_1m", snapshot=self._snap, instrument_ids=[instrument_id],
                             start=start, end=end, **pf)
        return [Bar(instrument_id=r["instrument_id"], ts=r["ts"], open=r["open"], high=r["high"],
                    low=r["low"], close=r["close"], volume=r["volume"], oi=r["oi"],
                    origin=PriceOrigin(r["origin"])) for r in t.to_pylist()]
