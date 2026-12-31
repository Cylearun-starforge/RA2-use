"""Exercise admission with controlled Windows counters and one live read-only sample."""

from unittest.mock import Mock

import pytest

from ra2_use import pair_memory, pool_capacity
from ra2_use.pool_capacity import Capacity


def test_thresholds_are_inclusive_and_report_all_blockers_in_order():
    assert Capacity(2000, 3300, 75.0).blockers(75) == []
    assert Capacity(1999, 3300, 75.0).blockers(75) == ["low_memory"]
    assert Capacity(2000, 3299, 75.0).blockers(75) == ["low_commit"]
    assert Capacity(2000, 3300, None).blockers(100) == ["cpu_unknown"]
    assert Capacity(1999, 3299, 75.001).as_dict(75) == {
        "available_mib": 1999,
        "commit_headroom_mib": 3299,
        "cpu_percent": 75.001,
        "max_cpu_percent": 75,
        "min_available_mib": 2000,
        "min_commit_headroom_mib": 3300,
        "blockers": ["cpu_busy", "low_memory", "low_commit"],
    }


@pytest.fixture
def counters(monkeypatch):
    # Start near a low DWORD rollover. A 32-bit or reversed FILETIME read gives the wrong load.
    base = (1 << 35) - 50
    readings = []

    def read_times(*pointers):
        values = readings.pop(0)
        if values is None:
            return False
        for pointer, delta in zip(pointers, values, strict=True):
            high, low = divmod(base + delta, 1 << 32)
            pointer._obj.dwHighDateTime = high
            pointer._obj.dwLowDateTime = low
        return True

    api = Mock()
    api.GetSystemTimes.side_effect = read_times
    api.memory.return_value = (2000, 3300)
    monkeypatch.setattr(pool_capacity, "_kernel32", api)
    monkeypatch.setattr(pool_capacity, "sleep", api.sleep)
    monkeypatch.setattr(pair_memory, "_memory_mib", api.memory)
    return readings, api


def test_each_poll_uses_two_fresh_reads_including_kernel_idle_time(counters):
    readings, api = counters
    for delta, expected in [((100, 100, 0), 0.0), ((25, 60, 40), 75.0), ((0, 20, 80), 100.0)]:
        readings.extend([(0, 0, 0), delta])
        assert pool_capacity.sample() == Capacity(2000, 3300, expected)
    assert api.sleep.call_count == 3
    expected_calls = ["GetSystemTimes", "sleep", "GetSystemTimes", "memory"]
    assert [entry[0] for entry in api.mock_calls] == expected_calls * 3


@pytest.mark.parametrize(
    "delta", [None, (0, 0, 0), (-1, 50, 50), (0, -1, 50), (0, 50, -1), (51, 50, 50)]
)
def test_failed_second_read_or_inconsistent_counters_block_even_at_maximum(counters, delta):
    readings, _ = counters
    readings.extend([(0, 0, 0), delta])
    capacity = pool_capacity.sample()
    assert capacity == Capacity(2000, 3300, None)
    assert capacity.blockers(100) == ["cpu_unknown"]


def test_failing_os_calls_block_and_next_poll_can_recover(counters):
    readings, api = counters
    readings.extend([None, (0, 0, 0), (75, 80, 20)])
    api.memory.side_effect = [OSError("memory unavailable"), (3000, 4000)]
    failed = pool_capacity.sample()
    assert failed == Capacity(0, 0, None)
    assert failed.blockers(75) == ["cpu_unknown", "low_memory", "low_commit"]
    assert pool_capacity.sample() == Capacity(3000, 4000, 25.0)


def test_real_win32_read_only_sample():
    capacity = pool_capacity.sample()
    assert capacity.cpu_percent is not None and 0 <= capacity.cpu_percent <= 100
    assert capacity.available_mib > 0 and capacity.commit_headroom_mib > 0
