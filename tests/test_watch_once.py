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


def _asks(log, detail):
    import json

    line = {
        "event": "notification",
        "notification_type": "permission_prompt",
        "at": "2026-01-05T12:00:00Z",
        "session_id": "s2",
        "name": "parser",
        "detail": detail,
    }
    with log.open("a") as out:
        out.write(json.dumps(line) + "\n")


@pytest.mark.parametrize("hooks", [True, False])
def test_a_second_wait_that_began_between_two_runs_is_told_once(tmp_path, hooks):
    """Answered, it worked, and it waits again: waiting then and now, for another thing."""
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    log.write_text("")
    _, cursor = _run(home, log)

    def waits(since, what):
        write_registry(
            home,
            registry_record(
                102,
                "s2",
                name="parser",
                status="waiting",
                waiting_for=what,
                status_at_ms=since,
            ),
        )
        if hooks:
            _asks(log, what)

    waits(1_000, "may I push?")
    got, cursor = _run(home, log, resume=cursor)
    assert len(got) == 1 and "may I push?" in str(got)
    got, cursor = _run(home, log, resume=cursor)
    assert got == []  # the same wait
    waits(2_000, "may I delete it?")
    got, cursor = _run(home, log, resume=cursor)
    assert len(got) == 1 and "may I delete it?" in str(got)
    assert _run(home, log, resume=cursor)[0] == []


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


ME, OTHER = os.getpid(), os.getppid()  # two processes that are alive


def _live(sid, pid, start="t0"):
    from crowsnest.registry import LiveSession

    return LiveSession(
        pid=pid,
        session_id=sid,
        name="lead",
        cwd="/srv",
        kind="interactive",
        status="idle",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=False,
        version="",
        transcript="",
        proc_start=start,
    )


@pytest.fixture
def lookout(monkeypatch):
    """``run(name, id, pid)``: one ``--once`` run by that session; returns the position
    it started from (``None``: a fresh baseline). Each run ends one position later.
    ``run.live`` are the home's live sessions, ``{id: LiveSession}``."""
    from crowsnest import __main__ as cli
    from crowsnest import lineage

    me, used, live = {}, [], {}
    monkeypatch.setattr(lineage, "current_session", lambda home=None: dict(me))
    monkeypatch.setattr(_watch, "live_here", lambda home: list(live.values()))

    def events(**kw):
        used.append(kw["resume"] and kw["resume"]["position"])
        yield {"kind": "waiting", "name": "b"}
        scope = _watch.cursor_scope(kw["home"], kw["all_homes"])
        yield _watch.TickEnd(
            {"v": 1, "scope": scope, "at": time.time(), "position": len(used)}
        )

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: "x")

    def run(name, sid, pid=ME, *, start="t0", **options):
        me.update(name=name, session_id=sid, pid=pid)
        for other in [i for i, s in live.items() if s.pid == pid]:
            del live[other]  # a /clear: the process has a new id
        live[sid] = _live(sid, pid, start)
        cli.watch(once=True, include_self=True, **options)
        for n, path in enumerate(sorted(_files(), key=lambda p: p.stat().st_mtime_ns)):
            os.utime(path, (time.time() - 60 + n,) * 2)  # apart on a coarse clock too
        return used[-1]

    run.live = live
    return run


def _files():
    return list(_watch.cursor_path("x").parent.glob("*.json"))


def _named_cursor(name, home=None):
    """The cursor of a name, or of a session id."""
    from crowsnest.registry import claude_home

    return _watch.cursor_path(f"{name}@{claude_home(home)}")


holds = pytest.mark.skipif(sys.platform == "win32", reason="nothing is held there")


def test_two_sessions_of_one_name_never_take_each_others_place(lookout):
    """A ``--once`` run lets go of its cursor after every event: whose it is decides,
    not who holds it at that instant."""
    assert lookout("lead", "L1") is None  # 1
    assert lookout("lead", "L2", OTHER) is None  # 2, its own
    assert lookout("lead", "L1") == 1  # 3
    assert lookout("lead", "L2", OTHER) == 2  # 4
    assert lookout("lead", "L1") == 3


@holds
def test_the_second_session_starts_while_the_first_watches(lookout):
    lookout.live["L1"] = _live("L1", ME)
    held = _watch.hold_cursor(_named_cursor("lead"), session_pid=ME)
    try:
        assert lookout("lead", "L2", OTHER) is None
        assert _named_cursor("L2").exists()
    finally:
        held.close()
    assert lookout("lead", "L2", OTHER) == 1  # the name is free now: it stays on its own


