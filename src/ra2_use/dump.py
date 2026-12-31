"""Read only bounded diagnostic streams of Ares minidumps, never the memory image."""

import json
import re
import stat
import struct
from pathlib import PureWindowsPath

_DUMP = "extcrashdump.dmp"
_MODULE = struct.Struct("<QI8xI84x")  # MINIDUMP_MODULE, packed to four-byte alignment.
_ACCESS = struct.Struct("<8xI12xQI4xQQ")  # ExceptionStream through ExceptionInformation[1].
_OPERATIONS = {0: "read", 1: "write", 8: "execute"}


def _ordinary(path, kind):
    try:
        info = path.lstat()
    except OSError:
        return False
    return (
        kind(info.st_mode) and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def snapshots(root):
    if not _ordinary(root, stat.S_ISDIR):
        return set()
    return {
        path
        for path in root.glob("snapshot-????????-??????")
        if re.fullmatch(r"snapshot-[0-9]{8}-[0-9]{6}", path.name) and _ordinary(path, stat.S_ISDIR)
    }


def snapshot_logs(root):
    for snapshot in sorted(snapshots(root)):
        for name in ("except.txt", "debug.log"):
            if _ordinary(snapshot / name, stat.S_ISREG):
                yield snapshot / name


def _valid_module(name, base, size):
    return (
        isinstance(name, str)
        and 0 < len(name) <= 255
        and name.isprintable()
        and name != ".."
        and ":" not in name
        and PureWindowsPath(name).name == name
        and type(base) is int
        and type(size) is int
        and 0 < base < base + size <= 2**32
    )


def _address(value):
    # Some YR dumps sign-extend high 32-bit pointers in the 64-bit fields.
    return value & 0xFFFFFFFF if value >= 0xFFFFFFFF80000000 else value


def _streams(file):
    def read(offset, length):
        file.seek(offset)
        data = file.read(length)
        if len(data) != length:
            raise ValueError("truncated minidump")
        return data

    signature, version, count, directory = struct.unpack("<4sIII16x", read(0, 32))
    if signature != b"MDMP" or version & 0xFFFF != 0xA793 or count > 256:
        return {}
    entries = struct.iter_unpack("<III", read(directory, count * 12))
    streams = {kind: (size, offset) for kind, size, offset in entries}
    if 4 not in streams:
        return {}
    size, offset = streams[4]  # ModuleListStream
    (count,) = struct.unpack("<I", read(offset, 4))
    if count > 2048 or size != 4 + count * _MODULE.size:
        return {}
    modules = []
    for base, length, name_rva in _MODULE.iter_unpack(read(offset + 4, size - 4)):
        base = _address(base)
        (byte_count,) = struct.unpack("<I", read(name_rva, 4))
        if byte_count > 2048 or byte_count % 2:
            continue
        path = read(name_rva + 4, byte_count).decode("utf-16-le")
        name = PureWindowsPath(path).name
        if path.isprintable() and not path.endswith(("\\", "/")) and _valid_module(name, base, length):
            modules.append(dict(name=name, base=base, size=length))
    data = dict(modules=modules)
    if 6 in streams and streams[6][0] == 168:
        code, ip, params, operation, address = _ACCESS.unpack(read(streams[6][1], _ACCESS.size))
        ip, address = _address(ip), _address(address)
        if code == 0xC0000005 and params == 2 and operation in _OPERATIONS and max(ip, address) < 2**32:
            data["access"] = dict(instruction=ip, operation=_OPERATIONS[operation], address=address)
    return data


def metadata(snapshot, *, staged=True):
    path = snapshot / _DUMP
    if _ordinary(path, stat.S_ISREG):
        try:
            with path.open("rb", buffering=0) as file:
                data = _streams(file)
            if data.get("modules"):
                prefix = "Debug/" if staged else ""
                return dict(dump=f"{prefix}{snapshot.name}/{_DUMP}", **data)
        except (OSError, ValueError):
            pass
    return {}


def _saved_modules(snapshot):
    path = snapshot / "modules.json"
    if _ordinary(path, stat.S_ISREG):
        try:
            # Never open a path supplied by metadata.
            with path.open("rb") as file:
                data = json.loads(file.read(4 * 1024 * 1024))
            if (
                isinstance(data, dict)
                and data.get("dump") == f"Debug/{snapshot.name}/{_DUMP}"
                and isinstance(data.get("modules"), list)
                and len(data["modules"]) <= 2048
            ):
                return data
        except (OSError, ValueError, RecursionError):
            pass
    return metadata(snapshot, staged=False)


def _image(modules, ip):
    match = None
    for module in modules:
        if not isinstance(module, dict):
            continue
        base, size, name = module.get("base"), module.get("size"), module.get("name")
        if _valid_module(name, base, size) and base <= ip < base + size:
            if match:  # Overlapping image ranges cannot identify a unique module.
                return None
            match = name, f"0x{ip - base:X}"
    return match


def attribute_dump(folder, fault):
    """Fill a missing module from this run without synthesizing an event or a frame."""
    if not fault or fault.get("module") or not re.fullmatch(r"0x[\da-fA-F]{1,8}", str(fault.get("address"))):
        return
    ip = int(fault["address"], 16)
    for snapshot in sorted(snapshots(folder)):
        data = _saved_modules(snapshot)
        if not (image := _image(data.get("modules", []), ip)):
            continue
        name, offset = image
        fault.update(module=name, offset=offset, location=f"{name}+{offset}", dump=data["dump"])
        access = data.get("access")
        if (
            fault.get("code") == "0xC0000005"
            and isinstance(access, dict)
            and access.get("instruction") == ip
            and access.get("operation") in _OPERATIONS.values()
            and type(access.get("address")) is int
            and 0 <= access["address"] < 2**32
        ):
            fault["access"] = dict(operation=access["operation"], address=f"0x{access['address']:08X}")
        return
