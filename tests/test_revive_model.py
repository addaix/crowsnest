"""A revived session comes back on its own model and effort, and a reboot's casualties come back in bulk.

No real session starts: ``spawner`` is the seam, and records the argv it is handed.
"""

import importlib
import json
import os
import time
import time
from pathlib import Path

import pytest
from fixtures import registry_record, write_registry

from crowsnest import guard, registry, tools
from crowsnest.registry import project_slug
from crowsnest.spawn import original_record

spawn_module = importlib.import_module("crowsnest.spawn")

CWD = "/w/demo"


def _transcript(home, sid, *rows, cwd=CWD):
    path = home / "projects" / project_slug(cwd) / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return path


def _request(model, effort, source="repl_main_thread"):
    return {
        "type": "api-request",
        "querySource": source,
        "params": {"model": model, "output_config": {"effort": effort}},
    }


@pytest.fixture
def started(monkeypatch):
    """Spawner stand-in: records each argv and registers a live process for the session."""
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: pid >= 5000, **kw),
    )
    monkeypatch.setattr(tools, "_url_of", lambda pid, home, **_: "")
    argvs: list[list[str]] = []

    def spawner(argv, *, cwd, name, home):
        argvs.append(argv)
        write_registry(
            Path(home),
            registry_record(
                5000 + len(argvs), f"new{len(argvs)}", name=name, status="busy"
            ),
        )

    spawner.argvs = argvs
    return spawner


