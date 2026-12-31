"""Offline review of RA2-use skirmish evidence. Does not start a game."""
import json
import os
import re
import subprocess
from html import escape
from pathlib import Path

from .dump import attribute_dump, snapshot_logs
from .fault import fault_report, syringe_exceptions

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
RECORDER = Path(os.environ.get("RA2_USE_RECORDER", ROOT / "out/recorder.exe")).resolve()
API_VERSION = 1


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _fault_summary(fault):
    if not fault:
        return ""
    action = fault["action"]
    step = f'{action["verb"]} {action["arg"]}（帧 {action["frame"]}）' if action else "无记录"
    frame = fault["frame"] if fault["frame"] is not None else "未知"
    fields = [
        ("异常码", fault["code"]), ("指令地址", fault["address"]), ("最后逻辑帧", frame),
        ("最近 Action", step), ("异常来源", fault["source"]),
    ]
    if access := fault.get("access"):
        fields.append(("访问", f'{access["operation"]} {access["address"]}'))
    if fault.get("dump"):
        fields.append(("转储", fault["dump"]))
    details = "".join(f"<span>{label} <code>{escape(str(value)) if value is not None else '未知'}</code></span>"
                      for label, value in fields)
    location = escape(fault["location"] or "模块未定位")
    return (f'<section class="fault"><h2>异常退出 · {location}</h2>'
            f'<div>{details}</div></section>')


def expected_teardown(report):
    """Hide confirmed teardown codes in summaries, including older known exits."""
    return (
        report.get("expected_teardown", report.get("known_exit_issue")) is True
        and report.get("loop_finished") is not False
        and not report.get("forced_shutdown") and not report.get("fault")
    )


def _review_exit(folder, report):
    # Reassess legacy exits in memory only. Never replace a recorded fault
    # unless the original logs identify that exact fault as expected teardown.
    if report.get("passed") or expected_teardown(report):
        return report
    if ("fault" in report or "expected_teardown" in report) and report.get("launcher_exit") != 0xC0000005:
        return report
    reviewed = report.copy()
    if "passed" in report:
        reviewed["original_passed"] = report["passed"]
    assess_exit(folder, reviewed)
    if report.get("fault") and reviewed.get("fault") == report["fault"]:
        return report
    return reviewed


def render_report(folder):
    try:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        # A crash can leave only raw logs. Don't invent a recorded verdict.
        logs = ("events.log", "Syringe.log", "debug.log", "except.txt")
        if not any((folder / name).is_file() for name in logs) and not any(snapshot_logs(folder)):
            raise
        report = {}
    report = _review_exit(folder, report)
    attribute_dump(folder, report.get("fault"))
    try:
        capture = capture_liveness(folder, decoded_count=report.get("decoded_frames"))
    except (ValueError, OSError) as e:
        # The page must still open; show the record as unusable.
        capture = dict(live=False, error=str(e))
    if capture is not None:
        report["capture"] = capture
    events = folder / "events.jsonl"
    lines = events.read_text(encoding="utf-8").splitlines() if events.exists() else []
    images = [p.stem[5:] for p in folder.glob("step-*.png") if re.fullmatch(r"step-[\w-]+", p.stem)]
    payload = dict(run=folder.name, report=report, events=[json.loads(line) for line in lines], images=images,
                   show_exit_codes=not expected_teardown(report))
    safe_json = json.dumps(payload, ensure_ascii=False).replace("<", r"\u003c")
    template = (HERE / "report.html").read_text(encoding="utf-8")
    before, after = template.split("@@PAYLOAD@@")
    before = before.replace("@@FAULT@@", _fault_summary(report.get("fault")))
    (folder / "index.html").write_text(before + safe_json + after, encoding="utf-8")


