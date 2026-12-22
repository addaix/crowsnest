"""Scheduled sessions (#225): whenthen starts `crowsnest spawn NAME --scheduled`."""

from __future__ import annotations

import importlib
import shlex
from types import SimpleNamespace

import pytest

from crowsnest import __main__ as cli
from crowsnest import schedule, tools

SPAWN = importlib.import_module(
    "crowsnest.spawn"
)  # the package's `spawn` is the function


class FakeScheduler:
    """whenthen's add/ls/show/runs/rm over dicts, with whenthen's own keyword names."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.history: dict[str, list[dict]] = {}
        self.added: list[dict] = []

    def add(
        self, name, *, command, every=None, cron=None, overlap, timeout,
        confirmed_by, source, replace, dry_run,
    ):  # fmt: skip
        self.added.append(
            {
                "name": name,
                "command": command,
                "every": every,
                "cron": cron,
                "confirmed_by": confirmed_by,
                "source": source,
            }
        )
        if name in self.jobs and not replace:
            raise ValueError(f"a job named {name!r} exists")
        trigger = (
            {"kind": "every", "seconds": 604800}
            if every
            else {"kind": "cron", "expr": cron}
        )
        job = {
            "name": name,
            "trigger": trigger,
            "task": {"kind": "command", "argv": shlex.split(command)},
        }
        if not dry_run:
            self.jobs[name] = job
        return {"echo": f"{name}: {every or cron}", "job": job, "warnings": []}

    def ls(self):
        return [{"name": n} for n in self.jobs]

    def show(self, name):
        if name not in self.jobs:
            raise ValueError(f"no job named {name!r}")
        return {"name": name, "state": "active", "when": "every 7d", "next": "soon",
                "job": self.jobs[name], "runs": self.history.get(name, [])[:3]}  # fmt: skip

    def runs(self, name, *, limit):
        return self.history.get(name, [])[:limit]

    def rm(self, name):
        del self.jobs[name]
        return {"removed": name, "kept_at": f"/trash/{name}"}


def _session(label, status="idle"):
    return SimpleNamespace(label=label, status=status)


def _add(sched, **kw):
    kw = {"cwd": "/w", "prompt": "go", "every": "1w", "confirmed_by": "me", **kw}
    return schedule.add("weekly-review", scheduler=sched, **kw)


def test_a_schedule_is_a_whenthen_job_running_a_scheduled_spawn():
    sched = FakeScheduler()
    out = _add(
        sched,
        prompt="-review the week",
        home="/h/.claude",
        permission_mode="acceptEdits",
        model="sonnet",
    )
    assert out["job"] == "schedule-weekly-review"
    argv = shlex.split(sched.added[0]["command"])
    assert argv[:4] == ["crowsnest", "spawn", "weekly-review", "--scheduled"]
    assert {"--cwd=/w", "--home=/h/.claude", "--model=sonnet"} <= set(argv)
    assert "--permission-mode=acceptEdits" in argv
    assert argv[-1] == "--prompt=-review the week"
    assert sched.added[0]["every"] == "1w"
    assert sched.added[0]["confirmed_by"] == "me"
    assert sched.added[0]["source"] == "crowsnest schedule add"
    assert schedule.target_of(argv) == "weekly-review"


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"every": "1w", "cron": "0 9 * * 1"}, "exactly one"),
        ({"every": ""}, "exactly one"),
        ({"prompt": "  "}, "needs its prompt"),
        ({"confirmed_by": ""}, "confirmed-by"),
    ],
)
def test_a_schedule_says_when_once_what_and_who_asked(kw, match):
    with pytest.raises(ValueError, match=match):
        _add(FakeScheduler(), **kw)


def test_a_dry_run_needs_nobody_to_confirm():
    sched = FakeScheduler()
    _add(sched, confirmed_by="", dry_run=True)
    assert sched.added and not sched.jobs


@pytest.mark.parametrize("bad", ["", " w", "-w", "review-20261207-0900"])
def test_names_that_would_not_read_back_are_refused(bad):
    with pytest.raises(ValueError):
        schedule.check_name(bad)


def test_an_idle_earlier_run_does_not_stop_the_schedule():
    """A Claude Code session never exits: an idle run must not block the next forever."""
    assert schedule.blocked("w", [_session("w-20261130-0900", "idle")]) is None
    assert schedule.blocked("w", [_session("w-other", "busy")]) is None
    for status in ("busy", "shell", "waiting"):
        assert status in schedule.blocked("w", [_session("w-20261130-0900", status)])
    two = [_session("w-20261123-0900"), _session("w-20261130-0900")]
    assert "2 runs of w are still open" in schedule.blocked("w", two)


def test_the_listing_reads_each_schedules_own_home_and_ignores_other_jobs():
    sched = FakeScheduler()
    _add(sched, cron="0 9 * * 1", every="", home="/h/a")
    sched.jobs["schedule-plain"] = {
        "name": "schedule-plain",
        "trigger": {"kind": "every", "seconds": 60},
        "task": {"kind": "command", "argv": ["/bin/crowsnest", "spawn", "x", "--cwd=/w"]},
    }
    sched.history["schedule-weekly-review"] = [
        {"status": "ok", "started_at": "2026-12-07T08:00:00+00:00"}
    ]
    homes_read = []

    def sessions_of(home):
        homes_read.append(home)
        return [_session("weekly-review-notes"), _session("weekly-review-20261207-0900")]

    (row,) = schedule.schedules(scheduler=sched, sessions_of=sessions_of)
    assert homes_read == ["/h/a"] and row["home"] == "/h/a"
    assert row["open_runs"] == [
        {"label": "weekly-review-20261207-0900", "status": "idle"}
    ]
    assert row["last_status"] == "ok" and row["period_s"] is None
    with pytest.raises(ValueError, match="not a scheduled session"):
        schedule.remove("schedule-plain", scheduler=sched)
    assert schedule.remove("weekly-review", scheduler=sched)["removed"] == (
        "schedule-weekly-review"
    )
    assert schedule.schedules(scheduler=sched) == []


def _stub_spawn(monkeypatch, live):
    started, read = [], []

    def sessions(**k):
        read.append(k.get("home"))
        return live

    monkeypatch.setattr(cli.tools, "sessions", sessions)
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {"items": []})

    def spawned(name, **kw):
        started.append({"name": name, **kw})
        return {"name": name, "pid": 7, "session_id": "abcdef0123", "how": "tmux",
                "model": "sonnet", "home": ""}  # fmt: skip

    monkeypatch.setattr(cli, "_spawn", spawned)
    return started, read


def test_a_scheduled_spawn_is_named_for_its_run_and_waits_longer(monkeypatch):
    started, _ = _stub_spawn(monkeypatch, [_session("weekly-review-20261130-0900")])
    out = cli.spawn(
        "weekly-review", cwd="/w", prompt="go", model="sonnet", scheduled=True
    )
    (run,) = started
    assert (
        schedule.is_run_of(run["name"], "weekly-review")
        and run["name"] != "weekly-review"
    )
    assert run["wait"] >= schedule.SCHEDULED_WAIT
    assert out.startswith(run["name"])


def test_a_scheduled_spawn_reads_the_home_it_starts_in(monkeypatch, tmp_path):
    started, read = _stub_spawn(monkeypatch, [])
    cli.spawn("w", cwd="/w", prompt="go", scheduled=True, home=str(tmp_path))
    assert read == [str(tmp_path)] and started[0]["home"] == str(tmp_path)


def test_a_scheduled_spawn_starts_nothing_while_a_run_works_and_says_so(
    monkeypatch, capsys
):
    started, _ = _stub_spawn(
        monkeypatch, [_session("weekly-review-20261130-0900", "busy")]
    )
    with pytest.raises(SystemExit) as stop:
        cli.spawn("weekly-review", cwd="/w", prompt="go", scheduled=True)
    assert stop.value.code == schedule.EX_SKIPPED != 0  # whenthen records it as failed
    assert capsys.readouterr().out.startswith("skipped: weekly-review-20261130-0900")
    assert started == []


def test_an_unscheduled_spawn_is_unchanged(monkeypatch):
    started, read = _stub_spawn(monkeypatch, [_session("weekly-review", "busy")])
    cli.spawn("weekly-review", cwd="/w", prompt="go", model="sonnet")
    assert [s["name"] for s in started] == ["weekly-review"] and read == []


def test_a_scheduled_spawn_cannot_resume(monkeypatch):
    _stub_spawn(monkeypatch, [])
    with pytest.raises(ValueError, match="cannot --resume"):
        cli.spawn("w", cwd="/w", scheduled=True, resume="abc")


def test_tools_pin_home_mode_and_absolute_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    monkeypatch.delenv("CROWSNEST_PROFILE", raising=False)
    monkeypatch.setattr(SPAWN, "trusted", lambda folder, home=None: None)
    extra = tmp_path / "extra"
    extra.mkdir()
    monkeypatch.chdir(tmp_path)
    sched = FakeScheduler()
    tools.schedule_add(
        "w", cwd=str(tmp_path), prompt="go", every="1w", add_dirs="extra",
        permission_mode="plan", confirmed_by="me", scheduler=sched,
    )  # fmt: skip
    argv = shlex.split(sched.added[0]["command"])
    assert f"--home={(tmp_path / 'acct').resolve()}" in argv
    assert f"--cwd={tmp_path.resolve()}" in argv
    assert f"--add-dirs={extra.resolve()}" in argv
    assert "--permission-mode=plan" in argv
    with pytest.raises(ValueError, match="not a directory"):
        tools.schedule_add(
            "w", cwd=str(tmp_path / "nope"), prompt="go", every="1w",
            confirmed_by="me", scheduler=sched,
        )  # fmt: skip


def test_a_memory_limit_is_written_into_each_run_and_tried_at_add(tmp_path, monkeypatch):
    from crowsnest import memlimit

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    monkeypatch.setattr(SPAWN, "trusted", lambda folder, home=None: None)
    tried = []
    monkeypatch.setattr(
        memlimit, "checked_scope", lambda limit, **kw: tried.append(limit)
    )
    sched = FakeScheduler()

    def add(**asked):
        tools.schedule_add(
            "w", cwd=str(tmp_path), prompt="go", every="1w", permission_mode="plan",
            confirmed_by="me", scheduler=sched, replace=True, **asked,
        )  # fmt: skip
        return shlex.split(sched.added[-1]["command"])

    assert "--memory-max=8G" in add(memory_max="8G") and tried == [8 * 1024**3]
    assert "--memory-max=" in add(memory_max="") and len(tried) == 1
    assert not [a for a in add() if a.startswith("--memory-max")]
    with pytest.raises(ValueError, match="not a memory size"):
        add(memory_max="lots")


def test_an_untrusted_folder_is_refused_at_add(tmp_path, monkeypatch):
    monkeypatch.setattr(SPAWN, "trusted", lambda folder, home=None: False)
    with pytest.raises(ValueError, match="not a trusted folder"):
        tools.schedule_add(
            "w", cwd=str(tmp_path), prompt="go", every="1w", confirmed_by="me",
            scheduler=FakeScheduler(),
        )  # fmt: skip


def test_an_untrusted_add_dir_is_refused_at_add(tmp_path, monkeypatch):
    """#405: spawn refuses an untrusted add-dir, so every run would fail."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    monkeypatch.delenv("CROWSNEST_PROFILE", raising=False)
    wild = tmp_path / "wild"
    wild.mkdir()
    monkeypatch.setattr(
        SPAWN, "trusted", lambda folder, home=None: str(folder) != str(wild.resolve())
    )
    sched = FakeScheduler()
    with pytest.raises(ValueError, match="--add-dirs .*not a trusted folder"):
        tools.schedule_add(
            "w", cwd=str(tmp_path), prompt="go", every="1w", add_dirs=str(wild),
            permission_mode="plan", confirmed_by="me", scheduler=sched,
        )  # fmt: skip
    assert sched.added == []


