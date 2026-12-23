"""The watch a lookout is taught to arm (#783)."""

import re
from pathlib import Path

import pytest

import crowsnest
from crowsnest import tools

DATA = Path(crowsnest.__file__).parent / "data"
ARMED = re.compile(r"crowsnest watch --once[^`\n]*")


@pytest.mark.parametrize(
    "page",
    [
        "skills/crowsnest/SKILL.md",
        "skills/crowsnest-dispatch/SKILL.md",
        "templates/CLAUDE.md",
    ],
)
def test_the_watch_a_lookout_arms_wakes_it_only_for_what_needs_the_person(page):
    """A bare ``--once`` is a full turn for every busy, started and stopped line."""
    text = (DATA / page).read_text(encoding="utf-8")
    armed = ARMED.findall(text)
    assert armed and all("--kinds loud" in command for command in armed)


def test_so_does_the_one_the_watchdog_asks_for():
    (armed,) = ARMED.findall(tools.DFLT_REWATCH_TEXT)
    assert "--kinds loud" in armed and "Monitor" not in tools.DFLT_REWATCH_TEXT
