"""Read-only isolation and Spawner checks for concurrent single-player QA runs."""

import hashlib
import os
import re
import stat
from functools import cache
from itertools import combinations
from pathlib import Path, PureWindowsPath

from .staging import _LOGS

# Unpacked DLLs in CnCNet-Spawner-v0.0.0.{17,18}.zip (regular builds only).
# https://github.com/CnCNet/yrpp-spawner/releases
_SPAWNER_SHA256 = {
    227328: "d29b0d75b5da24b556f194d1e79438974c32fcfa66bb5d4ce9c5575d57064043",
    258048: "570233c6fa2c3c69540b505b39eeb705cb86ca5b7e245ddf19335d57bfce8be5",
}


def _plain_name(name: str) -> bool:
    return (
        bool(re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+', name))
        and not name.endswith((" ", "."))
        and not (os.path.isreserved(name) if hasattr(os.path, "isreserved") else PureWindowsPath(name).is_reserved())
    )


def _ini_name(name: str) -> bool:
    return _plain_name(name) and Path(name).suffix.lower() == ".ini"


def _entry(path: Path) -> os.stat_result:
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError(f"Refusing reparse point: {path}")
    return info


def _root(path: Path) -> Path:
    # Inspect the original spelling before resolve() hides junctions in the parent chain.
    parts = path.parts[1:] if path.anchor else path.parts
    if any(not _plain_name(name) for name in parts if name != ".."):
        raise ValueError(f"Ambiguous Windows directory name: {path}")
    path = Path(os.path.abspath(path))
    for component in (*reversed(path.parents), path):
        try:
            if not stat.S_ISDIR(_entry(component).st_mode):
                raise ValueError(f"Expected a directory: {component}")
        except FileNotFoundError:
            break
    return path.resolve()


def require_separate(paths: list[Path]) -> None:
    """Reject nested or aliased roots, including directories that have yet to be created."""
    # Match samefile() across drive aliases. Cache each ancestor for this admission check only.
    @cache
    def identity(path: Path):
        try:
            info = path.stat()
        except FileNotFoundError:
            if path == path.parent:
                return path
            return identity(path.parent), os.path.normcase(path.name)
        return info.st_dev, info.st_ino

    roots = [(p, identity(p), {identity(a) for a in p.parents}) for p in paths]
    for (left, a, parents_a), (right, b, parents_b) in combinations(roots, 2):
        if a == b or a in parents_b or b in parents_a:
            raise ValueError(f"Game and Evidence directories must not overlap: {left}, {right}")


def _check_copy(root: Path) -> None:
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            info = _entry(path)
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
            elif not stat.S_ISREG(info.st_mode):
                raise ValueError(f"Expected a regular file: {path}")
            elif info.st_nlink > 1:
                raise ValueError(f"Game copy contains a hard link: {path}")
    for name in ("Debug", "RA2Use"):
        if (root / name).is_file():
            raise ValueError(f"Expected a directory: {root / name}")
    for name in (*_LOGS, "ddraw.ini", "spawn.ini"):
        if (root / name).is_dir():
            raise ValueError(f"Expected a file: {root / name}")


def _check_debug(path: Path, *, require_multi: bool) -> None:
    # Only the ASCII options in [Debug] matter. Mods use different encodings elsewhere.
    data = path.read_bytes().removeprefix(b"\xef\xbb\xbf")
    if b"\0" in data or b"\x1a" in data:
        raise ValueError(f"Ambiguous INI encoding or end of file: {path}")
    debug = seen = False
    settings = {}
    for line in data.splitlines():
        entry = line.partition(b";")[0].strip().lower()
        if not entry:
            continue
        if entry.startswith(b"["):
            if not re.fullmatch(rb"\[[^\[\]]+\]", entry):
                raise ValueError(f"Malformed section in {path}")
            debug = entry[1:-1].strip() == b"debug"
            if debug and (seen or entry != b"[debug]"):
                raise ValueError(f"Duplicate or ambiguous [Debug] section in {path}")
            seen |= debug
        elif debug:
            key, equal, value = entry.partition(b"=")
            key = key.strip()
            if not equal or not key or key in settings:
                raise ValueError(f"Duplicate or malformed [Debug] setting in {path}")
            settings[key] = value.strip()
    if settings.get(b"forcemultiplayer", b"false") not in (b"false", b"no", b"0"):
        raise ValueError(f"Refusing [Debug] ForceMultiplayer in {path}")
    if require_multi and settings.get(b"skipcreateappmutex") != b"true":
        raise ValueError(f"Expected [Debug] SkipCreateAppMutex=true in {path}")


def _check_spawner(game: Path, label: str) -> None:
    if (game / "cncnet5.dll").exists():
        raise ValueError(f"{label} cannot combine cncnet5.dll with CnCNet-Spawner.dll")
    dll = game / "CnCNet-Spawner.dll"
    expected = _SPAWNER_SHA256.get(dll.stat().st_size)
    if not expected or hashlib.sha256(dll.read_bytes()).hexdigest() != expected:
        raise ValueError(f"{label} requires regular CnCNet-Spawner.dll 0.0.0.17 or 0.0.0.18")


def check_pair(first: Path, second: Path, out: Path, *, second_ini: str = "RA2MD.ini") -> None:
    """Check isolation and the second game's multi-instance prerequisites before staging."""
    if not _ini_name(second_ini):
        raise ValueError("Expected a plain second-game INI filename")
    first, second, out = (_root(p) for p in (first, second, out))
    require_separate([first, second, out])
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"Evidence directory must be empty: {out}")
    for game in (first, second):
        _check_copy(game)
    _check_spawner(second, "Second game")
    active = second / second_ini
    _check_debug(active, require_multi=True)
    for default in (first / "RA2MD.ini", second / "RA2MD.ini"):
        if default != active and default.exists():
            _check_debug(default, require_multi=False)
