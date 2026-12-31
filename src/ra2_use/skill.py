"""Install the bundled RA2-use skill for local agents."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

_FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "references/setup.md",
    "references/actions-and-state.md",
    "references/troubleshooting.md",
)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="ra2-use install-skill", description=__doc__)
    parser.add_argument(
        "--dest",
        action="append",
        type=Path,
        metavar="SKILLS",
        help="Install under this skills directory instead of the Codex and Antigravity defaults. Repeatable.",
    )
    args = parser.parse_args(argv)
    # Setuptools maps the repository skill into the wheel. Editable installs read the source directly.
    package = Path(__file__).resolve().parent
    source = package / "_skill"
    if not source.is_dir() and package.parent.name == "src":
        source = package.parents[1] / "skills/ra2-use"

    try:
        contents = {name: (source / name).read_bytes() for name in _FILES}
        roots = args.dest or (Path.home() / ".codex/skills", Path.home() / ".gemini/config/skills")
        for root in roots:
            target = root.expanduser().resolve() / "ra2-use"
            _install(target, contents)
            print(target)
    except (OSError, RuntimeError) as exc:
        parser.error(str(exc))
    return 0


def _install(target, contents):
    # Check for conflicts and stage all files before replacing any existing instructions.
    for name in contents:
        path = target / name
        if path.resolve() != path or path.is_dir():
            raise OSError(f"Expected a regular skill file at {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target) as temp:
        for name, data in contents.items():
            staged = Path(temp) / name
            staged.parent.mkdir(exist_ok=True)
            staged.write_bytes(data)
        for name in contents:
            (Path(temp) / name).replace(target / name)
