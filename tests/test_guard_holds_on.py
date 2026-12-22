"""The guard goes on working when the machine is at its worst: an odd process name, a
full disk, a damaged state file, a long shortage of memory. Each was a way to stop it, to
make it push the same alarm at every tick, or to lose a resume line."""

from __future__ import annotations

import json
import os
import time

import pytest
from test_bias_outside import proc  # noqa: F401 -- a fixture
from test_resources import CALM

from crowsnest import diskio, guard, pressure, resources, vanished
from crowsnest.config import GuardSettings
from crowsnest.registry import LiveSession

needs_flock = pytest.mark.skipif(
    __import__("importlib").util.find_spec("fcntl") is None, reason="no fcntl here"
)
NOW = 1_000_000.0
#: "convertir_donnée" as the kernel keeps it: 15 bytes, the last one half a letter.
CUT_NAME = "convertir_donnée".encode()[:15]


def _session(i, **kw):
    return LiveSession(
        **{
            "pid": 900_000 + i,
            "session_id": f"s{i}",
            "name": f"n{i}",
            "cwd": "/x",
            "kind": "",
            "status": "idle",
            "waiting_for": "",
            "status_since": 1.0,
            "started_at": 1.0,
            "remote_control": False,
            "version": "",
            "transcript": f"/h/.claude/projects/p/s{i}.jsonl",
            **kw,
        }
    )


# A process name that is not UTF-8


@needs_flock
def test_a_process_name_cut_inside_a_letter_stops_nothing(proc):  # noqa: F811
    proc.add(20)
    stat = proc.root / "20" / "stat"
    stat.write_bytes(b"20 (" + CUT_NAME + b") " + stat.read_bytes().rsplit(b") ", 1)[1])
    (proc.root / "20" / "comm").write_bytes(CUT_NAME + b"\n")
    (proc.root / "20" / "io").write_text("write_bytes: 5\n")
    got = guard.oom_pass(proc=proc.root, sessions=[], settings=GuardSettings())
    assert got["errors"] == []
    assert proc.bias([20])["set"] == {20: 900}
    assert proc.bias([20], short=False)["restored"] == {20: 0}
    assert diskio._linux([20], proc=proc.root) == {20: (1020, 5)}
    assert vanished.pid_reused(20, "1020", proc=proc.root) is False
    assert vanished.pid_reused(20, "7", proc=proc.root) is True


def _tick(monkeypatch, **settings):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "_vanished", lambda *a, **k: {"seen": 0})
    return guard.tick(settings=GuardSettings(**settings), double_runner_of=lambda: None)


def test_a_part_that_raises_leaves_the_others_and_is_still_a_failure(monkeypatch, capsys):
    from crowsnest import __main__, tools

    def broken(*a, **k):
        raise RuntimeError("no")

    monkeypatch.setattr(guard, "oom_pass", broken)
    monkeypatch.setattr(resources, "check", broken)
    out = _tick(monkeypatch, resources=True)
    assert out["vanished"] == {"seen": 0}
    assert guard.failed(out) == ["oom: RuntimeError: no", "resources: RuntimeError: no"]
    monkeypatch.setattr(tools, "guard_tick", lambda **k: out)
    monkeypatch.setattr(__main__._os, "nice", lambda n: 0, raising=False)
    with pytest.raises(SystemExit, match="failed in part: oom: RuntimeError"):
        __main__.guard_tick()
    assert "oom tiers set on 0 pids, 1 errors" in capsys.readouterr().out


# A state that cannot be written


@pytest.fixture
def full_disk(monkeypatch):
    """Nothing with a body can be written any more; empty files and dates still can."""
    real = os.replace

    def refuse(src, dst):
        if str(src).endswith(".tmp"):
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", refuse)


class Checks:
    """Resource checks, a tick at a time."""

    def __init__(self, tmp_path, **over):
        self.path, self.now = tmp_path / "guard" / "resources.json", NOW
        self.got = {**CALM, **over}
        self.pushes, self.order, self.handed = [], [], []
        self.reached = True  # whether a push goes out

    def tick(self, minutes=5, **settings):
        self.now += minutes * 60
        kw = {"resources": True, "handler": "h", "handover_after_minutes": 0, **settings}

        def finished():
            self.order.append("pass")
            return {"finished": [], "review": [], "archivable": [], "plan": []}

        def bias(reading, *, short):
            self.order.append(f"bias {short}")
            return {}

        def push(title, body):
            self.order.append("push")
            if self.reached:
                self.pushes.append(body)
            return self.reached

        def hand(*a):
            self.handed.append(self.now)
            return {"delivered": True}

        return resources.check(
            GuardSettings(**kw),
            read=lambda **_: json.loads(json.dumps(self.got)),
            finished=finished,
            notify=push,
            bias=bias,
            handover=hand,
            causes_of=lambda reading: self.order.append("causes") or {},
            state_path=self.path,
            now=self.now,
        )


