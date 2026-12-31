"""Generated Evidence shared by the offline tests."""

import subprocess

import pytest

from tests import support


@pytest.fixture(scope="session")
def sample_media(tmp_path_factory):
    folder = tmp_path_factory.mktemp("sample")
    result = subprocess.run(
        [support.recorder_binary(), "--self-test", folder],
        capture_output=True,
        encoding="utf-8",
        timeout=60,
    )
    assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
    return folder


class FakeProcesses:
    """Toolhelp and process handles for one synthetic Syringe.exe -> gamemd.exe launch."""

    parent = 11
    pid = 77
    game_handle = 301
    running = True
    stalled = False
    created = 200

    def __init__(self):
        self.terminated = []

    def CreateToolhelp32Snapshot(self, flags, pid):
        return 101

    def Process32FirstW(self, snapshot, entry):
        entry._obj.szExeFile = "gamemd.exe"
        entry._obj.th32ParentProcessID = self.parent
        entry._obj.th32ProcessID = self.pid
        return True

    def Process32NextW(self, snapshot, entry):
        return False

    def OpenProcess(self, access, inherit, pid):
        return self.game_handle if pid == self.pid else 201

    def GetProcessTimes(self, handle, created, *rest):
        created._obj.dwLowDateTime = self.created if handle == self.game_handle else 100
        return True

    def QueryFullProcessImageNameW(self, handle, flags, path, length):
        path.value = str(self.image)
        return True

    def CloseHandle(self, handle):
        return True

    def WaitForSingleObject(self, handle, timeout):
        if timeout and not self.stalled:
            self.running = False
        return 258 if self.running else 0

    def TerminateProcess(self, handle, code):
        self.terminated.append(handle)
        self.running = False
        return True


@pytest.fixture
def processes(monkeypatch, tmp_path):
    from ra2_use import game_process
    kernel = FakeProcesses()
    kernel.image = tmp_path / "Game/gamemd.exe"
    monkeypatch.setattr(game_process, "_kernel32", kernel)
    return kernel
