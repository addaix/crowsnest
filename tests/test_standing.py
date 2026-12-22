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
        self.history: dict[str, list[dict]] = {}
        self.added: list[dict] = []

    def add(self, name, *, command, every, overlap, replace, dry_run, **retry):
        self.added.append(
            {
                "name": name,
                "command": command,
                "every": every,
                "dry_run": dry_run,
                **retry,
            }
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
            "runs": self.history.get(name, [])[:3],  # as whenthen's show: three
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
    assert "--text=scan the queue" in argv
    assert standing.target_of(argv) == "cn-mac"


def test_text_with_quotes_and_newlines_survives_the_command_line():
    sched = FakeScheduler()
    text = "Scan: 'open' PRs; then\nreport \"two\" lines $HOME"
    standing.add("cn-mac", text, every="2h", scheduler=sched)
    argv = sched.jobs["standing-cn-mac"]["task"]["argv"]
    assert argv[-1] == "--text=" + text


def test_an_empty_text_is_refused_before_anything_is_stored():
    sched = FakeScheduler()
    with pytest.raises(ValueError, match="needs the text"):
        standing.add("cn-mac", "  ", every="2h", scheduler=sched)
    assert not sched.added


def test_the_reader_says_when_a_watch_is_overdue_and_lists_it_first():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    standing.add("ol-burn", "b", every="30m", scheduler=sched)
    sched.history["standing-cn-mac"] = [_run("ok", T0 + timedelta(hours=6))]
    sched.history["standing-ol-burn"] = [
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
    for exact in (False, True):  # a prefix never reaches it, --exact or not (#577)
        with pytest.raises(KeyError, match="did you mean"):
            tools.tell("fix", "hi", sender="t", exact=exact, **kw)
    tools.tell("fixer", "hi", sender="t", exact=True, **kw)
    assert sent == ["fixer"]


def test_a_text_that_looks_like_a_flag_reaches_tell_as_text():
    from crowsnest.__main__ import main

    sched = FakeScheduler()
    standing.add("cn-mac", "-x", every="2h", scheduler=sched)
    argv = sched.jobs["standing-cn-mac"]["task"]["argv"]
    sent = {}

    def fake_tell(session, text, **kw):
        sent.update(session=session, text=text, **kw)
        return {
            "to": session,
            "status": "idle",
            "sender": kw["sender"],
            "inbound": "accept",
        }

    import crowsnest.tools as t

    orig, t.tell = t.tell, fake_tell
    try:
        main(argv[1:])
    finally:
        t.tell = orig
    assert sent["session"] == "cn-mac" and sent["text"] == "-x"
    assert sent["exact"] and sent["busy_ok"] and sent["sender"] == standing.SENDER


def test_a_text_too_long_for_one_tick_is_refused_at_add():
    from crowsnest.switchboard import MAX_TEXT

    with pytest.raises(ValueError, match="characters"):
        standing.add(
            "cn-mac", "x" * (MAX_TEXT + 1), every="2h", scheduler=FakeScheduler()
        )


def test_the_home_the_session_was_found_in_is_pinned_into_the_tick(tmp_path, monkeypatch):
    home = demo_home(tmp_path)
    _pids(monkeypatch)
    sched = FakeScheduler()
    tools.standing_add("fixer", "hi", every="2h", home=home, scheduler=sched)
    argv = sched.jobs["standing-fixer"]["task"]["argv"]
    assert f"--home={home.resolve()}" in argv
    assert standing.target_of(argv) == "fixer"


class WithRuns(FakeScheduler):
    """A scheduler that also answers ``runs``, as whenthen does."""

    def runs(self, name, *, limit):
        return self.history.get(name, [])[:limit]


def test_an_old_success_behind_three_refused_ticks_is_still_found():
    at = T0 + timedelta(hours=10)
    history = [_run("failed", at - timedelta(minutes=30 * k)) for k in range(3)]
    history.append(_run("ok", at - timedelta(hours=2)))
    for sched, ok_at in ((FakeScheduler(), None), (WithRuns(), at - timedelta(hours=2))):
        standing.add("cn-mac", "a", every="30m", scheduler=sched)
        sched.history["standing-cn-mac"] = history
        row = standing.watches(scheduler=sched, now=at)[0]
        assert row["overdue"]
        assert row["last_ok_at"] == (ok_at.isoformat() if ok_at else None)
    assert row["overdue_s"] == 75 * 60  # from the real last success, not from creation


def test_a_job_that_cannot_be_shown_is_skipped_not_fatal():
    class Flaky(FakeScheduler):
        def show(self, name):
            if name == "standing-gone":
                raise ValueError("no job named 'standing-gone'")
            return super().show(name)

    sched = Flaky()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    sched.jobs["standing-gone"] = dict(
        sched.jobs["standing-cn-mac"], name="standing-gone"
    )
    assert [r["name"] for r in standing.watches(scheduler=sched, now=T0)] == [
        "standing-cn-mac"
    ]


def test_against_the_real_whenthen_in_a_scratch_root(tmp_path, monkeypatch):
    whenthen = pytest.importorskip("whenthen")
    # whenthen locks a job's state with fcntl (0.0.71, whenthen#123): POSIX only, like
    # the schedulers it drives
    pytest.importorskip("fcntl")
    import shutil

    if shutil.which("crowsnest") is None:  # whenthen pins the program it finds on PATH
        pytest.skip("no crowsnest command on PATH")
    from functools import partial
    from types import SimpleNamespace

    from whenthen import clocks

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
    text = '--help me; it\'s "quoted"\nand $HOME'
    out = standing.add("cn-mac", text, every="2h", home="/h/.claude", scheduler=sched)
    assert out["name"] == "standing-cn-mac"
    stored = whenthen.show("standing-cn-mac", root=root)["job"]["task"]["argv"]
    assert stored[-1] == "--text=" + text and "--home=/h/.claude" in stored
    rows = standing.watches(scheduler=sched)
    assert len(rows) == 1 and rows[0]["period_s"] == 7200 and not rows[0]["overdue"]
    standing.remove("standing-cn-mac", scheduler=sched)
    assert standing.watches(scheduler=sched) == []


def test_a_session_name_starting_with_a_dash_is_refused_at_add():
    """#403: it would be read as an option on every tick, and could not be listed."""
    sched = FakeScheduler()
    with pytest.raises(ValueError, match="cannot start with '-'"):
        standing.add("-foo", "x", every="2h", scheduler=sched)


# --------------------------------------------------------------------------------------
# #373: a slug collision never overwrites another session's watch; a refused tick retries


def test_replace_refuses_another_sessions_watch_with_the_same_slug():
    sched = FakeScheduler()
    standing.add("burn-tw-addaix", "scan", every="2h", scheduler=sched)
    with pytest.raises(ValueError, match="'burn-tw-addaix''s standing watch"):
        standing.add("Burn TW/addaix", "other", every="2h", replace=True, scheduler=sched)
    (job,) = sched.jobs.values()
    assert standing.target_of(job["task"]["argv"]) == "burn-tw-addaix"


def test_replace_of_ones_own_watch_still_works():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="2h", scheduler=sched)
    standing.add("cn-mac", "b", every="30m", replace=True, scheduler=sched)
    (job,) = sched.jobs.values()
    assert job["task"]["argv"][-1] == "--text=b"


def test_a_job_that_is_not_a_watch_is_never_touched():
    sched = FakeScheduler()
    sched.jobs["standing-cn-mac"] = {
        "name": "standing-cn-mac",
        "trigger": {"kind": "every", "seconds": 7200},
        "task": {"kind": "command", "argv": ["rsync", "-a"]},
    }
    with pytest.raises(ValueError, match="not a standing watch"):
        standing.add("cn-mac", "a", every="2h", replace=True, scheduler=sched)


def test_a_tick_is_retried_within_its_period():
    sched = FakeScheduler()
    standing.add("cn-mac", "a", every="30m", scheduler=sched)
    assert sched.added[-1]["retry"] == standing.TICK_RETRIES
    assert sched.added[-1]["retry_after"] == "600s"
    # only a refused tell (exit 2, nothing sent) is retried: never a second send (#547)
    assert sched.added[-1]["retry_on"] == "2"


# --------------------------------------------------------------------------------------
# #373: the roster's mark for an overdue watch


class _ListingScheduler(FakeScheduler):
    """whenthen's ``ls`` carries each job's command; this one counts the ``show`` calls."""

    def __init__(self):
        super().__init__()
        self.shown: list[str] = []

    def ls(self):
        return [
            {"name": n, "command": shlex.join(j["task"]["argv"])}
            for n, j in self.jobs.items()
        ]

    def show(self, name):
        self.shown.append(name)
        return super().show(name)


def test_overdue_by_session_names_each_sessions_late_watches_and_reads_only_watches():
    sched = _ListingScheduler()
    standing.add("cn-mac", "scan", every="2h", scheduler=sched)
    standing.add("cn-tw", "scan", every="2h", scheduler=sched)
    sched.jobs["nightly-backup"] = {
        "name": "nightly-backup",
        "trigger": {"kind": "every", "seconds": 7200},
        "task": {"kind": "command", "argv": ["rsync", "-a", "x", "y"]},
        "created_at": T0.isoformat(),
    }
    sched.history["standing-cn-tw"] = [
        {"status": "ok", "started_at": (T0 + timedelta(hours=5)).isoformat()}
    ]
    late = standing.overdue_by_session(scheduler=sched, now=T0 + timedelta(hours=6))
    assert late == {"cn-mac": ["standing-cn-mac"]}
    assert "nightly-backup" not in sched.shown


def test_overdue_by_session_never_fails_the_roster():
    class Broken:
        def ls(self):
            raise RuntimeError("whenthen store unreadable")

    assert standing.overdue_by_session(scheduler=Broken()) == {}


# --------------------------------------------------------------------------------------
# #373: a compacted session is told its watches


def test_compact_note_names_the_sessions_watches_and_the_reminder():
    sched = _ListingScheduler()
    standing.add("cn-mac", "scan", every="2h", scheduler=sched)
    standing.add("cn-tw", "scan", every="2h", scheduler=sched)
    sched.shown.clear()  # add's own collision check shows the job
    note = standing.compact_note("cn-mac", scheduler=sched, now=T0 + timedelta(hours=6))
    lines = note.splitlines()
    assert lines[0].startswith("Your standing watches")
    assert lines[1].startswith("- standing-cn-mac") and lines[1].endswith("OVERDUE")
    assert "standing-cn-tw" not in note
    assert lines[-1] == standing.COMPACT_REMINDER
    assert "standing-cn-tw" not in sched.shown  # read only this session's watch


def test_compact_note_says_nothing_without_watches_or_whenthen():
    class Broken:
        def ls(self):
            raise RuntimeError("no store")

    assert standing.compact_note("cn-mac", scheduler=_ListingScheduler()) == ""
    assert standing.compact_note("cn-mac", scheduler=Broken()) == ""


def test_replace_refuses_the_same_name_in_another_home():
    # two accounts, one session name: one job name; --replace would overwrite (#547)
    sched = FakeScheduler()
    standing.add("lookout", "a", every="2h", home="/u/.claude", scheduler=sched)
    with pytest.raises(ValueError, match="another home"):
        standing.add(
            "lookout",
            "b",
            every="2h",
            home="/u/.claude-iq",
            replace=True,
            scheduler=sched,
        )
    (job,) = sched.jobs.values()
    assert job["task"]["argv"][-1] == "--text=a"
    standing.add(
        "lookout", "c", every="2h", home="/u/.claude", replace=True, scheduler=sched
    )
    standing.add("lookout", "d", every="2h", replace=True, scheduler=sched)  # unpinned
    (job,) = sched.jobs.values()
    assert job["task"]["argv"][-1] == "--text=d"


def _program(folder, name="crowsnest"):
    folder.mkdir(parents=True)
    import os

    path = folder / (f"{name}.exe" if os.name == "nt" else name)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_a_job_runs_a_program_that_stays(tmp_path, monkeypatch):
    """#373: a watch added from a worktree's environment died with the worktree."""
    import os
    from pathlib import Path

    monkeypatch.setattr(standing, "_temporary_folders", lambda: {str(tmp_path / "tmp")})
    in_tmp = _program(tmp_path / "tmp" / "bin")
    in_tree = _program(tmp_path / "worktrees" / "a" / "bin")
    in_venv = _program(tmp_path / "repo" / ".venv" / "bin")
    (tmp_path / "repo" / ".venv" / "pyvenv.cfg").write_text("", encoding="utf-8")
    steady = _program(tmp_path / "local" / "bin")

    def pick(*programs):
        path = os.pathsep.join(str(p.parent) for p in programs)
        return standing.lasting_program(path=path)

    assert Path(pick(in_tmp, in_tree, in_venv, steady)) == steady
    assert Path(pick(in_tree, in_venv)) == in_tree  # nothing better: said, not refused
    assert standing.lasting_program(path=str(tmp_path)) == "crowsnest"
    for program, why in (
        (in_tmp, "temporary"),
        (in_tree, "worktree"),
        (in_venv, "virtual environment"),
    ):
        (note,) = standing.job_notes(str(program), FakeScheduler())
        assert why in note and str(program) in note
    assert standing.job_notes(str(steady), FakeScheduler()) == []
    monkeypatch.chdir(in_tree.parent.parent)
    assert (
        Path(pick(Path("bin/crowsnest"), steady)) == steady
    )  # relative: still a worktree


@pytest.mark.skipif("os.name == 'nt'", reason="links need a right there")
def test_a_link_lasts_as_long_as_what_it_names(tmp_path, monkeypatch):
    monkeypatch.setattr(standing, "_temporary_folders", lambda: {str(tmp_path / "tmp")})
    links = tmp_path / "local" / "bin"
    links.mkdir(parents=True)
    tool = _program(tmp_path / "tools" / "crowsnest" / "bin")  # as uv installs a tool
    (tool.parent.parent / "pyvenv.cfg").write_text("", encoding="utf-8")
    (links / "crowsnest").symlink_to(tool)
    assert standing.why_it_may_move(str(links / "crowsnest")) == ""
    (links / "other").symlink_to(_program(tmp_path / "worktrees" / "a" / "bin"))
    assert standing.why_it_may_move(str(links / "other")) == "a git worktree"


def test_a_job_that_runs_another_crowsnest_than_this_one_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(standing, "_temporary_folders", lambda: {str(tmp_path / "tmp")})
    old, mine = _program(tmp_path / "old"), _program(tmp_path / "mine")
    (note,) = standing.job_notes(str(old), FakeScheduler(), running=str(mine))
    assert str(old) in note and f"running ({mine})" in note
    assert standing.job_notes(str(mine), FakeScheduler(), running=str(mine)) == []
    monkeypatch.setattr(standing.sys, "argv", [str(mine), "standing"])
    assert standing.running_program() == str(mine)
    monkeypatch.setattr(standing.sys, "argv", ["pytest"])
    assert standing.running_program() == ""


def test_the_real_whenthen_says_when_nobody_would_hear(tmp_path, monkeypatch):
    whenthen = pytest.importorskip("whenthen")
    if not hasattr(whenthen.tools, "on_failure"):
        pytest.skip("this whenthen cannot report failures")
    monkeypatch.setenv("WHENTHEN_DATA_DIR", str(tmp_path))
    (note,) = standing.job_notes("crowsnest", whenthen)
    assert "on-failure" in note


def test_adding_a_watch_says_when_nobody_would_hear_of_its_failures():
    class Telling(FakeScheduler):
        told = False

        def on_failure(self):
            return {"set": self.told}

    sched = Telling()
    out = standing.add("cn", "scan", every="2h", scheduler=sched)
    assert ["on-failure" in w for w in out["warnings"]] == [True]
    sched.told = True
    out = standing.add("cn", "scan", every="2h", replace=True, scheduler=sched)
    assert out["warnings"] == []