def write_events(folder, lines):
    marker = folder / "recording.ready"
    start = marker.read_text().strip() if marker.exists() else ""
    with (folder / "events.jsonl").open("w", encoding="utf-8") as out:
        for line in lines:
            match = re.fullmatch(r"native frame=(\d+) ms=(\d+) (.*)", line)
            if match:
                frame, ms, body = match.groups()
                item = {"frame": int(frame), "ms": int(ms), "event": body}
                if start.isdigit():
                    item["video_ms"] = int(ms) - int(start)
                fields, sep, caption = body.partition(" text=")
                item.update(dict(re.findall(r"(?:^| )(\w+)=([^ ]+)", fields)))
                if sep:
                    item["text"] = caption
                out.write(json.dumps(item, ensure_ascii=False) + "\n")


def check_broadcast(lines, shots, settings):
    # This fixture has one controller, fixed spawn positions and no executor
    # costs or other restrictions. Recompute membership from cells, not flags.
    low, high, rate = (settings[k] for k in ("min", "max", "rate"))
    observed, eligible = {}, set()
    pattern = re.compile(r"native frame=(\d+) ms=\d+ qa radio source=(\d+) from=(\d+),(\d+) "
                         r"receiver=(\d+) at=(\d+),(\d+) minimum=(\d+) maximum=(-?\d+) rate=(\d+) in_range=([01])")
    valid = bool(shots)
    end = int(shots[0]["frame"]) if shots and shots[0].get("frame", "").isdigit() else -1
    for line in lines:
        if " qa radio " not in line:
            continue
        m = pattern.fullmatch(line)
        if not m:
            valid = False
            continue
        frame, source, x, y, controller, cx, cy, lo, hi, period, hit = map(int, m.groups())
        if frame > end:
            continue
        distance = (cx - x)**2 + (cy - y)**2
        inside = distance >= low**2 and (high == -1 or distance <= high**2)
        seen = observed.setdefault(frame, set())
        valid &= ((lo, hi, period) == (low, high, rate) and inside == bool(hit)
                  and source not in seen and str(controller) == shots[0].get("caster"))
        seen.add(source)
        if inside:
            eligible.add(str(source))
    samples = list(observed)
    timed = (len(samples) >= 2 and len(samples) == end // rate + 1
             and all(frame == i * rate for i, frame in enumerate(samples))
             and all(group == observed[0] for group in observed.values()))
    actual = {s.get("caster") for s in shots[1:]}
    return [dict(name="按指定间隔搜索同一组单位", hits=len(samples), passed=timed),
            dict(name="按地图距离复算接令名单", hits=len(eligible), passed=valid and bool(eligible) and eligible == actual)]


