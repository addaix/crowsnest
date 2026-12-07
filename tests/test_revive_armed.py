"""#347's remainder: an idle session a kill left with a watcher still armed is unfinished.

Synthetic transcripts only: the record shapes are those Claude Code writes for a
background shell command, a ``Monitor``, their notifications and ``TaskStop``.
"""

from __future__ import annotations

import json

from fixtures import registry_record, write_registry
from test_revive_model import CWD, _exit_line, _request, _transcript

from crowsnest import activity, tools

T0 = "2026-12-05T09:00:00.000Z"


def _at(minutes: float) -> str:
    from datetime import datetime, timedelta, timezone

    base = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)
    return (base + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _launch(minutes, tool_use_id, name="Bash", **inputs):
    return {
        "type": "assistant",
        "timestamp": _at(minutes),
        "message": {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": tool_use_id, "name": name, "input": inputs}
            ],
        },
    }


def _result(minutes, tool_use_id, text):
    return {
        "type": "user",
        "timestamp": _at(minutes),
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
            ],
        },
    }


def _bash(minutes, tool_use_id, task_id, description="wait for CI"):
    return [
        _launch(
            minutes,
            tool_use_id,
            command="gh pr checks 1 --watch",
            description=description,
            run_in_background=True,
        ),
        _result(
            minutes,
            tool_use_id,
            f"Command running in background with ID: {task_id}. Output is being "
            "written to: /tmp/x.output. You will be notified when it completes",
        ),
    ]


def _monitor(minutes, tool_use_id, task_id, timeout_ms=1_800_000):
    return [
        _launch(
            minutes,
            tool_use_id,
            name="Monitor",
            command="crowsnest watch 2>&1",
            description="crowsnest session changes",
            timeout_ms=timeout_ms,
        ),
        _result(
            minutes,
            tool_use_id,
            f"Monitor started (task {task_id}, expires in 30m unless the source ends "
            "first; you get one notice at expiry).",
        ),
    ]


def _notice(minutes, task_id, *, tool_use_id="", status="", kind="user"):
    body = f"<task-notification>\n<task-id>{task_id}</task-id>\n"
    if tool_use_id:
        body += f"<tool-use-id>{tool_use_id}</tool-use-id>\n"
    if status:
        body += f"<status>{status}</status>\n"
    body += "<summary>Monitor event: x</summary>\n</task-notification>"
    if kind == "attachment":
        return {
            "type": "attachment",
            "timestamp": _at(minutes),
            "attachment": {"type": "queued_command", "prompt": body},
        }
    return {
        "type": "user",
        "timestamp": _at(minutes),
        "message": {"role": "user", "content": body},
    }


def _stop(minutes, task_id):
    return _launch(minutes, f"toolu_stop_{task_id}", name="TaskStop", task_id=task_id)


def _write(tmp_path, rows):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return path


def _open(tmp_path, rows):
    return [t["task_id"] for t in activity.armed_tasks(_write(tmp_path, rows))]


# --- reading the transcript ---------------------------------------------------------------


def test_a_background_command_with_no_notice_is_still_armed(tmp_path):
    assert _open(tmp_path, _bash(0, "toolu_1", "b1")) == ["b1"]


def test_a_background_command_that_reported_is_not(tmp_path):
    rows = [
        *_bash(0, "toolu_1", "b1"),
        _notice(3, "b1", tool_use_id="toolu_1", status="completed"),
    ]
    assert _open(tmp_path, rows) == []
    rows = [
        *_bash(0, "toolu_1", "b1"),
        _notice(3, "b1", tool_use_id="toolu_1", status="failed", kind="attachment"),
    ]
    assert _open(tmp_path, rows) == []


def test_a_monitors_events_leave_it_armed_and_its_stop_ends_it(tmp_path):
    rows = [*_monitor(0, "toolu_m", "m1"), _notice(1, "m1"), _notice(2, "m1")]
    (task,) = activity.armed_tasks(_write(tmp_path, rows))
    assert task["task_id"] == "m1" and task["tool"] == "Monitor"
    assert task["description"] == "crowsnest session changes"
    assert _open(tmp_path, [*rows, _stop(4, "m1")]) == []