def test_an_add_dir_that_is_a_file_is_refused_at_add(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    monkeypatch.setattr(SPAWN, "trusted", lambda folder, home=None: True)
    f = tmp_path / "dirs.txt"
    f.write_text("x")
    with pytest.raises(ValueError, match="is not a folder"):
        tools.schedule_add(
            "w", cwd=str(tmp_path), prompt="go", every="1w", add_dirs=str(f),
            permission_mode="plan", confirmed_by="me", scheduler=FakeScheduler(),
        )  # fmt: skip


def test_a_bypass_that_only_this_environment_allows_is_refused_at_add(
    tmp_path, monkeypatch
):
    """#405: as root, IS_SANDBOX=1 here is gone in a run; the mode must work without it."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    monkeypatch.delenv("CROWSNEST_PROFILE", raising=False)
    monkeypatch.setenv("IS_SANDBOX", "1")
    monkeypatch.setattr(SPAWN, "trusted", lambda folder, home=None: None)
    real = SPAWN.pick_permission_mode
    monkeypatch.setattr(
        SPAWN, "pick_permission_mode", lambda *a, **k: real(*a, euid=0, **k)
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))  # Path.home() on Windows
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    cfg = tmp_path / ".config" / "crowsnest" / "config.toml"  # where a run finds it
    sched = FakeScheduler()
    with pytest.raises(
        ValueError, match="refuses --dangerously-skip-permissions to root"
    ):
        tools.schedule_add(
            "w", cwd=str(tmp_path), prompt="go", every="1w", config=cfg,
            permission_mode="bypass", confirmed_by="me", scheduler=sched,
        )  # fmt: skip
    assert sched.added == []
    cfg.parent.mkdir(parents=True)
    cfg.write_text("root_bypass_ok = true\n")  # a launcher that sets it itself: fine
    tools.schedule_add(
        "w", cwd=str(tmp_path), prompt="go", every="1w", config=cfg,
        permission_mode="bypass", confirmed_by="me", scheduler=sched,
    )  # fmt: skip
    assert "--permission-mode=bypassPermissions" in shlex.split(sched.added[0]["command"])


def test_against_the_real_whenthen_in_a_scratch_root(tmp_path, monkeypatch):
    whenthen = pytest.importorskip("whenthen")
    # whenthen locks a job's state with fcntl (0.0.71, whenthen#123): POSIX only, like
    # the schedulers it drives
    pytest.importorskip("fcntl")
    import shutil
    from functools import partial

    from whenthen import clocks

    if shutil.which("crowsnest") is None:  # whenthen pins the program it finds on PATH
        pytest.skip("no crowsnest command on PATH")

    def refuse(argv, **kwargs):
        raise AssertionError(f"a test ran {argv[0]} on the real machine")

    monkeypatch.setattr(clocks, "_run", refuse)

    class FakeClock:
        name = "fake"

        def status(self):
            return {"clock": self.name, "installed": True}

        def install(self):
            return {"clock": self.name, "installed": True, "action": "installed"}

        def remove(self):
            return {"clock": self.name, "installed": False, "action": "removed"}

    root = str(tmp_path / "whenthen")
    sched = SimpleNamespace(
        add=partial(whenthen.add, root=root, clock=FakeClock()),
        ls=partial(whenthen.ls, root=root),
        show=partial(whenthen.show, root=root),
        runs=partial(whenthen.runs, root=root),
        rm=partial(whenthen.rm, root=root),
    )
    _add(sched, prompt="go 'now'", home="/h", permission_mode="")
    (row,) = schedule.schedules(scheduler=sched)
    assert row["name"] == "weekly-review" and row["period_s"] == 7 * 86400
    assert row["home"] == "/h"
    stored = whenthen.show("schedule-weekly-review", root=root)["job"]
    assert stored["task"]["argv"][-1] == "--prompt=go 'now'"
    assert stored["policy"]["overlap"] == "skip" and stored["policy"]["timeout_s"] == 900
    assert stored["confirmed_by"] == "me"
    schedule.remove("weekly-review", scheduler=sched)


# --------------------------------------------------------------------------------------
# #375: a per-schedule --max-live


def test_max_live_is_written_into_the_run_and_read_back_by_the_listing():
    sched = FakeScheduler()
    _add(sched, max_live=4)
    argv = shlex.split(sched.added[0]["command"])
    assert "--max-live=4" in argv and argv[-1] == "--prompt=go"
    (row,) = schedule.schedules(scheduler=sched)
    assert row["max_live"] == 4


def test_without_max_live_the_run_and_row_keep_the_default():
    sched = FakeScheduler()
    _add(sched)
    assert not any(
        a.startswith("--max-live") for a in shlex.split(sched.added[0]["command"])
    )
    (row,) = schedule.schedules(scheduler=sched)
    assert row["max_live"] == schedule.MAX_LIVE


def test_a_negative_max_live_is_refused():
    with pytest.raises(ValueError, match="--max-live"):
        _add(FakeScheduler(), max_live=-1)


def test_a_scheduled_spawn_honours_its_max_live(monkeypatch, capsys):
    open_runs = [
        _session("weekly-review-20261123-0900"),
        _session("weekly-review-20261130-0900"),
    ]
    started, _ = _stub_spawn(monkeypatch, open_runs)
    with pytest.raises(SystemExit):
        cli.spawn("weekly-review", cwd="/w", prompt="go", scheduled=True)
    assert started == []
    capsys.readouterr()
    cli.spawn("weekly-review", cwd="/w", prompt="go", scheduled=True, max_live=3)
    assert len(started) == 1 and started[0]["name"].startswith("weekly-review-")


def test_the_listing_names_the_session_the_last_run_started():
    sched = FakeScheduler()
    _add(sched)
    job = "schedule-weekly-review"
    run = {
        "status": "ok",
        "started_at": "2026-12-07T09:00:00+00:00",
        "ended_at": "2026-12-07T09:00:41+00:00",
    }
    line = {
        "name": "weekly-review-20261207-1000",  # local time: the clock's zone, not the log's
        "session_id": "s-new",
        "at": "2026-12-07T09:00:40+00:00",
    }
    others = [
        {**line, "session_id": "s-old", "at": "2026-11-30T09:00:40+00:00"},
        {**line, "name": "weekly-20261207-1000", "session_id": "s-else"},
        {**line, "session_id": ""},
        {**line, "session_id": "s-bad", "at": "not a time"},
        {**line, "name": "weekly-review", "session_id": "s-by-hand"},
    ]
    sched.history[job] = [run]
    (row,) = schedule.schedules(scheduler=sched, spawned=[*others, line])
    assert row["last_session"] == {"label": line["name"], "session_id": "s-new"}
    # an older run revived while this one was going is not the one it started
    revived = {**others[0], "at": "2026-12-07T09:00:41+00:00"}
    (row,) = schedule.schedules(scheduler=sched, spawned=[*others, line, revived])
    assert row["last_session"]["session_id"] == "s-new"

    sched.history[job] = [{**run, "status": "failed"}]  # skipped: it started nothing
    (row,) = schedule.schedules(scheduler=sched, spawned=others)
    assert row["last_session"] is None


def test_close_finished_is_written_only_when_asked_for():
    sched = FakeScheduler()
    _add(sched)
    assert "--close-finished" not in sched.added[0]["command"]
    assert schedule.schedules(scheduler=sched)[0]["close_finished"] is False
    _add(sched, close_finished=True, replace=True)
    assert "--close-finished" in shlex.split(sched.added[1]["command"])
    assert schedule.schedules(scheduler=sched)[0]["close_finished"] is True


def _runs(*statuses):
    return [
        SimpleNamespace(
            label=f"weekly-review-2026112{i}-0900", status=st, session_id=f"s{i}"
        )
        for i, st in enumerate(statuses)
    ]


def test_a_run_closes_the_finished_ones_first_and_only_when_asked(monkeypatch, tmp_path):
    other = SimpleNamespace(label="else", status="idle", session_id="x")
    by_hand = SimpleNamespace(label="weekly-review", status="idle", session_id="h")
    live = [*_runs("idle", "idle"), other, by_hand]
    started, _ = _stub_spawn(monkeypatch, live)
    asked = []

    def close(ids, **kw):
        asked.append((ids, kw))
        live[:] = [s for s in live if s.session_id not in ("s0", "h")]
        return {"closed": [{"session_id": "s0", "result": "closed"}]}

    monkeypatch.setattr(cli.tools, "close", close)
    kw = {"cwd": "/w", "prompt": "go", "scheduled": True, "home": str(tmp_path)}
    with pytest.raises(SystemExit):
        cli.spawn("weekly-review", **kw)
    assert asked == [] and started == []
    cli.spawn("weekly-review", close_finished=True, **kw)
    assert asked == [(["s0", "s1"], {"archivable": True, "home": str(tmp_path)})]
    assert len(started) == 1


@pytest.mark.parametrize("answer", ["not closed", None])
def test_a_run_that_could_not_be_closed_still_counts(monkeypatch, capsys, answer):
    started, _ = _stub_spawn(monkeypatch, _runs("idle", "idle"))

    def close(ids, **kw):
        if answer is None:
            raise OSError("no process table")
        return {"closed": [{"session_id": i, "result": answer} for i in ids]}

    monkeypatch.setattr(cli.tools, "close", close)
    with pytest.raises(SystemExit) as stop:
        cli.spawn(
            "weekly-review", cwd="/w", prompt="go", scheduled=True, close_finished=True
        )
    assert stop.value.code == schedule.EX_SKIPPED and started == []
    assert "skipped: 2 runs" in capsys.readouterr().out


def test_a_run_at_work_is_never_a_candidate():
    asked = []
    schedule.close_finished(
        "weekly-review",
        _runs("busy", "waiting", "shell"),
        close=lambda ids: asked.append(ids) or {},
    )
    assert asked == []


def test_what_is_there_after_the_closing_decides(monkeypatch):
    live = _runs("idle", "idle")
    started, _ = _stub_spawn(monkeypatch, live)
    kw = {"cwd": "/w", "prompt": "go", "scheduled": True, "close_finished": True}

    def close(ids, **_):
        live[:] = [SimpleNamespace(**{**vars(live[1]), "status": "busy"})]
        return {"closed": [{"session_id": "s0", "result": "closed"}]}

    monkeypatch.setattr(cli.tools, "close", close)
    with pytest.raises(SystemExit):  # the other went to work while the first was closed
        cli.spawn("weekly-review", **kw)
    assert started == []

    live[:] = _runs("idle", "idle")

    def closes_then_fails(ids, **_):
        live.clear()
        raise OSError("disk full")

    monkeypatch.setattr(cli.tools, "close", closes_then_fails)
    cli.spawn("weekly-review", **kw)
    assert len(started) == 1


def test_nothing_is_closed_for_a_run_that_cannot_start(monkeypatch):
    _stub_spawn(monkeypatch, _runs("idle", "busy"))
    monkeypatch.setattr(cli.tools, "close", lambda *a, **k: pytest.fail("closed"))
    with pytest.raises(SystemExit):
        cli.spawn("weekly-review", cwd="/w", prompt="go", scheduled=True,
                  close_finished=True)  # fmt: skip


def test_close_finished_is_for_scheduled_runs():
    with pytest.raises(ValueError, match="--scheduled"):
        cli.spawn("w", cwd="/w", prompt="go", close_finished=True)


def test_spawn_still_takes_c_for_its_folder():
    got = cli.mk_parser().parse_args(["spawn", "w", "-c", "/srv/me/x"])
    assert got.cwd == "/srv/me/x"
