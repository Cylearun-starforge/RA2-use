"""Memory admission, working set limits and optional per-game CPU affinity."""

import ctypes
from collections.abc import Callable
from ctypes import wintypes as w
from threading import Lock

_MIB = 1024**2
_WORKING_SET_MIB = 896
SINGLE_LAUNCH_MINIMUMS = (2000, 3300)
_LAUNCH_MINIMUMS = ((3200, 5500), SINGLE_LAUNCH_MINIMUMS)
_RUNNING_MINIMUMS = (768, 1100)
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_SET_INFORMATION = 0x0200
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_QUOTA_LIMITS_HARDWS_MAX_ENABLE = 0x00000004


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", w.DWORD),
        ("dwMemoryLoad", w.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
_kernel32.GlobalMemoryStatusEx.restype = w.BOOL
_kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_kernel32.OpenProcess.restype = w.HANDLE
_kernel32.SetProcessWorkingSetSizeEx.argtypes = [w.HANDLE, ctypes.c_size_t, ctypes.c_size_t, w.DWORD]
_kernel32.SetProcessWorkingSetSizeEx.restype = w.BOOL
_kernel32.GetProcessAffinityMask.argtypes = [w.HANDLE] + [ctypes.POINTER(ctypes.c_size_t)] * 2
_kernel32.GetProcessAffinityMask.restype = w.BOOL
_kernel32.SetProcessAffinityMask.argtypes = [w.HANDLE, ctypes.c_size_t]
_kernel32.SetProcessAffinityMask.restype = w.BOOL
_kernel32.CloseHandle.argtypes = [w.HANDLE]
_kernel32.CloseHandle.restype = w.BOOL


def _memory_mib() -> tuple[int, int]:
    status = _MemoryStatusEx(dwLength=ctypes.sizeof(_MemoryStatusEx))
    if not _kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError(ctypes.get_last_error())
    return status.ullAvailPhys // _MIB, status.ullAvailPageFile // _MIB


def _check_index(index: int) -> None:
    if type(index) is not int or index not in (0, 1):
        raise RuntimeError("Expected game index 0 or 1")


def _affinity(handle: int) -> tuple[int, int]:
    process, system = ctypes.c_size_t(), ctypes.c_size_t()
    if not _kernel32.GetProcessAffinityMask(handle, ctypes.byref(process), ctypes.byref(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    return process.value, system.value


class MemoryGuard:
    """One guard per pair. The coordinator polls it throughout startup and play."""

    def __init__(self):
        self._lock = Lock()
        self._pids: dict[int, int] = {}
        self._available: int | None = None
        self._commit: int | None = None

    def before_launch(self, index: int) -> None:
        _check_index(index)
        self._sample(*_LAUNCH_MINIMUMS[index])

    def before_instance(self) -> None:
        """Pool applicants reserve one new process rather than an entire pair."""
        self._sample(*SINGLE_LAUNCH_MINIMUMS)

    def check(self) -> None:
        self._sample(*_RUNNING_MINIMUMS)

    def _sample(self, min_available: int, min_commit: int) -> None:
        available, commit = _memory_mib()
        with self._lock:
            if self._available is None or available < self._available:
                self._available = available
            if self._commit is None or commit < self._commit:
                self._commit = commit
        if available < min_available or commit < min_commit:
            raise RuntimeError(
                f"Insufficient memory for paired games. Available {available} MiB (need {min_available}), "
                f"commit headroom {commit} MiB (need {min_commit})"
            )

    def observe_child(self, index: int, running_pid: Callable[[], int | None]) -> None:
        """Use GameProcess.running_pid from the verified launch, including at game.ready."""
        _check_index(index)
        with self._lock:
            pid = running_pid()
            if index in self._pids:
                if pid != self._pids[index]:
                    raise RuntimeError("Validated game process changed or exited during startup")
                return
            if pid is None:
                return  # GameProcess has not discovered a verified child yet.
            if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF or pid in self._pids.values():
                raise RuntimeError("Expected a distinct validated game process")
            handle = _kernel32.OpenProcess(_PROCESS_SET_QUOTA, False, pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                # Recheck the original live handle after opening the quota-only handle.
                if running_pid() != pid:
                    raise RuntimeError("Lost the validated game before setting its working set limit")
                if not _kernel32.SetProcessWorkingSetSizeEx(
                    handle, 64 * 1024, _WORKING_SET_MIB * _MIB, _QUOTA_LIMITS_HARDWS_MAX_ENABLE
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                self._pids[index] = pid
            finally:
                if not _kernel32.CloseHandle(handle):
                    raise ctypes.WinError(ctypes.get_last_error())

    def set_affinity(self, index: int, running_pid: Callable[[], int | None], mask: int) -> int:
        """Apply an explicitly requested CPU mask at game.ready and return the verified mask."""
        _check_index(index)
        if type(mask) is not int or not 0 < mask <= 0xFFFFFFFF or mask.bit_count() != 1:
            raise RuntimeError("Expected a 32-bit affinity mask selecting one logical processor")
        with self._lock:
            pid = self._pids.get(index)
            if pid is None or running_pid() != pid:
                raise RuntimeError("Cannot set affinity without the original validated game")
            access = _PROCESS_SET_INFORMATION | _PROCESS_QUERY_LIMITED_INFORMATION
            handle = _kernel32.OpenProcess(access, False, pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if running_pid() != pid:
                    raise RuntimeError("Lost the validated game before setting CPU affinity")
                current, system = _affinity(handle)
                if not mask & system:
                    raise RuntimeError(f"CPU affinity mask {mask} is unavailable")
                if current != mask:
                    if not _kernel32.SetProcessAffinityMask(handle, mask):
                        raise ctypes.WinError(ctypes.get_last_error())
                    current, _ = _affinity(handle)
                    if current != mask:
                        raise RuntimeError(f"CPU affinity mask is {current}, expected {mask}")
                return current
            finally:
                if not _kernel32.CloseHandle(handle):
                    raise ctypes.WinError(ctypes.get_last_error())

    def summary(self) -> dict:
        with self._lock:
            return {
                "min_available_mib": self._available,
                "min_commit_headroom_mib": self._commit,
                "working_set_limit_mib": _WORKING_SET_MIB,
            }