# The Plan, Session and Verification all use the engine's packed hotkey
# code. Prepend modifiers in reverse to keep one spelling: CTRL+SHIFT+ALT+key.
KEYS = {"ESC": 27, "RIGHT": 2, "TAB": 9, "ENTER": 13, "SPACE": 32}
KEYS.update({f"F{i}": 111 + i for i in range(1, 13)})
KEYS.update({x: ord(x) for x in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"})
for modifier, bit in (("ALT", 0x400), ("SHIFT", 0x100), ("CTRL", 0x200)):
    KEYS.update({f"{modifier}+{name}": code | bit for name, code in KEYS.items()})
KEYS.update({"CTRL": 17, "SHIFT": 16, "ALT": 18})

_TYPE_RE = re.compile(r"[A-Za-z0-9_.-]{1,24}")
_LABEL_RE = re.compile(r"[A-Za-z0-9_-]{1,24}")
_IDS_RE = re.compile(r"[1-9]\d*(?:,[1-9]\d*){0,7}", re.ASCII)


def valid_type_name(text):
    return isinstance(text, str) and text != "-" and bool(_TYPE_RE.fullmatch(text))


def valid_label(text):
    return isinstance(text, str) and text != "-" and bool(_LABEL_RE.fullmatch(text))


def valid_unit_ids(text, *, max_count=8):
    if not (isinstance(text, str) and len(text) <= 24 and _IDS_RE.fullmatch(text)):
        return False
    ids = [int(v) for v in text.split(",")]
    return 1 <= len(ids) <= max_count and len(ids) == len(set(ids)) and all(v <= 0x7FFFFFFF for v in ids)


def _match_state_trace(args, body, frame, listed):
    m = re.fullmatch(
        rf"state={re.escape(str(args[0]))} money=-?\d+ owned=(\d+) selected=\d+ visible=(\d+) build=(\d+)",
        body,
    )
    return bool(
        m and all(int(count) == listed.get((frame, kind), 0) for count, kind in zip(m.groups(), ("own", "seen", "offer")))
    )


def _match_camera_trace(args, body, _frame, _listed):
    target = f"target={args[0]}" if len(args) == 1 else f"cell={args[0]},{args[1]}"
    return body == f"native=camera {target} result=accepted"


def _match_combat_trace(args, body, _frame, _listed):
    # check_native compares the verb and execution frame separately.
    target = f" cell={args[0]},{args[1]}" if args else ""
    return bool(re.fullmatch(rf"native=\S+ units=[1-9]\d*{target} result=accepted", body))


def _order_trace(fields):
    def match(args, body, _frame, _listed):
        return body.partition(" ")[2] == f"{fields.format(*args)} result=accepted"
    return match


def _match_production_trace(args, body, _frame, _listed):
    # The sidebar reports its own spelling of a type even for a mixed-case request.
    return body.partition(" ")[2].lower() == f"type={args[0].lower()} result=accepted"


# Single declarative schema for all Action kinds across offline Verification,
# Session Plan export, and Plan compilation.
VERB_SCHEMA = {
    "select": {"native": False, "arg": "type", "xy": "none"},
    "key": {"native": False, "arg": "key", "xy": "key"},
    "move": {"native": False, "arg": "none", "xy": "view"},
    "click": {"native": False, "arg": "none", "xy": "view"},
    "hover": {"native": False, "arg": "type", "xy": "offset"},
    "map": {"native": False, "arg": "type", "xy": "offset"},
    "dump": {"native": False, "arg": "label", "xy": "none"},
    "end": {"native": False, "arg": "none", "xy": "none"},
    "select-id": {
        "native": True,
        "arg": "ids",
        "xy": "none",
        "trace": lambda args, body, _f, _l: body == f"native=select-id units={args[0]} result=accepted",
    },
    "select-add": {
        "native": True,
        "arg": "ids",
        "xy": "none",
        "trace": lambda args, body, _f, _l: body == f"native=select-add units={args[0]} result=accepted",
    },
    "attack-id": {
        "native": True,
        "arg": "id",
        "xy": "none",
        "trace": lambda args, body, _f, _l: bool(
            re.fullmatch(rf"native=attack-id units=[1-9]\d* target={args[0]} result=accepted", body)
        ),
    },
    "produce": {
        "native": True,
        "arg": "type",
        "xy": "none",
        "trace": lambda args, body, _f, _l: body.lower() == f"native=produce type={args[0]} result=accepted".lower(),
    },
    "state": {
        "native": True,
        "arg": "label",
        "xy": "none",
        "trace": _match_state_trace,
    },
    "move-to": {
        "native": True,
        "arg": "none",
        "xy": "cell",
        "trace": lambda args, body, _f, _l: bool(
            re.fullmatch(rf"native=move-to units=[1-9]\d* cell={args[0]},{args[1]} result=accepted", body)
        ),
    },
    "place": {
        "native": True,
        "arg": "type",
        "xy": "cell",
        "trace": lambda args, body, _f, _l: (
            body.lower() == f"native=place type={args[0]} cell={args[1]},{args[2]} result=accepted".lower()
        ),
    },
    "deploy": {
        "native": True,
        "arg": "none",
        "xy": "none",
        "trace": lambda _args, body, _f, _l: bool(
            re.fullmatch(r"native=deploy units=[1-9]\d* result=accepted", body)
        ),
    },
    "camera": {"native": True, "arg": "optional-id", "xy": "cell", "trace": _match_camera_trace},
    "stop": {"native": True, "arg": "none", "xy": "none", "trace": _match_combat_trace},
    "guard": {"native": True, "arg": "none", "xy": "none", "trace": _match_combat_trace},
    "scatter": {"native": True, "arg": "none", "xy": "none", "trace": _match_combat_trace},
    "attack-move": {"native": True, "arg": "none", "xy": "cell", "trace": _match_combat_trace},
    "group-set": {"native": True, "arg": "none", "xy": "group", "trace": _order_trace("group={0}")},
    "group-select": {"native": True, "arg": "none", "xy": "group", "trace": _order_trace("group={0}")},
    "primary": {"native": True, "arg": "id", "xy": "none", "trace": _order_trace("target={0}")},
    "repair": {"native": True, "arg": "id", "xy": "none", "trace": _order_trace("target={0}")},
    "toggle-power": {"native": True, "arg": "id", "xy": "none", "trace": _order_trace("target={0}")},
    "sell": {"native": True, "arg": "id", "xy": "none", "trace": _order_trace("target={0}")},
    "suspend": {"native": True, "arg": "type", "xy": "none", "trace": _match_production_trace},
    "abandon": {"native": True, "arg": "type", "xy": "none", "trace": _match_production_trace},
    "fire-sw": {"native": True, "arg": "type", "xy": "cell", "trace": _order_trace("type={0} cell={1},{2}")},
}

PANEL = tuple(v for v, s in VERB_SCHEMA.items() if not s["native"])
NATIVE_LABEL = tuple(v for v, s in VERB_SCHEMA.items() if s["native"] and s["arg"] != "none" and s["xy"] == "none")
NATIVE = tuple(v for v, s in VERB_SCHEMA.items() if s["native"])


def _parameter_kinds(schema, arg):
    # The camera takes either a target ID or a map cell, never both.
    if schema["arg"] == "optional-id":
        return ("none", "cell") if arg == "-" else ("id", "none")
    return schema["arg"], schema["xy"]


def validate_action_tokens(verb, arg, x, y, *, strict_bounds=False):
    schema = VERB_SCHEMA.get(verb)
    if schema is None:
        return f"unknown verb {verb}"
    if any(type(v) is not int or not (-2**31 <= v < 2**31) for v in (x, y)):
        return f"{verb} requires 32-bit integer coordinates"
    arg_kind, xy_kind = _parameter_kinds(schema, arg)
    if arg_kind == "none":
        if arg != "-":
            return f"{verb} takes no argument"
    elif arg_kind == "key":
        if KEYS.get(arg) != x or y != 0:
            return f"key {arg} {x} {y} does not match the Plan key table"
    elif arg_kind == "label":
        if not valid_label(arg):
            return f"bad label {arg} for {verb}"
    elif arg_kind == "type":
        if not valid_type_name(arg):
            return f"bad unit or building type {arg} for {verb}"
    elif arg_kind == "id":
        if not valid_unit_ids(arg, max_count=1):
            return f"bad target ID {arg} for {verb}"
    elif arg_kind == "ids":
        if not valid_unit_ids(arg, max_count=8):
            return f"bad unit ID list {arg} for {verb}"

    if xy_kind == "none":
        if (x, y) != (0, 0):
            return f"{verb} takes no numbers"
    elif xy_kind == "cell":
        if not (0 <= x <= 511 and 0 <= y <= 511):
            return f"{verb} expects cell coordinates in 0..511"
    elif xy_kind == "group":
        if not (0 <= x <= 9 and y == 0):
            return f"{verb} expects a group in 0..9 and zero Y"
    elif xy_kind == "view" and strict_bounds:
        if not (0 <= x <= 8192 and 32 <= y <= 8192):
            return f"{verb} coordinates out of bounds"
    elif xy_kind == "offset" and strict_bounds:
        if not (-512 <= x <= 512 and -512 <= y <= 512):
            return f"{verb} cell offsets out of bounds"
    return None


def _step_columns(schema, arg):
    """Plan columns exposed in a JSON step, in order. Key codes are derived from the name."""
    arg_kind, xy_kind = _parameter_kinds(schema, arg)
    if xy_kind == "group":
        return ("x",)
    columns = ("arg",) if arg_kind != "none" else ()
    return columns if xy_kind in ("none", "key") else columns + ("x", "y")


def step_from_tokens(at, verb, arg, x, y):
    values = dict(arg=arg, x=x, y=y)
    return [at, verb, *(values[k] for k in _step_columns(VERB_SCHEMA[verb], arg))]


def tokens_from_step(step, *, strict_bounds=True):
    if not isinstance(step, list) or len(step) < 2:
        raise ValueError("Malformed step")
    at, verb, *args = step
    schema = VERB_SCHEMA.get(verb)
    if schema is None:
        raise ValueError(f"Unsupported verb {verb}")
    columns = _step_columns(schema, args[0] if args and isinstance(args[0], str) else "-")
    if len(args) != len(columns):
        raise ValueError(f"{verb} expects {len(columns)} parameter(s), got {len(args)}")
    values = dict(zip(columns, args))
    arg, x, y = values.get("arg", "-"), values.get("x", 0), values.get("y", 0)
    if schema["xy"] == "key":
        if not isinstance(arg, str) or arg not in KEYS:
            raise ValueError(f"Unknown key {arg!r}")
        x = KEYS[arg]
    problem = validate_action_tokens(verb, arg, x, y, strict_bounds=strict_bounds)
    if problem:
        raise ValueError(problem)
    return at, verb, arg, x, y


def check_native(lines, steps):
    # Each native Action must be followed, on the frame it ran on, by the outcome
    # the executor wrote, with the parameters of the saved Plan and accepted.
    wanted = [step for step in steps if step[1] in NATIVE]
    if not wanted:
        return []
    ran, outcomes, listed = [], [], {}
    for line in lines:
        m = re.fullmatch(r"native frame=(\d+) ms=\d+ qa (.*)", line)
        if not m:
            continue
        frame, body = int(m[1]), m[2]
        if a := re.match(r"action=(\S+) arg=\S+ due=\d+ ", body):
            if a[1] in NATIVE:
                ran.append((frame, a[1]))
        elif o := re.match(r"(?:native=(\S+)|state=\S+) ", body):
            outcomes.append((frame, o[1] or "state", body))
        elif o := re.match(r"(own|seen|offer)=", body):
            listed[frame, o[1]] = listed.get((frame, o[1]), 0) + 1
    hits = 0
    for (_at, verb, *args), (frame, name, body) in zip(wanted, outcomes):
        hits += bool(name == verb and VERB_SCHEMA[verb]["trace"](args, body, frame, listed))
    ok = hits == len(wanted) == len(outcomes) and ran == [(frame, name) for frame, name, _ in outcomes]
    return [dict(name="原生动作留痕", hits=hits, passed=ok)]


def evaluate(folder, spec, *, save=False):
    lines = (folder / "events.log").read_text(encoding="utf-8", errors="replace").splitlines()
    if save:
        write_events(folder, lines)
    checks = []
    for title, pattern, minimum, *maximum in spec.get("checks", []):
        count = sum(pattern in line for line in lines)
        ok = count >= minimum and (not maximum or count <= maximum[0])
        checks.append(dict(name=title, hits=count, passed=ok))
    actions = [(int(m[3]), m[1], m[2]) for line in lines
               if (m := re.search(r"qa action=(\S+) arg=(\S+) due=(\d+) ", line))]
    expected = [tokens_from_step(step, strict_bounds=False)[:3] for step in spec["steps"]]
    checks.append(dict(name="动作顺序完整", hits=len(actions),
                       passed=actions == expected))
    checks.extend(check_native(lines, spec["steps"]))
    dumps = [s[2] for s in spec["steps"] if s[1] == "dump"]
    checks.extend(check_snapshots(folder, dumps))
    if spec.get("single_volley"):
        shots = [dict(re.findall(r"(\w+)=([^ ]+)", line)) for line in lines if " fire caster=" in line]
        def unique(field):
            return {s.get(field) for s in shots}
        count = len(shots)
        linked = [re.search(r" id=(\d+) .* controller=(\d+)$", line) for line in lines
                  if " cast type=" in line and not line.endswith(" controller=0")]
        ok = (count >= 2 and len(linked)==count-1 and all(linked)
              and all(None not in unique(k) for k in ("frame","to","bullet","caster"))
              and len(unique("frame")) == len(unique("to")) == 1
              and len(unique("bullet")) == len(unique("caster")) == count
              and {m[2] for m in linked} == {shots[0]["caster"]}
              and {m[1] for m in linked} == unique("caster") - {shots[0]["caster"]})
        checks.append(dict(name="同一帧向同一格协同发射", hits=count, passed=bool(ok)))
        if "broadcast" in spec:
            checks.extend(check_broadcast(lines, shots, spec["broadcast"]))
    return checks


def check_snapshots(folder, dumps):
    snapshots = sum((folder / f"step-{name}.png").is_file() for name in dumps)
    checks = [dict(name="快照完整", hits=snapshots, passed=snapshots == len(dumps))]
    record = _capture_record(folder)
    if record is not None:
        labels = [shot["label"] for shot in record["screenshots"]]
        checks.append(dict(name="录像截图清单", hits=len(labels), passed=labels == dumps))
    return checks


def decoded_frames(folder):
    """Return the number of decodable samples, even in an all-black recording."""
    return _decode_video(folder)[0]


def _decode_video(folder):
    # Keep a finite limit even with corrupt metadata. Decoding remains available
    # independently of the capture-liveness verdict, including on older Evidence.
    try:
        data = _capture_record(folder)
    except (ValueError, OSError):
        data = None
    seconds = data["duration_ms"] // 1000 if data else 0
    timeout = max(40, min(600, 20 + 2 * seconds))
    try:
        return int(subprocess.check_output([RECORDER, "--verify", folder / "game.mp4"], timeout=timeout)), False
    except subprocess.CalledProcessError as exc:
        # New recorders distinguish a decodable black video from damaged media.
        if exc.returncode == 3 and exc.output and exc.output.strip().isdigit() and int(exc.output) > 0:
            return int(exc.output), True
        raise


def _capture_record(folder):
    path = folder / "capture.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"capture.json cannot be read: {e}") from None
    names = ("samples", "fresh", "duration_ms", "longest_gap_ms", "longest_gap_at_ms")
    shots = data.get("screenshots") if isinstance(data, dict) else None
    if (not isinstance(shots, list) or data.get("version") != 1
            or any(type(data.get(k)) is not int or data[k] < 0 for k in names)
            or data["fresh"] > data["samples"]
            or ("nonblack" in data and (type(data["nonblack"]) is not int or not 0 <= data["nonblack"] <= data["fresh"]))
            or any(not isinstance(s, dict) or type(s.get("label")) is not str or not s["label"]
                   or type(s.get("age_ms")) is not int or s["age_ms"] < 0
                   or ("black" in s) != ("nonblack" in data)
                   or ("black" in s and type(s["black"]) is not bool)
                   for s in shots)):
        raise ValueError("capture.json is not a version 1 capture record.")
    return data


def capture_liveness(folder, *, gap_ms=1000, screenshot_ms=500, decoded_count=None):
    """Whether the recorder kept receiving fresh frames, from its capture.json.

    The video repeats the last frame while the window delivers nothing, so the
    frame count cannot show this. Returns None for Evidence recorded before the
    record existed. Live 12 fps WGC runs measured 146-167 ms gaps and 0 ms
    screenshot age, well inside the 1000 ms / 500 ms defaults.
    """
    data = _capture_record(folder)
    if data is None:
        return None
    shots = data["screenshots"]
    stale = [s["label"] for s in shots if s["age_ms"] > screenshot_ms]
    result = dict(samples=data["samples"], fresh=data["fresh"], longest_gap_ms=data["longest_gap_ms"],
                  longest_gap_at_ms=data["longest_gap_at_ms"], stale=stale,
                  live=data["fresh"] > 0 and data["longest_gap_ms"] <= gap_ms and not stale)
    if "nonblack" in data:
        black = [s["label"] for s in shots if s["black"]]
        result.update(nonblack=data["nonblack"], black_screenshots=black)
        result["live"] = result["live"] and data["nonblack"] > 0 and not black
        if decoded_count is not None and decoded_count != data["samples"]:
            result.update(live=False, sample_mismatch=True)
    return result


def spawner_debug_confirmed(events: str, debug: str) -> bool:
    """Match the Spawner debug option and supported release to this process's module map."""
    modules = list(re.finditer(
        r"^native frame=\d+ ms=\d+ qa module base=(0x[0-9A-F]{8}) size=(0x[0-9A-F]{8}) "
        r"name=CnCNet-Spawner\.dll$", events, re.M
    ))
    if len(modules) != 1:
        return False
    module = modules[0]
    base, size = int(module[1], 16), int(module[2], 16)
    if not 0 < base < base + size <= 2**32:
        return False
    if re.search(r"^native frame=\d+ ms=\d+ qa (?:play|action=|finished |exit )", events[:module.start()], re.M):
        return False
    markers = re.findall(
        r"^(?:\[Spawner\] (?:Skip create AppMutex|Initialized YRpp Spawner)|Module CnCNet-Spawner\.dll\b"
        r"|Adding event EXIT).*", debug, re.M
    )
    if markers and markers[-1] == "Adding event EXIT":
        markers.pop()
    return (
        len(markers) == 3
        and markers[0] == "[Spawner] Skip create AppMutex."
        and markers[1] in {
            "[Spawner] Initialized YRpp Spawner (regular) Release Build 0.0.0.17",
            "[Spawner] Initialized YRpp Spawner (regular) Release Build 0.0.0.18",
        }
        and markers[2] == f"Module CnCNet-Spawner.dll  base address : {module[1]}."
    )


def confirmed_exit(events, debug):
    # The event log contains only this run. Reject fallback window closes and
    # require the engine to acknowledge the queued EXIT on the same game frame.
    markers = re.findall(r"^native frame=(\d+) ms=\d+ qa (finished .*|exit .*)$", events, re.M)
    if len(markers) != 2:
        return False
    (end, result), (frame, queued) = markers
    if result != "finished result=complete" or queued != "exit queued=1" or int(frame) < int(end):
        return False
    markers = re.findall(r"^Adding event EXIT$|SawCompletion=\d+$|^Processing EXIT event on frame \d+$"
                         r"|^Game loop finished\.", debug, re.M)
    tail = [f"Processing EXIT event on frame {frame}", "Game loop finished."]
    if markers == ["Adding event EXIT", "SawCompletion=1", *tail]:
        return True
    # This Spawner build can omit the statistics message entirely. An explicit
    # negative or truncated completion message is never equivalent to absence.
    return (
        markers == ["Adding event EXIT", *tail]
        and "SawCompletion" not in debug and "Sending game results" not in debug
        and spawner_debug_confirmed(events, debug)
    )


def _clock_seconds(stamp):
    h, m, s = map(int, stamp.split(":"))
    return h * 3600 + m * 60 + s


def expected_exceptions(log, engine):
    # The debugger also reports handled exceptions during startup. Keep addresses
    # relative to this log: module addresses can change between launches.
    exceptions, complete = syringe_exceptions(log)
    if not complete:
        return False
    faults = []
    for stamp, code, address in exceptions:
        if code.upper() != "C0000005":
            return False
        faults.append((stamp, address))
    done = re.search(r"^\[(\d\d:\d\d:\d\d)\] SyringeDebugger::Run: Done with exit code ", log, re.M)
    if not done:
        return False
    if engine == "1":
        return not faults
    if len(faults) != 2 or faults[0][1] != faults[1][1]:
        return False
    pair_gap = (_clock_seconds(faults[1][0]) - _clock_seconds(faults[0][0])) % 86400
    done_gap = (_clock_seconds(done[1]) - _clock_seconds(faults[1][0])) % 86400
    return pair_gap <= 2 and done_gap <= 10


def assess_exit(folder, report):
    def read(name):
        path = folder / name
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    debug, log = read("debug.log"), read("Syringe.log")
    events, exception = read("events.log"), read("except.txt").strip()
    for path in snapshot_logs(folder):
        if not exception and path.name == "except.txt":
            exception = read(path.relative_to(folder)).strip()
        elif not debug and path.name == "debug.log":
            debug = read(path.relative_to(folder))
    codes = re.findall(r"Done with exit code ([0-9a-fA-F]+)\b", log)
    engine = report.setdefault("engine_exit", codes[-1] if codes else "unknown")
    launcher = report.get("launcher_exit")
    scenario = report.get("scenario_passed", False)
    report["loop_finished"] = "Game loop finished" in debug
    forced = report.get("forced_shutdown", False)
    clean = bool(re.fullmatch("0+", engine)) and launcher == 0 and not forced
    # Diagnose shutdown independently of the recording, checks and restoration.
    # Only a complete scenario can turn a confirmed teardown into a pass.
    teardown = (
        not forced and launcher == 0xC0000005 and engine.upper() in ("1", "C0000005") and codes == [engine]
        and read("result.txt").strip() == "complete" and confirmed_exit(events, debug)
        and expected_exceptions(log, engine)
    )
    fault = fault_report(log, events, exception, debug, clean=clean, teardown=teardown)
    if report.get("fault"):
        # Before expected_teardown, a failed check made the debugger's final
        # pair look like a fault. Match the full original diagnosis, not the code.
        if teardown and report["fault"] == fault_report(
            log, events, exception, debug, clean=clean, teardown=False
        ):
            del report["fault"]
        else:
            fault = report["fault"]
    if fault:
        attribute_dump(folder, fault)
        report["fault"] = fault
    report["clean_exit"] = clean and not fault
    report["expected_teardown"] = teardown and not fault
    report["known_exit_issue"] = (
        report["expected_teardown"] and scenario and report.get("restored") is True and report.get("errors") == []
        and bool(report.get("checks")) and all(c["passed"] for c in report["checks"])
        and report.get("decoded_frames", 0) > 0
    )
    report["passed"] = scenario and (report["clean_exit"] or report["known_exit_issue"])


def recorded_steps(folder):
    # Read the independently saved plan, including coordinates missing from
    # the event stream. This tool never replays those actions into a game.
    # Every token of `<frame> <verb> <arg> <x> <y>` is checked so no tampered
    # parameter can hide in an unused column.
    for line in (folder / "plan.txt").read_text(encoding="ascii").splitlines():
        frame, verb, label, x, y = line.split()
        fi, xi, yi = int(frame), int(x), int(y)
        if (frame, x, y) != (str(fi), str(xi), str(yi)):
            raise ValueError(f"Recorded {verb} action has a non-canonical number.")
        problem = validate_action_tokens(verb, label, xi, yi)
        if problem:
            raise ValueError(f"Recorded {verb} action is invalid: {problem}")
        yield step_from_tokens(fi, verb, label, xi, yi)


def verify(folder, spec):
    if spec["steps"] != list(recorded_steps(folder)):
        raise ValueError("Recorded actions differ. Change only the checks or run the new script in-game.")
    checks = evaluate(folder, spec)
    frames, black_video = _decode_video(folder)
    recorded = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    ok = not black_video and all(c["passed"] for c in checks) and frames == recorded.get("decoded_frames")
    ok = ok and (folder / "result.txt").read_text().strip()=="complete"
    shown = dict(recheck_passed=ok, frames=frames, checks=checks)
    if black_video:
        shown["black_video"] = True
    reviewed = _review_exit(folder, recorded) if recorded.get("launcher_exit") == 0xC0000005 else recorded
    if not expected_teardown(reviewed):
        shown["original_engine_exit"] = recorded.get("engine_exit")
    # The frame count is the same whether or not the capture stalled. Evidence
    # recorded before capture.json existed has no record and is judged as before.
    capture = capture_liveness(folder, decoded_count=frames)
    if capture is not None:
        ok = shown["recheck_passed"] = ok and capture["live"]
        shown["capture"] = capture
    print(json.dumps(shown, ensure_ascii=False, indent=2))
    return 0 if ok else 1
