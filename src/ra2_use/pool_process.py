"""Read-only process ownership checks for concurrent single-player QA runs."""

from pathlib import Path

from . import game_process, preflight, window
from .pair_check import _plain_name

_GAME_NAMES = ("syringe.exe", "gamemd.exe")
_DEFAULT_RECORDER = "recorder.exe"


def _recorder_name(name: str) -> str:
    name = name.lower()
    if (
        name in _GAME_NAMES or name != name.strip()
        or not _plain_name(name) or Path(name).suffix != ".exe" or len(name) > 255
        # A filename lost in tasklist's OEM output cannot be checked for other instances.
        or name.encode("oem", errors="replace").decode("oem") != name
    ):
        raise ValueError("Invalid QA recorder filename")
    return name


def capture(info, recorder, recorder_path: Path) -> list[dict]:
    """Return JSON-ready fingerprints of the launcher, game and recorder after recording.ready."""
    pids = (info.launcher.pid, info.pid, recorder.pid)
    if len(set(pids)) != 3:
        raise RuntimeError("Expected three distinct QA processes")

    def check_originals():
        if (
            info.launcher.poll() is not None or recorder.poll() is not None
            or info.running_pid() != info.pid or window.owner(info.hwnd) != info.pid
        ):
            raise RuntimeError("Lost a QA process or game window before registration")

    # Check the original handles on both sides of the PID-based queries.
    check_originals()
    result = []
    recorder_name = _recorder_name(recorder_path.name)
    for pid, name in zip(pids, (*_GAME_NAMES, recorder_name)):
        identity = game_process.live_identity(pid)
        if not identity or identity[0] != name or not identity[1]:
            raise RuntimeError(f"Cannot confirm live {name} process {pid}")
        result.append({"pid": pid, "name": name, "birth": identity[1]})
    if recorder_name != _DEFAULT_RECORDER:
        result[-1]["role"] = "recorder"
    check_originals()
    return result


def unexpected(registered: list[dict], recorder_path: Path) -> list[int]:
    """Return unowned QA PIDs. Siblings may already have stopped since registration."""
    expected = {}
    names = {*_GAME_NAMES, _DEFAULT_RECORDER, _recorder_name(recorder_path.name)}
    extra_recorders = set()
    if not isinstance(registered, list):
        raise ValueError("Expected a list of registered QA processes")
    for item in registered:
        if not isinstance(item, dict) or item.keys() - {"role"} != {"pid", "name", "birth"}:
            raise ValueError("Malformed QA process registration")
        pid, name, birth = item["pid"], item["name"], item["birth"]
        if (
            type(pid) is not int or not 0 < pid <= 0xFFFFFFFF or pid in expected
            or not isinstance(name, str)
            or type(birth) is not int or not 0 < birth < 2**64
        ):
            raise ValueError("Invalid or duplicate QA process registration")
        name = name.lower()
        if "role" in item:
            if item["role"] != "recorder":
                raise ValueError("Invalid QA process role")
            if _recorder_name(name) not in names:
                extra_recorders.add(name)
        elif name not in names:
            raise ValueError("Unknown QA process name")
        expected[pid] = (name, birth)

    unmatched = []
    for pid, name in preflight.qa_processes(recorder_path, *sorted(extra_recorders)).items():
        if pid in expected and name.lower() == expected[pid][0]:
            try:
                if game_process.live_identity(pid) == expected[pid]:
                    continue
            except OSError:
                # Exit between tasklist and OpenProcess is safe to retry on the next poll.
                pass
        unmatched.append(pid)
    return sorted(unmatched)
