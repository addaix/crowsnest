"""Background sessions waiting on the person, read from `claude agents --json` (#187).

The command is a stand-in; nothing here runs claude."""

from __future__ import annotations

import json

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
