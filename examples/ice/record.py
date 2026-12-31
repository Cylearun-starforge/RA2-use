"""Local QA scenario for Heck Freezes Over. See README.md before use."""

import argparse
import json
import math
import time
from configparser import ConfigParser
from pathlib import Path

from ra2_use.run import live_session
from ra2_use.session import Session


def sequence(s: Session, folder: Path):
    st, frame, own, build = {}, 0, [], {}

    def log(*a):
        print(*a, flush=True)

    def save(name, data):
        (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def state():
        nonlocal st, frame, own, build
        r = s.state()
        if not r["singlePlayer"] or r["session"] != "playing":
            raise RuntimeError("Expected a playing single-player QA session")
        st = r["state"]
        frame = r["frame"]
        own = st["owned"]
        build = {b["type"]: b["state"] for b in st["build"]}
        with (folder / "states.ndjson").open("a") as f:
            f.write(json.dumps(st) + "\n")

    def units(k):
        return [u for u in own if u["type"] == k]

    def xy(u):
        return (u["x"], u["y"])

    def d2(p, q):
        return sum((a - b) ** 2 for a, b in zip(p, q))

    def act(v, a="-", x=0, y=0):
        r = s.action(v, str(a), x, y)
        log(r["frame"], v, a, x, y, r["status"], r["reason"])
        if r["status"] != "ok":
            raise RuntimeError(r["reason"])

    def wait(n):
        s.wait(frame + n)
        state()

    def until(pred, limit=420):
        start = frame
        while not pred():
            if frame - start > limit:
                raise RuntimeError((frame, build, [(u["type"], xy(u), u["mission"]) for u in own]))
            wait(5)

    def shot(name):
        act("dump", name)
        save(name + ".json", st)

    def select(u):
        act("select-id", u["id"])

    def grid(pt, t=None):
        r = s.grid(*pt, 12, t)
        if r["status"] != "ok":
            raise RuntimeError(r.get("reason"))
        return [c for c in r["grid"]["cells"] if not c["shrouded"]]

    def start(k):
        until(lambda: build.get(k) == "available")
        act("produce", k)
        wait(5)

    def place(k, goal, num=1):
        until(lambda: build.get(k) == "ready", 2150)
        options = grid(base, k)
        free = [xy(c) for c in options if c.get("placeable")]
        save(k + str(num) + "-grid.json", options)
        if not free:
            raise ValueError("No legal site " + k)
        p = min(free, key=lambda p: d2(p, goal))
        act("place", k, *p)
        wait(6)
        until(lambda: len(units(k)) >= num)
        log("Building", k, xy(units(k)[-1]), "money", st["money"])
        return xy(units(k)[-1])

    # Check the opening before issuing orders.
    state()
    wait(14)
    log("Opening", [(u["type"], xy(u)) for u in own], st["money"])
    shot("start")
    m = units("AMCV")[0]
    base = xy(m)
    if d2(base, (39, 82)) > 16:
        raise ValueError(("Unexpected start", base))
    save("opening-grid.json", grid(base))
    select(m)
    wait(9)
    act("deploy")
    wait(9)
    until(lambda: units("GACNST"))
    base = xy(units("GACNST")[0])
    log("Yard", base)
    if base[0] not in range(35, 42):
        raise ValueError(("Unexpected yard", base))
    notes = []

    def note(k, *a):
        log(frame, k, *a)
        notes.append([frame, k, *a])
        save("decisions.json", notes)

    def camera(p):
        if isinstance(p, int):
            act("camera", p)
        else:
            act("camera", "-", *p)
        wait(7)

    def mapat(p):
        act("map", "GACNST", p[0] - base[0], p[1] - base[1])
        wait(5)

    def look(k):
        return next((u for u in own if u["id"] == k), None)

    def live_order(u, p):
        camera(p)
        select(u)
        wait(4)
        mapat(p)

    def miner_order(u, gem):
        goal = (28, 92) if gem else (44, 72)
        ore = [xy(c) for c in grid(goal) if c.get("ore") and d2(xy(c), goal) < 48]
        if not ore:
            return
        p = min(ore, key=lambda p: d2(p, goal) + sum(10 for v in units("CMIN") if d2(xy(v), p) <= 2))
        note("gems" if gem else "gold", u["id"], p)
        live_order(u, p)

    start("GAPOWR")
    shot("yard")
    place("GAPOWR", (34, 84))
    start("GAPILE")
    shot("power")
    place("GAPILE", (42, 77))
    start("ADOG")
    start("GAREFN")
    shot("barracks")
    known = set()
    roads = set()
    goals = {}
    last = {}
    sent = {}
    stops = []
    discover = {}
    missions = {}
    assigned = set()
    captures = set()
    camera_until = 0

    def discover_oil():
        for u in st["visible"]:
            if u["type"] == "CAOILD" and u["side"] == "neutral" and u["id"] not in discover:
                discover[u["id"]] = xy(u)
                note("found", u["id"], xy(u))
        for u in units("CAOILD"):
            if xy(u) not in captures:
                captures.add(xy(u))
                note("captured", xy(u), len(captures))
                if len(captures) <= 3:
                    shot("owned" + str(len(captures)))

    def scan(p):
        cells = grid(p)
        for c in cells:
            known.add(xy(c))
            if c.get("passable"):
                roads.add(xy(c))
        return cells

    def uv(p):
        return (p[0] - p[1], p[0] + p[1])

    def distance(a, b):
        return math.sqrt(d2(a, b))

    # Scout along short initial routes, then prefer unexplored edges.
    def explore(i, dog):
        nonlocal camera_until
        key = dog["id"]
        p = xy(dog)
        age = frame - last.get(key, -500)
        if age < 41:
            return
        if dog["mission"] == "Move" and key in sent and d2(sent[key], p) > 10 and age < 480:
            if age % 80 < 19:
                scan(p)
            return
        cells = scan(p)
        init = [[(29, 92), (33, 109)], [(55, 101)], [(54, 65)]][i]
        route = goals.setdefault(i, init)
        if route and (d2(p, route[0]) < 15 or age > 250 and key in sent):
            route.pop(0)
        if route:
            opts = [
                xy(c)
                for c in cells
                if c.get("passable")
                and d2(xy(c), p) > 6
                and xy(c) not in stops
                and not c.get("ore")
                and all(d2(xy(c), xy(o)) > 2 for o in own if o["type"].startswith("GA"))
            ]
            q = min(opts, key=lambda v: d2(v, route[0]), default=None)
            if q is None or d2(q, route[0]) >= d2(p, route[0]):
                route.pop(0)
                q = None
        else:
            q = None
        if q is None:

            def frontier(q):
                x, y = q
                return sum(
                    (x + a, y + b) not in known
                    for a, b in ((-4, 0), (4, 0), (0, 4), (0, -4), (-3, 3), (3, -3), (3, 3), (-3, -3))
                )

            def score(q):
                u, v = uv(q)
                if not (-82 <= u <= 82 and 103 <= v <= 277):
                    return -9999
                near = min([distance(q, s) for j, s in sent.items() if j != key] + [25])
                return (
                    3.6 * frontier(q)
                    - distance(p, q) * 0.8
                    - max(0, abs(u - [-53, 0, 53][i]) - 34) * 0.62
                    - min(15, max(0, 16 - near))
                )

            candidates = [
                q
                for q in roads
                if q not in blocked
                and d2(q, p) >= 34
                and frontier(q) >= 2
                and all(d2(q, b) > 12 for b in discover.values())
            ]
            if not candidates:
                return
            q = max(candidates, key=score)
        if q == sent.get(key):
            return
        select(dog)
        result = s.action("move-to", "-", *q)
        if result["status"] != "ok":
            note("blocked", key, q, result["reason"])
            roads.discard(q)
            last[key] = frame
            return
        sent[key] = q
        last[key] = frame
        stops.append(q)
        blocked.update((q[0] + x, q[1] + y) for x in range(-2, 3) for y in range(-2, 3))
        if key not in shown and frame > 1200:
            shown.add(key)
            camera(key)
            shot("scout" + str(i))
            camera_until = frame + 48

    blocked = set()
    shown = set()
    scan(base)
    for i in range(3):
        until(lambda: len(units("ADOG")) > i)
        if i < 2:
            start("ADOG")
        wait(12)
        dog = units("ADOG")[i]
        explore(i, dog)
        discover_oil()
    ids = [u["id"] for u in units("ADOG")]
    note("scouts", ids)

    # Assign engineers only to previously seen neutral derricks.
    def dispatch_engineers():
        nonlocal camera_until
        targets = [
            k
            for k, v in discover.items()
            if k not in assigned and v not in captures and (v[0] + 1, v[1] + 1) in known
        ]
        idle = [u for u in units("ENGINEER") if u["id"] not in missions]
        if targets and idle:
            u = idle[0]
            k = min(targets, key=lambda k: d2(discover[k], xy(u)))
            pt = discover[k]
            if frame - last.get("eng", 0) < 309 or u["mission"] not in ("Guard", "Area_Guard", "Move"):
                return
            if (pt[0] + 1, pt[1] + 1) not in known:
                return
            live_order(u, (pt[0] + 1, pt[1] + 1))
            missions[u["id"]] = k
            assigned.add(k)
            note("dispatch", u["id"], pt)
            if len(missions) < 4:
                shot("eng" + str(len(missions)))
            camera_until = frame + 70
        elif (
            targets
            and not idle
            and build.get("ENGINEER") == "available"
            and st["money"] > 900
            and frame - last.get("eng", -1000) > 120
        ):
            start("ENGINEER")
            last["eng"] = frame
            note("train", len(targets))

    pending = [("GAREFN", (29, 88), 1), ("GAWEAP", (45, 78), 1), ("GAREFN", (42, 74), 2)]
    ref = wf = ref2 = None
    miners = set()
    first = None
    train = 0

    lastsummary = 0
    lastengcam = 0
    fullstart = None
    lastsurvey = 0

    def reset_cam():
        nonlocal camera_until
        camera(base)
        camera_until = 0

    def taskplace():
        nonlocal ref, wf, ref2, camera_until
        k, g, n = pending[0]
        if build.get(k) == "ready":
            reset_cam()
            loc = place(k, g, n)
            pending.pop(0)
            note("built", k, n, loc)
            if k == "GAWEAP":
                wf = loc
            elif n == 1:
                ref = loc
                start("GAWEAP")
            else:
                ref2 = loc
            wait(20)
            shot("built" + str(len(pending)))
        elif n == 2 and train >= 3 and build.get(k) == "available" and st["money"] > 1400:
            start(k)

    def manage_trucks():
        nonlocal train, first, camera_until
        if not ref:
            return
        for u in units("CMIN"):
            if u["id"] in miners:
                continue
            if first is None:
                first = u["id"]
                miners.add(first)
                wait(23)
                miner_order(u, True)
                camera_until = frame + 160
                return
            if wf and (not ref2 or d2(xy(u), wf) < d2(xy(u), ref2)) and train > len(miners) - 1:
                if units("GAWEAP")[0]["mission"] == "Unload" or u["mission"] == "Guard":
                    return
                for _ in range(21):
                    if not any(
                        z["mission"] in ("Enter", "Unload") and z["id"] != u["id"] and d2(xy(z), ref) <= 32
                        for z in units("CMIN")
                    ):
                        break
                    wait(6)
                reset_cam()
                select(u)
                wait(4)
                mapat((ref[0] + 1, ref[1] + 1))
                origin = xy(u)
                for _ in range(36):
                    wait(4)
                    if d2(xy(look(u["id"])), ref) <= 16:
                        break
                note("return", u["id"], origin, xy(look(u["id"])))
                wait(25)
                miners.add(u["id"])
                miner_order(u, True)
                camera_until = frame + 105
                return
            if ref2 and d2(xy(u), ref2) < 27:
                wait(25)
                miners.add(u["id"])
                miner_order(u, False)
                camera_until = frame + 155
                return
        if wf and train < 3 and train == len(miners) - 1 and build.get("CMIN") == "available":
            start("CMIN")
            train += 1
            note("vehicle", train)

    # Interleave building, mining, scouting and camera work.
    while frame < 17900:
        state()
        discover_oil()
        if pending:
            taskplace()
        manage_trucks()
        if camera_until and frame >= camera_until:
            reset_cam()
        if frame >= camera_until:
            dispatch_engineers()
        for i, k in enumerate(ids):
            u = look(k)
            if u:
                explore(i, u)
        if frame > lastsurvey + 190:
            for u in own:
                if u["type"] in ["ENGINEER", "CMIN", "ADOG"]:
                    scan(xy(u))
            lastsurvey = frame
        if frame > 8000 and frame - last.get("extra", 0) > 360:
            last["extra"] = frame
            for k in list(missions):
                worker = look(k)
                if (
                    worker
                    and worker["mission"] in ("Guard", "Area_Guard")
                    and discover[missions[k]] not in captures
                ):
                    note("idle", k, worker["mission"])
                    assigned.discard(missions.pop(k))
        if frame > lastsummary + 390:
            note("survey", len(known), len(discover), len(captures), len(miners), st["money"])
            if frame > 2000 and frame >= camera_until and all(b["state"] != "ready" for b in st["build"]):
                chase = ids[(frame // 390) % 3]
                if look(chase):
                    camera(chase)
                    camera_until = frame + 108
            save("visible-cells.json", sorted(known))
            lastsummary = frame
        if frame > lastengcam + 295 and frame >= camera_until:
            for u in units("ENGINEER"):
                if u["id"] not in missions:
                    continue
                goal = discover[missions[u["id"]]]
                if goal in known and d2(xy(u), goal) < 73 and u["mission"] in ("Enter", "Capture", "Move"):
                    camera(goal)
                    camera_until = frame + 166
                    lastengcam = frame
                    break
        if ref2 and len(miners) >= 5 and len(captures) > 0 and fullstart is None:
            fullstart = frame
            note("economy", st["money"])
        if fullstart and frame - fullstart > 1250 and len(known) > 14650 and len(captures) == len(discover):
            break
        wait(13)
    note("survey", len(known), len(discover), len(captures), len(miners), st["money"])
    save("visible-cells.json", sorted(known))
    if captures:
        camera(sorted(captures)[0])
        wait(86)
        shot("oil")
    if ref2:
        camera(ref2)
        wait(96)
        shot("gold")
    if ref:
        camera(ref)
        wait(95)
        shot("gems")
    reset_cam()
    wait(110)
    shot("finish")
    wait(72)
    note("done", st["money"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", required=True, type=Path, help="Dedicated offline QA copy")
    parser.add_argument("--out", required=True, type=Path, help="New evidence directory outside the game")
    parser.add_argument("--speed", type=int, choices=range(7), default=2, help="Raw GameSpeed setting")
    parser.add_argument(
        "--qa-copy", action="store_true", required=True, help="Confirm this is an isolated, idle QA copy"
    )
    args = parser.parse_args()
    game = args.game.resolve(strict=True)
    folder = args.out.resolve()
    if not game.is_dir() or folder.exists() or folder.is_relative_to(game):
        parser.error("Use an independent game directory and a fresh external output path")
    config = ConfigParser(interpolation=None)
    config.read_string((game / "spawn.ini").read_text(encoding="utf-8-sig", errors="surrogateescape"))
    expected = {
        "PlayerCount": "1",
        "AIPlayers": "0",
        "IsSpectator": "false",
        "UIMapName": "heck freezes over",
    }
    for key, value in expected.items():
        if config.get("Settings", key, fallback="").lower() != value:
            parser.error(f"Expected {key}={value}")
    if config.get("SpawnLocations", "Multi1", fallback="") != "0":
        parser.error("Expected Multi1=0")
    with live_session(
        game_dir=game, run_dir=folder, timeout=510, unit_count=0, game_speed=args.speed, player_side=0
    ) as info:
        with Session(folder, timeout=18) as s:
            try:
                deadline = time.monotonic() + 90
                while s.state()["session"] == "waiting":
                    if time.monotonic() > deadline:
                        raise TimeoutError("Session did not start")
                    time.sleep(0.08)
                sequence(s, folder)
            finally:
                print("End", s.end()["status"])
        info.wait_for_result("Session")
    print("Result", info.report.get("passed"), info.report.get("restored"), info.report.get("errors"))
    if not info.report.get("passed") or not info.report.get("restored"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
