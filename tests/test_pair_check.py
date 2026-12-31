"""Offline admission checks for independent synthetic game directories."""

import hashlib
import os
from pathlib import Path

import pytest

from ra2_use.pair_check import check_pair


@pytest.fixture
def pair(tmp_path):
    first, second, out = tmp_path / "first", tmp_path / "second", tmp_path / "evidence"
    for game in (first, second):
        game.mkdir()
        (game / "spawn.ini").write_bytes(b"[Settings]\n")
    (second / "RA2MD.ini").write_bytes(b"[Debug]\r\nSkipCreateAppMutex=true\r\n")
    (second / "CnCNet-Spawner.dll").write_bytes(b"synthetic")
    return first, second, out


@pytest.fixture
def known_pair(pair, monkeypatch):
    # Allow only the inert fixture in these tests. No game binaries are needed.
    monkeypatch.setattr("ra2_use.pair_check._SPAWNER_SHA256", {9: hashlib.sha256(b"synthetic").hexdigest()})
    return pair


def test_rejects_overlapping_games_or_evidence_without_creating_directories(pair):
    first, second, out = pair
    for roots in (
        (first, first, out),
        (first.parent, second, out),
        (first, second, second),
        (first, second, first / "new"),
        (first, second, first.parent),
    ):
        with pytest.raises(ValueError, match="overlap"):
            check_pair(*roots)
    assert not (first / "new").exists()
    assert not out.exists()


@pytest.mark.parametrize(
    "name", ["spawn.ini", "RA2MD.ini", "gamemd.exe", "Debug/debug.log", "Data/config.ini"]
)
def test_rejects_files_linked_to_another_copy_even_under_a_different_name(pair, name):
    first, second, out = pair
    source = second / name
    source.parent.mkdir(exist_ok=True)
    source.touch()
    (first / "another-name").hardlink_to(source)
    with pytest.raises(ValueError, match="hard link"):
        check_pair(first, second, out)


@pytest.mark.parametrize("name", ["Debug", "RA2Use", "Data/Config", "outer"])
def test_rejects_junctions_before_following_them(pair, tmp_path, name):
    first, second, out = pair
    external = tmp_path / "external"
    external.mkdir()
    junction = (tmp_path if name == "outer" else first) / name
    junction.parent.mkdir(exist_ok=True)
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(external), str(junction))
    else:
        junction.symlink_to(external, target_is_directory=True)
    if name == "outer":
        out = junction / "evidence"
    with pytest.raises(ValueError, match="reparse"):
        check_pair(first, second, out)
    assert not list(external.iterdir())


@pytest.mark.parametrize(
    "name",
    [
        "../other.ini",
        r"sub\mod.ini",
        "C:mod.ini",
        "file:stream.ini",
        "NUL.ini",
        "name.ini.",
        "mod.ini ",
        "bad\0.ini",
        "mod.txt",
        "",
    ],
)
def test_second_ini_is_a_plain_ini_file_name(pair, name):
    with pytest.raises(ValueError, match="INI filename"):
        check_pair(*pair, second_ini=name)


def test_use_windows_reserved_name_rules_when_available(pair, monkeypatch):
    monkeypatch.setattr(os.path, "isreserved", lambda name: name == "blocked.ini", raising=False)
    with pytest.raises(ValueError, match="INI filename"):
        check_pair(*pair, second_ini="blocked.ini")


def test_unrecognized_spawner_cannot_be_admitted_by_file_name_or_version_text(pair):
    first, second, out = pair
    (second / "CnCNet-Spawner.dll").write_bytes(b"YRpp Spawner (regular) 0.0.0.18")
    with pytest.raises(ValueError, match="CnCNet-Spawner.dll"):
        check_pair(first, second, out)
    assert not out.exists()


def test_unknown_bytes_with_a_recognized_size_still_fail(known_pair):
    first, second, out = known_pair
    (second / "CnCNet-Spawner.dll").write_bytes(b"Synthetic")
    with pytest.raises(ValueError, match="CnCNet-Spawner.dll"):
        check_pair(first, second, out)