def _flag(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def _dead_session(
    home, pid, sid, name, *, status="busy", model="claude-fable-5-2", effort="high"
):
    write_registry(home, registry_record(pid, sid, name=name, cwd=CWD, status=status))
    rows = [_request(model, effort)] if model else [{"type": "user"}]
    return _transcript(home, sid, *rows)


def test_revive_resumes_on_its_own_model_and_effort(tmp_path, monkeypatch, started):
    home = tmp_path / "home"
    _dead_session(home, 901, "s1", "cn-x")
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    got = tools.revive(
        "cn-x", cwd=CWD, home=home, config=tmp_path / "none.toml", spawner=started
    )
    argv = started.argvs[0]
    assert _flag(argv, "--resume") == "s1"
    assert _flag(argv, "--model") == "claude-fable-5-2"
    assert _flag(argv, "--effort") == "high"
    assert got["action"] == "resumed"
    assert (got["model_source"], got["effort_source"]) == ("api-request", "api-request")


def test_revive_flags_win(tmp_path, monkeypatch, started):
    home = tmp_path / "home"
    _dead_session(home, 901, "s1", "cn-x")
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    got = tools.revive(
        "cn-x",
        cwd=CWD,
        home=home,
        config=tmp_path / "none.toml",
        spawner=started,
        model="haiku",
        effort="low",
    )
    argv = started.argvs[0]
    assert (_flag(argv, "--model"), _flag(argv, "--effort")) == ("haiku", "low")
    assert (got["model_source"], got["effort_source"]) == ("explicit", "explicit")


def test_the_main_thread_request_beats_a_newer_side_request(tmp_path):
    _transcript(
        tmp_path,
        "s1",
        _request("claude-opus-5-5", "xhigh"),
        _request("claude-haiku-5-5", "low", source="sdk"),
    )
    r = original_record("s1", cwd=CWD, home=tmp_path)
    assert (r["model"], r["effort"]) == ("claude-opus-5-5", "xhigh")


def test_a_later_model_switch_is_what_is_kept(tmp_path):
    _transcript(
        tmp_path,
        "s1",
        _request("claude-sonnet-5-5", "medium"),
        _request("claude-fable-5-2", "high"),
    )
    assert original_record("s1", cwd=CWD, home=tmp_path)["model"] == "claude-fable-5-2"


def test_without_a_request_the_last_assistant_model_is_used_and_named(tmp_path):
    _transcript(
        tmp_path,
        "s1",
        {"type": "assistant", "message": {"model": "claude-opus-5-5", "content": []}},
        {"type": "user"},
    )
    r = original_record("s1", cwd=CWD, home=tmp_path)
    assert r == {"model": "claude-opus-5-5", "effort": "", "source": "assistant"}


def test_revive_killed_lists_then_resumes_each_on_its_own_model(tmp_path, started):
    home = tmp_path / "home"
    _dead_session(home, 901, "a", "worker-a", model="claude-fable-5-2", effort="high")
    _dead_session(
        home,
        902,
        "b",
        "worker-b",
        status="waiting",
        model="claude-opus-5-5",
        effort="xhigh",
    )
    _dead_session(home, 903, "c", "worker-c", status="idle")  # nothing in flight
    _dead_session(home, 904, "d", "worker-d", model="")  # no model recorded
    write_registry(
        home, registry_record(os.getpid(), "e", name="worker-e", status="busy")
    )  # alive

    def alive(pid):
        return pid >= 5000 or pid == os.getpid()

    cfg = tmp_path / "none.toml"
    dry = tools.revive_killed(home=home, config=cfg, dry_run=True, is_alive=alive)
    assert sorted(k["name"] for k in dry["before"]) == [
        "worker-a",
        "worker-b",
        "worker-d",
    ]
    assert started.argvs == [] and dry["started"] == []

    got = tools.revive_killed(home=home, config=cfg, spawner=started, is_alive=alive)
    by_name = {r["name"]: r for r in got["started"]}
    assert set(by_name) == {"worker-a", "worker-b", "worker-d"}
    by_resume = {_flag(a, "--resume"): a for a in started.argvs}
    assert (_flag(by_resume["a"], "--model"), _flag(by_resume["a"], "--effort")) == (
        "claude-fable-5-2",
        "high",
    )
    assert (_flag(by_resume["b"], "--model"), _flag(by_resume["b"], "--effort")) == (
        "claude-opus-5-5",
        "xhigh",
    )
    # Nothing recorded: no --model at all, never the reviver's own default.
    assert "--model" not in by_resume["d"] and "--effort" not in by_resume["d"]
    assert by_name["worker-d"]["model_source"] == "none"
    assert got["after"] == []


def test_a_fresh_revive_takes_the_last_sessions_model_and_effort(
    tmp_path, monkeypatch, started
):
    """The last session is too old to resume: the new one still starts on its model."""
    home = tmp_path / "home"
    path = _dead_session(home, 901, "old", "book-lead")
    long_ago = time.time() - 9 * 24 * 3600
    os.utime(path, (long_ago, long_ago))
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    got = tools.revive(
        "book-lead",
        cwd=CWD,
        prompt="BRIEF",
        home=home,
        config=tmp_path / "none.toml",
        spawner=started,
    )
    argv = started.argvs[0]
    assert got["action"] == "fresh" and "--resume" not in argv
    assert (_flag(argv, "--model"), _flag(argv, "--effort")) == (
        "claude-fable-5-2",
        "high",
    )
    assert got["model_source"].startswith("last session old, api-request")


def test_a_fresh_revive_with_no_history_uses_the_default(tmp_path, monkeypatch, started):
    home = tmp_path / "home"
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    got = tools.revive(
        "nobody", cwd=CWD, home=home, config=tmp_path / "none.toml", spawner=started
    )
    assert got["action"] == "fresh" and got["model_source"] == "default"


def test_a_1m_context_session_keeps_its_variant(tmp_path):
    # The request's model id is the plain one; only its context-1m beta says "1M".
    row = _request("claude-opus-5-5", "high")
    row["params"]["betas"] = ["oauth-2025-04-20", "context-1m-2025-08-07"]
    _transcript(tmp_path, "s1", row)
    r = original_record("s1", cwd=CWD, home=tmp_path)
    assert (r["model"], r["effort"]) == ("claude-opus-5-5[1m]", "high")
    plain = _request("claude-opus-5-5", "high")
    plain["params"]["betas"] = ["oauth-2025-04-20"]
    _transcript(tmp_path, "s2", plain)
    assert original_record("s2", cwd=CWD, home=tmp_path)["model"] == "claude-opus-5-5"


def _closed(tmp_path, sid):
    from crowsnest.registry import LiveSession

    return LiveSession(
        pid=1,
        session_id=sid,
        name="w",
        cwd=CWD,
        kind="interactive",
        status="idle",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=True,
        version="2",
        transcript=str(tmp_path / "projects" / project_slug(CWD) / f"{sid}.jsonl"),
    )


def test_the_resume_line_carries_the_sessions_own_model_and_effort(tmp_path):
    row = _request("claude-opus-5-5", "xhigh")
    row["params"]["betas"] = ["context-1m-2025-08-07"]
    _transcript(tmp_path, "s1", row)
    line = guard.resume_line(_closed(tmp_path, "s1"))
    assert " --model 'claude-opus-5-5[1m]' --effort xhigh --resume s1" in line
    assert f"CLAUDE_CONFIG_DIR={tmp_path.as_posix()} claude --remote-control -n w" in line


def test_the_resume_line_states_no_model_when_the_transcript_has_none(tmp_path):
    line = guard.resume_line(_closed(tmp_path, "nothing-recorded"))
    assert "--model" not in line and "--effort" not in line
    assert (
        guard.resume_line(_closed(tmp_path, "x"), settings=("haiku", "low")).count(
            "--model haiku --effort low"
        )
        == 1
    )


def _homes_config(tmp_path, home):
    config = tmp_path / "homes.toml"
    config.write_text(f"[[homes]]\nname = 'iq'\npath = '{home}'\n")
    return config


def test_revive_takes_a_home_name_not_a_relative_folder(tmp_path, monkeypatch, started):
    """`--home iq` once started the session under `./iq`: a blank account, stuck on the theme picker."""
    home = tmp_path / "home"
    _dead_session(home, 901, "s1", "cn-x")
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    monkeypatch.chdir(tmp_path)
    got = tools.revive(
        "cn-x",
        cwd=CWD,
        home="iq",
        config=_homes_config(tmp_path, home),
        spawner=started,
    )
    assert got["action"] == "resumed"
    assert _flag(started.argvs[0], "--resume") == "s1"
    assert not (tmp_path / "iq").exists()


def test_account_home_reads_a_bare_word_as_a_home_name(tmp_path):
    from crowsnest.account import account_home

    home = tmp_path / "home"
    got = account_home(home="iq", config=_homes_config(tmp_path, home), environ={})
    assert Path(got) == home


def _exit_line(sid, name, at, status="busy"):
    return {
        "event": "exited",
        "source": "registry",
        "session_id": sid,
        "name": name,
        "project": "p",
        "home": "main",
        "status": status,
        "at": at,
    }


def test_killed_sessions_falls_back_to_the_event_logs_batch_of_exits(tmp_path):
    """#347: after a reboot the registry holds no dead records; the log's batch of exits does."""
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    log = tmp_path / "events.jsonl"
    rows = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-05T10:00:{i:02d}+00:00") for i in range(5)
    ]
    rows.append(_exit_line("s9", "w9", "2026-12-05T10:00:06+00:00", status="idle"))
    # s1 wrote a line after its exit: it was resumed, so it was not killed after all
    rows.append({"event": "stop", "session_id": "s1", "at": "2026-12-05T11:00:00+00:00"})
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    for i in (0, 1, 2, 3):  # s4 has no transcript left: it cannot be resumed
        _transcript(home, f"s{i}", {"type": "user", "cwd": CWD}, _request("m", "high"))
    cfg = tmp_path / "none.toml"

    got = tools.killed_sessions(
        home=home, config=cfg, events_path=log, events_since="2026-12-01T00:00:00Z"
    )
    assert sorted(k["name"] for k in got) == ["w0", "w2", "w3"]
    assert {k["source"] for k in got} == {"events"} and got[0]["cwd"] == CWD
    assert got[0]["model"] == "m" and got[0]["effort"] == "high"
    off = tools.killed_sessions(home=home, config=cfg, events_path=log, from_events=False)
    assert off == []
    # two exits are a person closing sessions, not a kill
    log.write_text("\n".join(json.dumps(r) for r in rows[:2]) + "\n")
    assert (
        tools.killed_sessions(
            home=home, config=cfg, events_path=log, events_since="2026-12-01T00:00:00Z"
        )
        == []
    )


