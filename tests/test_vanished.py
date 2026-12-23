"""Sessions that vanished between two guard ticks (#646)."""

from __future__ import annotations

import dataclasses
import json

from crowsnest import vanished
from crowsnest.registry import LiveSession


def _s(i: int) -> LiveSession:
    return LiveSession(
        pid=100 + i,
        session_id=f"sid-{i}",
        name=f"w{i}",
        cwd="/r",
        kind="interactive",
        status="busy",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=False,
        version="2",
        transcript=f"/h/.claude/projects/p/sid-{i}.jsonl",
    )


def _tick(tmp_path, sessions, *, closed=(), pushes=None, now=1000.0, **kw):
    kw.setdefault("left", lambda row: True)  # every gone session was killed
    kw.setdefault("killed", lambda since: {})  # never this machine's own log
    kw.setdefault("booted", lambda: 0.0)
    return vanished.check(
        sessions,
        state_path=tmp_path / "seen.json",
        closed=lambda since: closed,
        resume_of=lambda row: f"claude --resume {row['session_id']}",
        notify=kw.pop(
            "notify",
            (lambda t, b: pushes.append((t, b)) or True) if pushes is not None else None,
        ),
        now=now,
        **kw,
    )


def test_a_collapse_names_every_lost_session_and_pushes_once(tmp_path):
    pushes: list = []
    all_six = [_s(i) for i in range(6)]
    first = _tick(tmp_path, all_six, pushes=pushes)
    assert first == {"seen": 6, "now": 6, "gone": 0} and pushes == []
    got = _tick(tmp_path, all_six[:1], pushes=pushes, now=1300.0)
    assert [row["name"] for row in got["lost"]] == ["w1", "w2", "w3", "w4", "w5"]
    assert got["lost"][0]["resume"] == "claude --resume sid-1"
    assert got["pushed"] is True
    ((title, body),) = pushes
    assert title == "5 of 6 sessions vanished"
    assert "r sid-5: claude --resume sid-5" in body and "w5" not in body
    for later in (1600.0, 1900.0, 2200.0):
        again = _tick(tmp_path, all_six[:1], pushes=pushes, now=later)
        assert "lost" not in again
    assert len(pushes) == 1  # said once


def test_sessions_that_exited_cleanly_are_not_gone(tmp_path):
    pushes: list = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six, pushes=pushes)
    got = _tick(tmp_path, six[:1], pushes=pushes, left=lambda row: False, now=1300.0)
    assert got["gone"] == 0 and got["seen"] == 1 and pushes == []


def test_the_registry_file_left_behind_is_the_evidence(tmp_path):
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    row = {
        "transcript": str(home / "projects" / "p" / "sid-7.jsonl"),
        "pid": 7,
        "session_id": "sid-7",
    }
    assert vanished.registry_left(row) is False  # removed: a clean exit
    (home / "sessions" / "7.json").write_text(json.dumps({"sessionId": "sid-7"}))
    assert vanished.registry_left(row) is True  # left by a killed process
    (home / "sessions" / "7.json").write_text(json.dumps({"sessionId": "other"}))
    assert vanished.registry_left(row) is False  # the pid's file is another session's


def test_a_push_that_failed_is_tried_at_the_next_tick(tmp_path):
    sent = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six)

    def flaky(title, body):
        sent.append(title)
        return len(sent) > 1

    def tick(at):
        return vanished.check(
            six[:1],
            state_path=tmp_path / "seen.json",
            left=lambda r: True,
            closed=lambda s: (),
            resume_of=lambda r: "x",
            notify=flaky,
            now=at,
        )

    first, second, third = tick(1300.0), tick(1600.0), tick(1900.0)
    assert first["pushed"] is False and second["pushed"] is True
    assert "lost" not in third and len(sent) == 2


def test_after_a_push_one_more_loss_waits_for_a_collapse_of_its_own(tmp_path):
    pushes: list = []
    ten = [_s(i) for i in range(10)]
    _tick(tmp_path, ten, pushes=pushes, now=0.0)
    _tick(tmp_path, ten[:4], pushes=pushes, now=300.0)  # 6 of 10: pushed
    for at, left in ((600.0, 3), (900.0, 2)):
        _tick(tmp_path, ten[:left], pushes=pushes, now=at)
    assert len(pushes) == 1