LOW_DISK = {"disk": {"free_gb": 0.0, "free_percent": 0.0}}
LOW_MEMORY = {"memory": {"available_percent": 3.0, "pressure": 1}}
BUSY = {"load": {"5m": 90, "cores": 10, "per_core": 9.0}}


def test_a_full_disk_is_said_once_and_runs_no_pass(tmp_path, full_disk):
    c = Checks(tmp_path, **LOW_DISK, **BUSY)
    outs = [c.tick() for _ in range(12)]
    assert len(c.pushes) == 1 and "cannot write its state" in c.pushes[0]
    assert "disk 0 GB free" in c.pushes[0]
    assert (c.order.count("pass"), c.order.count("causes"), c.handed) == (0, 1, [])
    assert all("No space left" in out["state_error"] for out in outs)
    c.tick(minutes=24 * 60)  # past alert_every_hours, and still true
    assert len(c.pushes) == 2
    assert sorted(p.name for p in c.path.parent.iterdir()) == [
        ".resources.json.unsaved-disk",
        ".resources.json.unsaved-load",
    ]


@pytest.fixture
def no_new_file(monkeypatch, full_disk):
    """No file can be made at all in the folders added to it: no inode is left there."""
    folders, real = [], os.open

    def refuse(path, flags, *a, **k):
        if flags & os.O_CREAT and any(str(path).startswith(str(f)) for f in folders):
            raise OSError(28, "No space left on device")
        return real(path, flags, *a, **k)

    monkeypatch.setattr(os, "open", refuse)
    return folders


def test_a_disk_that_takes_no_file_at_all_is_noted_elsewhere(tmp_path, no_new_file, monkeypatch):  # fmt: skip
    elsewhere = tmp_path / "tmp"
    elsewhere.mkdir()
    monkeypatch.setattr(pressure.tempfile, "tempdir", str(elsewhere))
    no_new_file.append(tmp_path / "guard")
    c = Checks(tmp_path, **LOW_DISK)
    for _ in range(12):
        c.tick()
    assert len(c.pushes) == 1 and len(list(elsewhere.iterdir())) == 1
    no_new_file.append(elsewhere)  # and nowhere: said at every tick rather than never
    c.got.update(LOW_MEMORY)
    for _ in range(3):
        c.tick(pressure_below_percent=10)
    assert len(c.pushes) == 4 and all("memory" in body for body in c.pushes[1:])


def test_a_push_that_failed_on_a_full_disk_is_tried_again(tmp_path, full_disk):
    c = Checks(tmp_path, **LOW_DISK)
    c.reached = False
    out = [c.tick() for _ in range(3)][-1]
    assert guard.failed({"resources": out}) == [
        "resources: its state cannot be written: [Errno 28] No space left on device"
    ]
    assert guard.failed({"resources": {"notified": False}}) == []
    c.reached = True
    outs = [c.tick() for _ in range(3)]
    assert len(c.pushes) == 1
    assert [guard.failed({"resources": out}) for out in outs] == [[], [], []]


def test_each_figure_is_said_on_a_full_disk(tmp_path, full_disk):
    c = Checks(tmp_path, **LOW_DISK)
    c.tick(pressure_below_percent=10)
    c.got.update(LOW_MEMORY)
    for _ in range(3):
        c.tick(pressure_below_percent=10)
    assert len(c.pushes) == 2 and "memory" in c.pushes[1]


def test_a_disk_that_was_freed_and_filled_again_is_said_again(tmp_path, monkeypatch):
    c = Checks(tmp_path, **LOW_DISK)

    def full():
        with monkeypatch.context() as m:
            m.setattr(
                os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "full"))
            )
            c.tick()

    full()
    c.got.update(disk=CALM["disk"])
    c.tick()
    assert list(c.path.parent.glob(".*unsaved*")) == []
    c.got.update(LOW_DISK)
    full()
    assert len(c.pushes) == 2