def test_a_monitor_past_its_timeout_has_expired(tmp_path):
    # a monitor always expires (timeout_ms, at most 30 minutes); a session alive past
    # that has no watcher, whether or not its expiry notice is in view
    rows = [*_monitor(0, "toolu_m", "m1", timeout_ms=300_000), _notice(1, "m1")]
    assert _open(tmp_path, [*rows, _result(4, "toolu_x", "ok")]) == ["m1"]
    assert _open(tmp_path, [*rows, _result(6, "toolu_x", "ok")]) == []
    # a timeout above the cap is capped
    rows = [*_monitor(0, "toolu_m", "m1", timeout_ms=3_600_000)]
    assert _open(tmp_path, [*rows, _result(31, "toolu_x", "ok")]) == []


def test_a_persistent_monitor_never_expires(tmp_path):
    """The lookout's watch is ``persistent`` (the crowsnest skill arms it so): Claude Code
    ignores its ``timeout_ms`` and runs it until stopped or the session ends (#477)."""
    launch = _launch(0, "toolu_p", name="Monitor", command="crowsnest watch",
                     description="session events", persistent=True)  # fmt: skip
    started = _result(0, "toolu_p", "Monitor started (task p1, persistent).")
    rows = [launch, started, _notice(20, "p1"), _result(56, "toolu_x", "ok")]
    assert _open(tmp_path, rows) == ["p1"]
    assert _open(tmp_path, [*rows, _stop(57, "p1")]) == []


def test_a_re_armed_lookout_has_one_watcher_open(tmp_path):
    rows = [
        *_monitor(0, "toolu_m1", "m1"),
        _notice(30, "m1", status="completed"),  # its expiry notice
        *_monitor(30, "toolu_m2", "m2"),
        _notice(31, "m2"),
    ]
    assert _open(tmp_path, rows) == ["m2"]


def test_a_subagents_launches_are_its_own_not_the_sessions(tmp_path):
    rows = [{**r, "isSidechain": True} for r in _bash(0, "toolu_1", "b1")]
    assert _open(tmp_path, rows) == []


def test_a_foreground_command_is_no_watcher(tmp_path):
    rows = [_launch(0, "toolu_1", command="ls"), _result(0, "toolu_1", "a b")]
    assert _open(tmp_path, rows) == []


def test_a_missing_or_unreadable_transcript_has_nothing_armed(tmp_path):
    assert activity.armed_tasks(tmp_path / "nope.jsonl") == []
    (tmp_path / "bad.jsonl").write_text("not json\n{\n")
    assert activity.armed_tasks(tmp_path / "bad.jsonl") == []


def test_a_launch_older_than_the_look_back_is_not_counted(tmp_path):
    rows = [*_bash(0, "toolu_1", "b1"), _result(25 * 60, "toolu_x", "ok")]
    assert _open(tmp_path, rows) == []


# --- killed_sessions ----------------------------------------------------------------------


def _dead_idle(home, pid, sid, name, rows):
    write_registry(home, registry_record(pid, sid, name=name, cwd=CWD, status="idle"))
    return _transcript(home, sid, _request("m", "high"), *rows)


def test_an_idle_session_killed_with_a_watcher_armed_is_unfinished_when_asked(tmp_path):
    home = tmp_path / "home"
    cfg = tmp_path / "none.toml"
    _dead_idle(
        home, 901, "look", "lookout", [*_monitor(0, "toolu_m", "m1"), _notice(1, "m1")]
    )
    _dead_idle(home, 902, "done", "finished", _bash(0, "toolu_1", "b1")[:0])
    off = tools.killed_sessions(home=home, config=cfg, is_alive=lambda pid: False)
    assert off == []  # the default is what it was: idle sessions are left
    got = tools.killed_sessions(
        home=home, config=cfg, is_alive=lambda pid: False, armed=True
    )
    (k,) = got
    assert k["name"] == "lookout" and k["status"] == "idle"
    assert k["armed"] == [{"tool": "Monitor", "description": "crowsnest session changes"}]