def test_odd_saved_rows_are_dropped_not_trusted(tmp_path):
    (tmp_path / "seen.json").write_text(
        json.dumps(
            {
                "at": 1000.0,
                "window": {
                    "inf": {"last_seen": "inf", "gone": True},
                    "ahead": {"last_seen": 9e9, "gone": True},
                    "str": {"last_seen": 1000.0, "gone": "no", "transcript": ""},
                    "list": [1, 2],
                },
            }
        )
    )
    got = _tick(tmp_path, [], now=1000.0, homes=[])
    assert got == {"seen": 1, "now": 0, "gone": 0}


def test_a_collapse_over_several_ticks_is_still_one(tmp_path):
    pushes: list = []
    ten = [_s(i) for i in range(10)]
    _tick(tmp_path, ten, pushes=pushes, now=0.0)
    for at, left in ((300.0, 7), (600.0, 5), (900.0, 3)):  # never half in one tick
        got = _tick(tmp_path, ten[:left], pushes=pushes, now=at)
    assert [row["session_id"] for row in got["lost"]] == [
        f"sid-{i}" for i in range(3, 10)
    ]
    assert len(pushes) == 1 and pushes[0][0] == "7 of 10 sessions vanished"


def test_sessions_crowsnest_closed_itself_are_not_lost(tmp_path):
    all_six = [_s(i) for i in range(6)]
    _tick(tmp_path, all_six)
    got = _tick(tmp_path, all_six[:1], closed={"sid-1", "sid-2", "sid-3"})
    assert "lost" not in got and got["gone"] == 2


def test_a_small_or_partial_drop_is_not_a_collapse(tmp_path):
    _tick(tmp_path, [_s(i) for i in range(3)])
    assert "lost" not in _tick(tmp_path, [])  # three are too few
    (tmp_path / "seen.json").unlink()
    _tick(tmp_path, [_s(i) for i in range(6)])
    assert "lost" not in _tick(tmp_path, [_s(i) for i in range(3)])  # half, not more


def test_a_state_older_than_the_silent_limit_is_a_fresh_start(tmp_path):
    pushes: list = []
    _tick(tmp_path, [_s(i) for i in range(8)], pushes=pushes, now=0.0)
    got = _tick(tmp_path, [_s(0)], pushes=pushes, now=vanished.SILENT_LIMIT_S + 1)
    assert got == {"seen": 1, "now": 1, "gone": 0} and pushes == []


def test_a_collapse_while_the_guard_was_silent_is_seen_at_its_next_tick(tmp_path):
    """#668: ticks skipped in a long thrash; the state is older than the window, and the
    sessions it last saw are still compared."""
    pushes: list = []
    _tick(tmp_path, [_s(i) for i in range(8)], pushes=pushes, now=0.0)
    later = 2 * vanished.WINDOW_S
    got = _tick(tmp_path, [_s(0)], pushes=pushes, now=later)
    assert got["gone"] == 7 and len(got["lost"]) == 7 and len(pushes) == 1
    # a push that failed is still owed at the tick after: the gone rows age from when
    # they were found, not from when they were last seen
    (tmp_path / "seen.json").unlink()
    _tick(tmp_path, [_s(i) for i in range(8)], now=0.0)
    failed = _tick(tmp_path, [_s(0)], now=later, notify=lambda t, b: False)
    assert failed["pushed"] is False
    again = _tick(tmp_path, [_s(0)], pushes=pushes, now=later + 60)
    assert len(again["lost"]) == 7 and len(pushes) == 2


def test_a_pid_another_claude_took_is_not_its_session_alive(tmp_path):
    """#668: a dead session's registry file whose pid a new process took."""
    pushes: list = []
    six = [dataclasses.replace(_s(i), proc_start=f"start-{i}") for i in range(6)]
    first = _tick(tmp_path, six, pushes=pushes, reused=lambda pid, start: False)
    assert first["now"] == 6
    reused = {101, 102, 103, 104}  # their pids now belong to other processes

    got = _tick(
        tmp_path, six, pushes=pushes, now=1060.0, reused=lambda pid, start: pid in reused
    )
    assert got["gone"] == 4 and len(pushes) == 1