def test_no_temporary_folder_either(tmp_path, no_new_file, monkeypatch):
    """What `tempfile` does where every folder it knows is on the full disk."""

    def none_usable():
        raise FileNotFoundError(2, "No usable temporary directory found")

    monkeypatch.setattr(pressure.tempfile, "gettempdir", none_usable)
    c = Checks(tmp_path, **LOW_DISK)
    c.tick()
    c.tick()
    assert len(c.pushes) == 1
    no_new_file.append(tmp_path / "guard")
    c.got.update(LOW_MEMORY)
    out = c.tick(pressure_below_percent=10)
    assert len(c.pushes) == 2 and "memory" in c.pushes[1] and "error" not in out


def test_what_crossed_again_while_nothing_could_be_kept_is_said_in_the_end(tmp_path, monkeypatch):  # fmt: skip
    c = Checks(tmp_path, **LOW_MEMORY)
    on = {"pressure_below_percent": 10, "alert_every_hours": 6}
    with monkeypatch.context() as m:
        m.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "full")))
        c.tick(**on)
        c.got.update(memory=CALM["memory"])
        c.tick(**on)
        c.got.update(LOW_MEMORY)
        c.tick(**on)
    for _ in range(100):  # the disk is freed, and memory stays short
        c.tick(**on)
    assert len(c.pushes) == 2


def test_a_disk_that_fills_again_soon_has_its_causes_read_again(tmp_path):
    c = Checks(tmp_path, **LOW_DISK)
    c.tick()
    c.got.update(disk=CALM["disk"])
    c.tick()
    c.got.update(LOW_DISK)
    c.tick()
    c.tick()
    assert c.order.count("causes") == 2 and len(c.pushes) == 1


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no pipes in a folder here")
def test_a_pipe_in_the_marks_place_does_not_hold_the_guard(tmp_path):
    said = pressure.Unsaved(tmp_path / "s.json", elsewhere=tmp_path / "none")
    os.mkfifo(said._marks("disk")[0])
    assert said.note("disk", now=NOW) is False and said.said_at("disk") is None


def test_a_mark_somebody_else_left_is_not_ours(tmp_path):
    said = pressure.Unsaved(tmp_path / "s.json", elsewhere=tmp_path / "t")
    (tmp_path / "file").write_text("")
    for mark in said._marks("disk")[:1]:
        mark.symlink_to(tmp_path / "file")
    assert said.said_at("disk") is None
    assert not said.note("disk", now=NOW)
    (tmp_path / "t").mkdir()
    assert said.note("disk", now=NOW) and said.recently("disk", now=NOW + 60, hours=1)
    assert not said.recently("disk", now=NOW - 60, hours=1)  # a clock set back
    assert not said.recently("disk", now=NOW + 3601, hours=1)


def test_once_the_state_can_be_written_the_guard_goes_on(tmp_path, monkeypatch):
    c = Checks(tmp_path, **LOW_DISK)
    with monkeypatch.context() as m:
        m.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "full")))
        c.tick()
    for _ in range(3):
        out = c.tick()
    assert "state_error" not in out
    assert c.order.count("pass") == 1 and len(c.pushes) == 1  # said, and now kept too
    assert json.loads(c.path.read_text())["alerts"]["disk"]["pushed_at"] == NOW + 300
    for _ in range(3):
        c.tick(minutes=6 * 60)
    assert len(c.pushes) == 2  # nobody could tell it from a second crossing
    assert list(c.path.parent.glob(".*unsaved*")) == []


def test_the_pressure_check_is_quiet_on_a_full_disk_too(tmp_path, full_disk):
    looks, pushes, outs = [], [], []
    for n in range(12):
        out = pressure.check(
            below_percent=10,
            every_hours=6,
            read=lambda: {"available_percent": 3.0},
            finished=lambda: looks.append(1) or {"finished": ["a"], "plan": []},
            notify=lambda title, body: pushes.append(title) or True,
            state_path=tmp_path / "pressure.json",
            now=NOW + 300 * n,
        )
        outs.append(out)
    assert (len(looks), len(pushes)) == (1, 1)
    assert "No space left" in outs[0]["state_error"] and outs[1]["cooling"]
    assert list(tmp_path.glob("*.tmp")) == list(tmp_path.glob(".*.tmp")) == []


