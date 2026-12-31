"""Attribute a QA run's first unexpected exception using only that run's logs."""

import re
from pathlib import PureWindowsPath
from urllib.parse import unquote

_EXCEPTION = re.compile(
    r"^\[(\d\d:\d\d:\d\d)\] SyringeDebugger::HandleException: "
    r"Exception \(Code: 0x([\da-fA-F]{8}) at (0x[\da-fA-F]{1,8})\)!$",
    re.M,
)
_NOTIFICATIONS = {"04242420", "E0434352", "E0434F4E", "E06D7363"}


def syringe_exceptions(log):
    """Separate handled startup exceptions from possible faults, retaining log order."""
    records = _EXCEPTION.findall(log)
    complete = len(records) == log.count("Exception (Code:")
    # This AV pair is reported immediately after hook creation and before
    # the first CLR notification. Logging registers may take a second.
    hooks = re.search(r"^\[.*?\] SyringeDebugger::HandleException: Creating code hooks\.\n", log, re.M)
    if (
        hooks
        and len(records) >= 3
        and not log.count("Exception (Code:", 0, hooks.start())
        and _EXCEPTION.match(log, hooks.end())
        and records[0][1] == "C0000005"
        and records[0][1:] == records[1][1:]
        and records[2][1] == "04242420"
    ):
        records = records[2:]
    return [r for r in records if r[1].upper() not in _NOTIFICATIONS], complete


_HEX = r"(?:0x)?([0-9a-f]{1,8})\b"
_TRACE_MODULE = re.compile(
    rf"^native frame=\d+ ms=\d+ qa module base={_HEX} size={_HEX} name(_pct)?=(.+)$", re.I | re.M
)
_LOG_MODULE = re.compile(
    rf"""(?ix)\b(?:module|loaded\s+dll)\s*[:]?\s*["']?(.+?\.(?:dll|exe))["']?
         [,\s]+(?:at|base(?:\s+address)?)\s*[:=]?\s*{_HEX}
         [,\s(]+size\s*[:=]?\s*{_HEX}"""
)


def _module(ip, events, log):
    if ip is None:
        return None, None
    for base, size, encoded, name in _TRACE_MODULE.findall(events):
        start = int(base, 16)
        if start <= ip < start + int(size, 16):
            return unquote(name) if encoded else name, f"0x{ip - start:X}"
    for name, base, size in _LOG_MODULE.findall(log):
        start = int(base, 16)
        if start <= ip < start + int(size, 16):
            return PureWindowsPath(name).name, f"0x{ip - start:X}"
    return None, None


_FRAME = re.compile(r"\b(?:(?:current|logic|game)\s*)?frame\s*[:=]?\s*(\d{1,10})\b", re.I)


def _context(events, fault_frame, debug):
    frame = action = None
    for trace in re.finditer(r"^native frame=(\d{1,10}) ms=\d+ (.*)$", events, re.M):
        frame, body = int(trace[1]), trace[2]
        if fault_frame is not None and frame > fault_frame:
            break
        if step := re.fullmatch(r"qa action=(\S+) arg=(\S+) due=(\d{1,10}) elapsed=(\d{1,10})", body):
            action = dict(frame=frame, verb=step[1], arg=step[2], due=int(step[3]), elapsed=int(step[4]))
    if fault_frame is not None:
        return fault_frame, action
    if frames := _FRAME.findall(debug):
        frame = max(frame or 0, int(frames[-1]))
    return frame, action


_ENGINE_EXCEPTION = re.compile(
    rf"\b(?:unhandled |fatal )?exception(?: code)?\s*[:=]?\s*(?:0x)?([0-9a-f]{{8}})\s+at\s+{_HEX}", re.I
)


def fault_report(log, events, exception, debug, *, clean, teardown):
    records, _ = syringe_exceptions(log)
    if teardown and records:
        # Older runs have no module map. With a map, the known ntdll teardown
        # pair must not hide an AV from a Target mod at the same time.
        image, _ = _module(int(records[0][2], 16), events, log)
        if image or _TRACE_MODULE.search(events):
            teardown = bool(image and image.casefold() == "ntdll.dll")
    if records and not teardown:
        _, code, address = records[0]
        source, ip = "Syringe.log", int(address, 16)
    elif error := _ENGINE_EXCEPTION.search(exception):
        source, code, ip = "except.txt", error[1], int(error[2], 16)
    elif exception and re.search(r"\b(?:exception code|exception address|EIP)\s*[:=]", exception, re.I):
        error = re.search(rf"\bexception code\s*[:=]\s*{_HEX}", exception, re.I)
        address = re.search(rf"\b(?:exception address|EIP)\s*[:=]\s*{_HEX}", exception, re.I)
        code = error[1] if error else None
        ip = int(address[1], 16) if address else None
        source = "except.txt"
    elif error := _ENGINE_EXCEPTION.search(debug):
        source, code, ip = "debug.log", error[1], int(error[2], 16)
    elif exception:
        source, code, ip = "except.txt", None, None
    elif not (clean or teardown) and (log or debug or events):
        # A truncated debugger log can leave a failed process exit and an
        # Action Trace but no exception. Neither exit code is a substitute.
        source = code = ip = None
    else:
        return None
    at = _FRAME.search(exception)
    frame, action = _context(events, int(at[1]) if at else None, debug)
    module, offset = _module(ip, events, log)
    return dict(
        code=f"0x{int(code, 16):08X}" if code else None,
        address=f"0x{ip:08X}" if ip is not None else None,
        source=source,
        module=module,
        offset=offset,
        location=f"{module}+{offset}" if module else None,
        frame=frame,
        action=action,
    )