def test_sessions_the_reaper_or_close_ended_are_not_revived_as_killed(tmp_path):
    """#398: five or more deliberate closes in a row look like a kill in the log."""
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    log = tmp_path / "events.jsonl"
    rows = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-05T10:00:{i:02d}+00:00", status="idle")
        for i in range(6)
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    for i in range(6):
        _transcript(home, f"s{i}", {"type": "user", "cwd": CWD}, _request("m", "high"))
    cfg = tmp_path / "none.toml"
    ask = lambda: tools.killed_sessions(
        home=home,
        config=cfg,
        events_path=log,
        events_since="2026-12-01T00:00:00Z",
        statuses=("busy", "waiting", "shell", "idle"),
    )
    assert len(ask()) == 6
    from crowsnest.paths import data_dir

    reaped = data_dir() / "guard" / "reaped.jsonl"
    reaped.parent.mkdir(parents=True, exist_ok=True)
    now = "2026-12-05T09:59:30Z"  # just before the registry saw them exit
    reaped.write_text(
        "".join(
            json.dumps({"at": now, "session_id": f"s{i}", "result": result}) + "\n"
            for i, result in enumerate(["closed", "closed", "closed", "closed"])
        )
        + json.dumps({"at": now, "session_id": "s4", "result": "kept: it became busy"})
        + "\n"
    )
    # s0-s3 were closed on purpose; s4 was kept (so its exit was a kill); s5 is not in the log
    assert sorted(k["session_id"] for k in ask()) == ["s4", "s5"]
    # a session closed long before, then resumed and killed in this batch, is a kill
    old = "2026-11-20T10:00:00Z"
    reaped.write_text(
        json.dumps({"at": old, "session_id": "s0", "result": "closed"}) + "\n"
    )
    assert "s0" in {k["session_id"] for k in ask()}