@holds
def test_one_session_never_watches_twice_under_any_name(lookout):
    lookout("lead", "L1")
    lookout("lead", "L2", OTHER)
    for sid, pid, name, path in (
        ("L2", OTHER, "lead", _named_cursor("L2")),
        ("L1", ME, "renamed", _named_cursor("lead")),
    ):
        held = _watch.hold_cursor(path, session_pid=pid, scope="home:")
        try:
            with pytest.raises(SystemExit) as stopped:
                lookout(name, sid, pid)
            assert stopped.value.code == 75
        finally:
            held.close()


@holds
def test_a_run_of_an_older_version_still_refuses_a_second(lookout):
    held = _watch.hold_cursor(_named_cursor("lead"))  # it does not say its session
    try:
        with pytest.raises(SystemExit) as stopped:
            lookout("lead", "L1")
        assert stopped.value.code == 75
    finally:
        held.close()


def test_a_renamed_lookout_goes_on_where_it_stopped_and_back(lookout):
    assert lookout("old", "S") is None
    assert lookout("new", "S") == 1
    assert lookout("new", "S") == 2
    assert lookout("old", "S") == 3  # never from the older cursor of that name


@pytest.mark.parametrize(
    "sid, pid, why",
    [("S2", ME, "a /clear"), ("S", OTHER, "a revive"), ("S2", OTHER, "started again")],
)
def test_the_next_life_of_a_session_goes_on(lookout, sid, pid, why):
    assert lookout("lead", "S") is None
    lookout.live.clear()
    assert lookout("lead", sid, pid) == 1, why


def test_a_cleared_second_session_finds_its_own_again(lookout):
    lookout("lead", "L1")  # 1
    lookout("lead", "L2", OTHER)  # 2
    assert lookout("lead", "L2b", OTHER) == 2


def test_a_cursor_the_person_named_is_a_watch_of_its_own(lookout):
    lookout("lead", "S")  # 1
    assert lookout("lead", "S", cursor="errs") is None  # 2
    assert lookout("lead", "S") == 1  # nothing between 1 and 2 is lost
    assert lookout("lead", "S", cursor="errs") == 2
    held = _watch.hold_cursor(_watch.cursor_path("errs"))
    try:
        assert lookout("lead", "S") == 3  # nor does it wait for that one
    finally:
        held.close()


@holds
def test_one_session_may_watch_two_homes(lookout, tmp_path):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    lookout("lead", "S", home=a)  # 1
    path = _named_cursor("lead", a)
    held = _watch.hold_cursor(path, session_pid=ME, scope=_watch.cursor_scope(a, False))
    try:
        assert lookout("lead", "S", home=b) is None  # 2
        assert lookout("lead", "S", home=b) == 2
    finally:
        held.close()
    assert lookout("lead", "S", home=a) == 1


def test_a_pid_used_again_never_outranks_the_session_s_id(lookout):
    lookout("x", "X", ME)  # 1
    lookout("y", "Y", OTHER)  # 2
    lookout.live.clear()  # both end; after a reboot X has the pid Y had
    assert lookout("x", "X", OTHER, start="t9") == 1


def test_two_sessions_of_one_name_revived_keep_their_places(lookout):
    lookout("lead", "L1", ME)  # 1, on the cursor of the name
    lookout.live.clear()
    lookout.live["L1"] = _live("L1", 71, "t9")  # L1 is back, under a new pid
    assert lookout("lead", "L2", OTHER, start="t9") is None  # not L1's place
    assert lookout("lead", "L1", ME, start="t9") == 1


def test_a_session_revived_after_its_name_was_taken_goes_on_from_its_own_place(lookout):
    lookout("lead", "L1", ME)  # 1
    lookout.live.clear()
    assert lookout("lead", "L2", OTHER) == 1  # started again: it goes on from there
    assert lookout("lead", "L2", OTHER) == 2
    assert lookout("lead", "L1", ME, start="t9") == 1  # beside L2
    lookout.live.clear()
    assert lookout("lead", "L1", ME, start="t10") == 4
    lookout.live.clear()
    assert lookout("lead", "L2", OTHER, start="t9") == 3


