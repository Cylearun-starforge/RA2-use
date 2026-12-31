"""Synthetic configuration, reservation and per-slot admission checks. No launches."""

import ctypes
import hashlib
import json
import os
from pathlib import Path

import pytest

from ra2_use.pool_config import PoolConfig, Slot, check_output, check_slot, load_config, require_separate


def _write(path: Path, data: object) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _junction(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def pool(tmp_path):
    for name in ("one", "two", "three"):
        (tmp_path / name).mkdir()
    return _write(tmp_path / "pool.json", {"version": 1, "slots": [{"name": "A", "game": "one"}]})


@pytest.fixture
def multi(pool, monkeypatch):
    monkeypatch.setattr("ra2_use.pair_check._SPAWNER_SHA256", {9: hashlib.sha256(b"synthetic").hexdigest()})
    entries = [
        {"name": "A", "game": "one", "ini": "Mod.ini"},
        {"name": "B", "game": "two"},
        {"name": "C", "game": "three", "ini": "Mod.ini"},
    ]
    config = load_config(_write(pool, {"version": 1, "slots": entries}))
    for slot in config.slots:
        if slot.multi:
            (slot.game / "CnCNet-Spawner.dll").write_bytes(b"synthetic")
            (slot.game / slot.ini).write_bytes(b"[Debug]\r\nSkipCreateAppMutex=true\r\n")
        else:
            (slot.game / slot.ini).write_bytes(b"[Debug]\r\nForceMultiplayer=no\r\n")
    return config


def test_single_slot_defaults_and_read_only_checks_relative_to_config(pool, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path / "three")
    config = load_config(Path("../pool.json"))
    slot = Slot("A", tmp_path / "one", "RA2MD.ini", False)
    assert config == PoolConfig(pool, (slot,), 1, 80)
    assert check_slot(slot) is None
    assert not list(slot.game.iterdir())
    assert check_output(config, Path("runs/new")) == tmp_path / "three/runs/new"
    assert not (tmp_path / "three/runs").exists()


def test_more_than_two_slots_can_run_with_explicit_limits(pool, tmp_path, multi):
    assert multi.max_parallel == 2
    assert [slot.multi for slot in multi.slots] == [False, True, True]
    data = json.loads(pool.read_text(encoding="utf-8"))
    data.update(max_parallel=3, max_cpu_percent=100)
    data["slots"][0]["game"] = str(tmp_path / "one")
    path = _write(pool, data)
    assert load_config(path) == PoolConfig(pool, multi.slots, 3, 100)


@pytest.mark.parametrize(
    "data",
    [None, [], {}, {"slots": []}, {"version": 1}, {"version": 1, "slots": [], "future": True}],
)
def test_requires_known_root_fields(pool, data):
    with pytest.raises(ValueError):
        load_config(_write(pool, data))


@pytest.mark.parametrize(
    ("key", "values"),
    [
        ("version", [True, None, "1", 1.0, 0, 2]),
        ("slots", [False, None, 1, [], [None], {}, "one"]),
        ("max_parallel", [True, None, "1", 1.0, 0, 2]),
        ("max_cpu_percent", [True, None, "80", 80.0, 0, 101]),
    ],
)
def test_rejects_invalid_types_and_limits(pool, key, values):
    data = json.loads(pool.read_text(encoding="utf-8"))
    for value in values:
        with pytest.raises(ValueError, match=key):
            load_config(_write(pool, {**data, key: value}))


@pytest.mark.parametrize(
    "text",
    [
        '{"version":1,"version":1,"slots":[{"name":"A","game":"one"}]}',
        r'{"version":1,"slots":[{"name":"A","\u006Eame":"B","game":"one"}]}',
    ],
)
def test_rejects_duplicate_json_keys_even_if_values_match_or_names_are_escaped(pool, text):
    pool.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate"):
        load_config(pool)


@pytest.mark.parametrize(
    "entry",
    [
        {"name": "A"},
        {"game": "one"},
        {"name": "A", "game": "one", "multi": False},
        {"name": "A", "game": "one", "INI": "Custom.ini"},
        {"name": "A", "game": "one", "ini": None},
    ],
)
def test_requires_known_slot_fields(pool, entry):
    with pytest.raises(ValueError):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


@pytest.mark.parametrize(
    "name", ["a", "A", "NUL", "CON", "", "x" * 33, "_x", "-x", "x y", "x.y", "../link", "测试", 1, None]
)
def test_names_are_unambiguous_short_unique_ascii_identifiers(pool, name):
    entries = [{"name": "A", "game": "one"}, {"name": name, "game": "two"}]
    with pytest.raises(ValueError, match="name"):
        load_config(_write(pool, {"version": 1, "slots": entries}))


@pytest.mark.parametrize(
    "ini", ["../game.ini", r"folder\game.ini", "x:game.ini", "NUL.ini", "x.ini.", "x.ini ", "x.txt", ""]
)
def test_custom_ini_must_be_a_plain_filename_even_for_the_first_slot(pool, ini):
    entry = {"name": "A", "game": "one", "ini": ini}
    with pytest.raises(ValueError, match="INI filename"):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


@pytest.mark.parametrize("game", [None, True, 1, [], "", ".", "missing", "pool.json"])
def test_requires_an_existing_game_directory_outside_the_configuration(pool, game):
    entry = {"name": "A", "game": game}
    with pytest.raises(ValueError):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


@pytest.mark.parametrize("other", ["one", "one/nested", "two/../one"])
def test_rejects_identical_or_nested_copies(pool, tmp_path, other):
    (tmp_path / "one/nested").mkdir()
    entries = [{"name": "A", "game": "one"}, {"name": "B", "game": other}]
    with pytest.raises(ValueError, match="overlap"):
        load_config(_write(pool, {"version": 1, "slots": entries}))


@pytest.mark.parametrize(
    "name", ["one.", "one ", "file:stream", "aux", "new/NUL.txt", "bad\x00name", "new/bad*/path"]
)
def test_refuses_ambiguous_windows_names_in_all_paths(pool, tmp_path, name):
    config = load_config(pool)
    with pytest.raises(ValueError):
        check_output(config, tmp_path / name)
    with pytest.raises(ValueError):
        load_config(tmp_path / name)
    entry = {"name": "A", "game": name}
    with pytest.raises(ValueError):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


@pytest.mark.skipif(os.name != "nt", reason="Windows drive syntax")
@pytest.mark.parametrize("path", [r"\\server\share\game", r"\\?\C:\game", r"\\.\C:\game", r"\game", "C:game"])
def test_rejects_unc_device_and_drive_relative_paths_before_access(pool, path):
    config = load_config(pool)
    with pytest.raises(ValueError, match="local"):
        check_output(config, Path(path))
    with pytest.raises(ValueError, match="local"):
        load_config(Path(path))
    entry = {"name": "A", "game": path}
    with pytest.raises(ValueError, match="local"):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


@pytest.mark.skipif(os.name != "nt", reason="Windows drive type")
def test_rejects_mapped_drives_without_accessing_a_share(pool, monkeypatch):
    config = load_config(pool)
    monkeypatch.setattr(ctypes.windll.kernel32, "GetDriveTypeW", lambda _: 4)
    with pytest.raises(ValueError, match="local"):
        check_output(config, pool.parent / "out")
    with pytest.raises(ValueError, match="local"):
        load_config(pool)


@pytest.mark.skipif(os.name != "nt", reason="Windows short paths")
def test_rejects_existing_short_names_in_game_and_new_output_paths(pool, tmp_path):
    game = tmp_path / "A Long Game Directory"
    game.mkdir()
    buffer = ctypes.create_unicode_buffer(32768)
    assert ctypes.windll.kernel32.GetShortPathNameW(str(game), buffer, len(buffer))
    short = Path(buffer.value)
    if short == game:
        pytest.skip("Short names disabled on the temporary volume")
    config = load_config(pool)
    for out in (short / "new", short / "../other"):
        with pytest.raises(ValueError, match="alias"):
            check_output(config, out)
    entry = {"name": "A", "game": str(short)}
    with pytest.raises(ValueError, match="alias"):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))