def test_a_busy_session_is_listed_as_before_and_says_nothing_of_watchers(tmp_path):
    home = tmp_path / "home"
    cfg = tmp_path / "none.toml"
    write_registry(home, registry_record(901, "w", name="worker", cwd=CWD, status="busy"))
    _transcript(home, "w", _request("m", "high"), *_bash(0, "toolu_1", "b1"))
    (k,) = tools.killed_sessions(
        home=home, config=cfg, is_alive=lambda pid: False, armed=True
    )
    assert k["name"] == "worker" and "armed" not in k


def test_the_event_logs_idle_exits_count_when_a_watcher_was_armed(tmp_path):
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    log = tmp_path / "events.jsonl"
    rows = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-05T10:00:{i:02d}+00:00", status="idle")
        for i in range(5)
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    _transcript(home, "s0", {"type": "user", "cwd": CWD}, *_monitor(0, "toolu_m", "m1"))
    for i in (1, 2, 3, 4):
        _transcript(home, f"s{i}", {"type": "user", "cwd": CWD}, _request("m", "high"))
    cfg = tmp_path / "none.toml"
    since = "2026-12-01T00:00:00Z"
    off = tools.killed_sessions(
        home=home, config=cfg, events_path=log, events_since=since
    )
    assert off == []
    got = tools.killed_sessions(
        home=home, config=cfg, events_path=log, events_since=since, armed=True
    )
    assert [k["name"] for k in got] == ["w0"] and got[0]["source"] == "events"
    assert got[0]["armed"][0]["tool"] == "Monitor"


def test_revive_killed_takes_armed_through(tmp_path, monkeypatch):
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return []

    monkeypatch.setattr(tools, "killed_sessions", fake)
    tools.revive_killed(home=tmp_path, dry_run=True, armed=True)
    assert seen["armed"] is True


def test_the_cli_flag_reaches_revive_killed(monkeypatch):
    from crowsnest import __main__ as cli

    seen = {}

    def fake(**kw):
        seen.update(kw)
        return {"before": [], "started": [], "failed": [], "refused": [], "after": []}

    monkeypatch.setattr(tools, "revive_killed", fake)
    out = cli.revive_killed(dry_run=True, armed=True)
    assert seen["armed"] is True and "killed, unfinished: 0" in out


# --- shapes found in real transcripts (the review of #471) --------------------------------


def _error(minutes, tool_use_id, text):
    row = _result(minutes, tool_use_id, text)
    row["message"]["content"][0]["is_error"] = True
    return row


def test_a_launch_refused_by_a_hook_or_a_rule_never_started(tmp_path):
    launch = _launch(0, "toolu_1", command="x", description="d", run_in_background=True)
    rows = [launch, _error(0, "toolu_1", "PreToolUse:Bash hook error: blocked")]
    assert _open(tmp_path, [*rows, _result(3, "toolu_9", "later")]) == []
    # nor one whose result names no task at all
    rows = [launch, _result(0, "toolu_1", "Permission denied by the auto mode")]
    assert _open(tmp_path, rows) == []


def test_a_subagent_sent_to_the_background_is_armed_until_it_reports(tmp_path):
    for flag in ("true", True, None):
        inputs = {"description": "review", "prompt": "p"}
        if flag is not None:
            inputs["run_in_background"] = flag
        rows = [
            _launch(0, "toolu_a", name="Agent", **inputs),
            _result(0, "toolu_a", "Async agent launched successfully. agentId: a123"),
        ]
        assert _open(tmp_path, rows) == ["a123"], flag
        done = _notice(5, "a123", tool_use_id="toolu_a", status="completed")
        assert _open(tmp_path, [*rows, done]) == []


def test_an_agent_that_answered_in_the_foreground_is_no_watcher(tmp_path):
    rows = [
        _launch(0, "toolu_a", name="Agent", description="look", prompt="p"),
        _result(0, "toolu_a", "Found it.\nagentId: a9 (use SendMessage to continue)"),
    ]
    assert _open(tmp_path, rows) == []