@pytest.mark.parametrize(
    "config",
    [
        b"[Options]\nSkipCreateAppMutex=true",
        b"[Debug]\nSkipCreateAppMutex=false",
        b"[Debug]\nSkipCreateAppMutex=true\nForceMultiplayer=yes",
        b"[Debug]\nSkipCreateAppMutex=true\nForceMultiplayer=maybe",
        b"[Debug]\nSkipCreateAppMutex=true\n[debug]",
        b"[Debug]\nSkipCreateAppMutex=true\nsKipCreateAppMutex=True",
        b"[Debug]\nSkipCreateAppMutex=true\nForceMultiplayer=true\nForceMultiplayer=false",
        b"[Debug]\nSkipCreateAppMutex=true\n[Options] trailing\nForceMultiplayer=true",
        b"[Debug]\nSkipCreateAppMutex=true\nForceMultiplayer",
        b"; Comment\0\n[Debug]\nSkipCreateAppMutex=true",
    ],
)
def test_requires_unambiguous_single_player_debug_settings_in_the_named_ini(known_pair, config):
    first, second, out = known_pair
    (second / "Custom.ini").write_bytes(config)
    with pytest.raises(ValueError, match="Custom.ini"):
        check_pair(first, second, out, second_ini="Custom.ini")


def test_accepts_existing_custom_ini_without_changing_either_copy(known_pair):
    first, second, out = known_pair
    (second / "RA2MD.ini").unlink()
    config = b"[Video]\r\nName=\x81\x81\r\n[dEBug]\r\nSkipCreateAppMutex = TRUE ; ok\r\nForceMultiplayer=no"
    (second / "Custom.ini").write_bytes(config)
    assert check_pair(first, second, out, second_ini="Custom.ini") is None
    assert (second / "Custom.ini").read_bytes() == config
    assert (first / "spawn.ini").read_bytes() == b"[Settings]\n"
    assert not out.exists()


@pytest.mark.parametrize("index", [0, 1])
def test_rejects_force_multiplayer_in_either_default_ini_with_a_custom_second_ini(known_pair, index):
    first, second, out = known_pair
    (second / "Custom.ini").write_bytes(b"[Debug]\nSkipCreateAppMutex=true\n")
    (known_pair[index] / "RA2MD.ini").write_bytes(b"[Debug]\nForceMultiplayer=1\n")
    with pytest.raises(ValueError, match="ForceMultiplayer"):
        check_pair(first, second, out, second_ini="Custom.ini")


@pytest.mark.parametrize("name", ["Debug", "RA2Use", "Debug/debug.log", "RA2Use/RA2Use.log", "ddraw.ini"])
def test_staging_paths_have_the_expected_type_before_either_copy_is_written(known_pair, name):
    first, second, out = known_pair
    wrong = first / name
    if wrong.suffix:
        wrong.mkdir(parents=True)
    else:
        wrong.touch()
    with pytest.raises(ValueError, match="Expected"):
        check_pair(first, second, out)
    assert not out.exists()


def test_rejects_second_game_with_two_spawners(known_pair):
    first, second, out = known_pair
    (second / "cncnet5.dll").write_bytes(b"old")
    with pytest.raises(ValueError, match="cncnet5.dll"):
        check_pair(first, second, out)


def test_accepts_an_empty_evidence_directory_but_never_reuses_existing_files(known_pair):
    first, second, out = known_pair
    out.mkdir()
    check_pair(first, second, out)
    (out / "first").mkdir()
    with pytest.raises(ValueError, match="empty"):
        check_pair(first, second, out)


@pytest.mark.parametrize("name", ["output:stream", "alias.", "trailing ", "missing/bad:name/run"])
def test_rejects_ambiguous_windows_names_in_new_output_paths(known_pair, name):
    first, second, out = known_pair
    with pytest.raises(ValueError, match="directory name"):
        check_pair(first, second, out / name)
    assert not out.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended drive paths")
def test_windows_extended_path_is_still_inside_the_game(known_pair):
    first, second, _ = known_pair
    out = Path("\\\\?\\" + str(first)) / "new"
    with pytest.raises(ValueError, match="overlap"):
        check_pair(first, second, out)
