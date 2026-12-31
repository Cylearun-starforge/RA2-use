"""Exercise pair resource limits with synthetic counters and short-lived Python children."""

import ctypes
import subprocess
import sys
from ctypes import wintypes as w
from unittest.mock import Mock, call

import pytest

from ra2_use import pair_memory


@pytest.fixture
def kernel(monkeypatch):
    fake = Mock(spec=[
        "GlobalMemoryStatusEx", "OpenProcess", "SetProcessWorkingSetSizeEx", "CloseHandle",
        "GetProcessAffinityMask", "SetProcessAffinityMask",
    ])
    fake.OpenProcess.return_value = 123
    fake.SetProcessWorkingSetSizeEx.return_value = True
    fake.SetProcessAffinityMask.return_value = True
    fake.CloseHandle.return_value = True
    monkeypatch.setattr(pair_memory, "_kernel32", fake)
    return fake


@pytest.mark.parametrize("index,available,commit", [(0, 3200, 5500), (1, 2000, 3300), (None, 768, 1100)])
def test_thresholds_include_boundary_and_record_both_low_points(kernel, index, available, commit):
    guard = pair_memory.MemoryGuard()
    assert guard.summary()["min_available_mib"] is None

    def sample(free, headroom):
        def read(pointer):
            status = pointer._obj
            assert status.dwLength == 64
            status.ullAvailPhys = free * 1024**2
            status.ullAvailPageFile = headroom * 1024**2
            return True

        kernel.GlobalMemoryStatusEx.side_effect = read
        if index is None:
            guard.check()
        else:
            guard.before_launch(index)

    sample(available, commit)
    with pytest.raises(RuntimeError, match="MiB"):
        sample(available - 1, commit + 100)
    with pytest.raises(RuntimeError, match="MiB"):
        sample(available + 100, commit - 1)
    assert guard.summary() == {
        "min_available_mib": available - 1,
        "min_commit_headroom_mib": commit - 1,
        "working_set_limit_mib": 896,
    }


def test_no_cap_before_discovery_and_only_one_call_per_child(kernel):
    guard = pair_memory.MemoryGuard()
    guard.observe_child(0, lambda: None)
    kernel.OpenProcess.assert_not_called()
    for index, pid in [(0, 77), (0, 77), (1, 88), (1, 88)]:
        guard.observe_child(index, lambda: pid)
    assert kernel.OpenProcess.call_args_list == [call(0x0100, False, 77), call(0x0100, False, 88)]
    assert kernel.SetProcessWorkingSetSizeEx.call_args_list == [call(123, 65536, 896 * 1024**2, 4)] * 2
    assert kernel.CloseHandle.call_args_list == [call(123)] * 2
    for index, pid in [(0, 88), (1, 99), (1, None)]:
        with pytest.raises(RuntimeError):
            guard.observe_child(index, lambda: pid)
    assert kernel.OpenProcess.call_count == 2


def test_rejects_same_process_for_both_games(kernel):
    guard = pair_memory.MemoryGuard()
    guard.observe_child(0, lambda: 77)
    with pytest.raises(RuntimeError):
        guard.observe_child(1, lambda: 77)
    kernel.OpenProcess.assert_called_once()


@pytest.mark.parametrize("index", [-1, 2, True])
def test_invalid_game_index_cannot_change_another_limit(kernel, index):
    guard = pair_memory.MemoryGuard()
    with pytest.raises(RuntimeError):
        guard.before_launch(index)
    with pytest.raises(RuntimeError):
        guard.observe_child(index, lambda: 77)
    assert not kernel.mock_calls


@pytest.mark.parametrize("pid", [0, -1, 2**32 + 77, True])
def test_rejects_invalid_pid_before_conversion_to_dword(kernel, pid):
    with pytest.raises(RuntimeError):
        pair_memory.MemoryGuard().observe_child(0, lambda: pid)
    kernel.OpenProcess.assert_not_called()


@pytest.mark.parametrize("pid", [None, 88])
def test_rechecks_original_handle_after_opening_quota_handle(kernel, pid):
    running_pid = Mock(side_effect=[77, pid])
    with pytest.raises(RuntimeError):
        pair_memory.MemoryGuard().observe_child(0, running_pid)
    kernel.OpenProcess.assert_called_once_with(0x0100, False, 77)
    kernel.SetProcessWorkingSetSizeEx.assert_not_called()
    kernel.CloseHandle.assert_called_once_with(123)


@pytest.mark.parametrize(
    "api", ["GlobalMemoryStatusEx", "OpenProcess", "SetProcessWorkingSetSizeEx", "CloseHandle"]
)
def test_win32_failures_abort_and_release_only_owned_handles(kernel, api):
    getattr(kernel, api).return_value = 0
    guard = pair_memory.MemoryGuard()
    with pytest.raises(OSError):
        if api == "GlobalMemoryStatusEx":
            guard.check()
        else:
            guard.observe_child(0, lambda: 77)
    if api in ("SetProcessWorkingSetSizeEx", "CloseHandle"):
        kernel.CloseHandle.assert_called_once_with(123)
    else:
        kernel.CloseHandle.assert_not_called()


@pytest.fixture
def observed(kernel):
    guard = pair_memory.MemoryGuard()
    guard.observe_child(1, lambda: 88)
    kernel.GetProcessAffinityMask.assert_not_called()
    kernel.SetProcessAffinityMask.assert_not_called()
    kernel.reset_mock()
    return guard


def _affinity_reader(*masks, system=15):
    values = iter(masks)

    def read(handle, process, available):
        assert handle == 123
        process._obj.value = next(values)
        available._obj.value = system
        return True

    return read


