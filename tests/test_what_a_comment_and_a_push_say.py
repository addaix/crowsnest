"""What a hand-off comment, a gate's line on a pull request and a push say of the session,
the machine and its programs."""

from __future__ import annotations

import socket

import pytest

from crowsnest import guard, lander
from crowsnest.lineage import current_session
from crowsnest.registry import LiveSession
from crowsnest.resources import program_of

TITLE = "Prepare the notes for the board"


def _session(name=TITLE, source="ai", sid="abcdef0123"):
    return LiveSession(
        1, sid, name, "/w/demo", "interactive", "idle", "", 0, 0, False, "2", "",
        name_source=source,
    )  # fmt: skip


@pytest.mark.parametrize(
    "source, said", [("ai", "demo abcdef01"), ("user", TITLE), ("derived", TITLE)]
)
def test_a_hand_off_names_a_session_as_a_push_does(source, said, monkeypatch):
    monkeypatch.setattr(
        "crowsnest.lineage.live_sessions", lambda home=None: [_session(source=source)]
    )
    me = current_session(environ={"CLAUDE_CODE_SESSION_ID": "abcdef0123"})
    body = lander.handoff_comment(session=me, host="box-9", at="2026-01-01T00:00:00Z")
    assert f"handed off by {said}." in body
    assert (TITLE in body) is (said == TITLE) and "box-9" not in body
    read = lander.parse_handoff([body])
    assert read["session"] == "abcdef0123" and read["at"] == "2026-01-01T00:00:00Z"


@pytest.mark.parametrize(
    "session, said",
    [({}, "a person"), ({"name": TITLE, "session_id": "abcdef0123"}, "abcdef01")],
)
def test_a_hand_off_of_a_session_nobody_can_name(session, said):
    body = lander.handoff_comment(session=session, host="box-9", at="now")
    assert f"handed off by {said}." in body and "board" not in body


@pytest.mark.parametrize("mark", [str, lander._host_mark])
def test_only_the_machine_a_change_was_handed_off_on_tells_its_session(mark, monkeypatch):
    """By its name too, as an older crowsnest wrote it."""
    told = []
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [_session()])
    monkeypatch.setattr("crowsnest.conflictwarn._accepts", lambda s: True)
    monkeypatch.setattr("crowsnest.switchboard.tell", lambda s, *a, **k: told.append(s))
    here = {"session": "abcdef0123", "host": mark(socket.gethostname())}
    assert lander._tell_session(here, "Landed") == "told" and len(told) == 1
    there = {**here, "host": mark("another-box")}
    assert lander._tell_session(there, "Landed") == "handed off on another machine"
    assert len(told) == 1


@pytest.mark.parametrize(
    "line, said",
    [
        ("\x1b[1m/srv/ana/work/src/a.js\x1b[0m failed", "…/a.js failed"),
        ("at \x1b[36m/srv/ana/a.js\x1b[39m:3", "at …/a.js:3"),
        ("open /srv//ana/work//a.js: no", "open …/a.js: no"),
        ("open //srv/ana/a.js", "open …/a.js"),
        ("see https://example.org//a/b", "see https://example.org//a/b"),
    ],
)
def test_a_gates_line_names_no_folder(line, said):
    assert lander.without_folders(line, home="/home/ana") == said


ODD = "a1B2c3D4" * 3


@pytest.mark.parametrize(
    "command, said",
    [
        (f"python {ODD}", "python"),
        (f"node server.js {ODD}", "node server.js"),
        (f"node server.js {'q' * 40}", "node server.js"),
        ("bash https://ana:pw@example.org/x.sh", "bash"),
        (f"python -m {ODD}", "python"),
        (f"python3 -c print('{ODD}')", "python3"),
        (f"bash -lc 'curl -u ana:{ODD}'", "bash"),
        (f"node --eval={ODD}", "node"),
        (f"uv run --token={ODD} serve", "uv run"),
        (
            "/usr/bin/python3.12 /x/bin/crowsnest publish --all",
            "python3.12 crowsnest publish",
        ),
        ("python -m pytest -q", "python -m pytest"),
        ("node /x/node_modules/.bin/vitest run", "node vitest run"),
        ("python -u big_job_2.py", "python big_job_2.py"),
    ],
)
def test_a_program_is_named_without_what_it_was_given(command, said):
    assert program_of(command) == said
