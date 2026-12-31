"""Read-only compatibility checks shared by doctor and run."""

import csv
import struct
import subprocess
import zlib
from pathlib import Path


def inspect_engine(game: Path) -> dict:
    path = game / "gamemd.exe"
    guidance = "Use standard YR 1.001 gamemd.exe with Syringe.exe in the same directory."
    if not path.is_file():
        other = next((name for name in ("gamemd-spawn.exe", "game.exe") if (game / name).is_file()), None)
        reason = f"Unsupported {other}" if other else "Missing gamemd.exe"
        raise ValueError(f"{reason}. {guidance}")
    size = path.stat().st_size
    if size != 0x497110:
        raise ValueError(f"gamemd.exe size {size:#x} differs from 0x497110. {guidance}")
    data = path.read_bytes()
    pe = int.from_bytes(data[0x3C:0x40], "little")
    if len(data) != size or data[:2] != b"MZ" or pe + 24 > len(data) or data[pe : pe + 4] != b"PE\0\0":
        raise ValueError(f"Invalid gamemd.exe PE header. {guidance}")
    stamp = struct.unpack_from("<I", data, pe + 8)[0]
    if stamp != 0x3BDF544E:
        raise ValueError(f"gamemd.exe PE timestamp 0x{stamp:08X} differs from 0x3BDF544E. {guidance}")
    crc = zlib.crc32(data)
    if crc not in (0x54CC0A13, 0x89B510CE):
        raise ValueError(f"Unsupported gamemd.exe CRC32 0x{crc:08X}. {guidance}")
    return {"size": size, "timestamp": f"0x{stamp:08X}", "crc32": f"0x{crc:08X}"}


QA_MARKER_BYTES = "COMMANDLINK_QA_RUN".encode("utf-16-le")
PENDING_RESTORE = ".RA2Use.pending"

_ALLOWED_SPAWN_SECTIONS = {
    "settings",
    "spawnlocations",
    "housecountries",
    "housecolors",
    "househandicaps",
    "statistics",
}
_NETWORK_KEYS = (
    "address",
    "connect",
    "host",
    "ip",
    "ishost",
    "listen",
    "lobby",
    "multiplayer",
    "network",
    "peer",
    "port",
    "protocol",
    "server",
    "tunnel",
    "useudp",
    "usenat",
)


def qa_processes(recorder: Path | None = None, *extra_recorders: str) -> dict[int, str]:
    """Take one snapshot including recorder filenames registered by other pool members."""
    names = {"gamemd.exe", "syringe.exe", "recorder.exe"}
    if recorder is not None:
        names.add(recorder.name.lower())
    names.update(name.lower() for name in extra_recorders)
    out = subprocess.check_output(
        ["tasklist", "/FO", "CSV", "/NH"],
        text=True,
        encoding="oem",
        errors="replace",
        timeout=15,
    )
    if not out.strip():
        raise ValueError("Empty tasklist output")
    found = {}
    for row in csv.reader(out.splitlines(), strict=True):
        if len(row) != 5 or not row[0].strip() or not row[1].isdigit():
            raise ValueError("Malformed tasklist output")
        name = row[0].strip()
        if name.lower() in names:
            pid = int(row[1])
            if not 0 < pid <= 0xFFFFFFFF or pid in found:
                raise ValueError("Invalid or duplicate QA process ID in tasklist output")
            found[pid] = name
    return found


def _validate_and_patch_spawn_ini(
    raw_bytes: bytes, *, game_speed: int = 4, unit_count: int = 6, player_side: int | None = None
) -> tuple[bytes, int]:
    text = raw_bytes.decode("utf-8-sig", errors="surrogateescape")
    section = ""
    sections = set()
    settings: dict[str, str] = {}

    for raw_line in text.splitlines():
        s = raw_line.partition(";")[0].strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            if section not in _ALLOWED_SPAWN_SECTIONS:
                raise ValueError(f"Refusing non-skirmish section [{section}]")
            if section in sections:
                raise ValueError(f"Duplicate section [{section}]")
            sections.add(section)
            continue
        if not section or s.startswith("[") or "=" not in s or "\0" in s:
            raise ValueError("Malformed spawn.ini setting")
        k, _, v = s.partition("=")
        key = k.strip().lower()
        if key.startswith(_NETWORK_KEYS):
            raise ValueError(f"Refusing network setting {k.strip()}")
        if section == "settings":
            if key in settings:
                raise ValueError(f"Duplicate setting {key}")
            settings[key] = v.strip()

    if settings.get("scenario", "").lower() != "spawnmap.ini":
        raise ValueError(f"Expected Scenario=spawnmap.ini, got {settings.get('scenario')!r}")
    if settings.get("playercount") != "1":
        raise ValueError(f"Expected PlayerCount=1, got {settings.get('playercount')!r}")
    if settings.get("isspectator", "false").lower() != "false":
        raise ValueError("Refusing spectator spawn.ini")
    if settings.get("forcemultiplayer", "false").lower() not in {"false", "no", "0", "off"}:
        raise ValueError("Refusing ForceMultiplayer in single-player spawn.ini")
    ai_text = settings.get("aiplayers", "")
    if ai_text not in tuple("01234567"):
        raise ValueError(f"Expected AIPlayers in 0..7, got {ai_text!r}")
    ai_count = int(ai_text)

    updates = {"gamespeed": str(int(game_speed)), "unitcount": str(int(unit_count))}
    if player_side is not None:
        if not (0 <= int(player_side) <= 5):
            raise ValueError("playerSide must be 0..5")
        updates["side"] = str(int(player_side))

    return _patch_section(raw_bytes, "settings", updates), ai_count