def test_the_registry_file_decides_through_check_with_real_files(tmp_path):
    """#668: `registry_left` itself, through `check`, over a home with real files."""
    home = tmp_path / ".claude"
    (home / "sessions").mkdir(parents=True)

    def at_home(i: int) -> LiveSession:
        return dataclasses.replace(_s(i), transcript=f"{home}/projects/p/sid-{i}.jsonl")

    eight = [at_home(i) for i in range(8)]
    for s in eight:
        (home / "sessions" / f"{s.pid}.json").write_text(
            json.dumps({"pid": s.pid, "sessionId": s.session_id})
        )
    pushes: list = []
    state = tmp_path / "seen.json"

    def tick(sessions, now):
        return vanished.check(
            sessions,
            homes=[str(home)],
            state_path=state,
            closed=lambda since: (),
            resume_of=lambda row: "r",
            notify=lambda t, b: pushes.append(t) or True,
            now=now,
            reused=lambda pid, start: False,
            killed=lambda since: {},
            booted=lambda: 0.0,
        )

    tick(eight, 1000.0)
    # two exited cleanly (file removed), one's file now names another session, three
    # were killed (file left), two live on
    for i in (1, 2):
        (home / "sessions" / f"{eight[i].pid}.json").unlink()
    (home / "sessions" / f"{eight[3].pid}.json").write_text(
        json.dumps({"pid": eight[3].pid, "sessionId": "someone-else"})
    )
    got = tick([eight[0], eight[7]], 1060.0)
    assert sorted(row["session_id"] for row in got["lost"]) == [
        "sid-4",
        "sid-5",
        "sid-6",
    ]
    assert pushes == ["3 of 5 sessions vanished"]


def test_a_home_this_tick_did_not_read_is_never_lost(tmp_path):
    pushes: list = []
    here = [_s(i) for i in range(2)]
    there = [
        dataclasses.replace(_s(i), transcript=f"/b/.claude/projects/p/sid-{i}.jsonl")
        for i in range(2, 8)
    ]
    _tick(tmp_path, here + there, pushes=pushes, homes=["/h/.claude", "/b/.claude"])
    got = _tick(tmp_path, here, pushes=pushes, homes=["/h/.claude"], now=1300.0)
    assert got["gone"] == 0 and pushes == []
    got = _tick(
        tmp_path, here, pushes=pushes, homes=["/h/.claude", "/b/.claude"], now=1600.0
    )
    assert got["gone"] == 6 and len(pushes) == 1  # read again, and gone: told


def test_a_session_under_a_new_id_in_the_same_process_is_not_lost(tmp_path):
    six = [dataclasses.replace(_s(i), proc_start=f"start-{i}") for i in range(6)]
    assert _tick(tmp_path, six)["now"] == 6
    renamed = [dataclasses.replace(s, session_id=s.session_id + "-new") for s in six]
    got = _tick(tmp_path, renamed, now=1300.0)
    assert "lost" not in got and got["gone"] == 0