def test_a_close_explains_an_exit_the_registry_sweep_wrote_late(tmp_path):
    """#420: a courier tick 12 minutes late must not turn five closes into a kill."""
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    log = tmp_path / "events.jsonl"
    rows = [
        _exit_line(f"s{i}", f"w{i}", f"2026-12-06T03:12:{i:02d}+00:00", status="idle")
        for i in range(5)
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    for i in range(5):
        _transcript(home, f"s{i}", {"type": "user", "cwd": CWD}, _request("m", "high"))
    from crowsnest.paths import data_dir

    reaped = data_dir() / "guard" / "reaped.jsonl"
    reaped.parent.mkdir(parents=True, exist_ok=True)
    reaped.write_text(
        "".join(
            json.dumps(
                {"at": "2026-12-06T03:00:00Z", "session_id": f"s{i}", "result": "closed"}
            )
            + "\n"
            for i in range(5)
        )
    )
    ask = lambda: tools.killed_sessions(
        home=home, config=tmp_path / "none.toml", events_path=log,
        events_since="2026-12-01T00:00:00Z", statuses=("idle",),
    )  # fmt: skip
    assert ask() == []
    # s0 was resumed after the close (it wrote a line), so its later exit is a kill
    rows.insert(
        0, {"event": "stop", "session_id": "s0", "at": "2026-12-06T03:05:00+00:00"}
    )
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    assert [k["session_id"] for k in ask()] == ["s0"]


def test_the_default_relative_window_still_floors_a_close(tmp_path):
    """#420, review: events_since='3d' is a span, not an ISO time."""
    from crowsnest.tools import _epoch_of

    assert _epoch_of("3d") > 1.7e9 and _epoch_of(None) == 0.0


def _reply(model, at="", **extra):
    """An assistant record as Claude Code writes it: ``type`` after the whole message."""
    message = {"model": model, "content": [{"type": "text", "text": "x" * 80}]}
    return {
        "parentUuid": "p1",
        "message": message,
        "type": "assistant",
        "timestamp": at,
        **extra,
    }


def test_a_reply_is_found_wherever_its_type_stands_in_the_line(tmp_path):
    _transcript(tmp_path, "s1", _reply("claude-opus-5-5"), {"type": "user"})
    r = original_record("s1", cwd=CWD, home=tmp_path)
    assert r == {"model": "claude-opus-5-5", "effort": "", "source": "assistant"}


def test_only_a_reply_of_the_main_thread_names_the_model(tmp_path):
    _transcript(
        tmp_path,
        "s1",
        _reply("claude-opus-5-5"),
        _reply("claude-haiku-5-5", isSidechain=True),
        _reply("<synthetic>"),
        {"type": "user", "message": {"model": "not-a-reply", "role": "assistant"}},
    )
    assert original_record("s1", cwd=CWD, home=tmp_path)["model"] == "claude-opus-5-5"


def test_a_reply_after_a_resume_that_recorded_no_model_does_not_count(tmp_path):
    rows = [
        _reply("claude-opus-5-5", at="2026-01-01T09:00:00Z"),
        _reply("claude-haiku-5-5", at="2026-01-03T09:00:00Z"),
    ]
    _transcript(tmp_path, "s1", *rows)
    ledger = tmp_path / "lineage.jsonl"
    line = {"event": "spawn", "session_id": "s1", "at": "2026-01-03T08:59:00Z"}
    ledger.write_text(json.dumps(line) + "\n")
    r = original_record("s1", cwd=CWD, home=tmp_path, lineage_path=ledger)
    assert (r["model"], r["source"]) == ("claude-opus-5-5", "assistant")


@pytest.mark.parametrize(
    "configured, kept",
    [
        ("opus[1m]", "claude-opus-5-5[1m]"),
        ("claude-opus-5-5[1m]", "claude-opus-5-5[1m]"),
        ("opus", "claude-opus-5-5"),
        ("sonnet[1m]", "claude-opus-5-5"),
        # another version is another model
        ("claude-opus-5[1m]", "claude-opus-5-5"),
        ("claude[1m]", "claude-opus-5-5"),
        ("[1m]", "claude-opus-5-5"),
    ],
)
def test_a_reply_keeps_the_variant_its_account_is_set_to(tmp_path, configured, kept):
    _transcript(tmp_path, "s1", _reply("claude-opus-5-5"))
    (tmp_path / "settings.json").write_text(json.dumps({"model": configured}))
    assert original_record("s1", cwd=CWD, home=tmp_path)["model"] == kept


def test_a_record_of_another_shape_is_passed_over(tmp_path):
    odd = [
        {"parentUuid": "p", "message": "hi", "type": "assistant"},
        {"type": "assistant", "message": ["hi"]},
        {"type": "assistant", "message": {"model": 5}},
    ]
    path = _transcript(tmp_path, "s1", _reply("claude-opus-5-5"), *odd)
    deep = "[" * 100_000 + "]" * 100_000
    with path.open("a") as f:
        f.write('{"type": "user", "of": "assistant", "deep": ' + deep + "}\n")
    assert original_record("s1", cwd=CWD, home=tmp_path)["model"] == "claude-opus-5-5"
    _transcript(tmp_path, "s2", {"type": "api-request", "params": "none"})
    assert original_record("s2", cwd=CWD, home=tmp_path)["model"] == ""


@pytest.mark.parametrize(
    "started, configured, kept",
    [
        ("opus[1m]", "sonnet", "claude-opus-5-5[1m]"),
        ("opus", "opus[1m]", "claude-opus-5-5"),
        ("", "opus[1m]", "claude-opus-5-5[1m]"),
    ],
)
def test_the_variant_a_session_was_started_with_goes_before_its_accounts(
    tmp_path, started, configured, kept
):
    _transcript(tmp_path, "s1", _reply("claude-opus-5-5"))
    (tmp_path / "settings.json").write_text(json.dumps({"model": configured}))
    ledger = tmp_path / "lineage.jsonl"
    line = {"event": "spawn", "session_id": "s1", "at": "2026-01-01T09:00:00Z"}
    line |= {"model": started, "effort": "", "work": {"cwd": CWD}}
    ledger.write_text(json.dumps(line) + "\n")
    r = original_record("s1", cwd=CWD, home=tmp_path, lineage_path=ledger)
    assert r["model"] == kept


def test_a_request_that_names_no_model_leaves_it_to_the_replies(tmp_path):
    bare = {"type": "api-request", "params": "none", "querySource": "repl_main_thread"}
    _transcript(tmp_path, "s1", _reply("claude-opus-5-5"), bare)
    r = original_record("s1", cwd=CWD, home=tmp_path)
    assert (r["model"], r["source"]) == ("claude-opus-5-5", "assistant")


def test_replies_from_before_a_resume_count_when_every_request_is_from_after_it(tmp_path):
    after = {
        "type": "api-request",
        "timestamp": "2026-01-03T09:00:00Z",
        "querySource": "repl_main_thread",
        "params": {"model": "claude-haiku-5-5"},
    }
    _transcript(
        tmp_path, "s1", _reply("claude-opus-5-5", at="2026-01-01T09:00:00Z"), after
    )
    ledger = tmp_path / "lineage.jsonl"
    line = {"event": "spawn", "session_id": "s1", "at": "2026-01-03T08:59:00Z"}
    ledger.write_text(json.dumps(line) + "\n")
    r = original_record("s1", cwd=CWD, home=tmp_path, lineage_path=ledger)
    assert (r["model"], r["source"]) == ("claude-opus-5-5", "assistant")
