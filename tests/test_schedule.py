"""Scheduled sessions (#225): whenthen starts `crowsnest spawn NAME --scheduled`."""

from __future__ import annotations

import shlex
from types import SimpleNamespace

import pytest

from crowsnest import __main__ as cli
from crowsnest import schedule, tools


class FakeScheduler:
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.history: dict[str, list[dict]] = {}
        self.added: list[dict] = []

    def add(self, name, *, command, overlap, timeout, replace, dry_run, **when):
        self.added.append({"name": name, "command": command, "when": when})
        if name in self.jobs and not replace:
            raise ValueError(f"a job named {name!r} exists")
        kind, value = next(iter(when.items()))
        trigger = (
            {"kind": "every", "seconds": 604800}
            if kind == "every"
            else {"kind": "cron", "expr": value}
        )
        job = {
            "name": name,
            "trigger": trigger,
            "task": {"kind": "command", "argv": shlex.split(command)},
        }
        if not dry_run:
            self.jobs[name] = job
        return {"echo": f"{name}: {kind} {value}", "job": job, "warnings": []}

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


def _session(label):
    return SimpleNamespace(label=label)


def test_a_schedule_is_a_whenthen_job_running_a_scheduled_spawn():
    sched = FakeScheduler()
    out = schedule.add(
        "weekly-review",
        cwd="/w",
        prompt="-review the week",
        every="1w",
        home="/h/.claude",
        model="sonnet",
        scheduler=sched,
    )
    assert out["job"] == "schedule-weekly-review"
    argv = shlex.split(sched.added[0]["command"])
    assert argv[:4] == ["crowsnest", "spawn", "weekly-review", "--scheduled"]
    assert {"--cwd=/w", "--home=/h/.claude", "--model=sonnet"} <= set(argv)
    assert argv[-1] == "--prompt=-review the week"
    assert sched.added[0]["when"] == {"every": "1w"}
    assert schedule.target_of(argv) == "weekly-review"


@pytest.mark.parametrize(
    "kw, match",
    [
        ({"every": "1w", "cron": "0 9 * * 1"}, "exactly one"),
        ({}, "exactly one"),
        ({"every": "1w", "prompt": "  "}, "needs its prompt"),
    ],
)
def test_a_schedule_says_when_once_and_what(kw, match):
    kw = {"prompt": "go", **kw}
    with pytest.raises(ValueError, match=match):
        schedule.add("w", cwd="/w", scheduler=FakeScheduler(), **kw)


@pytest.mark.parametrize("bad", ["", " w", "-w", "review-20261207-0900"])
def test_names_that_would_not_read_back_are_refused(bad):
    with pytest.raises(ValueError):
        schedule.check_name(bad)


def test_the_listing_names_the_live_run_and_ignores_other_jobs():
    sched = FakeScheduler()
    schedule.add(
        "weekly-review", cwd="/w", prompt="go", cron="0 9 * * 1", scheduler=sched
    )
    sched.jobs["plain"] = {
        "name": "plain",
        "trigger": {"kind": "every", "seconds": 60},
        "task": {"kind": "command", "argv": ["/bin/crowsnest", "spawn", "x", "--cwd=/w"]},
    }
    sched.history["schedule-weekly-review"] = [
        {"status": "ok", "started_at": "2026-12-07T08:00:00+00:00"}
    ]
    live = [_session("weekly-review-notes"), _session("weekly-review-20261207-0900")]
    (row,) = schedule.schedules(scheduler=sched, sessions=live)
    assert row["name"] == "weekly-review" and row["job"] == "schedule-weekly-review"
    assert row["live_run"] == "weekly-review-20261207-0900"
    assert row["last_status"] == "ok" and row["period_s"] is None
    with pytest.raises(ValueError, match="not a scheduled session"):
        schedule.remove("plain", scheduler=sched)
    schedule.remove("schedule-weekly-review", scheduler=sched)
    assert schedule.schedules(scheduler=sched) == []


def _stub_spawn(monkeypatch, live):
    started = []
    monkeypatch.setattr(cli.tools, "sessions", lambda **k: live)
    monkeypatch.setattr(cli.tools, "dispatch_overlap", lambda *a, **k: {"items": []})

    def spawned(name, **kw):
        started.append(name)
        return {"name": name, "pid": 7, "session_id": "abcdef0123", "how": "tmux",
                "model": "sonnet", "home": ""}  # fmt: skip

    monkeypatch.setattr(cli, "_spawn", spawned)
    return started


def test_a_scheduled_spawn_is_named_for_its_run(monkeypatch):
    started = _stub_spawn(monkeypatch, [_session("other")])
    out = cli.spawn(
        "weekly-review", cwd="/w", prompt="go", model="sonnet", scheduled=True
    )
    (name,) = started
    assert schedule.is_run_of(name, "weekly-review") and name != "weekly-review"
    assert out.startswith(name)


def test_a_scheduled_spawn_starts_nothing_while_an_earlier_run_lives(monkeypatch):
    started = _stub_spawn(monkeypatch, [_session("weekly-review-20261130-0900")])
    out = cli.spawn("weekly-review", cwd="/w", prompt="go", scheduled=True)
    assert out.startswith("skipped: weekly-review-20261130-0900")
    assert started == []


def test_an_unscheduled_spawn_is_unchanged(monkeypatch):
    started = _stub_spawn(monkeypatch, [_session("weekly-review")])
    cli.spawn("weekly-review", cwd="/w", prompt="go", model="sonnet")
    assert started == ["weekly-review"]


def test_a_scheduled_spawn_cannot_resume(monkeypatch):
    _stub_spawn(monkeypatch, [])
    with pytest.raises(ValueError, match="cannot --resume"):
        cli.spawn("w", cwd="/w", scheduled=True, resume="abc")


def test_tools_pin_the_home_and_check_the_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "acct"))
    sched = FakeScheduler()
    tools.schedule_add("w", cwd=str(tmp_path), prompt="go", every="1w", scheduler=sched)
    argv = shlex.split(sched.added[0]["command"])
    assert f"--home={(tmp_path / 'acct').resolve()}" in argv
    assert f"--cwd={tmp_path.resolve()}" in argv
    with pytest.raises(ValueError, match="not a directory"):
        tools.schedule_add(
            "w", cwd=str(tmp_path / "nope"), prompt="go", every="1w", scheduler=sched
        )


def test_against_the_real_whenthen_in_a_scratch_root(tmp_path, monkeypatch):
    whenthen = pytest.importorskip("whenthen")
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
    schedule.add(
        "weekly-review", cwd="/w", prompt="go 'now'", every="1w", scheduler=sched
    )
    (row,) = schedule.schedules(scheduler=sched)
    assert row["name"] == "weekly-review" and row["period_s"] == 7 * 86400
    stored = whenthen.show("schedule-weekly-review", root=root)["job"]
    assert stored["task"]["argv"][-1] == "--prompt=go 'now'"
    assert stored["policy"]["overlap"] == "skip" and stored["policy"]["timeout_s"] == 900
    schedule.remove("schedule-weekly-review", scheduler=sched)