def test_one_notice_that_stops_several_tasks_ends_each(tmp_path):
    body = (
        "<task-notification>\n<task-id>b1</task-id>\n<task-id>b2</task-id>\n"
        "<task-id>__orphan_summary__:shell</task-id>\n<status>stopped</status>\n"
        "<summary>2 background shell tasks stopped</summary>\n</task-notification>"
    )
    rows = [
        *_bash(0, "toolu_1", "b1"),
        *_bash(1, "toolu_2", "b2"),
        {
            "type": "user",
            "timestamp": _at(5),
            "message": {"role": "user", "content": body},
        },
    ]
    assert _open(tmp_path, rows) == []


def test_a_monitors_timeout_given_as_text_is_read(tmp_path):
    rows = [*_monitor(0, "toolu_m", "m1", timeout_ms="1800000")]
    assert _open(tmp_path, [*rows, _result(10, "toolu_x", "x")]) == ["m1"]
    assert _open(tmp_path, [*rows, _result(31, "toolu_x", "x")]) == []


def test_a_stamp_with_another_offset_is_placed_by_its_instant(tmp_path):
    rows = [*_monitor(0, "toolu_m", "m1")]  # 09:00Z, for 30 minutes
    late = {"type": "user", "timestamp": "2026-12-05T10:31:00+01:00", "message": {}}
    assert _open(tmp_path, [*rows, late]) == []


def test_armed_of_is_the_seam_a_recorded_source_plugs_into(tmp_path):
    home = tmp_path / "home"
    cfg = tmp_path / "none.toml"
    _dead_idle(home, 901, "look", "lookout", [])  # its transcript shows nothing
    asked = []

    def recorded(transcript):
        asked.append(transcript)
        return [{"tool": "Monitor", "description": "from a hook's record"}]

    (k,) = tools.killed_sessions(
        home=home, config=cfg, is_alive=lambda pid: False, armed=True, armed_of=recorded
    )
    assert k["armed"][0]["description"] == "from a hook's record" and len(asked) == 1


def test_a_session_running_again_is_never_read(tmp_path):
    home = tmp_path / "home"
    cfg = tmp_path / "none.toml"
    _dead_idle(home, 901, "look", "lookout", [*_monitor(0, "toolu_m", "m1")])
    write_registry(home, registry_record(5001, "new", name="lookout", status="idle"))
    asked = []

    def reader(transcript):
        asked.append(transcript)
        return [{"tool": "Monitor", "description": "x"}]

    got = tools.killed_sessions(
        home=home,
        config=cfg,
        is_alive=lambda pid: pid == 5001,
        armed=True,
        armed_of=reader,
    )
    assert got == [] and asked == []


def test_armed_only_adds_an_idle_exit_never_hides_a_busy_one(tmp_path):
    """An idle exit of s0 in a newer batch must not shadow its busy exit in an older one."""
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    log = tmp_path / "events.jsonl"
    older = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-04T10:00:{i:02d}+00:00") for i in range(5)
    ]
    newer = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-05T10:00:{i:02d}+00:00", status="idle")
        for i in (0, 5, 6, 7, 8)
    ]
    log.write_text("\n".join(json.dumps(r) for r in older + newer) + "\n")
    for i in range(9):
        _transcript(home, f"s{i}", {"type": "user", "cwd": CWD}, _request("m", "high"))
    cfg = tmp_path / "none.toml"
    since = "2026-12-01T00:00:00Z"
    off = tools.killed_sessions(
        home=home, config=cfg, events_path=log, events_since=since
    )
    on = tools.killed_sessions(
        home=home, config=cfg, events_path=log, events_since=since, armed=True
    )
    assert {k["session_id"] for k in off} <= {k["session_id"] for k in on}


def test_a_task_armed_before_the_process_began_is_not_armed_after_a_resume(tmp_path):
    """#477: a resume appends to the transcript; what the killed process armed died with it."""
    rows = [
        *_bash(0, "toolu_old", "bOLD"),
        *_bash(30, "toolu_new", "bNEW"),
    ]
    path = _write(tmp_path, rows)
    from datetime import datetime

    began = datetime.fromisoformat(_at(20).replace("Z", "+00:00")).timestamp()
    assert [t["task_id"] for t in activity.armed_tasks(path)] == ["bOLD", "bNEW"]
    after = [t["task_id"] for t in activity.armed_tasks(path, since=began)]
    assert after == ["bNEW"]
