"""Locate CMake outputs. A missing binary must fail its tests."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _resolve(env_name, *paths):
    if env_name in os.environ:
        candidates = [Path(os.environ[env_name])]
    else:
        candidates = [ROOT / "out" / path for path in paths]
    for path in candidates:
        if path.is_file():
            return path.resolve()
    expected = ", ".join(str(path) for path in candidates)
    raise AssertionError(
        f"Missing {env_name} ({expected}). Run cmake --preset x64 and cmake --build --preset x64 first."
    )


def executor_binary():
    return _resolve("RA2_USE_EXECUTOR_CHECKS", "executor-x64/executor_checks.exe", "executor-x86/executor_checks.exe")


def session_binary():
    return _resolve("RA2_USE_SESSION_GAME", "executor-x64/session_checks.exe", "executor-x86/session_checks.exe")


def recorder_binary():
    return _resolve("RA2_USE_RECORDER", "recorder.exe")
