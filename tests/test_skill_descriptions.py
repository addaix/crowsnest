"""Every shipped skill's ``description`` fits the 1024 characters Claude Code reads (#399)."""

from pathlib import Path

import pytest

import crowsnest

SKILLS = sorted((Path(crowsnest.__file__).parent / "data" / "skills").glob("*/SKILL.md"))


def _description(text: str) -> str:
    head = text.split("---")[1]
    lines = head.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("description:"))
    first = lines[start].split(":", 1)[1].strip()
    body = []
    for ln in lines[start + 1 :]:
        if ln and not ln.startswith(" "):
            break
        body.append(ln.strip())
    return " ".join([first.lstrip(">-| ")] + body).strip()


@pytest.mark.parametrize("skill", SKILLS, ids=lambda p: p.parent.name)
def test_a_skill_description_stays_under_the_limit(skill):
    assert len(_description(skill.read_text())) < 1024


def test_the_crowsnest_skill_sends_a_search_for_a_closed_session_to_recent_first():
    """#517: `crowsnest recent` before a deep search; never resume on its own; say when the
    window is empty."""
    text = (
        Path(crowsnest.__file__).parent / "data" / "skills" / "crowsnest" / "SKILL.md"
    ).read_text()
    assert "crowsnest recent <words>" in text and "deep search" in text
    assert "never resume a session yourself" in text
    assert "recent_days" in text and "say so" in text