def test_config_and_output_reject_reparse_points_before_resolving_them(pool, tmp_path):
    config = load_config(pool)
    link = tmp_path / "linked"
    _junction(link, tmp_path / "two")
    for out in (link, link / "new", link / "../new"):
        with pytest.raises(ValueError, match="reparse"):
            check_output(config, out)
    with pytest.raises(ValueError, match="reparse"):
        load_config(link / "pool.json")
    entry = {"name": "A", "game": "linked"}
    with pytest.raises(ValueError, match="reparse"):
        load_config(_write(pool, {"version": 1, "slots": [entry]}))
    assert not list((tmp_path / "two").iterdir())


def test_disallows_a_configuration_hard_linked_into_a_copy(pool, tmp_path):
    (tmp_path / "one/other.json").hardlink_to(pool)
    with pytest.raises(ValueError, match="hard link"):
        load_config(pool)


def test_only_the_requested_idle_slot_is_scanned(multi, tmp_path):
    first, second, third = multi.slots
    (second.game / "hardlink").hardlink_to(second.game / second.ini)
    _junction(third.game / "Debug", tmp_path / "one")
    assert load_config(multi.path) == multi
    assert check_output(multi, tmp_path / "new") == tmp_path / "new"
    assert check_slot(first) is None
    with pytest.raises(ValueError, match="hard link"):
        check_slot(second)
    with pytest.raises(ValueError, match="reparse"):
        check_slot(third)