def test_a_state_that_cannot_be_written_pushes_nothing(tmp_path, monkeypatch):
    pushes: list = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six)

    def full_disk(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(vanished, "_save", full_disk)
    for at in (1300.0, 1600.0, 1900.0):
        got = _tick(tmp_path, six[:1], pushes=pushes, now=at)
        assert got["error"].startswith("OSError") and "pushed" not in got
    assert pushes == []


def test_the_state_file_keeps_this_ticks_sessions_and_a_bad_one_is_none(tmp_path):
    (tmp_path / "seen.json").write_text("not json")
    got = _tick(tmp_path, [_s(1)], now=42.0)
    assert got == {"seen": 1, "now": 1, "gone": 0}
    kept = json.loads((tmp_path / "seen.json").read_text())
    assert kept["at"] == 42.0 and kept["window"]["sid-1"]["last_seen"] == 42.0


def test_closed_since_reads_the_reapers_log(tmp_path):
    log = tmp_path / "reaped.jsonl"
    log.write_text(
        "\n".join(
            json.dumps(r)
            for r in (
                {"at": "2026-01-01T00:00:00Z", "session_id": "old", "result": "closed"},
                {"at": "2026-01-02T00:00:00Z", "session_id": "new", "result": "closed"},
                {
                    "at": "2026-01-02T00:00:00Z",
                    "session_id": "kept",
                    "result": "not closed",
                },
            )
        )
        + "\nnot json\n"
    )
    from datetime import datetime, timezone

    since = datetime(2026, 1, 1, 12, tzinfo=timezone.utc).timestamp()
    assert vanished.closed_since(since, log_path=log) == {"new"}
    assert vanished.closed_since(since, log_path=tmp_path / "none") == set()


def test_the_resume_line_is_rebuilt_from_the_saved_record(tmp_path, monkeypatch):
    import dataclasses

    from crowsnest import guard

    seen = {}

    def fake(session, **kw):
        seen["session"] = session
        return "claude --resume sid-1"

    monkeypatch.setattr(guard, "resume_line", fake)
    row = {**dataclasses.asdict(_s(1)), "unknown_field": 1}
    assert vanished._resume(row) == "claude --resume sid-1"
    assert seen["session"] == _s(1)


def test_the_tick_line_names_each_vanished_session(monkeypatch):
    from crowsnest import __main__ as cli

    lost = [{"name": "w1", "session_id": "sid-1", "resume": "claude --resume sid-1"}]
    out = {"at": "t", "sessions": 1, "cap": 0, "mode": "off", "memory": {}}
    out |= {
        "oom": {"set": [], "errors": []},
        "vanished": {"seen": 6, "now": 1, "gone": 5, "lost": lost},
    }
    monkeypatch.setattr(cli.tools, "guard_tick", lambda **k: out)
    monkeypatch.setattr(cli._os, "nice", lambda steps: 0, raising=False)
    said = cli.guard_tick().splitlines()
    assert (
        f"  5 of 6 sessions seen in the last {round(vanished.WINDOW_S / 60)} minutes "
        "vanished (killed, not closed by crowsnest); not told before:" in said
    )
    assert "    w1: claude --resume sid-1" in said

    out["vanished"] |= {"since": 60.0, "restarted": 3600.0}  # a guard long silent
    assert (
        "  5 of 6 sessions seen since 1970-01-01 00:01 UTC vanished (the machine "
        "restarted at 1970-01-01 01:00 UTC, not closed by crowsnest); not told before:"
    ) in cli.guard_tick().splitlines()


def test_the_guard_tick_counts_and_pushes_through_notify(tmp_path, monkeypatch):
    from crowsnest import guard
    from crowsnest.config import GuardSettings

    pushes = []
    monkeypatch.setattr(
        guard, "notify", lambda url, t, b, **k: pushes.append((t, k)) or True
    )
    settings = GuardSettings(notify="https://example.invalid/topic")
    monkeypatch.setattr(vanished, "registry_left", lambda row: True)
    assert guard._vanished(settings, [_s(i) for i in range(5)])["gone"] == 0
    got = guard._vanished(settings, [], homes=["/h/.claude"])
    assert len(got["lost"]) == 5 and got["pushed"] is True
    assert pushes == [("5 of 5 sessions vanished", {"priority": "high"})]


def test_a_pid_is_reused_only_on_proof(tmp_path):
    """#668's review: a start time it cannot read or compare is no proof."""
    proc = tmp_path / "proc"
    (proc / "7").mkdir(parents=True)
    fields = ["S"] + ["0"] * 18 + ["5000"]
    (proc / "7" / "stat").write_text("7 (claude) " + " ".join(fields))
    assert vanished.pid_reused(7, "4000", proc=proc) is True
    assert vanished.pid_reused(7, "5000", proc=proc) is False
    assert vanished.pid_reused(7, "2026-12-21T02:00:00Z", proc=proc) is False
    assert vanished.pid_reused(7, "", proc=proc) is False
    assert vanished.pid_reused(8, "4000", proc=proc) is False  # no stat to read


def test_a_session_closed_during_a_silence_is_not_lost(tmp_path):
    """#668's review: crowsnest's own closes are looked up over the whole silence."""
    pushes: list = []
    _tick(tmp_path, [_s(i) for i in range(8)], pushes=pushes, now=0.0)
    asked = []

    def closed(since):
        asked.append(since)
        return {f"sid-{i}" for i in range(1, 8)}

    got = vanished.check(
        [_s(0)],
        state_path=tmp_path / "seen.json",
        left=lambda row: True,
        closed=closed,
        resume_of=lambda row: "r",
        notify=lambda t, b: pushes.append(t) or True,
        now=3 * vanished.WINDOW_S,
    )
    assert asked == [0.0] and got["gone"] == 0 and pushes == []


def test_the_kernels_record_stands_in_for_a_swept_registry_file(tmp_path):
    """#687: a session started since removed the killed ones' files."""
    pushes: list = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six, pushes=pushes)
    asked = []

    def killed(since):
        asked.append(since)
        return {101: 1010.0, 102: 1011.0, 103: 1012.0, 104: 1013.0, 105: 500.0}

    got = _tick(
        tmp_path,
        six[:1],
        pushes=pushes,
        now=1060.0,
        left=lambda row: False,
        killed=killed,
    )
    # sid-5's pid was last killed long before the session was seen: not its kill
    assert [row["session_id"] for row in got["lost"]] == [
        f"sid-{i}" for i in (1, 2, 3, 4)
    ]
    assert len(pushes) == 1
    assert asked == [1000.0 - vanished.CLOCK_SLACK_S]  # one read of the log


