"""Keep the handle of the game started by this QA run's Syringe process."""

import ctypes
from ctypes import wintypes as w
from pathlib import Path

_QUERY = 0x1000  # PROCESS_QUERY_LIMITED_INFORMATION
_SYNC_TERMINATE = 0x00100001
_WAIT_TIMEOUT = 258
_TH32CS_SNAPPROCESS = 2


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", w.DWORD),
        ("cntUsage", w.DWORD),
        ("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", w.DWORD),
        ("cntThreads", w.DWORD),
        ("th32ParentProcessID", w.DWORD),
        ("pcPriClassBase", w.LONG),
        ("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * 260),
    ]


_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_kernel32.OpenProcess.restype = w.HANDLE
_kernel32.CloseHandle.argtypes = [w.HANDLE]
_kernel32.GetProcessTimes.argtypes = [w.HANDLE] + [ctypes.POINTER(w.FILETIME)] * 4
_kernel32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
_kernel32.CreateToolhelp32Snapshot.restype = w.HANDLE
_kernel32.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(_ProcessEntry)]
_kernel32.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_ProcessEntry)]
_kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
_kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
_kernel32.WaitForSingleObject.restype = w.DWORD
_kernel32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]


def _created(handle):
    times = [w.FILETIME() for _ in range(4)]
    if not _kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime


def live_identity(pid: int) -> tuple[str, int] | None:
    """Read the image name and creation FILETIME from the same live process handle."""
    if type(pid) is not int or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError("Expected a valid process ID")
    handle = _kernel32.OpenProcess(_QUERY | 0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        path = ctypes.create_unicode_buffer(32768)
        length = w.DWORD(len(path))
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        birth = _created(handle)
        if _kernel32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT:
            return Path(path.value).name.lower(), birth
        return None
    finally:
        if not _kernel32.CloseHandle(handle):
            raise ctypes.WinError(ctypes.get_last_error())


def _game_children(parent):
    snapshot = _kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        found = []
        more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.th32ParentProcessID == parent and entry.szExeFile.lower() == "gamemd.exe":
                found.append(entry.th32ProcessID)
            more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return found
    finally:
        _kernel32.CloseHandle(snapshot)


class GameProcess:
    """Trust neither a saved PID nor a process-list entry after the original process exits."""

    def __init__(self, image: Path):
        self.image = image
        self.pid = None
        self._handle = None

    def running_pid(self):
        if self._handle and _kernel32.WaitForSingleObject(self._handle, 0) == _WAIT_TIMEOUT:
            return self.pid

    def discover(self, launcher):
        """Locate the unique game child while the Control DLL is still starting."""
        if not self._handle:
            children = _game_children(launcher.pid)
            if len(children) == 1:
                self.acquire(launcher, children[0])

    def acquire(self, launcher, pid):
        if self._handle:
            return pid == self.running_pid()
        if not 0 < pid <= 0xFFFFFFFF:
            return False
        handle = _kernel32.OpenProcess(_QUERY | _SYNC_TERMINATE, False, pid)
        if not handle:
            return False
        try:
            # Check parentage while holding the handle, then check liveness again.
            if _game_children(launcher.pid) != [pid]:
                return False
            parent = _kernel32.OpenProcess(_QUERY, False, launcher.pid)
            if not parent:
                return False
            try:
                if _created(handle) < _created(parent):
                    return False
            finally:
                _kernel32.CloseHandle(parent)
            path = ctypes.create_unicode_buffer(32768)
            length = w.DWORD(len(path))
            if not _kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(length)):
                return False
            if Path(path.value) != self.image or _kernel32.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
                return False
            self.pid, self._handle = pid, handle
            return True
        finally:
            if not self._handle:
                _kernel32.CloseHandle(handle)

    def stop(self) -> bool:
        """Wait for shutdown and report whether the game required forced termination."""
        handle = self._handle
        if not handle:
            return False
        result = _kernel32.WaitForSingleObject(handle, 10000)
        forced = result == _WAIT_TIMEOUT
        if forced:
            if not _kernel32.TerminateProcess(handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            result = _kernel32.WaitForSingleObject(handle, 5000)
        if result != 0:
            raise OSError(f"Failed waiting for gamemd.exe (status {result})")
        return forced

    def close(self):
        if self._handle:
            _kernel32.CloseHandle(self._handle)
            self._handle = None