@pytest.mark.parametrize("first", ["the push fails", "the look raises", "nothing found"])
def test_a_pressure_look_that_said_nothing_is_taken_again(tmp_path, full_disk, first):
    looks, pushes, at = [], [], []

    def finished():
        looks.append(at[-1])
        if len(looks) == 1 and first == "the look raises":
            raise OSError("no")
        return {"finished": [] if len(looks) == 1 and first == "nothing found" else ["a"]}

    def push(title, body):
        if len(looks) == 1 and first == "the push fails":
            return False
        return pushes.append(title) or True

    for n in range(25):  # two hours
        at.append(5 * n)
        pressure.check(
            below_percent=10,
            every_hours=6,
            read=lambda: {"available_percent": 3.0},
            finished=finished,
            notify=push,
            state_path=tmp_path / "pressure.json",
            now=NOW + 300 * n,
        )
    assert (looks, len(pushes)) == ([0, 60], 1)


# Closing with a log that cannot be written


def _close(tmp_path, monkeypatch, closer):
    told = []
    monkeypatch.setattr(guard, "notify", lambda url, t, body, **k: told.append(body))
    closed = guard._close_each(
        [_session(i) for i in range(3)],
        settings=GuardSettings(notify="https://n.example/t"),
        closer=closer,
        log_path=tmp_path / "log" / "reaped.jsonl",
        by="reap",
    )
    return closed, told


def test_nothing_is_closed_when_its_resume_line_cannot_be_kept(tmp_path, monkeypatch):
    (tmp_path / "log").write_text("a file where the folder should be")
    ended = []
    closed, told = _close(tmp_path, monkeypatch, lambda s: ended.append(s) or "closed")
    assert ended == [] and told == []
    assert all(c["result"].startswith("not closed: the log") for c in closed)


def test_a_log_that_fails_after_a_close_stops_there_and_still_says_it(tmp_path, monkeypatch):  # fmt: skip
    ended = []

    def closer(s):
        ended.append(s.session_id)
        (tmp_path / "log" / "reaped.jsonl").mkdir()  # no line can be added now
        return "closed"

    closed, told = _close(tmp_path, monkeypatch, closer)
    assert ended == ["s0"] and closed[0]["log_error"]
    assert "--resume s0" in told[0]
    assert [c["result"][:10] for c in closed] == ["closed", "not closed", "not closed"]


def test_the_log_is_never_touched_by_the_trial(tmp_path):
    log = tmp_path / "reaped.jsonl"
    log.write_text("one\n")
    assert guard._unwritable(log) == "" and log.read_text() == "one\n"
    assert [p.name for p in tmp_path.iterdir()] == ["reaped.jsonl"]


# Memory runs short


def test_the_bias_comes_before_the_close_pass_and_the_push(tmp_path):
    c = Checks(tmp_path, **LOW_MEMORY)
    c.tick(pressure_below_percent=10, bias_outside_gb=8)
    assert c.order == ["bias True", "pass", "push"]


def test_a_figure_that_cannot_be_read_leaves_the_bias_as_it_is(tmp_path):
    c = Checks(tmp_path, **LOW_MEMORY)
    on = {"pressure_below_percent": 10, "bias_outside_gb": 8, "propose_every_hours": 0}
    unread = {"available_percent": None, "pressure": None, "error": "MemoryError"}
    for memory in (LOW_MEMORY["memory"], unread, unread, LOW_MEMORY["memory"]):
        c.got["memory"] = memory
        c.tick(**on)
    assert [o for o in c.order if "bias" in o] == ["bias True", "bias True"]
    c.got["memory"] = unread
    c.tick(**{**on, "bias_outside_gb": 0})  # turned off: put back whatever is known
    c.got["memory"] = CALM["memory"]
    c.tick(**on)
    assert c.order[-2:] == ["bias False", "bias False"]


def test_a_figure_that_stays_unreadable_does_not_hold_the_bias_for_good(tmp_path):
    c = Checks(tmp_path, **LOW_MEMORY)
    on = {"pressure_below_percent": 10, "bias_outside_gb": 8, "propose_every_hours": 0}
    c.tick(**on)
    c.got["memory"] = {"available_percent": None, "pressure": None, "error": "x"}
    for _ in range(11):  # 55 minutes
        c.tick(**on)
    assert [o for o in c.order if "bias" in o] == ["bias True"]
    c.tick(**on)
    c.tick(**on)
    assert [o for o in c.order if "bias" in o] == [
        "bias True",
        "bias False",
        "bias False",
    ]