def test_the_log_is_not_read_while_the_files_answer(tmp_path):
    def never(since):
        raise AssertionError("read the kernel's log for nothing")

    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six, killed=never)
    assert _tick(tmp_path, six[:1], now=1060.0, killed=never)["gone"] == 5
    # nor for a session crowsnest closed
    other = tmp_path / "other"
    other.mkdir()
    _tick(other, six, killed=never)
    ids = [s.session_id for s in six]
    got = _tick(other, [], now=1060.0, killed=never, closed=ids, left=lambda row: False)
    assert got["gone"] == 0


def test_a_log_that_cannot_be_read_is_no_evidence(tmp_path):
    def broken(since):
        raise OSError("no journal")

    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six)
    got = _tick(tmp_path, [], now=1060.0, left=lambda row: False, killed=broken)
    assert got["gone"] == 0 and "error" not in got


def test_a_restart_of_the_machine_is_named_as_the_reason(tmp_path):
    pushes: list = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six, pushes=pushes)
    got = _tick(tmp_path, [], pushes=pushes, now=5000.0, booted=lambda: 4000.0)
    assert got["restarted"] == 4000.0
    title, body = pushes[0]
    assert title == "the machine restarted: 6 of 6 sessions vanished"
    assert "the machine restarted at 1970-01-01 01:06 UTC" in body
    assert "OOM" not in body


def test_a_start_before_the_sessions_were_seen_is_not_the_reason(tmp_path):
    pushes: list = []
    six = [_s(i) for i in range(6)]
    _tick(tmp_path, six, pushes=pushes)
    got = _tick(tmp_path, [], pushes=pushes, now=1060.0, booted=lambda: 400.0)
    assert "restarted" not in got and "an OOM kill?" in pushes[0][1]


def test_kernel_kills_reads_the_log_line():
    import subprocess

    line = "1797904604.443937 host kernel: {}Killed process {} (python) total-vm:75908kB"
    said = "\n".join(
        [
            line.format("Memory cgroup out of memory: ", 41),
            line.format("Out of memory: ", 42),
            "1797904604.5 host kernel: oom_reaper: reaped process 43 (python)",
            "-- No entries --",
        ]
    )
    ran = []

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 0, said, "")

    got = vanished.kernel_kills(1797904000.7, run=run, platform="linux")
    assert got == {41: 1797904604.443937, 42: 1797904604.443937}
    assert ran[0][-2:] == ["--since", "@1797904000"]
    assert vanished.kernel_kills(0.0, run=run, platform="darwin") == {}

    def missing(argv, **kw):
        raise FileNotFoundError("journalctl")

    assert vanished.kernel_kills(0.0, run=missing, platform="linux") == {}


