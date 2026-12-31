"""Read-only configuration and admission checks for independent single-player QA slots."""

import ctypes
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .pair_check import (
    _check_copy,
    _check_debug,
    _check_spawner,
    _entry,
    _ini_name,
    _plain_name,
    _root,
    require_separate,
)
from .preflight import PENDING_RESTORE
from .staging import _LOGS

_DEFAULT_INI = "RA2MD.ini"
_BACKUP = re.compile(r"^\.(.+)\.[0-9a-f]{32}\.bak$", re.I)


class PendingRestore(ValueError):
    """An interrupted worker may have left this copy staged."""


@dataclass(frozen=True)
class Slot:
    name: str
    game: Path
    ini: str
    multi: bool


@dataclass(frozen=True)
class PoolConfig:
    path: Path
    slots: tuple[Slot, ...]
    max_parallel: int
    max_cpu_percent: int


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate pool configuration key: {key!r}")
        result[key] = value
    return result


def _fields(data: object, label: str, required: set[str], optional: set[str]) -> None:
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object for {label}")
    if missing := required - data.keys():
        raise ValueError(f"Missing {label} fields: {sorted(missing)}")
    if unknown := data.keys() - required - optional:
        raise ValueError(f"Unknown {label} fields: {sorted(unknown)}")


def _integer(key: str, value: object, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"Expected integer {key} in 1..{maximum}")
    return value


def _without_alias(path: Path, resolved: Path) -> Path:
    if resolved != Path(os.path.abspath(path)):
        raise ValueError(f"Refusing a Windows path alias: {path}")
    return resolved


def _directory(path: Path, *, base: Path | None = None) -> Path:
    # Joining a drive-relative path to a base can silently change its meaning.
    if path.anchor and not path.is_absolute():
        raise ValueError(f"Ambiguous local path: {path}")
    if not path.is_absolute():
        path = (base or Path.cwd()) / path
    if os.name == "nt":
        if not re.fullmatch("[A-Za-z]:", path.drive):
            raise ValueError(f"Expected a local drive path: {path}")
        # Exclude mapped network drives even if they have an ordinary drive letter.
        if ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6):
            raise ValueError(f"Expected a local volume: {path}")
    # Check components that abspath would remove before _root can inspect them.
    if ".." in path.parts:
        for part in (*reversed(path.parents), path):
            if part.name == "..":
                _without_alias(part.parent, _root(part.parent))
    return _without_alias(path, _root(path))


def _config_file(path: Path) -> Path:
    if not _plain_name(path.name):
        raise ValueError(f"Ambiguous pool configuration filename: {path}")
    path = _directory(path.parent) / path.name
    info = _entry(path)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular pool configuration file without hard links: {path}")
    return _without_alias(path, path.resolve(strict=True))


def _validate_ini(ini: str) -> None:
    if not isinstance(ini, str) or not _ini_name(ini):
        raise ValueError("Expected a plain slot INI filename")


def load_config(path: Path) -> PoolConfig:
    """Check pool structure and root ownership without enumerating potentially busy games."""
    path = _config_file(path)
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
    _fields(data, "pool", {"version", "slots"}, {"max_parallel", "max_cpu_percent"})
    _integer("version", data["version"], 1)
    entries = data["slots"]
    if not isinstance(entries, list) or not entries:
        raise ValueError("Expected a non-empty slots array")
    parallel = _integer("max_parallel", data.get("max_parallel", min(2, len(entries))), len(entries))
    cpu = _integer("max_cpu_percent", data.get("max_cpu_percent", 80), 100)
    names = set()
    slots = []
    for index, entry in enumerate(entries):
        _fields(entry, f"slots[{index}]", {"name", "game"}, {"ini"})
        name = entry["name"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", name):
            raise ValueError(f"Invalid slot name: {name!r}")
        if not _plain_name(name) or name.lower() in names:
            raise ValueError(f"Reserved or duplicate slot name: {name!r}")
        names.add(name.lower())
        ini = entry.get("ini", _DEFAULT_INI)
        _validate_ini(ini)
        if not isinstance(entry["game"], str) or not entry["game"]:
            raise ValueError(f"Expected a game directory for slot {name}")
        game = _directory(Path(entry["game"]), base=path.parent)
        if not game.is_dir():
            raise ValueError(f"Missing game directory for slot {name}: {game}")
        slots.append(Slot(name, game, ini, index != 0))
    require_separate([path, *(slot.game for slot in slots)])
    return PoolConfig(path, tuple(slots), parallel, cpu)


def ensure_restored(slot: Slot) -> None:
    """Check just the paths that can retain unfinished work, including for pool status."""
    game = slot.game
    for name in (PENDING_RESTORE, "RA2Use.dll"):
        if (game / name).exists():
            raise PendingRestore(f"Check and restore slot {slot.name} before reuse: {name} is present")
    # A failed undo can leave only an isolated INI or log after removing the DLL.
    originals = {game / name for name in (*_LOGS, "spawn.ini", "ddraw.ini")}
    for parent in {p.parent for p in originals}:
        try:
            if not stat.S_ISDIR(_entry(parent).st_mode):
                raise ValueError(f"Expected a directory: {parent}")
        except FileNotFoundError:
            continue
        for path in parent.glob(".*.bak"):
            match = _BACKUP.fullmatch(path.name)
            if match and (path.parent / match[1]) in originals:
                raise PendingRestore(f"Check and restore slot {slot.name} before reuse: {path.name}")


def check_slot(slot: Slot) -> None:
    """Inspect only the reserved, idle copy. The first slot keeps its original Spawner."""
    game = _directory(slot.game)
    _validate_ini(slot.ini)
    ensure_restored(slot)
    _check_copy(game)
    if slot.multi:
        _check_spawner(game, f"Slot {slot.name}")
    active = game / slot.ini
    default = game / _DEFAULT_INI
    if slot.multi or active != default or active.exists():
        if not active.is_file():
            raise ValueError(f"Expected an existing slot INI file: {active}")
        _without_alias(active, active.resolve(strict=True))
        _check_debug(active, require_multi=slot.multi)
    if active != default and default.exists():
        _check_debug(default, require_multi=False)


def check_output(config: PoolConfig, out: Path) -> Path:
    """Check proposed Evidence at reservation and again before staging. Never create it here."""
    out = _directory(out)
    require_separate([config.path, *(slot.game for slot in config.slots), out])
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"Evidence directory must be empty: {out}")
    return out
