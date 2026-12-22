"""``crowsnest watch --once`` and the line filters (#627)."""

import os
import sys
import time

import pytest

from crowsnest import watch as _watch
from crowsnest.config import watch_settings


def test_pattern_files_skip_comments_and_refuse_a_bad_pattern(tmp_path):
    good = tmp_path / "drop.txt"
    good.write_text("# idle ones\n\n\\*\\*idle\\*\\*\n  busy  \n")
    assert _watch.read_patterns(good) == (r"\*\*idle\*\*", "busy")
    bad = tmp_path / "bad.txt"
    bad.write_text("(unclosed\n")
    with pytest.raises(ValueError, match="unclosed"):
        _watch.read_patterns(bad)


def test_the_watch_table_takes_drop_and_keep(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[watch]\ndrop = ["idle"]\nkeep = ["waiting"]\n')
    table = watch_settings(path=config)
    assert (table.drop, table.keep) == (("idle",), ("waiting",))
    config.write_text('[watch]\ndrop = ["(bad"]\n')
    with pytest.raises(ValueError, match="drop pattern"):
        watch_settings(path=config)


# the cursor: nothing lost between two --once runs (#627's review)

from fixtures import alive, demo_home, registry_record, write_registry


def _run(home, log, *, resume=None, ticks=1):
    """One --once run's stream: its events and the cursor it ends with."""
    got, state = [], None
    for item in _watch.events(
        home=home,
        is_alive=alive,
        ticks=ticks,
        sleep=lambda s: None,
        events_path=log,
        resume=resume,
        tick_ends=True,
    ):
        if isinstance(item, _watch.TickEnd):
            state = item.state
        else:
            got.append(item)
    return got, state


def test_a_wait_that_began_between_two_runs_is_told(tmp_path):
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    _, cursor = _run(home, log)
    path = tmp_path / "cursor.json"
    _watch.write_cursor(path, cursor)
    # while the lookout handled the last line, a session started waiting
    write_registry(
        home,
        registry_record(102, "s2", name="parser", status="waiting", waiting_for="ok?"),
    )
    got, _ = _run(home, log, resume=_watch.read_cursor(path))
    assert [(e["kind"], e["name"]) for e in got] == [("waiting", "parser")]
    # without the cursor it was the silent baseline, and lost
    fresh, _ = _run(home, log)
    assert fresh == []


def test_a_hook_line_written_between_two_runs_is_read(tmp_path):
    import json

    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    log.write_text("")
    _, cursor = _run(home, log)
    with log.open("a") as out:
        out.write(
            json.dumps(
                {
                    "event": "notification",
                    "notification_type": "permission_prompt",
                    "at": "2026-01-05T12:00:00Z",
                    "session_id": "s9",
                    "name": "asker",
                    "detail": "permission",
                }
            )
            + "\n"
        )
    got, _ = _run(home, log, resume=cursor)
    assert [e["kind"] for e in got] == ["needs-you"]


def test_a_cursor_round_trips_and_ages_out(tmp_path):
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    _, cursor = _run(home, log)
    path = tmp_path / "c.json"
    _watch.write_cursor(path, cursor)
    if os.name == "posix":  # Windows has no such modes
        assert (path.stat().st_mode & 0o777) == 0o600
    assert _watch.read_cursor(path) == cursor
    later = cursor["at"] + _watch.CURSOR_MAX_AGE_S + 1
    assert _watch.read_cursor(path, now=later) is None
    path.write_text("{not json")
    assert _watch.read_cursor(path) is None


def test_a_cursor_that_does_not_read_is_a_fresh_start(tmp_path):
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    bad = {"v": _watch.CURSOR_VERSION, "at": time.time(), "position": "x", "before": 3}
    got, state = _run(home, log, resume=bad)
    assert got == [] and state["before"]


def test_watch_once_prints_one_tick_and_keeps_the_cursor(monkeypatch, capsys, tmp_path):
    from crowsnest import __main__ as cli

    ticks = iter(
        [
            [{"kind": "idle", "name": "a"}],  # dropped: ends nothing
            [{"kind": "waiting", "name": "b"}, {"kind": "error", "name": "c"}],
            [{"kind": "waiting", "name": "never"}],
        ]
    )
    seen = {}

    def events(**kw):
        seen["resume"] = kw.get("resume")
        for n, batch in enumerate(ticks):
            yield from batch
            yield _watch.TickEnd({"v": _watch.CURSOR_VERSION, "at": time.time(), "n": n})

    drop = tmp_path / "drop.txt"
    drop.write_text("^idle\n")
    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(
        _watch, "line", lambda event, plain=False: f"{event['kind']} {event['name']}"
    )
    cli.watch(once=True, include_self=True, cursor="t", drop=str(drop))
    assert capsys.readouterr().out.splitlines() == ["waiting b", "error c"]
    assert seen["resume"] is None
    assert _watch.read_cursor(_watch.cursor_path("t"))["n"] == 1


def test_a_cursor_of_another_scope_is_not_resumed(tmp_path):
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    _, cursor = _run(home, log)
    path = tmp_path / "c.json"
    _watch.write_cursor(path, cursor)
    assert _watch.read_cursor(path, scope=_watch.cursor_scope(home, False))
    assert _watch.read_cursor(path, scope=_watch.cursor_scope(None, True)) is None


def test_a_second_run_on_a_held_cursor_exits_at_once(monkeypatch, capsys, tmp_path):
    pytest.importorskip("fcntl")
    from crowsnest import __main__ as cli

    held = _watch.hold_cursor(_watch.cursor_path("busy"))
    assert held is not None
    try:
        with pytest.raises(SystemExit) as stop:
            cli.watch(once=True, include_self=True, cursor="busy")
        assert stop.value.code == 75
        assert "kill -0" in capsys.readouterr().err
    finally:
        held.close()
    again = _watch.hold_cursor(_watch.cursor_path("busy"))
    assert again is not None
    again.close()


def test_a_cursor_that_cannot_be_written_costs_no_run(monkeypatch, capsys):
    from crowsnest import __main__ as cli

    def events(**_):
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd({"v": _watch.CURSOR_VERSION, "at": time.time()})

    def refuse(*_a, **_k):
        raise OSError("read-only")

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "write_cursor", refuse)
    monkeypatch.setattr(
        _watch, "line", lambda event, plain=False: f"{event['kind']} {event['name']}"
    )
    cli.watch(once=True, include_self=True, cursor="ro")
    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["waiting b"]
    assert "cursor not kept" in captured.err


