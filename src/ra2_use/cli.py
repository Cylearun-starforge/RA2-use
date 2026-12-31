"""Run single-player QA and inspect local Evidence."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import evidence


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ra2-use", description=__doc__)
    parser.add_argument("command", choices=("doctor", "run", "pair", "pool", "session", "verify", "report",
                                           "install-skill"))
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.command == "pair":
        from . import pair

        return pair.main(args.args)
    if args.command == "pool":
        from . import pool

        return pool.main(args.args)
    if args.command in ("doctor", "run"):
        from . import run

        return run.doctor_main(args.args) if args.command == "doctor" else run.main(args.args)
    if args.command == "install-skill":
        from . import skill

        return skill.main(args.args)
    if args.command == "session":
        from . import session

        return session.main(args.args)

    offline = argparse.ArgumentParser(prog=f"ra2-use {args.command}")
    offline.add_argument("directory", type=Path, help="Evidence directory from a completed QA run")
    folder = offline.parse_args(args.args).directory
    try:
        if args.command == "report":
            evidence.render_report(folder)
            return 0
        scenario = json.loads((folder / "scenario.json").read_text(encoding="utf-8"))
        return evidence.verify(folder, scenario)
    except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.SubprocessError) as e:
        offline.error(str(e))
