"""Machine-wide launch guard for single-player QA runs."""

import ctypes
from contextlib import contextmanager
from ctypes import wintypes

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_ERROR_ALREADY_EXISTS = 183
_ERROR_FILE_NOT_FOUND = 2
_SYNCHRONIZE = 0x00100000
RUN_LOCK = r"Global\RA2-use.QA-run"


def exists(name: str) -> bool:
    """Check a live registration without creating one or waiting on its owner."""
    handle = _kernel32.OpenMutexW(_SYNCHRONIZE, False, name)
    if not handle:
        error = ctypes.get_last_error()
        if error == _ERROR_FILE_NOT_FOUND:
            return False
        raise ctypes.WinError(error)
    _kernel32.CloseHandle(handle)
    return True


@contextmanager
def hold(name: str):
    """Keep a name live until cleanup or process death. Yield whether we created it."""
    ctypes.set_last_error(0)
    handle = _kernel32.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield ctypes.get_last_error() != _ERROR_ALREADY_EXISTS
    finally:
        _kernel32.CloseHandle(handle)


@contextmanager
def exclusive_run():
    with hold(RUN_LOCK) as created:
        if not created:
            raise RuntimeError("Cannot launch while another QA run is active on this machine")
        yield