def test_the_cursor_is_named_for_the_session_not_its_id(monkeypatch, tmp_path):
    from crowsnest import __main__ as cli
    from crowsnest import lineage

    monkeypatch.setattr(
        lineage,
        "current_session",
        # a live pid everywhere (pid 1 is not one on Windows)
        lambda home=None: {
            "name": "lookout",
            "session_id": "id-after-clear",
            "pid": os.getpid(),
        },
    )
    used = {}

    def events(**kw):
        used["resume"] = kw["resume"]
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd({"v": 1, "at": time.time(), "scope": "home:"})

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: "x")
    cli.watch(once=True, include_self=True)
    [kept] = list(_watch.cursor_path("x").parent.glob("lookout_*.json"))
    assert "id-after-clear" not in kept.name


def test_a_run_whose_session_is_gone_ends_without_writing(monkeypatch, capsys):
    from crowsnest import __main__ as cli
    from crowsnest import lineage

    monkeypatch.setattr(
        lineage,
        "current_session",
        lambda home=None: {"name": "lookout", "session_id": "s", "pid": 999_999_999},
    )
    monkeypatch.setattr(_watch, "orphaned", lambda **kw: kw["session_pid"] == 999_999_999)

    def events(**_):
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd({"v": 1, "at": time.time(), "scope": "home:"})

    written = []
    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "write_cursor", lambda *a: written.append(a))
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: "x")
    cli.watch(once=True, include_self=True)
    assert written == []


def test_orphaned_reads_the_parent_and_the_session():
    import os

    assert not _watch.orphaned(parent=os.getppid(), session_pid=os.getpid())
    assert _watch.orphaned(parent=os.getppid() + 1, session_pid=0)
    assert _watch.orphaned(
        parent=os.getppid(), session_pid=12345, is_alive=lambda pid: False
    )


