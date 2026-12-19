import sqlite3
import threading
from datetime import date

import pytest

from bt.contracts import DataTier, RunConfig
from bt.registry import Registry, RegistryError, config_hash, config_json


def cfg(**kw):
    base = dict(strategy="sample", params={"b": 2, "a": 1}, start=date(2025, 1, 1),
                end=date(2025, 12, 31), data_tier=DataTier.A_EOD, seed=0)
    base.update(kw)
    return RunConfig(**base)


@pytest.fixture
def reg(tmp_path):
    return Registry(tmp_path / "registry.sqlite")


def test_config_hash_is_stable_and_key_order_independent():
    a = config_json(cfg(params={"a": 1, "b": 2}))
    b = config_json(cfg(params={"b": 2, "a": 1}))
    assert a == b and config_hash(a) == config_hash(b)
    assert config_hash(config_json(cfg(seed=1))) != config_hash(a)


def test_create_and_read_run(reg):
    rid = reg.create_run(cfg())
    r = reg.get_run(rid)
    assert r["status"] == "QUEUED" and r["strategy"] == "sample"
    assert r["config_hash"] == config_hash(r["config_json"])


def test_config_is_frozen(reg):
    rid = reg.create_run(cfg())
    c = sqlite3.connect(reg.path)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="frozen"):
            c.execute("UPDATE runs SET config_json='{}' WHERE run_id=?", (rid,))
    finally:
        c.close()


def test_snapshot_id_can_be_set_once_only(reg):
    rid = reg.create_run(cfg())
    reg.claim_next("w1")
    reg.set_snapshot(rid, "abc")
    reg.set_snapshot(rid, "abc")                      # same value is harmless
    with pytest.raises(RegistryError, match="set once"):
        reg.set_snapshot(rid, "def")


def test_claim_order_and_lifecycle(reg):
    a, b = reg.create_run(cfg()), reg.create_run(cfg(seed=1))
    assert reg.claim_next("w")["run_id"] == a
    assert reg.claim_next("w")["run_id"] == b
    assert reg.claim_next("w") is None
    reg.finish(a, "DONE")
    reg.finish(b, "FAILED", "boom")
    assert reg.get_run(a)["status"] == "DONE" and reg.get_run(b)["error"] == "boom"
    with pytest.raises(RegistryError):
        reg.finish(a, "DONE")                         # already finished


def test_cancel_only_queued(reg):
    a = reg.create_run(cfg())
    assert reg.cancel_queued(a) is True
    assert reg.cancel_queued(a) is False


def test_two_workers_never_claim_the_same_run(reg):
    ids = [reg.create_run(cfg(seed=i)) for i in range(200)]
    got, errors, lock = [], [], threading.Lock()

    def work(name):
        try:
            while True:
                r = reg.claim_next(name)
                if r is None:
                    return
                with lock:
                    got.append(r["run_id"])
        except Exception as e:                        # a worker that errors out is a failure
            with lock:
                errors.append(repr(e))

    threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    assert sorted(got) == ids and len(set(got)) == len(ids)
