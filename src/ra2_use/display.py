"""Read Windows session display state. Only an explicit request can keep the display on."""

import ctypes
from contextlib import contextmanager
from ctypes import wintypes as w
from itertools import count
from queue import Empty, SimpleQueue
from uuid import UUID

_CONTINUOUS = 0x80000000
_DISPLAY_REQUIRED = 0x00000002
_set_state = ctypes.WinDLL("kernel32").SetThreadExecutionState
_set_state.argtypes = [w.DWORD]
_set_state.restype = w.DWORD


@contextmanager
def keep_on(requested: bool):
    """Keep the request and its release on the coordinator thread, including for pairs."""
    if not requested:
        yield
        return
    previous = _set_state(_CONTINUOUS | _DISPLAY_REQUIRED)
    if not previous:
        raise RuntimeError("Windows refused the display power request")
    try:
        yield
    finally:
        if not _set_state(_CONTINUOUS | previous):
            raise RuntimeError("Cannot restore the previous display power request")


# PowerSettingRegisterNotification delivers an initial callback with the current
# value. A short-lived subscription avoids polling system-wide idle timers.
_SESSION_DISPLAY_STATUS = UUID("2b84c20e-ad23-4ddf-93db-05ffbd7efca5").bytes_le
_NOTIFY_CALLBACK = 2
_POWER_SETTING_CHANGE = 0x8013


class _Setting(ctypes.Structure):
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("length", w.DWORD), ("value", w.DWORD)]


_Callback = ctypes.WINFUNCTYPE(w.DWORD, w.LPVOID, w.DWORD, ctypes.POINTER(_Setting))


class _Subscription(ctypes.Structure):
    _fields_ = [("callback", _Callback), ("context", w.LPVOID)]


# Keep the callback address valid even if registration is interrupted or Windows
# fails to unregister. Late calls only carry a token, never a Python object pointer.
_tokens = count(1)
_pending: dict[int, SimpleQueue[int]] = {}


@_Callback
def _notify(token, kind, data):
    target = _pending.get(token)
    if target is not None and kind == _POWER_SETTING_CHANGE and data and data.contents.length == 4:
        if bytes(data.contents.guid) == _SESSION_DISPLAY_STATUS:
            target.put(data.contents.value)
    return 0


def status() -> str:
    """Read-only hint for preflight. A missing power service does not preclude capture."""
    try:
        power = ctypes.WinDLL("powrprof")
        register = power.PowerSettingRegisterNotification
        unregister = power.PowerSettingUnregisterNotification
    except (OSError, AttributeError):
        return "unknown"
    register.argtypes = [w.LPCVOID, w.DWORD, ctypes.POINTER(_Subscription), ctypes.POINTER(w.HANDLE)]
    register.restype = w.DWORD
    unregister.argtypes = [w.HANDLE]
    unregister.restype = w.DWORD
    token = next(_tokens)
    subscription = _Subscription(_notify, token)
    handle = w.HANDLE()
    value = "unknown"
    pending = SimpleQueue()
    try:
        _pending[token] = pending
        if not register(_SESSION_DISPLAY_STATUS, _NOTIFY_CALLBACK, subscription, handle):
            value = {0: "off", 1: "on", 2: "dimmed"}.get(pending.get(timeout=0.5), "unknown")
    except Empty:
        pass
    finally:
        _pending.pop(token, None)
        if handle.value and unregister(handle):
            value = "unknown"
    return value