@needs_flock
@pytest.mark.parametrize("then", ["the tier changes", "the hog's entry is damaged"])
def test_what_a_gone_worker_left_is_put_back_whatever_becomes_of_the_hog(proc, then):  # noqa: F811
    import shutil

    proc.add(20, start=5)
    proc.bias([20])
    proc.add(30, ppid=20, gb=0.1, adj=900, start=50)
    proc.bias([20])
    proc.add(31, ppid=30, gb=0.1, adj=900, start=60)  # forked after that look
    shutil.rmtree(proc.root / "30")
    proc.stat(31, ppid=1, start=60)
    proc.bias([20])
    assert "30-50" not in proc.entries() and "31-60" in proc.entries()
    if then == "the tier changes":
        proc.bias([20], value=950)
    else:
        (proc.journal / "20-5").write_text("{")
    proc.bias([], short=False)
    assert proc.adj(31) == 0


@needs_flock
def test_a_hog_that_forks_does_not_fill_the_journal(proc):  # noqa: F811
    import shutil

    proc.add(20, start=5, adj=100)
    proc.bias([20])
    for n in range(100, 140, 4):
        for pid in range(n, n + 4):
            proc.add(pid, ppid=20, gb=0.1, adj=900)
        proc.bias([20])
        for pid in range(n + 1, n + 4):
            shutil.rmtree(proc.root / str(pid))
        proc.stat(n, ppid=1, start=1000 + n)  # one outlives its parent's attention
    proc.bias([20])
    assert len(proc.entries()) == 1 + 10  # the hog, and the ten that still run
    shutil.rmtree(proc.root / "20")
    back = proc.bias([], short=False)
    assert back["restored"] == {pid: 100 for pid in range(100, 140, 4)}
    assert proc.entries() == []


@needs_flock
def test_an_entry_nothing_else_answers_for_is_kept(proc):  # noqa: F811
    import shutil

    proc.add(20, start=5)
    proc.add(30, start=9, sid=8, adj=7)  # another session, another old value
    proc.bias([20, 30])
    shutil.rmtree(proc.root / "30")
    proc.add(31, gb=0.1, adj=900, sid=8, start=50)  # what it left
    proc.bias([20])
    assert "30-9" in proc.entries()
    assert proc.bias([], short=False)["restored"] == {20: 0, 31: 7}


@needs_flock
def test_putting_back_reads_the_processes_once(proc, monkeypatch):  # noqa: F811
    import shutil

    proc.add(1, gb=0, sid=1)
    for pid in range(100, 160):
        proc.add(pid, start=pid, sid=pid)
    proc.bias(range(100, 160))
    for pid in range(100, 160):
        shutil.rmtree(proc.root / str(pid))
    reads = []
    real = guard._proc_text
    monkeypatch.setattr(guard, "_proc_text", lambda p: reads.append(p) or real(p))
    proc.bias([], short=False)
    assert proc.entries() == []
    assert len([p for p in reads if p.parent.name == "1"]) <= 3


# A damaged state


@pytest.mark.parametrize(
    "damaged",
    [
        {"free_history": [[NOW, "50.0", None]]},
        {"write_counters": {"7": ["x", "y", "z"]}, "writes_window": [[NOW, {"a": "x"}]]},
        {"proposal": {"sessions": 3}},
        {"proposal": {"sessions": [{"session_id": [], "status_since": 1.0}]}},
        {"causes": {"largest": [3]}},
    ],
)
def test_a_damaged_value_costs_one_state_not_every_tick(tmp_path, damaged):
    c = Checks(tmp_path)
    c.path.parent.mkdir()
    c.path.write_text(json.dumps(damaged))
    first, second = c.tick(minutes=1), c.tick(minutes=1)
    assert first["state_reset"] and "state_reset" not in second
    assert json.loads(c.path.with_name("resources.json.damaged").read_text()) == damaged


def test_a_number_too_large_is_no_figure(tmp_path):
    huge = 10**400
    assert pressure.number(huge) is None
    c = Checks(tmp_path)
    c.path.parent.mkdir()
    c.path.write_text(json.dumps({"passed_at": huge, "at": huge}))
    assert "state_reset" not in c.tick() and c.order.count("pass") == 1
    f = Fleet(tmp_path)
    for state in ({"at": huge, "window": {}}, {"at": NOW, "window": {"a": {"last_seen": huge}}}):  # fmt: skip
        f.path.write_text(json.dumps(state))
        assert f.tick([_session(1)], NOW)["seen"] == 1


