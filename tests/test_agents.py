"""Background sessions waiting on the person, read from `claude agents --json` (#187).

The command is a stand-in; nothing here runs claude."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from crowsnest import agents

ENTRIES = [
    {
        "id": "6db2579d",
        "cwd": "/w/a",
        "kind": "background",
        "startedAt": 1_789_140_374_607,
        "sessionId": "6db2579d-11fe",
        "name": "twp-little-issues",
        "state": "blocked",
    },
    {
        "id": "1175b09c",
        "cwd": "/w/b",
        "kind": "background",
        "startedAt": 1_791_430_530_787,
        "sessionId": "1175b09c-b3d9",
        "name": "swatches",
        "state": "failed",
    },
    {
        "id": "aa",
        "cwd": "/w/c",
        "kind": "background",
        "startedAt": 1,
        "name": "x",
        "state": "working",
    },
    {
        "pid": 1,
        "cwd": "/w/d",
        "kind": "interactive",
        "startedAt": 2,
        "sessionId": "s",
        "name": "i",
        "status": "idle",
    },
    {"kind": "background", "state": "blocked"},  # no name and no id: nothing to show
]


def test_only_background_sessions_waiting_on_the_person_are_kept_oldest_first():
    got = agents.blocked(ENTRIES)
    assert [g["name"] for g in got] == ["twp-little-issues", "swatches"]
    assert got[0]["attach"] == "claude attach twp-little-issues"
    assert got[0]["started_at"] == 1_789_140_374.607 and got[1]["state"] == "failed"


def test_a_command_that_cannot_be_read_is_none_not_no_sessions():
    def boom(argv, timeout):
        raise OSError("claude: command not found")

    assert agents.read(binary="claude", runner=boom) is None
    assert agents.read(binary="claude", runner=lambda a, t: "not json") is None
    assert agents.read(binary="claude", runner=lambda a, t: '{"a": 1}') is None
    assert agents.blocked_background(binary="claude", runner=boom) is None
    assert agents.read(binary="claude", runner=lambda a, t: "[]") == []


def test_the_command_line_is_agents_json():
    seen = []

    def runner(argv, timeout):
        seen.append(argv)
        return json.dumps(ENTRIES)

    got = agents.blocked_background(binary="/bin/claude", runner=runner)
    assert seen == [["/bin/claude", "agents", "--json"]] and len(got) == 2


def test_a_stated_launcher_that_cannot_run_leaves_the_list_out(monkeypatch):
    # $CROWSNEST_CLAUDE_BIN naming nothing must not take the roster down with it
    monkeypatch.setenv("CROWSNEST_CLAUDE_BIN", "/no/such/claude")
    assert agents.read(runner=lambda a, t: "[]") is None


def test_the_attach_command_is_quoted_for_pasting():
    entry = {**ENTRIES[0], "name": "my job; rm -rf ~"}
    assert agents.blocked([entry])[0]["attach"] == "claude attach 'my job; rm -rf ~'"


# --- #402 item 4: `claude agents` reads one account; the others' sessions need their home ---


def _homes(tmp_path):
    from crowsnest.config import Home

    return [
        Home("main", tmp_path / "a"),
        Home("iq", tmp_path / "b with space"),
        Home("server", tmp_path / "c", remote=True),
    ]


def test_blocked_sessions_of_every_local_home_are_read_through_that_home(tmp_path):
    asked = []
    waiting = {"kind": "background", "state": "blocked", "name": "job", "cwd": "/w",
               "startedAt": 1_700_000_000_000}  # fmt: skip

    def runner(argv, timeout, *, home=None):
        asked.append(home)
        return json.dumps([{**waiting, "sessionId": f"s-{Path(home).name}"}])

    got = agents.blocked_in_homes(_homes(tmp_path), binary="claude", runner=runner)
    assert asked == [
        str(tmp_path / "a"),
        str(tmp_path / "b with space"),
    ]  # never the remote
    assert [r["home"] for r in got] == ["main", "iq"]
    assert got[1]["attach"].startswith(
        f"CLAUDE_CONFIG_DIR={shlex.quote(str(tmp_path / 'b with space'))} claude attach "
    )


def test_a_home_that_cannot_be_read_is_left_out_and_none_means_none_could(tmp_path):
    def runner(argv, timeout, *, home=None):
        if home.endswith("a"):
            raise OSError("claude exited 1")
        return json.dumps([ENTRIES[0]])

    got = agents.blocked_in_homes(_homes(tmp_path), binary="claude", runner=runner)
    assert [r["home"] for r in got] == ["iq"]

    def broken(argv, timeout, *, home=None):
        raise OSError("down")

    assert (
        agents.blocked_in_homes(_homes(tmp_path), binary="claude", runner=broken) is None
    )


def test_a_session_two_homes_list_is_listed_once(tmp_path):
    runner = lambda argv, timeout, *, home=None: json.dumps([ENTRIES[0]])  # noqa: E731
    got = agents.blocked_in_homes(_homes(tmp_path), binary="claude", runner=runner)
    assert len(got) == 1 and got[0]["home"] == "main"
