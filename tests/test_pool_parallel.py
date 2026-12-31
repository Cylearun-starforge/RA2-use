"""Cross-process scheduling with empty slot directories and a private local mutex."""

import json
import multiprocessing
import os
from dataclasses import replace
from uuid import uuid4

import pytest

from ra2_use import exclusive, pool_queue
from ra2_use.pool_config import load_config

_SPAWN = multiprocessing.get_context("spawn")
_TIMEOUT = 15


def _check_isolation(config):
    assert pool_queue.exclusive.RUN_LOCK == exclusive.RUN_LOCK
    assert exclusive.RUN_LOCK.startswith("Local\\ra2-test-")
    assert pool_queue.STATE_ROOT == config.path.parent / "registry"


def _worker(config, lock, pipe, barrier):
    exclusive.RUN_LOCK = lock
    pool_queue.STATE_ROOT = config.path.parent / "registry"
    _check_isolation(config)
    output = config.path.parent / f"run-{os.getpid()}"
    with pipe, pool_queue.request(config, output) as job:
        pipe.send("waiting")
        while True:
            command = pipe.recv()
            if command == "claim":
                if barrier is not None:
                    barrier.wait(timeout=_TIMEOUT)
                    barrier = None
                pipe.send(job.claim([]) or job.slot.name)
            elif command == "running":
                job.running([])
                pipe.send("running")
            elif command == "finish":
                job.closing()
                return
            elif command == "crash":
                os._exit(37)
            else:
                raise AssertionError(command)


class Applicant:
    def __init__(self, config, barrier):
        self.pipe, child = _SPAWN.Pipe()
        self.process = _SPAWN.Process(target=_worker, args=(config, exclusive.RUN_LOCK, child, barrier))
        self.process.start()
        child.close()

    def receive(self):
        assert self.pipe.poll(_TIMEOUT), f"Worker {self.process.pid} did not reply"
        return self.pipe.recv()

    def ask(self, command):
        self.pipe.send(command)
        return self.receive()

    def run(self, slot):
        assert self.ask("claim") == slot
        assert self.ask("running") == "running"

    def finish(self, *, crash=False):
        self.pipe.send("crash" if crash else "finish")
        self.process.join(_TIMEOUT)
        assert self.process.exitcode == (37 if crash else 0)

    def cleanup(self):
        if self.process.is_alive():
            self.process.kill()
        self.process.join(_TIMEOUT)
        self.process.close()
        self.pipe.close()


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setattr(exclusive, "RUN_LOCK", rf"Local\ra2-test-{uuid4().hex}")
    monkeypatch.setattr(pool_queue, "STATE_ROOT", tmp_path / "registry")
    # A spare slot makes exceeding max_parallel observable.
    slots = [{"name": name, "game": name} for name in "ABCD"]
    for slot in slots:
        (tmp_path / slot["game"]).mkdir()
    path = tmp_path / "pool.json"
    path.write_text(json.dumps({"version": 1, "max_parallel": 3, "slots": slots}), encoding="utf-8")
    config = load_config(path)
    _check_isolation(config)
    return config


@pytest.fixture
def spawn(pool, request):
    def start(config=pool, *, barrier=None):
        worker = Applicant(config, barrier)
        request.addfinalizer(worker.cleanup)
        assert worker.receive() == "waiting"
        return worker

    return start


def _blocked():
    with pytest.raises(RuntimeError, match="another QA run"):
        with exclusive.exclusive_run():
            pytest.fail("exclusive launch admitted while a pool member is active")


def _assert_roster(pool, active, waiting):
    roster = pool_queue.snapshot(pool)
    assert [(row["owner"], row["slot"], row["phase"]) for row in roster.active] == [
        (worker.process.pid, slot, "running") for worker, slot in active
    ]
    assert [row["owner"] for row in roster.waiting] == [worker.process.pid for worker in waiting]


def test_simultaneous_claims_then_fifo_refill_after_out_of_order_exits(pool, spawn):
    # Register in a known order, then release all five claims together. The first
    # reservation stays in "starting" until every contender has replied.
    barrier = _SPAWN.Barrier(5)
    workers = [spawn(barrier=barrier) for _ in range(5)]
    first, second, third, fourth, fifth = workers
    for worker in workers:
        worker.pipe.send("claim")
    assert first.receive() == "A"
    for worker in workers[1:]:
        assert worker.receive() in (["queue"], ["starting"])
    assert first.ask("running") == "running"
    second.run("B")
    third.run("C")
    assert fourth.ask("claim") == fifth.ask("claim") == ["max_parallel"]
    _assert_roster(pool, [(first, "A"), (second, "B"), (third, "C")], [fourth, fifth])

    second.finish()
    _blocked()
    assert fifth.ask("claim") == ["queue"]
    fourth.run("B")
    first.finish()
    _blocked()
    fifth.run("A")
    _assert_roster(pool, [(third, "C"), (fourth, "B"), (fifth, "A")], [])
    fifth.finish()
    third.finish()
    _blocked()
    fourth.finish()
    with exclusive.exclusive_run():
        _assert_roster(pool, [], [])


def test_dead_waiter_and_original_holder_leave_live_peer_in_charge(pool, spawn):
    pool = replace(pool, max_parallel=2)
    first = spawn(pool)
    first.run("A")
    peer = spawn(pool)
    peer.run("B")
    waiter = spawn(pool)
    successor = spawn(pool)
    assert waiter.ask("claim") == successor.ask("claim") == ["max_parallel"]
    first.finish(crash=True)
    _blocked()
    _assert_roster(pool, [(peer, "B")], [waiter, successor])
    assert successor.ask("claim") == ["queue"]
    waiter.finish(crash=True)
    _assert_roster(pool, [(peer, "B")], [successor])

    # Even the same path and slots cannot authorize a changed manifest.
    changed = spawn(replace(pool, max_cpu_percent=pool.max_cpu_percent - 1))
    assert changed.ask("claim") == ["exclusive_busy"]
    successor.run("A")
    _assert_roster(pool, [(peer, "B"), (successor, "A")], [])
    peer.finish()
    _blocked()
    successor.finish()
    changed.run("A")
    changed.finish()
    with exclusive.exclusive_run():
        _assert_roster(pool, [], [])
