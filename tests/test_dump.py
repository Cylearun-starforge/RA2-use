"""Ares startup diagnostics through the public Evidence API and CLI."""

import json
import os
import struct

import pytest

import ra2_use
from ra2_use import cli
from ra2_use.staging import StagedGame
from tests.test_ra2_run import SAMPLE_SPAWN_INI, synthetic_yr

SNAPSHOT = "snapshot-20260102-120000"


def minidump():
    """One MINIDUMP_MODULE, followed by its length-prefixed UTF-16 name."""
    name = r"C:\Private\Game\Patch.dll".encode("utf-16-le")
    return (
        struct.pack("<4sIII16x", b"MDMP", 0xA793, 1, 32)
        + struct.pack("<III", 4, 112, 44)
        + struct.pack("<IQI8xI84x", 1, 0x54320000, 0x10000, 156)
        + struct.pack("<I", len(name))
        + name
    )


def with_av(ip=0x5432BCDE):
    """Append a MINIDUMP_EXCEPTION_STREAM for a null-pointer read and a new directory."""
    data = minidump()
    return (
        struct.pack("<4sIII16x", b"MDMP", 0xA793, 2, len(data) + 168)
        + data[32:]
        + struct.pack("<8xI12xQI4xQQ112x", 0xC0000005, ip, 2, 0, 0)
        + data[32:44]
        + struct.pack("<III", 6, 168, len(data))
    )


def test_report_enriches_an_unresolved_recorded_fault_without_changing_the_verdict(tmp_path):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    (snapshot / "extcrashdump.dmp").write_bytes(minidump())
    recorded = dict(
        engine_exit="unknown",
        launcher_exit=1,
        passed=False,
        fault=dict(
            code="0xC0000005",
            address="0x5432BCDE",
            source="debug.log",
            module=None,
            offset=None,
            location=None,
            frame=None,
            action=None,
        ),
    )
    ra2_use.write_json(tmp_path / "report.json", recorded)
    original = (tmp_path / "report.json").read_bytes()
    assert cli.main(["report", str(tmp_path)]) == 0
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Patch.dll+0xBCDE" in page.split("<video", 1)[0] and "Private" not in page
    report = json.loads(page.split('id="payload">', 1)[1].split("</script>", 1)[0])["report"]
    assert report["passed"] is False and report["engine_exit"] == "unknown" and report["launcher_exit"] == 1
    assert report["fault"] == dict(
        recorded["fault"],
        module="Patch.dll",
        offset="0xBCDE",
        location="Patch.dll+0xBCDE",
        dump=f"{SNAPSHOT}/extcrashdump.dmp",
    )
    assert (tmp_path / "report.json").read_bytes() == original


def test_staging_preserves_only_fresh_module_metadata_for_offline_assessment(tmp_path):
    game, run, dll = tmp_path / "Game", tmp_path / "run", tmp_path / "RA2Use.dll"
    old = game / "Debug/snapshot-20260101-110000"
    old.mkdir(parents=True)
    (old / "extcrashdump.dmp").write_bytes(minidump().replace(b"P\x00a", b"B\x00a"))
    (game / "Syringe.exe").touch()
    (game / "spawnmap.ini").touch()
    (game / "gamemd.exe").write_bytes(synthetic_yr())
    (game / "spawn.ini").write_bytes(SAMPLE_SPAWN_INI)
    dll.write_bytes("COMMANDLINK_QA_RUN".encode("utf-16-le"))
    with StagedGame(game_dir=game, run_dir=run, host_dll=dll, check_processes=False):
        snapshot = game / "Debug" / SNAPSHOT
        snapshot.mkdir()
        dump = snapshot / "extcrashdump.dmp"
        dump.write_bytes(minidump())
        (snapshot / "except.txt").write_bytes(b"Exception code: C0000005 at 5432BCDE\n")
    assert dump.read_bytes() == minidump() and not list(run.rglob("*.dmp"))
    assert not (run / old.name).exists()
    metadata = json.loads((run / SNAPSHOT / "modules.json").read_text(encoding="utf-8"))
    assert metadata == {
        "dump": f"Debug/{SNAPSHOT}/extcrashdump.dmp",
        "modules": [dict(name="Patch.dll", base=0x54320000, size=0x10000)],
    }
    game.rename(tmp_path / "offline")
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(run, report)
    assert report["passed"] is False
    assert report["fault"] == dict(
        code="0xC0000005",
        address="0x5432BCDE",
        source="except.txt",
        module="Patch.dll",
        offset="0xBCDE",
        location="Patch.dll+0xBCDE",
        frame=None,
        action=None,
        dump=f"Debug/{SNAPSHOT}/extcrashdump.dmp",
    )