def _patch_section(raw: bytes, section: str, updates: dict[str, str]) -> bytes:
    """Keep the mod's other renderer options, comments, encoding and line endings."""
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw.decode("utf-8-sig", errors="surrogateescape")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    start = None
    end = len(lines)
    pending = updates.copy()
    for i, line in enumerate(lines):
        entry = line.partition(";")[0].strip()
        if entry.startswith("[") and entry.endswith("]"):
            if start is not None:
                end = i
                break
            if entry[1:-1].strip().lower() == section:
                start = i
            continue
        name, equal, _ = entry.partition("=")
        key = name.strip().lower()
        if start is not None and equal and key in updates:
            lines[i] = f"{name.strip()}={updates[key]}"
            pending.pop(key, None)
    if start is None:
        lines.append(f"[{section}]")
        end += 1
    lines[end:end] = [f"{key}={value}" for key, value in pending.items()]
    trail = newline if text.endswith(("\r", "\n")) else ""
    return bom + (newline.join(lines) + trail).encode("utf-8", errors="surrogateescape")


def _window_settings(raw: bytes) -> tuple[bytes, dict]:
    settings = {}
    in_ddraw = False
    found = False
    for line in raw.decode("utf-8-sig", errors="surrogateescape").splitlines():
        entry = line.partition(";")[0].strip()
        if entry.startswith("[") and entry.endswith("]"):
            in_ddraw = entry[1:-1].strip().lower() == "ddraw"
            if in_ddraw and found:
                raise ValueError("Duplicate [ddraw] section")
            found |= in_ddraw
        elif in_ddraw and "=" in entry:
            key, _, value = entry.partition("=")
            settings[key.strip().lower()] = value.strip().lower()
    enabled = ("true", "yes", "1", "on")
    windowed = settings.get("windowed") in enabled and settings.get("fullscreen") not in enabled
    try:
        width = int(settings.get("width", "0"))
        height = int(settings.get("height", "0"))
    except ValueError:
        width = height = 0
    patch = not (windowed and width > 0 and height > 0)
    status = dict(present=True, windowed=windowed, width=width, height=height, will_stage=patch)
    if not patch:
        return raw, status
    updates = dict(windowed="true", fullscreen="false", border="true", width="1280", height="720")
    return _patch_section(raw, "ddraw", updates), status


class Inspection:
    """Check all prerequisites before staging and retain the exact bytes checked."""

    def __init__(
        self,
        game: Path,
        dll: Path,
        recorder: Path,
        *,
        game_speed=4,
        unit_count=6,
        player_side=None,
        check_processes=True,
    ):
        errors = []
        self.report = {
            "game_dir": str(game),
            "syringe": str(game / "Syringe.exe"),
            "extensions": sorted(p.name for p in game.glob("*.dll") if p.is_file()),
            "control_dll": str(dll),
            "recorder": str(recorder),
            "ddraw": {"present": False, "will_stage": False},
            "errors": errors,
        }
        if check_processes:
            try:
                procs = list(qa_processes(recorder).values())
                if procs:
                    errors.append(f"Refusing to stage while processes are running: {procs}")
            except (OSError, ValueError, csv.Error, subprocess.SubprocessError) as exc:
                errors.append(f"Failed to list running processes: {exc}")
        for path in (game / "Syringe.exe", game / "spawnmap.ini", recorder):
            if not path.is_file():
                errors.append(f"Missing file: {path}")
        if (game / "RA2Use.dll").exists():
            errors.append(f"{game / 'RA2Use.dll'} already exists")
        if (game / PENDING_RESTORE).exists():
            errors.append(f"Verify and restore the previous pool run first: {game / PENDING_RESTORE}")
        try:
            self.report["engine"] = inspect_engine(game)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
        try:
            self.dll = dll.read_bytes()
            if QA_MARKER_BYTES not in self.dll:
                errors.append(f"Control DLL lacks COMMANDLINK_QA_RUN marker: {dll}")
        except OSError as exc:
            errors.append(f"Cannot read Control DLL: {exc}")
        try:
            self.spawn = (game / "spawn.ini").read_bytes()
            self.patched_spawn, ai_count = _validate_and_patch_spawn_ini(
                self.spawn, game_speed=game_speed, unit_count=unit_count, player_side=player_side
            )
            self.report["spawn"] = {"ai_players": ai_count}
        except (OSError, ValueError) as exc:
            errors.append(f"spawn.ini: {exc}")
        self.ddraw = self.patched_ddraw = None
        try:
            path = game / "ddraw.ini"
            if path.exists():
                self.ddraw = path.read_bytes()
                self.patched_ddraw, self.report["ddraw"] = _window_settings(self.ddraw)
        except (OSError, ValueError) as exc:
            errors.append(f"ddraw.ini: {exc}")