@pytest.mark.parametrize("index", [0, 1, 2])
def test_one_slot_checks_its_active_and_default_ini_without_mutating_them(multi, index):
    slot = multi.slots[index]
    active = slot.game / slot.ini
    original = active.read_bytes()
    assert check_slot(slot) is None
    assert active.read_bytes() == original
    for path in (active, slot.game / "RA2MD.ini"):
        path.write_bytes(b"[Debug]\nSkipCreateAppMutex=true\nForceMultiplayer=1")
        with pytest.raises(ValueError, match="ForceMultiplayer"):
            check_slot(slot)
        active.write_bytes(original)
    active.unlink()
    with pytest.raises(ValueError, match="INI file"):
        check_slot(slot)


@pytest.mark.parametrize("index", [1, 2])
def test_all_secondary_slots_require_the_regular_spawner_and_mutex_setting(multi, index):
    slot = multi.slots[index]
    other = slot.game / "cncnet5.dll"
    other.touch()
    with pytest.raises(ValueError, match="cncnet5.dll"):
        check_slot(slot)
    other.unlink()
    (slot.game / slot.ini).write_bytes(b"[Debug]\nSkipCreateAppMutex=false")
    with pytest.raises(ValueError, match="SkipCreateAppMutex"):
        check_slot(slot)
    (slot.game / "CnCNet-Spawner.dll").write_bytes(b"Synthetic")
    with pytest.raises(ValueError, match="CnCNet-Spawner.dll"):
        check_slot(slot)


def test_output_must_remain_empty_and_separate_from_every_copy_and_the_config(multi, tmp_path):
    for path in [tmp_path, multi.path, *(slot.game / "new" for slot in multi.slots)]:
        with pytest.raises(ValueError):
            check_output(multi, path)
    assert all(not (slot.game / "new").exists() for slot in multi.slots)
    out = tmp_path / "runs"
    out.mkdir()
    assert check_output(multi, out) == out
    (out / "result.txt").touch()
    with pytest.raises(ValueError, match="empty"):
        check_output(multi, out)
    with pytest.raises(ValueError, match="directory"):
        check_output(multi, out / "result.txt")


def test_reserved_output_roots_cannot_overlap_before_creation(tmp_path):
    first, second = tmp_path / "run", tmp_path / "run-2"
    require_separate([first, second])
    for other in (first, first / "stage", first.parent):
        with pytest.raises(ValueError, match="overlap"):
            require_separate([first, second, other])


def test_admission_rechecks_physical_directory_identity_after_reservation(pool, tmp_path):
    config = load_config(pool)
    first = config.slots[0]
    out = check_output(config, tmp_path / "empty/run")
    require_separate([out, first.game / "run"])
    _junction(out.parent, first.game)
    for other in (first.game, first.game / "run", first.game / "run/nested"):
        with pytest.raises(ValueError, match="overlap"):
            require_separate([out, other])
    with pytest.raises(ValueError, match="reparse"):
        check_output(config, out)
    assert not list(first.game.iterdir())


def test_slot_root_is_rechecked_if_replaced_while_waiting(pool, tmp_path):
    slot = load_config(pool).slots[0]
    slot.game.rmdir()
    _junction(slot.game, tmp_path / "two")
    with pytest.raises(ValueError, match="reparse"):
        check_slot(slot)