def test_report_after_interrupted_startup_with_only_an_ares_snapshot(tmp_path):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    (snapshot / "extcrashdump.dmp").write_bytes(minidump())
    (snapshot / "except.txt").write_bytes(b"Exception code: C0000005 at 5432BCDE\n")
    (snapshot / "debug.log").write_bytes(b"Found protocol UDP/IP, max frame size is 65527\n")
    assert cli.main(["report", str(tmp_path)]) == 0
    page = (tmp_path / "index.html").read_text(encoding="utf-8")
    fault = json.loads(page.split('id="payload">', 1)[1].split("</script>", 1)[0])["report"]["fault"]
    assert fault["location"] == "Patch.dll+0xBCDE"
    assert fault["code"] == "0xC0000005"
    assert fault["frame"] is fault["action"] is None
    assert not (tmp_path / "report.json").exists()


@pytest.mark.parametrize("ip", [0x5432BCDE, 0x5432ABCD])
def test_access_details_are_only_for_the_first_unexpected_exception(tmp_path, ip):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    (snapshot / "extcrashdump.dmp").write_bytes(with_av(ip))
    (tmp_path / "Syringe.log").write_bytes(
        b"[11:59:59] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x5432BCDE)!\n"
        b"[12:00:00] SyringeDebugger::HandleException: Exception (Code: 0xC0000005 at 0x5432ABCD)!\n"
    )
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    fault = report["fault"]
    assert fault["location"] == "Patch.dll+0xBCDE"
    if ip == 0x5432BCDE:
        assert fault["access"] == {"operation": "read", "address": "0x00000000"}
        assert cli.main(["report", str(tmp_path)]) == 0
        summary = (tmp_path / "index.html").read_text(encoding="utf-8").split("<video", 1)[0]
        assert "read 0x00000000" in summary and f"{SNAPSHOT}/extcrashdump.dmp" in summary
    else:
        assert "access" not in fault


@pytest.mark.parametrize(
    "data",
    [
        minidump()[:-1],
        minidump().replace(b"MDMP", b"text"),
        minidump()[:8] + b"\xff" * 4 + minidump()[12:],
        minidump()[:44] + b"\xff" * 4 + minidump()[48:],
        minidump()[:68] + b"\xff" * 4 + minidump()[72:],
        minidump()[:156] + b"\xfe\xff\xff\xff" + minidump()[160:],
        minidump()[:-2] + b"\x00\xd8",
        minidump()[:-2] + b"\\\x00",
        minidump()[:160] + b"\x00\x00" + minidump()[162:],
    ],
    ids=["truncated", "magic", "streams", "modules", "name-rva", "name-size", "utf16", "directory", "nul"],
)
def test_bad_snapshot_metadata_leaves_log_diagnostics_intact(tmp_path, data):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    (snapshot / "extcrashdump.dmp").write_bytes(data)
    (snapshot / "except.txt").write_bytes(b"Exception code: C0000005 at 5432BCDE\n")
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert not report["passed"]
    assert report["fault"]["location"] is None and "dump" not in report["fault"]
    assert report["fault"]["address"] == "0x5432BCDE"


def test_external_snapshot_link_cannot_supply_a_module_or_frame(tmp_path):
    outside = tmp_path / "unrelated"
    outside.mkdir()
    (outside / "extcrashdump.dmp").write_bytes(minidump())
    (outside / "debug.log").write_bytes(b"Current frame: 567\n")
    if os.name == "nt":
        import _winapi

        # Junctions, unlike symlinks, work without administrator privileges.
        _winapi.CreateJunction(str(outside), str(tmp_path / SNAPSHOT))
    else:
        (tmp_path / SNAPSHOT).symlink_to(outside, target_is_directory=True)
    (tmp_path / "except.txt").write_bytes(b"Exception code: C0000005 at 5432BCDE\n")
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert report["fault"]["location"] is report["fault"]["frame"] is None


def test_overlapping_saved_modules_cannot_identify_an_image(tmp_path):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    ra2_use.write_json(
        snapshot / "modules.json",
        {
            "dump": f"Debug/{SNAPSHOT}/extcrashdump.dmp",
            "modules": [
                dict(name="One.dll", base=0x54320000, size=0x10000),
                dict(name="Two.dll", base=0x5432A000, size=0x10000),
            ],
        },
    )
    (tmp_path / "except.txt").write_bytes(b"Exception code: C0000005 at 5432BCDE\n")
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert report["fault"]["module"] is report["fault"]["location"] is None


def test_sign_extended_32_bit_image_and_exception_addresses(tmp_path):
    snapshot = tmp_path / SNAPSHOT
    snapshot.mkdir()
    data = bytearray(with_av(ip=0xFFFFFFFFD432BCDE))
    struct.pack_into("<Q", data, 48, 0xFFFFFFFFD4320000)
    (snapshot / "extcrashdump.dmp").write_bytes(data)
    (snapshot / "except.txt").write_bytes(b"Exception code: C0000005 at D432BCDE\n")
    report = dict(launcher_exit=1)
    ra2_use.assess_exit(tmp_path, report)
    assert report["fault"]["location"] == "Patch.dll+0xBCDE"
    assert report["fault"]["access"] == {"operation": "read", "address": "0x00000000"}