@pytest.mark.parametrize("initial", [1, 4])
def test_affinity_changes_only_a_different_mask_and_reads_back_the_result(kernel, observed, initial):
    kernel.GetProcessAffinityMask.side_effect = _affinity_reader(initial, 4)
    assert observed.set_affinity(1, lambda: 88, 4) == 4
    kernel.OpenProcess.assert_called_once_with(0x1200, False, 88)
    assert kernel.GetProcessAffinityMask.call_count == (1 if initial == 4 else 2)
    if initial == 4:
        kernel.SetProcessAffinityMask.assert_not_called()
    else:
        kernel.SetProcessAffinityMask.assert_called_once_with(123, 4)
    kernel.CloseHandle.assert_called_once_with(123)


@pytest.mark.parametrize("mask", [0, -1, 3, True, 1 << 32, None])
def test_affinity_rejects_invalid_32_bit_masks_before_open(kernel, observed, mask):
    with pytest.raises(RuntimeError):
        observed.set_affinity(1, lambda: 88, mask)
    kernel.OpenProcess.assert_not_called()


@pytest.mark.parametrize("index,pid", [(0, 88), (1, None), (1, 77)])
def test_affinity_requires_the_observed_game(kernel, observed, index, pid):
    with pytest.raises(RuntimeError):
        observed.set_affinity(index, lambda: pid, 4)
    kernel.OpenProcess.assert_not_called()


def test_affinity_rechecks_original_handle_before_touching_a_reused_pid(kernel, observed):
    with pytest.raises(RuntimeError):
        observed.set_affinity(1, Mock(side_effect=[88, None]), 4)
    kernel.GetProcessAffinityMask.assert_not_called()
    kernel.SetProcessAffinityMask.assert_not_called()
    kernel.CloseHandle.assert_called_once_with(123)


def test_affinity_rejects_unavailable_cpu_and_unsuccessful_readback(kernel, observed):
    kernel.GetProcessAffinityMask.side_effect = _affinity_reader(1, system=3)
    with pytest.raises(RuntimeError):
        observed.set_affinity(1, lambda: 88, 4)
    kernel.SetProcessAffinityMask.assert_not_called()
    kernel.GetProcessAffinityMask.side_effect = _affinity_reader(1, 1)
    with pytest.raises(RuntimeError):
        observed.set_affinity(1, lambda: 88, 4)
    kernel.SetProcessAffinityMask.assert_called_once_with(123, 4)
    assert kernel.CloseHandle.call_count == 2


@pytest.mark.parametrize("api", ["OpenProcess", "GetProcessAffinityMask", "SetProcessAffinityMask"])
def test_affinity_fails_closed_on_win32_errors(kernel, observed, api):
    if api == "SetProcessAffinityMask":
        kernel.GetProcessAffinityMask.side_effect = _affinity_reader(1)
    getattr(kernel, api).return_value = 0
    with pytest.raises(OSError):
        observed.set_affinity(1, lambda: 88, 4)
    assert kernel.CloseHandle.call_count == (0 if api == "OpenProcess" else 1)


def _python_child():
    # The child's read ends on EOF even if an assertion fails inside the with block.
    return subprocess.Popen(
        [sys.executable, "-I", "-S", "-c", "import sys; sys.stdin.buffer.read(1)"],
        stdin=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
    )


def test_win32_memory_and_working_set_signatures_on_our_own_child():
    available, commit = pair_memory._memory_mib()
    assert available >= 0 and commit >= 0
    get_limit = ctypes.WinDLL("kernel32", use_last_error=True).GetProcessWorkingSetSizeEx
    size_ptr = ctypes.POINTER(ctypes.c_size_t)
    get_limit.argtypes = [w.HANDLE, size_ptr, size_ptr, ctypes.POINTER(w.DWORD)]
    get_limit.restype = w.BOOL
    with _python_child() as child:
        guard = pair_memory.MemoryGuard()
        guard.observe_child(0, lambda: child.pid if child.poll() is None else None)
        low, high, flags = ctypes.c_size_t(), ctypes.c_size_t(), w.DWORD()
        assert get_limit(int(child._handle), ctypes.byref(low), ctypes.byref(high), ctypes.byref(flags))
        assert flags.value & 4
        assert high.value == 896 * 1024**2
    assert child.returncode == 0


def test_win32_affinity_on_our_own_child():
    get_mask = ctypes.WinDLL("kernel32", use_last_error=True).GetProcessAffinityMask
    mask_ptr = ctypes.POINTER(ctypes.c_size_t)
    get_mask.argtypes = [w.HANDLE, mask_ptr, mask_ptr]
    get_mask.restype = w.BOOL
    with _python_child() as child:
        def running_pid():
            return child.pid if child.poll() is None else None

        guard = pair_memory.MemoryGuard()
        guard.observe_child(1, running_pid)
        current, system = ctypes.c_size_t(), ctypes.c_size_t()
        assert get_mask(int(child._handle), ctypes.byref(current), ctypes.byref(system))
        allowed = current.value & 0xFFFFFFFF
        if not allowed:
            pytest.skip("No 32-bit CPU mask available to this child")
        # Reproduce a startup extension pinning the game before our explicit request.
        first = allowed & -allowed
        for target in (first, 1 << (allowed.bit_length() - 1)):
            assert guard.set_affinity(1, running_pid, target) == target
            assert get_mask(int(child._handle), ctypes.byref(current), ctypes.byref(system))
            assert current.value == target
    assert child.returncode == 0
