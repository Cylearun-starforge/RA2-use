"""Reversible staging for one single-player QA run."""

import hashlib
import os
import time
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

from . import dump, evidence, preflight

DEFAULT_HOST_DLL = Path(os.environ.get("RA2_USE_HOST_DLL", evidence.ROOT / "out/host/RA2Use.dll")).resolve()

# The engine and extensions may append to or truncate these on startup. Isolate
# old files first so even a byte-identical second crash gets its own Evidence.
_LOGS = {
    "RA2Use/RA2Use.log": "events.log",
    "Syringe.log": "Syringe.log",
    "Debug/debug.log": "debug.log",
    "debug.log": "debug.log",
    "except.txt": "except.txt",
    "Debug/except.txt": "except.txt",
}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


class StagedGame:
    """Back up settings and restore only paths owned by this run."""

    def __init__(
        self,
        *,
        game_dir: Path,
        host_dll: Path = DEFAULT_HOST_DLL,
        run_dir: Path,
        game_speed: int = 4,
        unit_count: int = 6,
        player_side: int | None = None,
        check_processes: bool = True,
        track_restore: bool = False,
    ):
        self.game_dir = Path(game_dir).resolve()
        self.host_dll = Path(host_dll).resolve()
        self.run_dir = Path(run_dir).resolve()
        self.game_speed = game_speed
        self.unit_count = unit_count
        self.player_side = player_side
        self.check_processes = check_processes
        self.track_restore = track_restore
        self._pending = None
        self.launcher_exit = None
        self.forced_shutdown = False
        self.interrupted = False
        self.host_dll_sha256 = None
        self.original_spawn_sha256 = None
        self.original_ddraw_sha256 = None
        self.restored = False
        self.errors: list[str] = []
        self._undo = ExitStack()

    def __enter__(self):
        checked = preflight.Inspection(
            self.game_dir,
            self.host_dll,
            evidence.RECORDER,
            game_speed=self.game_speed,
            unit_count=self.unit_count,
            player_side=self.player_side,
            check_processes=self.check_processes,
        )
        if checked.report["errors"]:
            raise ValueError("\n".join(checked.report["errors"]))

        self._old_snapshots = dump.snapshots(self.game_dir / "Debug")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.host_dll_sha256 = _digest(checked.dll)
        self.original_spawn_sha256 = _digest(checked.spawn)
        (self.run_dir / "spawn.ini.backup").write_bytes(checked.spawn)
        if checked.ddraw is not None:
            (self.run_dir / "ddraw.ini.backup").write_bytes(checked.ddraw)
            self.original_ddraw_sha256 = _digest(checked.ddraw)
        evidence.write_json(
            self.run_dir / "stage.json",
            {
                "game_dir": str(self.game_dir),
                "host_dll": str(self.host_dll),
                "host_dll_sha256": self.host_dll_sha256,
                "host_dll_bytes": len(checked.dll),
                "engine": checked.report["engine"],
                "original_spawn_sha256": self.original_spawn_sha256,
                "original_ddraw_sha256": self.original_ddraw_sha256,
                "game_speed": self.game_speed,
                "unit_count": self.unit_count,
                "player_side": self.player_side,
            },
        )
        try:
            # Unlike the process registration, this marker survives an abrupt worker exit.
            # Never reuse a pool copy with an unverified restoration, even after DLL removal.
            if self.track_restore:
                pending = self.game_dir / preflight.PENDING_RESTORE
                with pending.open("xb") as file:
                    self._pending = str(self.run_dir).encode("utf-8")
                    file.write(self._pending)
            # Exclusive creation also prevents simultaneous runs from staging the same game.
            dll = self.game_dir / "RA2Use.dll"
            with dll.open("xb") as file:
                self._undo.callback(self._restore, dll, None)
                file.write(checked.dll)
            for name in ("RA2Use", "Debug"):
                directory = self.game_dir / name
                if not directory.exists():
                    self._undo.callback(self._remove_empty_directory, directory)
            for name in _LOGS:
                self._isolate(self.game_dir / name)
            self._isolate(self.game_dir / "spawn.ini", self.original_spawn_sha256)
            (self.game_dir / "spawn.ini").write_bytes(checked.patched_spawn)
            self._isolate(self.game_dir / "ddraw.ini", self.original_ddraw_sha256)
            if checked.patched_ddraw is not None:
                (self.game_dir / "ddraw.ini").write_bytes(checked.patched_ddraw)
        except BaseException:
            self._finish()
            raise
        return self

    def _isolate(self, path: Path, digest: str | None = None) -> None:
        backup = None
        if path.exists():
            if not path.is_file():
                raise ValueError(f"Expected a regular file: {path}")
            # NTFS preserves the spelling supplied to replace(), even for a case-insensitive lookup.
            path = next(entry for entry in path.parent.iterdir() if entry == path)
            backup = path.with_name(f".{path.name}.{uuid4().hex}.bak")
            try:
                path.rename(backup)
            finally:
                # Ctrl+C can arrive after the filesystem has committed the rename.
                if backup.exists():
                    self._undo.callback(self._restore, path, backup, digest)
        else:
            self._undo.callback(self._restore, path, None, digest)

    def _restore(self, path: Path, backup: Path | None, digest: str | None = None) -> None:
        for attempt in range(20):
            try:
                if backup is None:
                    path.unlink(missing_ok=True)
                else:
                    backup.replace(path)
                break
            except OSError as exc:
                if attempt == 19:
                    self.errors.append(f"Cannot restore {path}: {exc}")
                    self.restored = False
                    return
                time.sleep(0.15)
        if digest:
            try:
                if _digest(path.read_bytes()) != digest:
                    raise ValueError("SHA-256 mismatch")
            except (OSError, ValueError) as exc:
                self.errors.append(f"Cannot verify restored {path}: {exc}")
                self.restored = False

    def _remove_empty_directory(self, directory: Path) -> None:
        try:
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError as exc:
            self.errors.append(f"Cannot remove {directory}: {exc}")
            self.restored = False

    def _collect_logs(self) -> None:
        logs = {self.game_dir / name: target for name, target in _LOGS.items()}
        # Ares can crash before game.ready and leave its diagnostics in a new snapshot directory.
        # Retain that entire directory in place, including any dumps.
        for snapshot in sorted(dump.snapshots(self.game_dir / "Debug") - self._old_snapshots):
            if metadata := dump.metadata(snapshot):
                try:
                    target = self.run_dir / snapshot.name
                    target.mkdir()
                    evidence.write_json(target / "modules.json", metadata)
                except OSError as exc:
                    self.errors.append(f"Cannot save module list for {snapshot.name}: {exc}")
            for name in ("except.txt", "debug.log"):
                logs[snapshot / name] = name
        for path, target in logs.items():
            if not path.is_file() or path.is_symlink():
                continue
            try:
                with (self.run_dir / target).open("ab") as log:
                    if log.tell():
                        log.write(b"\n")
                    log.write(path.read_bytes())
            except OSError as exc:
                self.errors.append(f"Cannot collect {path}: {exc}")
        (self.run_dir / "events.log").touch(exist_ok=True)

    def _finish(self):
        self.restored = True
        try:
            self._undo.close()
        except BaseException:
            self.restored = False
            raise
        if self._pending is not None and self.restored:
            pending = self.game_dir / preflight.PENDING_RESTORE
            try:
                if pending.is_symlink() or pending.read_bytes() != self._pending:
                    raise OSError("Restoration marker changed during the run")
                pending.unlink()
            except OSError as exc:
                self.errors.append(f"Cannot clear {pending}: {exc}")
                self.restored = False

    def __exit__(self, exc_type, exc, tb):
        try:
            self._collect_logs()
        finally:
            self._finish()
        if self.interrupted:
            # An interrupt during a child wait is deferred until all restoration callbacks finish.
            raise KeyboardInterrupt