def test_a_place_is_kept_under_a_pid_used_again_and_from_a_watch_of_another_scope(
    lookout,
):
    lookout("lead", "L1", ME)  # 1
    lookout.live.clear()  # a reboot, and the new one has the pid the old one had
    assert lookout("lead", "L2", ME, start="t9") == 1
    assert lookout("lead", "L1", OTHER) == 1
    lookout("wide", "W1", ME, start="t10", all_homes=True)  # 4
    lookout.live.clear()
    assert lookout("wide", "W2", OTHER, start="t11") is None  # it watches less
    lookout.live.clear()
    assert lookout("wide", "W1", ME, start="t12", all_homes=True) == 4


@holds
def test_a_place_is_never_written_over_one_a_run_holds(lookout):
    lookout("lead", "L1", ME)
    lookout.live.clear()
    held = _watch.hold_cursor(_named_cursor("L1"))
    try:
        lookout("lead", "L2", OTHER)
    finally:
        held.close()
    assert not _named_cursor("L1").exists()


def test_a_cleared_session_leaves_no_second_cursor(lookout):
    lookout("lead", "S")
    lookout.live.clear()
    lookout("lead", "S2")
    folder = _watch.cursor_path("x").parent
    assert [p.name for p in folder.glob("*.json")] == [_named_cursor("lead").name]


@holds
def test_a_rename_before_the_first_tick_starts_no_second_run(lookout):
    lock = _watch.hold_cursor(_named_cursor("old"), session_pid=ME, scope="home:")
    try:  # its cursor is not written yet
        with pytest.raises(SystemExit) as stopped:
            lookout("new", "S")
        assert stopped.value.code == 75
    finally:
        lock.close()


def _age(path, seconds):
    for file in (path, _watch._lock_path(path)):
        if file.exists():
            os.utime(file, (time.time() - seconds,) * 2)


def test_old_cursors_are_removed_and_held_or_recent_ones_kept():
    week, locks = _watch.CURSOR_KEEP_S + 60, {}
    for name in ("old", "recent", "held"):
        path = _watch.cursor_path(name)
        locks[name] = _watch.hold_cursor(path)
        _watch.write_cursor(path, {"v": 1, "at": 0})
        if name != "held" or sys.platform == "win32":
            locks[name].close()
        if name != "recent":
            _age(path, week)
    try:
        gone = _watch.prune_cursors(path.parent)
    finally:
        locks["held"].close()
    assert not _watch.cursor_path("old").exists()
    assert _watch.cursor_path("recent").exists()
    if sys.platform != "win32":
        assert gone == 2 and _watch.cursor_path("held").exists()


@holds
def test_a_lock_removed_before_it_is_taken_holds_nothing(monkeypatch):
    path, pruned = _watch.cursor_path("lead"), []
    _watch.hold_cursor(path).close()
    _age(path, _watch.CURSOR_KEEP_S + 60)
    real = _watch._fcntl.flock

    def flock(file, how):
        if not pruned:  # another run prunes between the opening and the locking
            pruned.append(None)
            pruned[0] = _watch.prune_cursors(path.parent)
        return real(file, how)

    monkeypatch.setattr(_watch._fcntl, "flock", flock)
    first = _watch.hold_cursor(path)
    assert pruned == [1] and first is not None
    assert _watch.hold_cursor(path) is None  # not a second one beside it
    first.close()


@holds
def test_a_prune_never_turns_the_owner_away(monkeypatch):
    path = _watch.cursor_path("lead")
    _watch.hold_cursor(path).close()
    _age(path, _watch.CURSOR_KEEP_S + 60)
    pruning = _watch._locked(path, tries=1)
    monkeypatch.setattr(_watch.time, "sleep", lambda s: pruning.close())
    held = _watch.hold_cursor(path, session_pid=ME)
    assert held is not None and _watch.cursor_holder(path) == ME
    held.close()


def test_watch_once_hands_on_the_count_of_a_cursor_too_old_to_resume(
    monkeypatch, capsys, tmp_path
):
    from crowsnest import __main__ as cli

    held = {"s1": ["docs", 3, "2026-01-05T12:00:00+00:00"]}
    seen = []

    def events(**kw):
        seen.append(kw.get("resume"))
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd(
            {
                "v": _watch.CURSOR_VERSION,
                "at": then,
                "scope": _watch.cursor_scope(kw.get("home"), kw.get("all_homes", False)),
                "asked": {"told": {"s1": {"key": "k"}}, "held": held},
            }
        )

    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(_watch, "line", lambda event, plain=False: event["name"])
    then = time.time() - 2 * _watch.CURSOR_MAX_AGE_S
    for _ in range(2):
        cli.watch(once=True, include_self=True, cursor="old")
        os.utime(_watch.cursor_path("old"), (then, then))
    assert seen == [None, {"asked": {"held": held}}]