def test_a_check_that_fails_without_a_state_too_does_not_lose_the_state(tmp_path):
    c = Checks(tmp_path)
    c.tick()
    kept = c.path.read_text()
    c.got["claude"] = {"by_memory": [3]}  # an odd reading, not an odd state
    assert "state_reset" not in c.tick()
    assert json.loads(c.path.read_text())["passed_at"] == json.loads(kept)["passed_at"]


# What crowsnest closed, and what vanished


class Fleet:
    def __init__(self, tmp_path):
        self.path, self.log = tmp_path / "seen.json", tmp_path / "reaped.jsonl"
        self.log.write_text("")
        self.killed, self.pushes = set(), []

    def close(self, ids, at):
        stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))
        with self.log.open("a") as f:
            for i in ids:
                row = {"at": stamp, "session_id": f"s{i}", "result": "closed"}
                f.write(json.dumps(row) + "\n")

    def tick(self, sessions, at):
        return vanished.check(
            sessions,
            state_path=self.path,
            left=lambda row: row["session_id"] in self.killed,
            closed=lambda since: vanished.closed_at(since, log_path=self.log),
            killed=lambda since: {},
            booted=lambda: 0.0,
            reused=lambda pid, start: False,
            resume_of=lambda row: "r",
            notify=lambda title, body: self.pushes.append(title) or True,
            now=at,
        )


def test_a_session_closed_resumed_and_then_killed_is_news(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(8)], NOW)
    f.close(range(8), NOW + 60)
    f.tick([_session(i, pid=i + 1, started_at=NOW + 200) for i in range(8)], NOW + 300)
    f.killed = {f"s{i}" for i in range(8)}
    f.tick([], NOW + 600)
    assert f.pushes == ["8 of 8 sessions vanished"]


def test_closing_sessions_does_not_turn_a_few_kills_into_a_collapse(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(10)], NOW)
    f.killed = {"s0", "s1", "s2"}
    f.tick([_session(i) for i in range(3, 10)], NOW + 300)
    f.close(range(4, 10), NOW + 310)
    got = f.tick([_session(3)], NOW + 600)
    assert f.pushes == [] and (got["seen"], got["gone"]) == (10, 3)
    f.log.write_text("")  # a close once seen is remembered without the log
    f.killed = {f"s{i}" for i in range(10)}
    assert f.tick([_session(3)], NOW + 900)["gone"] == 3 and f.pushes == []


def test_a_kill_before_a_clean_up_does_not_hide_the_collapse_after_it(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(20)], NOW)
    f.killed = {"s0"}
    f.tick([_session(i) for i in range(1, 20)], NOW + 300)
    f.close(range(1, 11), NOW + 310)
    f.tick([_session(i) for i in range(11, 20)], NOW + 600)
    f.killed = {f"s{i}" for i in range(20)}
    got = f.tick([], NOW + 900)
    assert f.pushes == ["10 of 10 sessions vanished"]
    assert "s0" in {row["session_id"] for row in got["lost"]}
    f.tick([_session(100 + i) for i in range(10)], NOW + 1200)
    assert len(f.pushes) == 1


def test_one_more_kill_after_a_clean_up_is_no_collapse(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(10)], NOW)
    f.killed = {"s0", "s1", "s2"}
    f.tick([_session(i) for i in range(3, 10)], NOW + 300)
    f.close(range(3, 8), NOW + 310)
    f.tick([_session(8), _session(9)], NOW + 600)
    f.killed.add("s8")
    f.tick([_session(9)], NOW + 900)
    assert f.pushes == []


def test_all_that_a_clean_up_left_vanishing_is_told(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(8)], NOW)
    f.killed = {"s0"}
    f.tick([_session(i) for i in range(1, 8)], NOW + 300)
    f.close(range(1, 5), NOW + 310)
    f.tick([_session(i) for i in range(5, 8)], NOW + 600)
    f.killed = {f"s{i}" for i in range(8)}
    f.tick([], NOW + 900)
    assert f.pushes == ["4 of 4 sessions vanished"]


def test_a_collapse_after_a_clean_up_is_still_one(tmp_path):
    f = Fleet(tmp_path)
    f.tick([_session(i) for i in range(14)], NOW)
    f.close(range(8), NOW + 10)
    f.tick([_session(i) for i in range(8, 14)], NOW + 300)
    f.killed = {f"s{i}" for i in range(9, 14)}
    f.tick([_session(8)], NOW + 600)
    assert f.pushes == ["5 of 6 sessions vanished"]
