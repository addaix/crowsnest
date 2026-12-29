"""``crowsnest install-skills`` through :func:`skill.install_bundled` (#229)."""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from crowsnest import skills


def test_install_then_again_is_ok_and_points_at_the_package(tmp_path):
    host = tmp_path / "host"
    first = skills.install_skills(target=host)
    names = {a.name for a in skills.bundled()}
    assert {r["name"] for r in first["actions"]} == names
    assert first["counts"]["install"] == len(names)
    for asset in skills.bundled():
        assert asset.destination(host).resolve() == asset.source.resolve()
    again = skills.install_skills(target=host)
    assert again["counts"] == {"install": 0, "ok": len(names), "conflict": 0}


def test_something_else_there_is_a_conflict_until_force(tmp_path):
    host = tmp_path / "host"
    (host / "skills" / "crowsnest").mkdir(parents=True)
    (host / "skills" / "crowsnest" / "SKILL.md").write_text("someone else's")
    got = skills.install_skills(target=host, only=["crowsnest"])
    assert [r["action"] for r in got["actions"]] == ["conflict"]
    forced = skills.install_skills(target=host, only=["crowsnest"], force=True)
    assert [r["action"] for r in forced["actions"]] == ["install"]


def test_an_unknown_name_is_refused(tmp_path):
    with pytest.raises(ValueError, match="nope"):
        skills.install_skills(target=tmp_path / "host", only=["nope"], dry_run=True)


def _reply_contract(path):
    """The quoted reply contract of a text, without the indent of the step it stands in."""
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    at = next(i for i, line in enumerate(lines) if line.startswith("> Reply in at most"))
    return list(itertools.takewhile(lambda line: line.startswith(">"), lines[at:]))


def test_the_lookout_and_the_dispatch_skill_state_one_reply_contract():
    data = Path(skills.__file__).parent / "data"
    told = _reply_contract(data / "skills" / "crowsnest-dispatch" / "SKILL.md")
    assert told == _reply_contract(data / "templates" / "CLAUDE.md")
    assert any("not run" in line for line in told)
