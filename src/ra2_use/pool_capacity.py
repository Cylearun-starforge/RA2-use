"""Read-only admission checks for one more single-player QA run."""

import ctypes
from ctypes import wintypes as w
from dataclasses import dataclass
from time import sleep

from . import pair_memory

_MIN_AVAILABLE_MIB, _MIN_COMMIT_MIB = pair_memory.SINGLE_LAUNCH_MINIMUMS
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(w.FILETIME)] * 3
_kernel32.GetSystemTimes.restype = w.BOOL


@dataclass(frozen=True)
class Capacity:
    available_mib: int
    commit_headroom_mib: int
    cpu_percent: float | None

    def blockers(self, max_cpu_percent: int) -> list[str]:
        """Equality passes each threshold. Unknown CPU use always blocks admission."""
        reasons = []
        if self.cpu_percent is None:
            reasons.append("cpu_unknown")
        elif self.cpu_percent > max_cpu_percent:
            reasons.append("cpu_busy")
        if self.available_mib < _MIN_AVAILABLE_MIB:
            reasons.append("low_memory")
        if self.commit_headroom_mib < _MIN_COMMIT_MIB:
            reasons.append("low_commit")
        return reasons

    def as_dict(self, max_cpu_percent: int) -> dict:
        return {
            "available_mib": self.available_mib,
            "commit_headroom_mib": self.commit_headroom_mib,
            "cpu_percent": self.cpu_percent,
            "max_cpu_percent": max_cpu_percent,
            "min_available_mib": _MIN_AVAILABLE_MIB,
            "min_commit_headroom_mib": _MIN_COMMIT_MIB,
            "blockers": self.blockers(max_cpu_percent),
        }


def _system_times() -> tuple[int, int, int]:
    times = [w.FILETIME() for _ in range(3)]
    if not _kernel32.GetSystemTimes(*(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    return tuple((t.dwHighDateTime << 32) | t.dwLowDateTime for t in times)


def _cpu_percent() -> float | None:
    try:
        before = _system_times()
        sleep(0.25)
        after = _system_times()
    except OSError:
        return None
    idle, kernel, user = (end - start for start, end in zip(before, after))
    # Windows includes idle time in kernel time. Reject inconsistent or stalled counters.
    total = kernel + user
    if not 0 <= idle <= kernel or user < 0 or total <= 0:
        return None
    return 100 * (total - idle) / total


def sample() -> Capacity:
    """Call outside the pool lock. Read current memory after the CPU sampling interval."""
    cpu = _cpu_percent()
    try:
        available, commit = pair_memory._memory_mib()
    except OSError:
        # Credit no memory on a failed read so a queued caller can retry safely.
        available, commit = 0, 0
    return Capacity(available, commit, cpu)
