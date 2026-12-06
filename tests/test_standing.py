"""Standing watches (#245): whenthen keeps the schedule, crowsnest reads and delivers."""

from __future__ import annotations

import shlex
from datetime import datetime, timedelta, timezone

import pytest
from fixtures import alive, demo_home

from crowsnest import standing, tools

T0 = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)


class FakeScheduler:
    """whenthen's add/ls/show/rm over a dict, enough for the reader and the writer."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.runs: dict[str, list[dict]] = {}
        self.added: list[dict] = []

    def add(self, name, *, command, every, overlap, replace, dry_run):
        self.added.append(
            {"name": name, "command": command, "every": every, "dry_run": dry_run}
        )
        if name in self.jobs and not replace:
            raise ValueError(f"a job named {name!r} exists")
        seconds = {"2h": 7200, "30m": 1800}[every]
        job = {
            "name": name,
            "trigger": {"kind": "every", "seconds": seconds},
            "task": {"kind": "command", "argv": shlex.split(command)},
            "paused": False,
            "created_at": T0.isoformat(),
        }
        if not dry_run:
            self.jobs[name] = job
        return {"registered": not dry_run, "echo": f"{name}: every {every}", "job": job}

    def ls(self):
        return [{"name": n} for n in self.jobs]

    def show(self, name):
        if name not in self.jobs:
            raise ValueError(f"no job named {name!r}")
        return {
            "name": name,
            "state": "paused" if self.jobs[name].get("paused") else "active",
            "when": "every 2h",
            "next": "soon",
            "job": self.jobs[name],
            "runs": self.runs.get(name, []),
        }

    def rm(self, name):
        del self.jobs[name]
        return {"removed": name, "kept_at": f"/trash/{name}"}


def _run(status, at):
    return {"status": status, "started_at": at.isoformat()}


def test_a_watch_is_a_whenthen_job_that_tells_the_session_exactly():
    sched = FakeScheduler()
    out = standing.add("cn-mac", "scan the queue", every="2h", scheduler=sched)
    assert out["name"] == "standing-cn-mac" and out["session"] == "cn-mac"
    argv = shlex.split(sched.added[0]["command"])
    assert argv[:3] == ["crowsnest", "tell", "cn-mac"]
    assert "--exact" in argv and "--busy-ok" in argv
    assert argv[argv.index("--text") + 1] == "scan the queue"
    assert standing.target_of(argv) == "cn-mac"


def test_text_with_quotes_and_newlines_survives_the_command_line():
    sched = FakeScheduler()
    text = "Scan: 'open' PRs; then\nreport \"two\" lines $HOME"
    standing.add("cn-mac", text, every="2h", scheduler=sched)
    argv = sched.jobs["standing-cn-mac"]["task"]["argv"]
    assert argv[argv.index("--text") + 1] == text


def test_an_empty_text_is_refused_before_anything_is_stored():
    sched = FakeScheduler()
    with pytest.raises(ValueError, match="needs the text"):
        standing.add("cn-mac", "  ", every="2h", scheduler=sched)
    assert not sched.added


def test_the_reader_says_when_a_watch_is_overdue_and_lists_it_first():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    standing.add("ol-burn", "b", every="30m", scheduler=sched)
    sched.runs["standing-cn-mac"] = [_run("ok", T0 + timedelta(hours=6))]
    sched.runs["standing-ol-burn"] = [
        _run("failed", T0 + timedelta(hours=6, minutes=30)),
        _run("ok", T0 + timedelta(hours=5)),
    ]
    rows = standing.watches(scheduler=sched, now=T0 + timedelta(hours=7))
    assert [r["session"] for r in rows] == ["ol-burn", "cn-mac"]
    late, fine = rows
    # 30m period, 15m grace -> 10m slack floor is lower, so 15m: due by 5:45, 1h15m late.
    assert late["overdue"] and late["overdue_s"] == 75 * 60
    assert late["last_status"] == "failed" and late["last_ok_at"].startswith(
        "2026-12-06T17"
    )
    assert not fine["overdue"] and fine["overdue_s"] == 0


def test_a_watch_that_never_ran_is_measured_from_when_it_was_made():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    assert not standing.watches(scheduler=sched, now=T0 + timedelta(hours=3))[0][
        "overdue"
    ]
    row = standing.watches(scheduler=sched, now=T0 + timedelta(hours=3, minutes=1))[0]
    assert row["overdue"] and row["last_status"] is None


def test_a_paused_watch_is_never_overdue():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    sched.jobs["standing-cn-mac"]["paused"] = True
    assert not standing.watches(scheduler=sched, now=T0 + timedelta(days=3))[0]["overdue"]


def test_other_jobs_are_not_watches_but_a_hand_made_tell_job_is():
    sched = FakeScheduler()
    sched.jobs["nightly"] = {
        "name": "nightly",
        "trigger": {"kind": "every", "seconds": 86400},
        "task": {"kind": "command", "argv": ["/usr/bin/rsync", "-a", "x", "y"]},
        "created_at": T0.isoformat(),
    }
    sched.jobs["by-hand"] = {
        "name": "by-hand",
        "trigger": {"kind": "cron", "expr": "0 * * * *"},
        "task": {"kind": "command", "argv": ["/opt/bin/crowsnest", "tell", "lookout"]},
        "created_at": T0.isoformat(),
    }
    sched.jobs["agent"] = {
        "name": "agent",
        "trigger": {"kind": "every", "seconds": 60},
        "task": {"kind": "agent", "prompt": "crowsnest tell x"},
    }
    rows = standing.watches(scheduler=sched, now=T0 + timedelta(days=3))
    assert [(r["name"], r["session"], r["overdue"]) for r in rows] == [
        ("by-hand", "lookout", False)  # no fixed period: never called overdue
    ]
    with pytest.raises(ValueError, match="not a standing watch"):
        standing.remove("nightly", scheduler=sched)
    assert "nightly" in sched.jobs


def test_the_session_filter_and_remove():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    standing.add("cn-mac", "b", every="2h", label="queue", scheduler=sched)
    standing.add("ol-burn", "c", every="2h", scheduler=sched)
    mine = standing.watches(session="cn-mac", scheduler=sched, now=T0)
    assert {r["name"] for r in mine} == {"standing-cn-mac", "standing-cn-mac-queue"}
    standing.remove("standing-cn-mac-queue", scheduler=sched)
    assert set(sched.jobs) == {"standing-cn-mac", "standing-ol-burn"}


def test_job_names_are_whenthen_keys():
    assert standing.job_name("A Very/Odd name!") == "standing-a-very-odd-name"
    assert len(standing.job_name("x" * 200)) <= 80
    with pytest.raises(ValueError):
        standing.job_name("///")


def test_without_whenthen_the_error_says_how_to_get_it(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_whenthen(name, *args, **kwargs):
        if name == "whenthen":
            raise ImportError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_whenthen)
    with pytest.raises(ValueError, match=r"crowsnest\[schedule\]"):
        standing.dflt_scheduler()


def _pids(monkeypatch):
    """Make tools read the registry with every fixture pid alive (they are fake)."""
    from functools import partial

    from crowsnest.registry import live_sessions

    monkeypatch.setattr(tools, "live_sessions", partial(live_sessions, is_alive=alive))


def test_tools_resolve_the_session_whole_before_scheduling(tmp_path, monkeypatch):
    home = demo_home(tmp_path)
    _pids(monkeypatch)
    sched = FakeScheduler()
    out = tools.standing_add("fixer", "hi", every="2h", home=home, scheduler=sched)
    assert out["name"] == "standing-fixer"
    with pytest.raises(KeyError):
        tools.standing_add("fix", "hi", every="2h", home=home, scheduler=sched)
    assert list(sched.jobs) == ["standing-fixer"]


def test_tell_exact_refuses_a_name_prefix(tmp_path, monkeypatch):
    home = demo_home(tmp_path)
    _pids(monkeypatch)
    sent = []

    def deliver(session, text):
        sent.append(session.label)

    kw = {"home": home, "deliver": deliver, "events_path": tmp_path / "e.jsonl"}
    tools.tell("fix", "hi", sender="t", **kw)  # a unique prefix still reaches it
    with pytest.raises(KeyError):
        tools.tell("fix", "hi", sender="t", exact=True, **kw)
    tools.tell("fixer", "hi", sender="t", exact=True, **kw)
    assert sent == ["fixer", "fixer"]
