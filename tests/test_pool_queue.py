"""Independent applicants use a private Windows lock and never launch a game."""

import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from ra2_use import exclusive, pool_queue
from ra2_use.pool_config import load_config


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setattr(exclusive, "RUN_LOCK", rf"Local\ra2-use-test-{uuid4().hex}")
    monkeypatch.setattr(pool_queue, "STATE_ROOT", tmp_path / "registry")
    slots = [{"name": name, "game": name} for name in "ABC"]
    for slot in slots:
        (tmp_path / slot["game"]).mkdir()
    path = tmp_path / "pool.json"
    path.write_text(json.dumps({"version": 1, "max_parallel": 3, "slots": slots}))
    return load_config(path)


def test_one_group_keeps_the_machine_guard_until_the_last_member_returns(pool, tmp_path):
    with pool_queue.request(pool, tmp_path / "later") as first:
        assert first.claim([]) == []
        assert first.slot.name == "A"
        with pool_queue.request(pool, tmp_path / "next") as second:
            assert second.claim([]) == ["starting"]
            first.running([{"pid": 101}])
            assert not second.claim([])
            assert second.slot.name == "B"
            assert pool_queue.snapshot(pool).registered == [{"pid": 101}]
            second.running([{"pid": 102}])
            with pool_queue.request(pool, tmp_path / "third") as third:
                assert not third.claim([])
                assert third.slot.name == "C"
                third.running([{"pid": 103}])
                with pool_queue.request(pool, tmp_path / "queued") as fourth:
                    assert fourth.claim([]) == ["max_parallel"]
                    assert len(pool_queue.snapshot(pool).waiting) == 1
            with pytest.raises(RuntimeError, match="another QA run"):
                with exclusive.exclusive_run():
                    pytest.fail("exclusive mode entered during a pooled run")
        assert len(pool_queue.snapshot(pool).active) == 1
        assert exclusive.exists(exclusive.RUN_LOCK)
    with exclusive.exclusive_run():
        assert not pool_queue.snapshot(pool).active


def test_fifo_pinned_waiter_does_not_block_a_free_slot(pool, tmp_path):
    with pool_queue.request(pool, tmp_path / "one", "C") as one:
        assert not one.claim([])
        assert one.slot.name == "C"
        one.running([])
        with pool_queue.request(pool, tmp_path / "two", "C") as two:
            assert two.claim([]) == ["slot_busy"]
            with pool_queue.request(pool, tmp_path / "three") as three:
                assert not three.claim([])
                assert three.slot.name == "A"
                three.running([])
                with pool_queue.request(pool, tmp_path / "four") as four:
                    with pool_queue.request(pool, tmp_path / "five") as five:
                        assert five.claim([]) == ["queue"]
                        assert four.claim(["cpu_busy"]) == ["cpu_busy"]
                        assert not four.claim([])


def test_queue_leaves_incompatible_runs_alone_and_releases_on_cancel(pool, tmp_path):
    with exclusive.exclusive_run():
        with pool_queue.request(pool, tmp_path / "test") as req:
            assert req.claim([]) == ["exclusive_busy"]
            assert not pool_queue.snapshot(pool).active
    assert not exclusive.exists(exclusive.RUN_LOCK)
    with pytest.raises(KeyboardInterrupt):
        with pool_queue.request(pool, tmp_path / "test") as req:
            assert not req.claim([])
            req.retry()
            assert not exclusive.exists(exclusive.RUN_LOCK)
            assert not req.claim([])
            req.running([])
            req.closing()
            raise KeyboardInterrupt()
    assert not pool_queue.snapshot(pool).active
    assert not exclusive.exists(exclusive.RUN_LOCK)


def test_output_is_reserved_even_before_admission(pool, tmp_path):
    with pool_queue.request(pool, tmp_path / "my-output"):
        for other in (tmp_path / "MY-output", tmp_path / "my-output" / "nested"):
            with pytest.raises(ValueError, match="overlap"):
                with pool_queue.request(pool, other):
                    pytest.fail("accepted a conflicting Evidence path")
        assert not (tmp_path / "my-output").exists()


def test_snapshot_never_writes_or_creates_any_global_guard(pool):
    assert not pool_queue.snapshot(pool).waiting
    assert not pool_queue.STATE_ROOT.exists()
    assert not exclusive.exists(exclusive.RUN_LOCK)


def test_dead_owner_cannot_block_or_authorize_a_new_run(pool, tmp_path):
    # Use a fresh Python interpreter; os._exit bypasses context-manager cleanup.
    code = """
import os, sys
from pathlib import Path
from ra2_use import exclusive, pool_queue
from ra2_use.pool_config import load_config
exclusive.RUN_LOCK = sys.argv[1]
pool_queue.STATE_ROOT = Path(sys.argv[2])
cfg = load_config(Path(sys.argv[3]))
with pool_queue.request(cfg, cfg.path.parent / 'dead') as job:
    assert not job.claim([])
    job.running([{'pid': 456}])
    os._exit(37)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, exclusive.RUN_LOCK, pool_queue.STATE_ROOT, pool.path],
        cwd=Path.cwd(), timeout=15, capture_output=True,
    )
    assert result.returncode == 37, result.stderr
    assert not pool_queue.snapshot(pool).active
    with exclusive.exclusive_run():
        with pool_queue.request(pool, tmp_path / "no-join") as req:
            assert req.claim([]) == ["exclusive_busy"]
    with pool_queue.request(pool, tmp_path / "new") as req:
        assert not req.claim([])
        assert pool_queue.snapshot(pool).registered == []
