"""Cross-process slot reservations. No daemon, client commands or game files in the queue."""

import hashlib
import json
import os
import sqlite3
import stat
import time
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from . import exclusive
from .pair_check import _entry
from .pool_config import PoolConfig, Slot, _directory, require_separate

STATE_ROOT = Path.home() / "AppData/Local/RA2-use/pools"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    seq INTEGER PRIMARY KEY,
    token TEXT UNIQUE NOT NULL,
    owner INTEGER NOT NULL,
    queued REAL NOT NULL,
    wanted TEXT,
    output TEXT NOT NULL,
    slot TEXT UNIQUE,
    phase TEXT NOT NULL DEFAULT 'waiting',
    children TEXT NOT NULL DEFAULT '[]'
)
"""


def _database(config: PoolConfig, out: Path | None = None) -> Path:
    root = _directory(STATE_ROOT)
    paths = [root, config.path, *(s.game for s in config.slots)]
    if out is not None:
        paths.append(out)
    require_separate(paths)
    # A changed manifest gets a separate queue. It cannot join the old group's machine lock.
    spec = [str(config.path), config.max_parallel, config.max_cpu_percent,
            [(s.name, str(s.game), s.ini) for s in config.slots]]
    key = hashlib.sha256(json.dumps(spec).encode()).hexdigest()
    path = root / f"{key}.sqlite3"
    for suffix in ("", "-journal", "-shm", "-wal"):
        item = path.with_name(path.name + suffix)
        try:
            info = _entry(item)
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a private regular pool file: {item}")
    return path


def _marker(token: str) -> str:
    return f"{exclusive.RUN_LOCK}.request.{token}"


@dataclass
class Roster:
    active: list[dict]
    waiting: list[dict]

    @property
    def registered(self) -> list[dict]:
        return [child for row in self.active for child in json.loads(row["children"])]

    def available(self, config: PoolConfig) -> list[Slot]:
        occupied = {row["slot"] for row in self.active}
        return [s for s in config.slots if s.name not in occupied]


def _roster(db, *, reap=False) -> Roster:
    live = Roster([], [])
    for row in db.execute("SELECT * FROM requests ORDER BY seq").fetchall():
        # A named handle lives exactly as long as its CLI registration, including os._exit.
        # Never trust an old PID or let a failed worker authorize an unrelated launch.
        if not exclusive.exists(_marker(row["token"])):
            if reap:
                db.execute("DELETE FROM requests WHERE seq=?", (row["seq"],))
            continue
        (live.active if row["slot"] else live.waiting).append(dict(row))
    return live


def snapshot(config: PoolConfig) -> Roster:
    """Status and preflight do not create or repair a database."""
    path = _database(config)
    if not path.exists():
        return Roster([], [])
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requests'").fetchone():
            return Roster([], [])
        return _roster(db)


@contextmanager
def _write(db):
    # Never hold the transaction during resource sampling, scanning, staging, or gameplay.
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


class Request:
    def __init__(self, config, db, token):
        self.config = config
        self.db = db
        self.token = token
        self.slot: Slot | None = None
        self.skipped: list[str] = []
        self.position = 0
        self._guard = ExitStack()

    def _candidate(self, roster: Roster, blockers: list[str]) -> Slot | str:
        free = {s.name: s for s in roster.available(self.config) if s.name not in self.skipped}
        ahead = False
        for position, row in enumerate(roster.waiting, start=1):
            if row["token"] == self.token:
                self.position = position
                break
            # A caller waiting for a specific busy copy should not strand another idle copy.
            if not row["wanted"] or row["wanted"] in free:
                ahead = True
        else:
            raise RuntimeError("Lost pool registration")
        if len(roster.active) >= self.config.max_parallel:
            return "max_parallel"
        for peer in roster.active:
            if peer["phase"] != "running":
                return peer["phase"]
        if not free or row["wanted"] and row["wanted"] not in free:
            return "slot_busy"
        if ahead:
            return "queue"
        if blockers:
            return "capacity"
        return free[row["wanted"]] if row["wanted"] else next(iter(free.values()))

    def claim(self, blockers: list[str]) -> list[str]:
        """Reserve exactly one slot, or leave this ticket in place with reasons to wait."""
        if self.slot:
            raise RuntimeError("Already holding a slot")
        with ExitStack() as guard:
            with _write(self.db):
                roster = _roster(self.db, reap=True)
                choice = self._candidate(roster, blockers)
                if isinstance(choice, str):
                    return blockers if choice == "capacity" else [choice]
                # Every member holds the legacy guard until its own restoration is complete.
                # Pin the name first, then confirm a live member of this exact pool still owns it.
                created = guard.enter_context(exclusive.hold(exclusive.RUN_LOCK))
                if not roster.active and not created:
                    return ["exclusive_busy"]
                if roster.active and (created or not all(
                    exclusive.exists(_marker(row["token"])) for row in roster.active
                )):
                    return ["exclusive_busy"]
                self.db.execute("UPDATE requests SET slot=?, phase='starting' WHERE token=?",
                                (choice.name, self.token))
            self._guard.enter_context(guard.pop_all())
            self.slot = choice
        return []

    def retry(self):
        """Return an unstarted reservation without losing its FIFO order."""
        with _write(self.db):
            self.db.execute("UPDATE requests SET slot=NULL, phase='waiting' WHERE token=?", (self.token,))
        self._guard.close()
        self.slot = None

    def running(self, children: list[dict]):
        with _write(self.db):
            self.db.execute("UPDATE requests SET phase='running', children=? WHERE token=?",
                            (json.dumps(children), self.token))

    def closing(self):
        with _write(self.db):
            self.db.execute("UPDATE requests SET phase='closing' WHERE token=?", (self.token,))


@contextmanager
def request(config: PoolConfig, out: Path, wanted: str | None = None):
    """Reserve an Evidence path while waiting. Only a successful claim takes the machine guard."""
    path = _database(config, out)
    path.parent.mkdir(parents=True, exist_ok=True)
    token = uuid4().hex
    with closing(sqlite3.connect(path)) as db, ExitStack() as cleanup:
        db.row_factory = sqlite3.Row
        job = Request(config, db, token)
        cleanup.callback(job._guard.close)
        if not cleanup.enter_context(exclusive.hold(_marker(token))):
            raise RuntimeError("Duplicate pool registration")
        db.execute(_SCHEMA)
        try:
            with _write(db):
                roster = _roster(db, reap=True)
                for row in roster.active + roster.waiting:
                    require_separate([out, Path(row["output"])])
                db.execute("INSERT INTO requests(token,owner,queued,wanted,output) VALUES(?,?,?,?,?)",
                           (token, os.getpid(), time.time(), wanted, str(out)))
            yield job
        finally:
            with _write(db):
                db.execute("DELETE FROM requests WHERE token=?", (token,))