def test_the_held_lock_names_its_holder(tmp_path):
    pytest.importorskip("fcntl")
    import os

    path = tmp_path / "c.json"
    held = _watch.hold_cursor(path)
    try:
        assert _watch.cursor_holder(path) == os.getpid()
    finally:
        held.close()


def test_an_unchanged_cursor_is_only_touched(monkeypatch, tmp_path):
    from crowsnest import __main__ as cli

    state = {"v": _watch.CURSOR_VERSION, "scope": "home:", "position": [1, 2]}

    def events(**_):
        for n in range(3):
            yield _watch.TickEnd({**state, "at": time.time() + n})
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd({**state, "at": time.time()})

    writes = []
    real = _watch.write_cursor
    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(
        _watch, "write_cursor", lambda p, s: (writes.append(s), real(p, s))
    )
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: "x")
    cli.watch(once=True, include_self=True, cursor="same")
    assert len(writes) == 1


# ------------------------------------------ shared names, renames, old files (#701)


@pytest.fixture
def lookout(monkeypatch):
    """``run(name, id, pid)``: one ``--once`` run by that session, and what it resumed."""
    from crowsnest import __main__ as cli
    from crowsnest import lineage

    me, used = {}, []
    monkeypatch.setattr(lineage, "current_session", lambda home=None: dict(me))

    def events(**kw):
        used.append(kw["resume"])
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd(
            {"v": 1, "at": time.time(), "scope": "home:", "by": me["session_id"]}
        )

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: "x")

    def run(name, sid, pid=None):
        me.update(name=name, session_id=sid, pid=pid or os.getpid())
        cli.watch(once=True, include_self=True)
        return used[-1]

    return run


def _named_cursor(name):
    from crowsnest.registry import claude_home

    return _watch.cursor_path(f"{name}@{claude_home(None)}")


def test_a_second_session_of_that_name_keeps_a_cursor_of_its_own(lookout, monkeypatch):
    other = os.getppid()  # any live process that is not this one
    held = _watch.hold_cursor(_named_cursor("lead"), session_pid=other)
    try:
        assert lookout("lead", "id-2") is None
        assert lookout("lead", "id-2")["by"] == "id-2"
        assert _watch.cursor_path("id-2").exists()
    finally:
        held.close()


@pytest.mark.skipif(sys.platform == "win32", reason="nothing is held without fcntl")
@pytest.mark.parametrize("whose", ["mine", "nobody's", "a dead session's"])
def test_a_second_run_for_one_session_is_still_refused(lookout, whose):
    pid = {"mine": os.getpid(), "nobody's": 0, "a dead session's": 999_999_999}[whose]
    held = _watch.hold_cursor(_named_cursor("lead"), session_pid=pid)
    try:
        with pytest.raises(SystemExit) as stopped:
            lookout("lead", "id-1")
        assert stopped.value.code == 75
    finally:
        held.close()


def test_a_renamed_lookout_goes_on_where_it_stopped(lookout):
    assert lookout("old", "id-1") is None
    assert lookout("new", "id-1")["by"] == "id-1"
    assert lookout("newer", "id-9") is None  # another session: a fresh baseline


def test_old_cursors_are_removed_and_held_or_recent_ones_kept():
    week = _watch.CURSOR_KEEP_S + 60
    kept = {}
    for name in ("old", "recent", "held"):
        path = _watch.cursor_path(name)
        lock = _watch.hold_cursor(path)
        _watch.write_cursor(path, {"v": 1, "at": 0})
        if name != "held":
            lock.close()
        kept[name] = (path, lock)
        if name != "recent":
            for file in (path, _watch._lock_path(path)):
                os.utime(file, (time.time() - week,) * 2)
    try:
        gone = _watch.prune_cursors(kept["old"][0].parent)
    finally:
        kept["held"][1].close()
    assert not kept["old"][0].exists() and kept["recent"][0].exists()
    if sys.platform != "win32":
        assert gone == 2 and kept["held"][0].exists()
