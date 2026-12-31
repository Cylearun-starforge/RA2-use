"""Install only into temporary agent homes, outside the working tree."""

import os
import subprocess
import sys

from tests.support import ROOT

FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "references/setup.md",
    "references/actions-and-state.md",
    "references/troubleshooting.md",
)


def install(home, *args):
    return subprocess.run(
        [sys.executable, "-m", "ra2_use", "install-skill", *args],
        cwd=home,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home), "PYTHONUTF8": "1"},
        capture_output=True,
        encoding="utf-8",
    )


def test_installs_complete_skill_for_both_agents(tmp_path):
    result = install(tmp_path)
    assert result.returncode == 0, result.stderr
    for agent in (".codex/skills", ".gemini/config/skills"):
        target = tmp_path / agent / "ra2-use"
        assert {p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()} == set(FILES)
        for name in FILES:
            assert (target / name).read_bytes() == (ROOT / "skills" / "ra2-use" / name).read_bytes()


def test_custom_destinations_replace_managed_files_only(tmp_path):
    roots = (tmp_path / "my skills", tmp_path / "other")
    skill = roots[0] / "ra2-use"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(b"old")
    (skill / "notes.md").write_bytes(b"local notes")
    (roots[0] / "another-skill").write_bytes(b"untouched")

    result = install(tmp_path, "--dest", roots[0], "--dest", roots[1])
    assert result.returncode == 0, result.stderr
    for root in roots:
        for name in FILES:
            assert (root / "ra2-use" / name).read_bytes() == (ROOT / "skills" / "ra2-use" / name).read_bytes()
    assert (skill / "notes.md").read_bytes() == b"local notes"
    assert (roots[0] / "another-skill").read_bytes() == b"untouched"
    assert not (tmp_path / ".codex").exists()
    assert not (tmp_path / ".gemini").exists()


def test_path_conflict_keeps_previous_skill_intact(tmp_path):
    skill = tmp_path / "skills" / "ra2-use"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_bytes(b"old")
    (skill / "references").write_bytes(b"unrelated file")

    result = install(tmp_path, "--dest", skill.parent)
    assert result.returncode == 2
    assert "references" in result.stderr
    assert (skill / "SKILL.md").read_bytes() == b"old"
    assert (skill / "references").read_bytes() == b"unrelated file"