def test_a_restart_counts_when_the_files_were_swept(tmp_path):
    """A session that starts with the machine sweeps them, and the log is the new boot's."""
    pushes = []
    _tick(tmp_path, [_s(i) for i in range(6)], now=1000.0)
    given = {"left": lambda row: False, "killed": lambda since: {}, "pushes": pushes}
    got = _tick(tmp_path, [], now=1300.0, booted=lambda: 1100.0, **given)
    assert got["gone"] == 6 and got["restarted"] == 1100.0
    assert pushes[0][0].startswith("the machine restarted")


def test_no_restart_since_and_no_files_is_a_clean_exit(tmp_path):
    pushes = []
    _tick(tmp_path, [_s(i) for i in range(6)], now=1000.0)
    given = {"left": lambda row: False, "killed": lambda since: {}, "pushes": pushes}
    assert _tick(tmp_path, [], now=1300.0, booted=lambda: 900.0, **given)["gone"] == 0
    assert pushes == []


def test_when_every_session_reads_as_reused_none_is(tmp_path):
    """That is a start time written in another form, not every pid taken over at once."""
    rows, pushes = [_s(i) for i in range(6)], []
    _tick(tmp_path, rows, now=1000.0)
    got = _tick(tmp_path, rows, now=1060.0, pushes=pushes, reused=lambda pid, at: True)
    assert got["now"] == 6 and pushes == []


def test_machine_started_reads_the_boot_time(tmp_path, monkeypatch):
    monkeypatch.setattr(vanished.sys, "platform", "linux")
    stat = tmp_path / "stat"
    stat.write_text("cpu 1 2 3\nbtime 1795000000\nprocesses 5\n")
    assert vanished.machine_started(stat=stat) == 1795000000.0
    assert vanished.machine_started(stat=tmp_path / "none") == 0.0


def test_a_reused_pid_is_proven_by_ps_on_macos(monkeypatch):
    from crowsnest import switchboard

    monkeypatch.setattr(vanished.sys, "platform", "darwin")
    now = {"said": "Tue Dec 22 01:56:16 2026"}
    monkeypatch.setattr(switchboard, "_started_darwin", lambda pid: now["said"])
    assert vanished.pid_reused(7, "Mon Dec 21 09:00:00 2026") is True
    assert vanished.pid_reused(7, "Tue Dec 22  01:56:16 2026") is False
    assert vanished.pid_reused(7, "") is False
    now["said"] = ""  # no such process, or ps said nothing
    assert vanished.pid_reused(7, "Mon Dec 21 09:00:00 2026") is False


def test_a_stale_record_does_not_hide_the_live_session_of_another_home(
    tmp_path, monkeypatch
):
    """#687: both homes name one pid; the dead session's home is read first."""
    from crowsnest import guard

    dead = dataclasses.replace(_s(1), proc_start="1")
    alive = dataclasses.replace(_s(1), session_id="alive", proc_start="2")
    homes = {tmp_path / "a": [dead], tmp_path / "b": [alive]}
    monkeypatch.setattr(guard, "_local_roots", lambda **k: list(homes))
    monkeypatch.setattr(guard, "_home_names", lambda config: {})
    monkeypatch.setattr(guard, "live_sessions", lambda *, home, **k: homes[home])
    monkeypatch.setattr(vanished, "pid_reused", lambda pid, start: start == "1")
    got = guard._local_sessions(home=None, config=None, is_alive=lambda pid: True)
    assert [s.session_id for s in got] == ["alive"]
    # nothing proven: the first home read keeps the pid, as before
    monkeypatch.setattr(vanished, "pid_reused", lambda pid, start: False)
    got = guard._local_sessions(home=None, config=None, is_alive=lambda pid: True)
    assert [s.session_id for s in got] == ["sid-1"]
