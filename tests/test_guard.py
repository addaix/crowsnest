"""The guard (#171): the spawn gate, the reaper's checks, OOM tiers, and revive.

The reaper is the one place crowsnest ends a session, so most of this file is about the
expensive error -- closing live or unlanded work -- and each way of making it has a test
that fails if the check guarding it is removed. Everything is synthetic: registry records
in ``tmp_path``, git repositories built here with a bare repository as their remote, and
a fake ``/proc`` tree.
"""

import json
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fixtures import registry_record, write_registry

from crowsnest import guard
from crowsnest.config import GuardSettings, guard_settings
from crowsnest.guard import ReapContext, SpawnRefused
from crowsnest.registry import LiveSession
from crowsnest.spawn import claude_argv, spawn

spawn_module = sys.modules["crowsnest.spawn"]
tools = sys.modules["crowsnest.tools"]

GB = 1024**3
NOW = 2_000_000_000.0


def _session(
    pid=101,
    *,
    name="worker",
    status="idle",
    cwd="/nowhere",
    transcript="/nowhere/t.jsonl",
    status_since=NOW - 48 * 3600,
    session_id=None,
):
    return LiveSession(
        pid=pid,
        session_id=session_id or f"sid-{pid}",
        name=name,
        cwd=cwd,
        kind="interactive",
        status=status,
        waiting_for="",
        status_since=status_since,
        started_at=status_since - 3600,
        remote_control=True,
        version="2",
        transcript=transcript,
    )


def _meminfo(tmp_path, *, total_gb, available_gb):
    path = tmp_path / "meminfo"
    path.write_text(
        f"MemTotal: {int(total_gb * 1024 * 1024)} kB\n"
        f"MemAvailable: {int(available_gb * 1024 * 1024)} kB\n"
    )
    return guard.meminfo(path)


# --------------------------------------------------------------------------------------
# Settings


@pytest.mark.parametrize("value", [0, 700])
def test_config_refuses_tiers_that_tw_platforms_script_owns(tmp_path, value):
    config = tmp_path / "config.toml"
    config.write_text(f"[guard.oom]\nidle = {value}\n")
    with pytest.raises(ValueError, match="may not be"):
        guard_settings(path=config)


def test_config_reads_sizes_and_refuses_unknown_keys(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text(
        '[guard]\nprotect = ["cn-tw"]\nmin_available = "1G"\nreserve = 512\n'
    )
    got = guard_settings(path=config)
    assert (got.protect, got.min_available_mb, got.reserve_mb) == (
        frozenset({"cn-tw"}),
        1024,
        512,
    )
    config.write_text("[guard]\nmax_session = 4\n")
    with pytest.raises(ValueError, match="has no max_session"):
        guard_settings(path=config)


def test_reap_defaults_to_report_only():
    assert GuardSettings().reap == "report"


# --------------------------------------------------------------------------------------
# The gate


def _homes(tmp_path, statuses):
    home = tmp_path / "home"
    for i, status in enumerate(statuses):
        # Distinct status times, w0 the oldest: equal ones left "idle longest" to the
        # order the registry happened to list them in, and CI listed them either way.
        record = registry_record(
            200 + i, f"s{i}", name=f"w{i}", status=status, status_at_ms=1_000_000 + i
        )
        write_registry(home, record)
    return home


def test_session_cap_is_derived_from_memory_on_tw():
    # 7.6 GB, 2 GB reserved, 1.5 GB floor, 330 MB a session.
    assert guard.session_cap(GuardSettings(), {"MemTotal": 7_751 * 1024 * 1024}) == 12
    assert guard.session_cap(GuardSettings(max_sessions=4), {}) == 4
    assert guard.session_cap(GuardSettings(), {}) is None


def test_gate_refuses_at_the_cap_and_names_the_longest_idle(tmp_path):
    home = _homes(tmp_path, ["idle", "busy", "idle"])
    with pytest.raises(
        SpawnRefused, match="3 sessions are running and the cap is 3"
    ) as e:
        guard.gate(
            "new",
            home=home,
            settings=GuardSettings(max_sessions=3),
            mem={},
            is_alive=lambda pid: True,
        )
    assert "idle longest: w0" in str(e.value)


def test_gate_refuses_below_the_memory_floor(tmp_path):
    home = _homes(tmp_path, ["idle"])
    mem = _meminfo(tmp_path, total_gb=32, available_gb=1.7)
    with pytest.raises(SpawnRefused, match="floor"):
        guard.gate(
            "new", home=home, settings=GuardSettings(), mem=mem, is_alive=lambda p: True
        )
    roomy = _meminfo(tmp_path, total_gb=32, available_gb=8)
    assert guard.gate(
        "new", home=home, settings=GuardSettings(), mem=roomy, is_alive=lambda p: True
    )["gated"]


def test_memory_now_reads_a_mac_from_the_pressure_reading(tmp_path):
    none = tmp_path / "no-meminfo"
    got = guard.memory_now(
        path=none, read=lambda: {"total": 32 * 1024**3, "available_percent": 5.0}
    )
    assert got["MemTotal"] == 32 * 1024**3
    assert got["MemAvailable"] == int(32 * 1024**3 * 0.05)
    for bad in (
        {"error": "x"},
        {"total": None, "available_percent": 5.0},
        {"total": 10, "available_percent": float("nan")},
        {"total": 10, "available_percent": 140.0},
        {"total": True, "available_percent": 5.0},
        {"total": 0.5, "available_percent": 5.0},  # a unit slip, not a machine
    ):
        assert guard.memory_now(path=none, read=lambda bad=bad: bad) == {}


def test_memory_now_prefers_proc_meminfo(tmp_path):
    mem = _meminfo(tmp_path, total_gb=8, available_gb=4)
    got = guard.memory_now(path=tmp_path / "meminfo", read=lambda: 1 / 0)
    assert got["MemTotal"] == mem["MemTotal"]


def test_gate_on_a_mac_refuses_from_the_pressure_reading(tmp_path, monkeypatch):
    home = _homes(tmp_path, ["idle"])
    real = guard.memory_now.func  # the conftest stub wraps it
    for percent, refused in ((4.0, True), (60.0, False)):
        monkeypatch.setattr(
            guard,
            "memory_now",
            lambda p=percent: real(
                path=tmp_path / "absent",
                read=lambda: {"total": 32 * 1024**3, "available_percent": p},
            ),
        )
        args = dict(home=home, settings=GuardSettings(), is_alive=lambda p: True)
        if refused:
            with pytest.raises(SpawnRefused, match="floor"):
                guard.gate("new", **args)
        else:
            assert guard.gate("new", **args)["gated"]


def test_gate_never_refuses_a_protected_name(tmp_path):
    home = _homes(tmp_path, ["idle"] * 5)
    mem = _meminfo(tmp_path, total_gb=4, available_gb=0.2)
    got = guard.gate(
        "cn-tw",
        home=home,
        settings=GuardSettings(protect=frozenset({"cn-tw"}), max_sessions=1),
        mem=mem,
        is_alive=lambda p: True,
    )
    assert got["gated"] is False


def test_gate_without_meminfo_or_a_cap_lets_everything_through(tmp_path):
    home = _homes(tmp_path, ["idle"] * 50)
    assert guard.gate(
        "new", home=home, settings=GuardSettings(), mem={}, is_alive=lambda p: True
    )


def test_spawn_is_gated_before_anything_starts(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(
        spawn_module,
        "default_spawner",
        lambda: (lambda *a, **k: started.append(a), "fake"),
    )
    config = tmp_path / "config.toml"
    config.write_text("[guard]\nmax_sessions = 1\n")
    home = _homes(tmp_path, ["idle"])
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    with pytest.raises(SpawnRefused):
        spawn("new", cwd=str(tmp_path), home=home, config=config, wait=0)
    assert started == []


def test_a_callers_own_spawner_is_not_gated(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text("[guard]\nmax_sessions = 1\n")
    home = _homes(tmp_path, ["idle"])
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    started = []
    spawn(
        "new",
        cwd=str(tmp_path),
        home=home,
        config=config,
        wait=0,
        spawner=lambda argv, **k: started.append(argv),
    )
    assert started


def test_resume_goes_on_the_command_line():
    argv = claude_argv("cn-tw", resume="abc", prompt="go on", remote_control=True)
    assert argv[:4] == ["claude", "--remote-control", "--resume", "abc"]
    assert argv[-1] == "go on"


# --------------------------------------------------------------------------------------
# Unlanded work


@pytest.fixture
def git_env(monkeypatch):
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path, git_env):
    """A clone whose ``main`` is pushed: nothing unlanded."""
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    work = tmp_path / "work"
    _git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    (work / "a.txt").write_text("a\n")
    _git("add", "a.txt", cwd=work)
    _git("commit", "-qm", "a", cwd=work)
    _git("remote", "add", "origin", str(remote), cwd=work)
    _git("push", "-q", "-u", "origin", "main", cwd=work)
    return work


def test_a_clean_pushed_checkout_has_nothing_unlanded(repo):
    assert guard.unlanded([str(repo)], since=0.0) == []


def test_uncommitted_and_untracked_changes_are_unlanded(repo):
    (repo / "a.txt").write_text("changed\n")
    assert "uncommitted" in guard.unlanded([str(repo)], since=0.0)[0]
    _git("checkout", "a.txt", cwd=repo)
    (repo / "new.txt").write_text("x")
    assert "uncommitted" in guard.unlanded([str(repo)], since=0.0)[0]


def test_ignored_files_are_not_work(repo):
    (repo / ".gitignore").write_text("build/\n")
    _git("add", ".gitignore", cwd=repo)
    _git("commit", "-qm", "ignore", cwd=repo)
    _git("push", "-q", cwd=repo)
    (repo / "build").mkdir()
    (repo / "build" / "x").write_text("x")
    assert guard.unlanded([str(repo)], since=0.0) == []


def test_a_local_only_branch_made_during_the_session_is_unlanded(repo):
    _git("checkout", "-qb", "feature", cwd=repo)
    (repo / "b.txt").write_text("b")
    _git("add", "b.txt", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    found = guard.unlanded([str(repo)], since=time.time() - 60)
    assert any("branch feature" in r for r in found)


def test_a_local_only_branch_older_than_the_session_is_not_its_work(repo, monkeypatch):
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2001-01-01T00:00:00Z")
    _git("checkout", "-qb", "old", cwd=repo)
    (repo / "b.txt").write_text("b")
    _git("add", "b.txt", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    log = repo / ".git" / "logs" / "refs" / "heads" / "old"
    os.utime(log, (978_307_200, 978_307_200))
    assert guard.unlanded([str(repo)], since=time.time() - 60) == []


def test_commits_on_main_not_pushed_are_unlanded(repo):
    (repo / "c.txt").write_text("c")
    _git("add", "c.txt", cwd=repo)
    _git("commit", "-qm", "c", cwd=repo)
    assert any("not merged" in r for r in guard.unlanded([str(repo)], since=0.0))


def test_a_detached_worktree_with_its_own_commit_is_unlanded(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "d.txt").write_text("d")
    _git("add", "d.txt", cwd=wt)
    _git("commit", "-qm", "d", cwd=wt)
    # Only the worktree was touched; its commit is still found. (git prints the path with
    # forward slashes on Windows, so the reason is matched, not the path.)
    assert any("HEAD is not merged" in r for r in guard.unlanded([str(wt)], since=0.0))


def test_a_stash_made_during_the_session_is_unlanded(repo):
    (repo / "a.txt").write_text("stash me\n")
    _git("stash", "-q", cwd=repo)
    assert any("stash" in r for r in guard.unlanded([str(repo)], since=time.time() - 60))


def test_an_operation_in_progress_is_unlanded(repo):
    (repo / ".git" / "MERGE_HEAD").write_text("0" * 40)
    assert any("in progress" in r for r in guard.unlanded([str(repo)], since=0.0))


def test_a_repository_with_no_remote_has_nothing_landed(tmp_path, git_env):
    lone = tmp_path / "lone"
    _git("init", "-q", "-b", "main", str(lone), cwd=tmp_path)
    (lone / "a").write_text("a")
    _git("add", "a", cwd=lone)
    _git("commit", "-qm", "a", cwd=lone)
    assert guard.unlanded([str(lone)], since=0.0)


# --------------------------------------------------------------------------------------
# The reaper's plan


def _transcript(tmp_path, records, *, asked=True):
    """A transcript of ``records``, opened by a prompt unless ``asked=False``: the ledger
    check keeps a session whose last prompt it cannot see."""
    from fixtures import user

    path = tmp_path / "home" / "projects" / "p" / "sid.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    opening = [user("go", at="2026-01-01T00:00:00Z")] if asked else []
    path.write_text("".join(json.dumps(r) + "\n" for r in opening + list(records)))
    old = NOW - 48 * 3600
    os.utime(path, (old, old))
    return path


def _after_done(tmp_path, *after):
    """``check_ledger_done`` for a session that wrote done at 15:30, then got ``after``."""
    from fixtures import assistant, user

    t = _transcript(
        tmp_path,
        [
            user("ship it", at="2026-10-24T15:00:00Z", origin={"kind": "human"}),
            assistant("shipped", at="2026-10-24T15:20:00Z"),
            *after,
        ],
    )
    s = _session(transcript=str(t))
    return guard.check_ledger_done(
        s, _ctx(verdicts=_done(s, said_at="2026-10-24T15:30:00Z"))
    )


def test_what_another_session_sends_after_done_leaves_the_done_standing(tmp_path):
    """#643: Claude Code records a delivered message (``crowsnest tell``), a background
    job's notice and a queued notice as input that is not a prompt, so none re-opens
    a finished session. Pinned on the shapes Claude Code 2.1 writes."""
    from fixtures import assistant, user

    peer = (
        "Another Claude session sent a message:\n"
        '<cross-session-message from-name="mgr via crowsnest">\n'
        'From "mgr", through crowsnest\'s switchboard:\n> deployed to prod\n'
        "</cross-session-message>"
    )
    notice = (
        "<task-notification>\n<task-id>b1</task-id>\n<status>completed</status>\n"
        "</task-notification>"
    )
    after = "2026-10-24T16:00:00Z", "2026-10-24T16:01:00Z"
    cases = {
        "a message from another session": user(
            peer, at=after[0], isMeta=True, origin={"kind": "peer"}
        ),
        "a background job's notice": user(
            notice, at=after[0], origin={"kind": "task-notification"}
        ),
        "a message queued while it worked": {
            "type": "attachment",
            "sessionId": "s1",
            "timestamp": after[0],
            "attachment": {"type": "queued_command", "prompt": peer},
        },
        "a message as string content": {
            **user("", at=after[0], isMeta=True, origin={"kind": "peer"}),
            "message": {"role": "user", "content": peer},
        },
    }
    for k, (name, record) in enumerate(cases.items()):
        got = _after_done(tmp_path / str(k), record, assistant("Noted.", at=after[1]))
        assert got is None, name


def test_a_prompt_typed_after_done_reopens_it_whoever_typed_it(tmp_path):
    """A prompt typed into the session (by its person, or relayed into its pane by
    another program) cannot be told from its person's, so it re-opens the session."""
    from fixtures import assistant, user

    got = _after_done(
        tmp_path,
        user("deployed to prod", at="2026-10-24T16:00:00Z", origin={"kind": "human"}),
        assistant("Noted.", at="2026-10-24T16:01:00Z"),
    )
    assert got and "older than its last prompt" in got


def _ctx(**kw):
    kw.setdefault("settings", GuardSettings())
    kw.setdefault("now", NOW)
    kw.setdefault("touched_cache", None)
    return ReapContext(**kw)


def _done(*sessions, said_at="2099-01-01T00:00:00Z", source=""):
    return {
        s.session_id: {"group": "safe_to_close", "said_at": said_at, "source": source}
        for s in sessions
    }


def test_a_finished_session_in_a_clean_checkout_would_close(repo, tmp_path):
    t = _transcript(tmp_path, [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}])
    s = _session(cwd=str(repo), transcript=str(t))
    rows = guard.plan(
        sessions=[s], ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    )
    assert rows[0]["close"], rows[0]["keep_because"]


@pytest.mark.parametrize("status", ["busy", "shell", "waiting", "unknown"])
def test_the_reaper_never_closes_a_session_that_is_not_resting(repo, tmp_path, status):
    t = _transcript(tmp_path, [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}])
    s = _session(cwd=str(repo), transcript=str(t), status=status)
    closed = []
    got = guard.reap(
        apply=True,
        sessions=[s],
        settings=GuardSettings(),
        ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c"),
        closer=lambda s: closed.append(s) or "closed",
        log_path=tmp_path / "log.jsonl",
    )
    assert closed == [] and got["would_close"] == []


def test_unlanded_work_in_a_repo_reached_only_by_an_edit_keeps_the_session(
    repo, tmp_path, git_env
):
    other = tmp_path / "other"
    _git("init", "-q", "-b", "main", str(other), cwd=tmp_path)
    (other / "x.py").write_text("x")  # untracked, in a repo with no remote
    t = _transcript(
        tmp_path,
        [
            {"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)},
            {
                "message": {
                    "content": [
                        {"type": "tool_use", "input": {"file_path": str(other / "x.py")}}
                    ]
                }
            },
        ],
    )
    s = _session(cwd=str(repo), transcript=str(t))
    rows = guard.plan(
        sessions=[s], ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    )
    assert not rows[0]["close"]
    assert "unlanded" in rows[0]["keep_because"][0]


def test_a_drop_zone_checkout_keeps_no_session_once_the_config_names_it(
    repo, tmp_path, git_env
):
    """#321: a deploy target is a checkout every deploy rewrites; its dirt is nobody's work."""
    zone = tmp_path / "deploys" / "site"
    _git("init", "-q", "-b", "main", str(zone), cwd=tmp_path)
    (zone / "index.html").write_text("x")
    t = _transcript(
        tmp_path,
        [
            {"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)},
            {
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "input": {"file_path": str(zone / "index.html")},
                        }
                    ]
                }
            },
        ],
    )
    s = _session(cwd=str(repo), transcript=str(t))

    def plan(settings):
        return guard.plan(
            sessions=[s],
            ctx=_ctx(settings=settings, verdicts=_done(s), touched_cache=tmp_path / "c"),
        )[0]

    assert not plan(GuardSettings())["close"]  # named nowhere: it keeps the session
    named = plan(GuardSettings(drop_zones=(str(zone.parent),)))
    assert named["close"], named["keep_because"]


def test_config_reads_drop_zones_and_refuses_a_non_list(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[guard]\ndrop_zones = ["~/deploys/site", " "]\n')
    assert guard_settings(path=config).drop_zones == ("~/deploys/site",)
    config.write_text('[guard]\ndrop_zones = "~/x"\n')
    with pytest.raises(ValueError, match="drop_zones must be a list"):
        guard_settings(path=config)


def _wrote(path, tool="Write"):
    return {
        "message": {
            "content": [
                {"type": "tool_use", "name": tool, "input": {"file_path": str(path)}}
            ]
        }
    }


def test_a_dirty_add_dir_keeps_the_session_even_when_its_cwd_is_clean(
    repo, tmp_path, git_env
):
    """The dirt in the ``--add-dir`` is this session's own write (#198: only its own counts)."""
    extra = tmp_path / "extra"
    _git("init", "-q", "-b", "main", str(extra), cwd=tmp_path)
    (extra / "x").write_text("x")
    t = _transcript(
        tmp_path,
        [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}, _wrote(extra / "x")],
    )
    s = _session(cwd=str(repo), transcript=str(t))
    ctx = _ctx(
        verdicts=_done(s),
        touched_cache=tmp_path / "c",
        argv_of=lambda pid: ["claude", "--add-dir", str(extra), "-n", "w"],
    )
    assert not guard.plan(sessions=[s], ctx=ctx)[0]["close"]


def test_a_session_that_touched_no_checkout_is_kept(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    t = _transcript(tmp_path, [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(plain)}])
    s = _session(cwd=str(plain), transcript=str(t))
    rows = guard.plan(
        sessions=[s], ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    )
    assert "no git checkout" in rows[0]["keep_because"][0]


def test_an_unreadable_transcript_keeps_the_session(repo, tmp_path):
    s = _session(cwd=str(repo), transcript=str(tmp_path / "missing.jsonl"))
    rows = guard.plan(
        sessions=[s], ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    )
    assert not rows[0]["close"]


def test_a_check_that_raises_keeps_the_session():
    def broken(session, ctx):
        raise RuntimeError("boom")

    s = _session()
    rows = guard.plan(sessions=[s], ctx=_ctx(), checks=(broken,))
    assert rows[0]["keep_because"] == ["broken could not tell: boom"]


def test_sessions_are_checked_concurrently_in_order_with_progress():
    """#228: slow per-session checks overlap; the rows keep the sessions' order."""
    import threading
    import time as _time

    live = {"now": 0, "peak": 0}
    lock = threading.Lock()

    def slow(session, ctx):
        with lock:
            live["now"] += 1
            live["peak"] = max(live["peak"], live["now"])
        _time.sleep(0.05)
        with lock:
            live["now"] -= 1
        return f"kept {session.pid}" if session.pid % 2 else None

    sessions = [_session(pid) for pid in range(1, 9)]
    seen = []
    rows = guard.plan(
        sessions=sessions,
        ctx=_ctx(),
        checks=(slow,),
        workers=4,
        progress=lambda done, total: seen.append((done, total)),
    )
    assert [r["session"]["pid"] for r in rows] == list(range(1, 9))
    assert [r["close"] for r in rows] == [bool(pid % 2 == 0) for pid in range(1, 9)]
    assert live["peak"] > 1
    assert seen[-1] == (8, 8) and len(seen) == 8
    serial = guard.plan(sessions=sessions, ctx=_ctx(), checks=(slow,), workers=1)
    assert [r["close"] for r in serial] == [r["close"] for r in rows]


def test_a_session_whose_checks_outlast_the_timeout_is_kept_not_closed():
    import time as _time

    def stuck(session, ctx):
        if session.pid == 2:
            _time.sleep(0.6)
        return None

    sessions = [_session(1), _session(2), _session(3)]
    rows = guard.plan(
        sessions=sessions, ctx=_ctx(), checks=(stuck,), workers=3, timeout=0.2
    )
    assert [r["close"] for r in rows] == [True, False, True]
    assert rows[1]["keep_because"][0].startswith(guard.TIMED_OUT)


def test_a_session_that_ran_out_of_time_is_checked_once_more_when_asked():
    """A long session run beside others on a loaded machine timed out at every run."""
    import time as _time

    tries: dict[int, int] = {}

    def slow_at_first(session, ctx):
        tries[session.pid] = tries.get(session.pid, 0) + 1
        if session.pid == 2 and tries[2] == 1:
            _time.sleep(1.5)
        if session.pid == 3:
            _time.sleep(1.5)
        return "it is busy" if session.pid == 4 else None

    def rows(**kw):
        tries.clear()
        sessions = [_session(pid) for pid in (1, 2, 3, 4)]
        return guard.plan(
            sessions=sessions, ctx=_ctx(), checks=(slow_at_first,), timeout=0.4, **kw
        )

    assert [r["close"] for r in rows()] == [True, False, False, False]
    assert tries == {1: 1, 2: 1, 3: 1, 4: 1}
    again = rows(again_timeout=0.4)
    assert [r["close"] for r in again] == [True, True, False, False]
    assert again[2]["keep_because"][0].startswith(guard.TIMED_OUT)  # late twice: kept
    assert again[3]["keep_because"] == ["it is busy"]
    assert tries == {1: 1, 2: 2, 3: 2, 4: 1}  # only the late ones, and only once more


def test_a_second_try_asks_git_again_for_what_ran_out_of_time():
    from crowsnest import ownwork

    memo = {"slow": ownwork._TimedOut(20.0, "git status"), "known": "clean"}
    ownwork.forget_timeouts(memo)
    assert memo == {"known": "clean"}


@pytest.mark.parametrize(
    "why, patient", [("nightly", True), ("", True), ("memory", False)]
)
def test_a_reap_for_memory_does_not_wait_for_a_second_try(monkeypatch, why, patient):
    asked = {}
    monkeypatch.setattr(guard, "reap", lambda **kw: asked.update(kw) or {"plan": []})
    tools.reap(why=why)
    assert bool(asked["again_timeout"]) is patient


def test_a_timed_out_session_says_where_its_checks_were():
    """#558: "checks timed out" named nothing, so the slow checkout could not be found."""
    import threading

    release = threading.Event()

    def stuck(session, ctx):
        guard.at_stage("git status in /repos/slow")
        release.wait(10)

    try:  # a timeout long enough for the stage to be set first, even on a loaded box
        rows = guard.plan(
            sessions=[_session(1)], ctx=_ctx(), checks=(stuck,), workers=1, timeout=1.5
        )
    finally:
        release.set()
    why = rows[0]["keep_because"][0]
    assert why.startswith(guard.TIMED_OUT) and "at git status in /repos/slow" in why


@pytest.mark.parametrize("workers,timeout", [(1, None), (2, 30.0)])
def test_a_check_with_no_name_of_its_own_still_answers(workers, timeout):
    """A ``functools.partial`` check (the ``checks=`` seam) has no ``__name__``."""
    import functools

    def keeps(session, ctx, *, why):
        return why

    check = functools.partial(keeps, why="kept by a partial")
    rows = guard.plan(
        sessions=[_session(1)], ctx=_ctx(), checks=(check, check), workers=workers,
        timeout=timeout,
    )  # fmt: skip
    assert rows[0]["keep_because"] == ["kept by a partial"]
    assert guard._check_name(check) == "partial"


def test_a_stage_outside_a_plan_is_noted_nowhere():
    import contextvars

    cell = ["kept"]
    contextvars.copy_context().run(lambda: (guard._STAGE.set(cell), guard.at_stage("x")))
    assert cell == ["x"]  # a cell set in a context is written there ...
    guard.at_stage("anything")  # ... and here, where none is set, nothing is
    assert cell == ["x"] and guard._STAGE.get() is None


def test_the_unlanded_check_names_each_step(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(guard, "at_stage", seen.append)
    monkeypatch.setattr(guard, "_checkouts", lambda d, **_: {"/repos/a": ["/repos/a"]})
    monkeypatch.setattr(guard, "_touched_dirs", lambda t, cache_dir=None: [])
    monkeypatch.setattr(guard, "_transcripts", lambda t: [])
    monkeypatch.setattr(guard, "_first_stamp", lambda t: None)
    from crowsnest import ownwork

    def own_unlanded(work, checkouts, *, git, prs, is_landed, step, **kw):
        step("checking its work in /repos/a")
        git(["status"], cwd="/repos/a")
        is_landed(Path("/repos/a"), "abc")
        prs("o/a", "feat")
        return []

    monkeypatch.setattr(guard, "_git", lambda args, *, cwd: seen.append("ran git") or "")

    monkeypatch.setattr(ownwork, "own_unlanded", own_unlanded)
    guard.check_nothing_unlanded(_session(1), _ctx(is_landed=lambda repo, rev: True))
    assert seen[0] == "reading which folders its transcript touched"
    assert any(s.startswith("reading its transcript") for s in seen)
    at = seen.index("git status in /repos/a")
    # the step after git is named too: #578's slow part came after the git call
    assert seen[at + 1 : at + 3] == ["ran git", "matching its commands against /repos/a"]
    assert seen[at - 1] == "checking its work in /repos/a"
    # a landed check, the seam's or the default, is a stage between two others
    repo = Path("/repos/a")  # as the check is given it: \repos\a on Windows
    landed = seen.index(f"asking whether abc landed in {repo}")
    assert seen[landed + 1] == f"matching its commands against {repo}"
    assert any("o/a" in s and "feat" in s for s in seen)
    assert seen[-1] == "matching its work against o/a's pull requests"


@pytest.mark.parametrize("sessions_n,workers", [(1, 4), (3, 1), (1, 1)])
def test_a_timeout_bounds_one_session_and_a_single_worker_too(sessions_n, workers):
    """#400: ``close <one id>`` used to walk in this thread and wait for a hung check."""
    import time as _time

    def stuck(session, ctx):
        _time.sleep(1.0)

    began = _time.monotonic()
    rows = guard.plan(
        sessions=[_session(i + 1) for i in range(sessions_n)],
        ctx=_ctx(),
        checks=(stuck,),
        workers=workers,
        timeout=0.1,
    )
    assert _time.monotonic() - began < 0.1 * sessions_n + 0.8
    assert all(not r["close"] for r in rows)
    assert all(r["keep_because"][0].startswith(guard.TIMED_OUT) for r in rows)


def test_a_queue_of_fast_sessions_longer_than_the_pool_is_not_timed_out():
    """The timeout is per session from its start, not a deadline for the whole run."""
    import time as _time

    def quick(session, ctx):
        _time.sleep(0.05)
        return None

    sessions = [_session(pid) for pid in range(1, 41)]
    rows = guard.plan(
        sessions=sessions, ctx=_ctx(), checks=(quick,), workers=4, timeout=0.4
    )
    assert all(r["close"] for r in rows)  # 40 x 0.05 s over 4 workers outlasts 0.4 s


def test_a_stuck_session_does_not_stop_the_queue_behind_it():
    import threading
    import time as _time

    hold = threading.Event()

    def check(session, ctx):
        if session.pid <= 2:
            hold.wait(5)  # two stuck sessions would starve a two-worker pool
        return None

    sessions = [_session(pid) for pid in range(1, 6)]
    began = _time.monotonic()
    rows = guard.plan(
        sessions=sessions, ctx=_ctx(), checks=(check,), workers=2, timeout=0.2
    )
    hold.set()
    assert _time.monotonic() - began < 3
    assert [r["close"] for r in rows] == [False, False, True, True, True]
    assert all(r["keep_because"][0].startswith(guard.TIMED_OUT) for r in rows[:2])


def test_finished_names_the_sessions_it_could_not_check(tmp_path):
    s = _session(transcript=str(_transcript(tmp_path, [])))

    def stuck(session, ctx):
        import time as _time

        _time.sleep(0.5)

    out = guard.finished(
        sessions=[s, _session(2)], ctx=_ctx(), checks=(stuck,), workers=2, timeout=0.1
    )
    assert sorted(out["not_checked"]) == sorted(x.session_id for x in (s, _session(2)))


def test_the_lookout_its_caller_and_any_parent_are_never_closed():
    lookout = _session(1, name="cn-tw")
    me = _session(2, name="me")
    parent = _session(3, name="mgr")
    ctx = _ctx(
        settings=GuardSettings(protect=frozenset({"cn-tw"})),
        callers=frozenset({me.session_id}),
        parents=frozenset({"mgr"}),
    )
    for s in (lookout, me, parent):
        assert guard.check_protected(s, ctx), s.name


def test_a_ledger_that_does_not_say_done_keeps_the_session(tmp_path):
    s = _session(transcript=str(_transcript(tmp_path, [])))
    assert "unclassified" in guard.check_ledger_done(s, _ctx())
    assert guard.check_ledger_done(s, _ctx(verdicts=_done(s))) is None


def test_an_all_clear_whose_last_prompt_is_out_of_view_keeps(tmp_path):
    s = _session(transcript=str(_transcript(tmp_path, [], asked=False)))
    assert "out of view" in guard.check_ledger_done(s, _ctx(verdicts=_done(s)))


def test_recent_activity_keeps_the_session():
    s = _session(status_since=NOW - 3600)
    assert "closes after 24h" in guard.check_idle_for(s, _ctx())


def test_reap_without_apply_closes_nothing(tmp_path):
    s = _session()
    closed = []
    got = guard.reap(
        sessions=[s],
        settings=GuardSettings(),
        ctx=_ctx(),
        checks=(),
        closer=lambda s: closed.append(s) or "closed",
    )
    assert got["would_close"] == ["worker"] and closed == [] and not got["applied"]


def test_reap_closes_at_most_max_closes_and_logs_how_to_resume(tmp_path):
    sessions = [_session(i, name=f"w{i}") for i in range(5)]
    closed = []
    log = tmp_path / "reaped.jsonl"
    guard.reap(
        apply=True,
        sessions=sessions,
        settings=GuardSettings(max_closes=2),
        ctx=_ctx(),
        checks=(),
        closer=lambda s: closed.append(s.name) or "closed",
        log_path=log,
    )
    assert closed == ["w0", "w1"]
    entries = [json.loads(line) for line in log.read_text().splitlines()]
    assert "--resume sid-0" in entries[0]["resume"]


def test_tick_in_report_mode_never_reaches_the_closer(tmp_path, monkeypatch):
    def forbidden(*a, **k):
        raise AssertionError("closed in report mode")

    monkeypatch.setattr(guard, "sigterm_closer", forbidden)
    monkeypatch.setattr(guard, "_context", lambda **k: _ctx())
    home = _homes(tmp_path, ["idle"])
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    out = guard.tick(home=home, settings=GuardSettings())
    assert out["mode"] == "report" and out["reap"]["closed"] == []


# --------------------------------------------------------------------------------------
# Closing


def _rec(s, **kw):
    rec = {
        "sessionId": s.session_id,
        "status": "idle",
        "statusUpdatedAt": s.status_since * 1000,
    }
    return {**rec, **kw}


def test_the_closer_keeps_a_session_that_woke_up_since_the_plan():
    s = _session()
    killed = []

    def kill(pid, sig):
        killed.append(pid)

    for rec, said in [
        (_rec(s, status="busy"), "became busy"),
        (_rec(s, statusUpdatedAt=(s.status_since + 60) * 1000), "status changed"),
        (_rec(s, sessionId="another"), "record changed"),
        (None, "record changed"),
    ]:
        got = guard.sigterm_closer(
            s, reread=lambda _, rec=rec: rec, kill=kill, is_alive=lambda p: True
        )
        assert said in got
    assert killed == []


def test_the_closer_reads_the_prompt_box_again_and_keeps_typed_text():
    """#408: the plan read an empty box; the person typed while it ran its other checks."""
    s = _session()
    killed = []
    panes = {"text": "half-written instructions"}

    def peek(_):
        return PANE_WITH.format(panes["text"])

    got = guard.sigterm_closer(
        s,
        reread=lambda _: _rec(s),
        kill=lambda pid, sig: killed.append(pid),
        is_alive=lambda p: True,
        peek=peek,
    )
    assert got.startswith("kept: its prompt holds unsent text") and killed == []
    # an unreadable box on a pane that exists keeps it, and no pane at all keeps nothing
    unreadable = guard.sigterm_closer(
        s,
        reread=lambda _: _rec(s),
        kill=lambda pid, sig: killed.append(pid),
        is_alive=lambda p: True,
        peek=lambda _: "no box here",
    )
    assert "could not be read" in unreadable and killed == []
    gone = iter([True, False])
    assert (
        guard.sigterm_closer(
            s,
            reread=lambda _: _rec(s),
            kill=lambda pid, sig: killed.append(pid),
            is_alive=lambda p: next(gone),
            peek=lambda _: None,
        )
        == "closed"
    )


def test_a_close_without_a_closer_reads_the_prompt_box_through_the_tmux_peek(
    tmp_path, monkeypatch
):
    """#408: the default closer carries ``peek_tmux()``; conftest stubs the real reader."""
    seen = []
    monkeypatch.setattr(
        guard, "peek_tmux", lambda: lambda session: PANE_WITH.format("typed words")
    )
    monkeypatch.setattr(
        guard,
        "sigterm_closer",
        lambda session, **kw: seen.append(kw["peek"](session)) or "kept: test",
    )
    out = guard._close_each(
        [_session(1)],
        settings=GuardSettings(),
        closer=None,
        log_path=tmp_path / "reaped.jsonl",
        by="test",
    )
    assert "typed words" in seen[0] and out[0]["result"] == "kept: test"


PANE_WITH = "─" * 20 + "\n❯ {}\n" + "─" * 20 + "\n"


def test_the_closer_keeps_a_pid_that_is_no_longer_a_claude():
    s = _session()
    got = guard.sigterm_closer(
        s, reread=lambda _: _rec(s), kill=lambda *a: None, is_alive=lambda p: False
    )
    assert "no longer that claude" in got


def test_the_closer_sends_sigterm_and_never_sigkill():
    import signal

    s = _session()
    sent = []
    alive = iter([True, False])
    got = guard.sigterm_closer(
        s,
        reread=lambda _: _rec(s),
        kill=lambda pid, sig: sent.append(sig),
        is_alive=lambda p: next(alive),
    )
    assert got == "closed" and sent == [signal.SIGTERM]


# --------------------------------------------------------------------------------------
# OOM tiers


def _proc(tmp_path, tree):
    """A fake /proc: ``tree`` maps pid -> (ppid, argv)."""
    proc = tmp_path / "proc"
    for pid, (ppid, argv) in tree.items():
        d = proc / str(pid)
        d.mkdir(parents=True)
        (d / "stat").write_text(f"{pid} (x y) S {ppid} 0 0\n")
        (d / "cmdline").write_bytes("\0".join(argv).encode() + b"\0")
        (d / "oom_score_adj").write_text("700\n")
    return proc


def test_oom_pass_writes_each_tier_down_the_process_tree(tmp_path):
    proc = _proc(
        tmp_path,
        {
            10: (1, ["/root/.local/bin/claude", "-n", "cn-tw"]),
            11: (10, ["node", "mcp-server"]),
            20: (1, ["/root/.local/bin/claude", "-n", "w"]),
            21: (20, ["bash"]),
            22: (21, ["python"]),
            30: (1, ["/root/.local/bin/claude", "-n", "busy"]),
            40: (1, ["nginx"]),
        },
    )
    sessions = [
        _session(10, name="cn-tw"),
        _session(20, name="w"),
        _session(30, name="busy", status="busy"),
    ]
    got = guard.oom_pass(
        settings=GuardSettings(protect=frozenset({"cn-tw"})), sessions=sessions, proc=proc
    )
    adj = {
        p: int((proc / str(p) / "oom_score_adj").read_text())
        for p in (10, 11, 20, 21, 22, 30, 40)
    }
    assert adj == {10: -300, 11: -300, 20: 800, 21: 800, 22: 800, 30: 300, 40: 700}
    assert got["errors"] == []


def test_a_registered_descendant_keeps_its_own_tier(tmp_path):
    proc = _proc(tmp_path, {10: (1, ["claude"]), 11: (10, ["claude"])})
    sessions = [_session(10, name="cn-tw"), _session(11, name="child", status="busy")]
    guard.oom_pass(
        settings=GuardSettings(protect=frozenset({"cn-tw"})), sessions=sessions, proc=proc
    )
    assert (proc / "11" / "oom_score_adj").read_text() == "300"


def test_what_a_limited_session_started_goes_before_it(tmp_path):
    """At its own memory limit the kernel must not pick ``claude`` (#731)."""
    tree = {
        10: (1, ["claude"]),
        11: (10, ["pytest"]),
        12: (11, ["python"]),
        13: (10, ["claude"]),
        20: (1, ["claude"]),
        21: (20, ["bash"]),
    }
    proc = _proc(tmp_path, tree)
    scope = tmp_path / "cg" / "crowsnest.slice" / "run-1.scope"
    scope.mkdir(parents=True)
    (scope / "memory.max").write_text("1073741824\n")
    (proc / "10" / "cgroup").write_text("0::/crowsnest.slice/run-1.scope\n")
    (proc / "20" / "cgroup").write_text("0::/user.slice/x.scope\n")
    sessions = [_session(p, name=f"s{p}", status="busy") for p in (10, 13, 20)]
    guard.oom_pass(
        settings=GuardSettings(), sessions=sessions, proc=proc, cgroups=tmp_path / "cg"
    )
    adj = {p: int((proc / str(p) / "oom_score_adj").read_text()) for p in tree}
    assert adj == {10: 300, 11: 650, 12: 650, 13: 300, 20: 300, 21: 300}


def test_a_limited_childs_tier_is_never_reserved_nor_the_outside_one():
    from crowsnest.config import DFLT_OOM_TIERS, RESERVED_OOM_VALUES

    for outside in (1, 351, 700 + 1, 702, 900, 1000):
        settings = GuardSettings(oom={**DFLT_OOM_TIERS, "outside": outside})
        for tier in range(-1000, 1001):
            if tier in RESERVED_OOM_VALUES:
                continue
            child = guard._child_tier(tier, settings)
            assert tier <= child <= 1000 and child not in RESERVED_OOM_VALUES
            assert child < outside or tier >= outside, (tier, outside)


def test_claude_alive_reads_the_command_line(tmp_path):
    proc = _proc(
        tmp_path, {10: (1, ["/root/.local/bin/claude"]), 11: (1, ["python3", "x.py"])}
    )
    assert guard.claude_alive(10, proc=proc)
    assert not guard.claude_alive(11, proc=proc)
    assert not guard.claude_alive(12, proc=proc)


# --------------------------------------------------------------------------------------
# Revive


def _transcript_for(home, cwd, sid, *, age_hours):
    from crowsnest.registry import project_slug

    path = home / "projects" / project_slug(cwd) / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"timestamp":"2026-01-01T00:00:00Z"}\n')
    when = time.time() - age_hours * 3600
    os.utime(path, (when, when))
    return path


def test_revive_leaves_a_live_session_alone(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_registry(home, registry_record(os.getpid(), "s1", name="cn-tw"))
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    calls = []
    monkeypatch.setattr(spawn_module, "spawn", lambda *a, **k: calls.append(k))
    got = tools.revive("cn-tw", cwd=str(tmp_path), home=home)
    assert got["action"] == "alive" and calls == []


def test_revive_resumes_the_newest_session_by_that_name(tmp_path, monkeypatch):
    home = tmp_path / "home"
    # Two dead records under the name (an OOM kill leaves its file); the newer transcript wins.
    write_registry(
        home,
        {
            **registry_record(901, "old", name="cn-tw", cwd="/w"),
            "bridgeSessionId": "session_A",
        },
    )
    write_registry(
        home,
        {
            **registry_record(902, "new", name="cn-tw", cwd="/w"),
            "bridgeSessionId": "session_B",
        },
    )
    _transcript_for(home, "/w", "old", age_hours=30)
    _transcript_for(home, "/w", "new", age_hours=1)
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    calls = []

    def fake_spawn(name, **k):
        calls.append(k)
        return {"pid": 4242, "session_id": k.get("resume"), "how": "fake"}

    monkeypatch.setattr(spawn_module, "spawn", fake_spawn)
    monkeypatch.setattr(
        tools, "_url_of", lambda pid, home: "https://claude.ai/code/session_B"
    )
    got = tools.revive(
        "cn-tw", cwd="/w", prompt="THE BRIEF", home=home, config=tmp_path / "none.toml"
    )
    assert calls[0]["resume"] == "new"
    assert calls[0]["prompt"] != "THE BRIEF"
    assert got["action"] == "resumed" and got["same_link"] is True


def test_revive_starts_fresh_when_the_last_one_is_stale_and_pushes_the_new_link(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    write_registry(home, registry_record(901, "old", name="cn-tw", cwd="/w"))
    _transcript_for(home, "/w", "old", age_hours=24 * 30)
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    calls, pushed = [], []
    monkeypatch.setattr(
        spawn_module,
        "spawn",
        lambda name, **k: (
            calls.append(k) or {"pid": 7, "session_id": "fresh", "how": "fake"}
        ),
    )
    monkeypatch.setattr(
        tools, "_url_of", lambda pid, home: "https://claude.ai/code/session_N"
    )
    monkeypatch.setattr(guard, "notify", lambda url, title, body: pushed.append(body))
    got = tools.revive(
        "cn-tw", cwd="/w", prompt="THE BRIEF", home=home, config=tmp_path / "none.toml"
    )
    assert "resume" not in calls[0] and calls[0]["prompt"] == "THE BRIEF"
    assert got["action"] == "fresh" and pushed == ["https://claude.ai/code/session_N"]
    assert "memory_max" not in calls[0]

    from crowsnest.lineage import record_spawn

    record_spawn("cn-tw", child_session_id="old", work={"memory_max": "1073741824"})
    tools.revive("cn-tw", cwd="/w", home=home, config=tmp_path / "none.toml")
    assert calls[1]["memory_max"] == "1073741824"  # a restart never lifts it (#723)


def test_units_render_this_interpreter_and_no_brace_is_left():
    got = guard.units(python="/opt/py/bin/python", home="/root", path="/usr/bin")
    service = got["crowsnest-guard.service"]
    assert "ExecStart=/opt/py/bin/python -m crowsnest guard tick" in service
    assert "{" not in service and "OOMScoreAdjust=-500" in service
    assert "OnUnitActiveSec=5min" in got["crowsnest-guard.timer"]


def test_last_session_is_none_for_a_name_never_seen(tmp_path):
    assert guard.last_session("ghost", home=tmp_path / "home", names={}) is None


def test_idle_is_measured_from_the_last_turn_not_from_housekeeping(tmp_path):
    # Measured on tw: Remote Control appends `bridge-session` and `system` records to a
    # session idle for two days, refreshing the file's mtime and the registry's status.
    from fixtures import assistant, user

    turn_at = "2026-10-24T16:00:00Z"
    records = [
        user("do the thing", at=turn_at),
        assistant("done", at=turn_at),
        {
            "type": "system",
            "subtype": "informational",
            "timestamp": "2026-10-26T13:41:02Z",
        },
    ]
    t = _transcript(tmp_path, records)
    now = guard._epoch("2026-10-26T13:45:00Z")
    os.utime(t, (now, now))
    s = _session(transcript=str(t), status_since=now - 60)
    assert guard.check_idle_for(s, _ctx(now=now)) is None
    assert guard._last_active(s) == guard._epoch(turn_at)


# --------------------------------------------------------------------------------------
# The adversarial review's findings, one test each


def test_a_pushed_but_unmerged_branch_is_not_landed(repo):
    _git("checkout", "-qb", "feature", cwd=repo)
    (repo / "f.txt").write_text("f")
    _git("add", "f.txt", cwd=repo)
    _git("commit", "-qm", "f", cwd=repo)
    _git("push", "-q", "-u", "origin", "feature", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    found = guard.unlanded([str(repo)], since=time.time() - 60)
    assert any("branch feature" in r for r in found)


def test_a_dirty_subagent_worktree_nobody_named_is_found(repo):
    agent = repo / ".claude" / "worktrees" / "agent-1"
    _git("worktree", "add", "-q", "-b", "agent-1", str(agent), cwd=repo)
    (agent / "half-done.py").write_text("x")
    found = guard.unlanded([str(repo)], since=time.time() - 60)
    assert any("agent-1" in r for r in found)


def test_a_prunable_worktree_whose_checkout_is_gone_is_skipped(repo, tmp_path):
    """A temp cleaner took the worktree's ``.git`` file and left its folders: git calls
    it prunable and cannot open it, so it must not make the check raise."""
    gone = tmp_path / "scratch" / "wt"
    _git("worktree", "add", "-q", "--detach", str(gone), cwd=repo)
    (gone / ".git").unlink()
    assert guard.unlanded([str(repo)], since=time.time() - 60) == []


def test_a_prunable_worktree_still_holding_an_unmerged_commit_keeps(repo, tmp_path):
    """Gone checkout, but its detached HEAD is a commit no branch carries: unlanded."""
    gone = tmp_path / "scratch" / "wt2"
    _git("worktree", "add", "-q", "--detach", str(gone), cwd=repo)
    (gone / "b.txt").write_text("b\n")
    _git("add", "b.txt", cwd=gone)
    _git("commit", "-qm", "b", cwd=gone)
    (gone / ".git").unlink()
    found = guard.unlanded([str(repo)], since=time.time() - 60)
    assert any("is gone, and its HEAD is not merged" in r for r in found)


def test_an_old_untouched_worktree_is_not_this_sessions_work(repo, tmp_path):
    other = tmp_path / "old-wt"
    _git("worktree", "add", "-q", "--detach", str(other), cwd=repo)
    (other / "scratch").write_text("x")
    git_dir = Path(_git("rev-parse", "--absolute-git-dir", cwd=other).strip())
    for f in (git_dir / "logs" / "HEAD", git_dir / "index"):
        if f.exists():
            os.utime(f, (978_307_200, 978_307_200))
    assert guard.unlanded([str(repo)], since=time.time() - 60) == []


def test_a_subdirectory_of_a_checkout_resolves_to_its_repository(repo):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "m.py").write_text("x")
    assert any("uncommitted" in r for r in guard.unlanded([str(repo / "pkg")], since=0.0))


def test_paths_named_in_shell_commands_and_subagent_transcripts_count(tmp_path):
    t = _transcript(
        tmp_path,
        [
            {
                "message": {
                    "content": [
                        {
                            "type": "tool_use",
                            "input": {
                                "command": "git -C /srv/a/repo commit -m x && cat /tmp/x"
                            },
                        }
                    ]
                }
            }
        ],
    )
    sub = t.parent / t.stem / "subagents"
    sub.mkdir(parents=True)
    (sub / "agent-1.jsonl").write_text(
        json.dumps({"input": {"file_path": "/srv/b/repo/x.py"}}) + "\n"
    )
    dirs = guard._touched_dirs(t, cache_dir=tmp_path / "c")
    assert "/srv/a/repo" in dirs and "/srv/b/repo" in dirs
    assert not any(d.startswith("/tmp") for d in dirs)


def test_an_all_clear_older_than_the_last_prompt_or_without_a_time_keeps(tmp_path):
    from fixtures import assistant, user

    t = _transcript(
        tmp_path,
        [
            user("one more thing", at="2026-10-24T16:00:00Z"),
            assistant("ok", at="2026-10-24T16:01:00Z"),
        ],
    )
    s = _session(transcript=str(t))
    stale = _ctx(verdicts=_done(s, said_at="2026-10-24T15:00:00Z"))
    assert "older than its last prompt" in guard.check_ledger_done(s, stale)
    timeless = _ctx(verdicts=_done(s, said_at=""))
    assert "no time" in guard.check_ledger_done(s, timeless)
    fresh = _ctx(verdicts=_done(s, said_at="2026-10-24T17:00:00Z"))
    assert guard.check_ledger_done(s, fresh) is None


def _hand_written_done(tmp_path, *calls, state="done — every PR merged, CI green"):
    """A ledger whose ``state`` was edited in place (no ``state at`` stamp, #583), and a
    transcript: a prompt at 16:00, then ``calls`` (``(at, tool, input)``)."""
    from fixtures import assistant, tool_use, user

    ledgers = tmp_path / "ledgers"
    ledgers.mkdir(parents=True)
    (ledgers / "worker.md").write_text(
        f"# worker\n\nstate: {state}\nopen questions: none\n\n## Notes\n"
    )
    records = [user("one more thing", at="2026-10-24T16:00:00Z")]
    records += [
        assistant(at=at, blocks=[tool_use(tool, given, call_id=f"c{i}")])
        for i, (at, tool, given) in enumerate(calls)
    ]
    s = _session(transcript=str(_transcript(tmp_path, records)))
    verdicts = _done(s, said_at="", source=guard.STATE_SOURCE)
    return s, _ctx(verdicts=verdicts, ledger_dir=ledgers), ledgers / "worker.md"


DONE_LINE = "state: done — every PR merged, CI green"
DONE_EARLY, DONE_LATE = "2026-10-24T15:00:00Z", "2026-10-24T17:00:00Z"


def _calls(path, *calls):
    """``(at, tool, input)`` triples, ``{p}`` in a string input replaced by ``path``."""

    def fill(v):
        return v.replace("{p}", str(path)) if isinstance(v, str) else v

    return [
        (at, tool, {k: fill(v) for k, v in given.items()}) for at, tool, given in calls
    ]


#: The ledger before the session's edits in :func:`_verdict_with`.
LEDGER_BEFORE = "# worker\n\nstate: working on #12\nopen questions: none\n\n## Notes\n"


def _with_results(records, path, *, text=LEDGER_BEFORE):
    """``records`` with each edit's result after it, as Claude Code records one: the
    file before the edit (``originalFile``), replayed from ``text``; a Write replaces
    it. An edit that does not apply is recorded as an error."""
    from fixtures import tool_result

    out = []
    for record in records:
        out.append(record)
        blocks = (record.get("message") or {}).get("content") or []
        for b in blocks:
            if not isinstance(b, dict) or b.get("type") != "tool_use":
                continue
            given = b["input"]
            if given.get("file_path") != str(path):
                continue
            if b["name"] == "Write":
                text = given.get("content", "")
                continue
            if b["name"] not in ("Edit", "MultiEdit"):
                continue
            result = tool_result(b["id"], at=record["timestamp"])
            before, ok = text, True
            for e in given.get("edits") or [given]:
                old, new = e.get("old_string", ""), e.get("new_string", "")
                ok = ok and bool(old) and text.count(old) == 1
                text = text.replace(old, new, 1) if ok else text
            if ok:
                result["toolUseResult"] = {"filePath": str(path), "originalFile": before}
            else:
                text = before
                result["message"]["content"][0]["is_error"] = True
            out.append(result)
    return out


def _verdict_with(tmp_path, *calls, source=guard.STATE_SOURCE, ledger=LEDGER_BEFORE):
    """``check_ledger_done`` after the prompt at 16:00 and ``calls``; the ledger at
    ``{p}``."""
    from fixtures import assistant, tool_use, user

    path = tmp_path / "ledgers" / "worker.md"
    s, ctx, _ = _hand_written_done(tmp_path)
    before = [(at, t, g) for at, t, g in _calls(path, *calls) if at < "2026-10-24T16"]
    after = [(at, t, g) for at, t, g in _calls(path, *calls) if at >= "2026-10-24T16"]

    def said(rows, k):
        return [
            assistant(at=at, blocks=[tool_use(tool, given, call_id=f"{k}{i}")])
            for i, (at, tool, given) in enumerate(rows)
        ]

    records = [
        *said(before, "b"),
        user("one more thing", at="2026-10-24T16:00:00Z"),
        *said(after, "a"),
    ]
    Path(s.transcript).write_text(
        "".join(json.dumps(r) + "\n" for r in _with_results(records, path, text=ledger))
    )
    ctx = _ctx(verdicts=_done(s, said_at="", source=source), ledger_dir=ctx.ledger_dir)
    return guard.check_ledger_done(s, ctx)


WORKING = "state: working on #12"


def _edit(old, new):
    return {"file_path": "{p}", "old_string": old, "new_string": new}


def test_a_state_written_by_hand_after_the_last_prompt_is_done(tmp_path):
    """#583: a worker rewrites its `state:` line itself, so the ledger carries no stamp;
    its own edit of that line, after its last prompt, dates it."""
    multi = {
        "file_path": "{p}",
        "edits": [{"old_string": WORKING, "new_string": DONE_LINE}],
    }
    value_only = _edit("working on #12", "done — every PR merged, CI green")
    for k, (tool, given) in enumerate(
        [("Edit", _edit(WORKING, DONE_LINE)), ("MultiEdit", multi), ("Edit", value_only)]
    ):
        assert _verdict_with(tmp_path / str(k), (DONE_LATE, tool, given)) is None, tool


def test_an_edit_of_a_continuation_line_alone_does_not_date_the_state(tmp_path):
    """#611: a `done` whose value ran on to a line under it reads as just `done` once
    that line goes; the edit that removed it never wrote the state line."""
    ledger = f"# worker\n\n{DONE_LINE}\n  still testing X\nopen questions: none\n"
    got = _verdict_with(
        tmp_path / "x",
        (DONE_LATE, "Edit", _edit("  still testing X\n", "")),
        ledger=ledger,
    )
    assert "no time" in got


def test_a_hand_written_state_older_than_the_last_prompt_keeps(tmp_path):
    assert "no time" in _verdict_with(tmp_path / "none")  # nothing wrote it
    edit = _edit(WORKING, DONE_LINE)
    assert "older than its last prompt" in _verdict_with(
        tmp_path / "early", (DONE_EARLY, "Edit", edit)
    )
    # Only a verdict read off the state field is dated this way.
    assert "no time" in _verdict_with(
        tmp_path / "other", (DONE_LATE, "Edit", edit), source="ledger:last section"
    )


def test_only_an_edit_of_the_state_line_dates_it(tmp_path):
    """Round 2 and round 3 of #583's review each found a call that carries the words
    without writing them, or writes them beside an older line. None dates the state, so
    a `done` written before the last prompt stays dated before it, and alone each is no
    time: the session is kept."""
    note = "- 12-10: reran the gate, still state: done — every PR merged, CI green"
    carriers = [
        ("Write", {"file_path": "{p}", "content": f"{DONE_LINE}\n- a note\n"}),
        ("Edit", _edit(DONE_LINE, f"{DONE_LINE}\nx")),  # the line is context
        ("Edit", _edit("## Notes", f"## Notes\n{note}")),  # in a note, not a line
        ("Edit", _edit("## Notes", "done — every PR merged, CI green\n## Notes")),
        ("Bash", {"command": f"sed -i '' 's/^state: .*/{DONE_LINE}/' {{p}}"}),
        ("Bash", {"command": f"cat > {{p}} <<'EOF'\n# w\n{DONE_LINE}\nEOF"}),
        ("Bash", {"command": f"echo '- note' >> {{p}}; grep '{DONE_LINE}' {{p}}"}),
        (
            "Bash",
            {"command": f"grep -q '{DONE_LINE}' {{p}} || echo '{DONE_LINE}' >> {{p}}"},
        ),
        ("Bash", {"command": f"sed -i '/{DONE_LINE}/d' {{p}}"}),
        ("Bash", {"command": f"grep -q '{DONE_LINE}' {{p}} >/dev/null && echo ok"}),
    ]
    for k, (tool, given) in enumerate(carriers):
        got = _verdict_with(
            tmp_path / str(k),
            (DONE_EARLY, "Edit", _edit(WORKING, DONE_LINE)),
            (DONE_LATE, tool, given),
        )
        assert "older than its last prompt" in got, (tool, given)
        alone = _verdict_with(tmp_path / f"alone{k}", (DONE_LATE, tool, given))
        assert "no time" in alone, (tool, given)


def test_an_edit_of_another_state_line_dates_nothing(tmp_path):
    """#583 fix check: the ledger's parser reads `state:` in the first column; an edit
    of an indented `state:` in the notes, or a file holding a second `state:` line, must
    not date the field."""
    indented = _edit("  state: in review", "  " + DONE_LINE)
    got = _verdict_with(
        tmp_path / "a",
        (DONE_EARLY, "Edit", _edit(WORKING, DONE_LINE)),
        (DONE_LATE, "Edit", indented),
    )
    assert "older than its last prompt" in got
    s, ctx, path = _hand_written_done(tmp_path / "b")
    path.write_text(path.read_text() + "PR 12\nstate: in review\n")
    from fixtures import assistant, tool_use

    edit = _calls(path, (DONE_LATE, "Edit", _edit("PR 12\nstate: in review", DONE_LINE)))
    at, tool, given = edit[0]
    Path(s.transcript).write_text(
        Path(s.transcript).read_text()
        + json.dumps(assistant(at=at, blocks=[tool_use(tool, given, call_id="z")]))
        + "\n"
    )
    assert "no time" in guard.check_ledger_done(s, ctx)


def test_an_edit_whose_strings_look_like_the_field_but_are_a_note_dates_nothing(tmp_path):
    """#583 fix check 2: `old_string` "state: in review" sits mid-line in a note; judged
    on its strings it looked like the field, judged on the file it is a note."""
    note_too = LEDGER_BEFORE.replace("working on #12", "done — every PR merged, CI green")
    note_too += "- PR 12 state: in review\n"
    got = _verdict_with(
        tmp_path,
        (DONE_LATE, "Edit", _edit("state: in review", DONE_LINE)),
        ledger=note_too,
    )
    assert "no time" in got


def test_a_copy_of_the_call_in_a_blob_record_neither_dates_nor_undates(tmp_path):
    """#583 fix check 3: Claude Code writes `api-request-blob` copies of a call and its
    result, with no time and no recorded file. The first real record stands."""
    s, ctx, path = _hand_written_done(tmp_path)
    from fixtures import assistant, tool_use, user

    ((_, tool, given),) = _calls(path, (DONE_LATE, "Edit", _edit(WORKING, DONE_LINE)))
    records = [
        user("one more thing", at="2026-10-24T16:00:00Z"),
        assistant(at=DONE_LATE, blocks=[tool_use(tool, given, call_id="e1")]),
    ]
    records = _with_results(records, path)
    blob = {
        "type": "api-request-blob",
        "hash": "x",
        "sessionId": "s1",
        "message": {"content": [r["message"]["content"][0] for r in records[1:]]},
    }
    Path(s.transcript).write_text("".join(json.dumps(r) + "\n" for r in [*records, blob]))
    assert guard.check_ledger_done(s, ctx) is None
    # a copy alone, with a time of its own, dates nothing
    late = dict(blob, type="assistant", timestamp="2026-10-24T18:00:00Z")
    Path(s.transcript).write_text(
        "".join(json.dumps(r) + "\n" for r in [records[0], late])
    )
    assert "no time" in guard.check_ledger_done(s, ctx)


def test_a_cosmetic_edit_of_a_done_state_does_not_date_it(tmp_path):
    """#583 fix check 3: `state:done` already reads as done; respacing it writes nothing."""
    ledger = LEDGER_BEFORE.replace(
        "state: working on #12", "state:done — every PR merged, CI green"
    )
    got = _verdict_with(
        tmp_path,
        (DONE_LATE, "Edit", _edit("state:done — every PR merged, CI green", DONE_LINE)),
        ledger=ledger,
    )
    assert "no time" in got


def test_an_edit_that_was_refused_dates_nothing(tmp_path):
    from fixtures import assistant, tool_result, tool_use

    s, ctx, path = _hand_written_done(tmp_path)
    ((_, tool, given),) = _calls(path, (DONE_LATE, "Edit", _edit(WORKING, DONE_LINE)))
    refused = tool_result("e1", at=DONE_LATE, text="File has been modified since read")
    refused["message"]["content"][0]["is_error"] = True
    Path(s.transcript).write_text(
        Path(s.transcript).read_text()
        + json.dumps(
            assistant(at=DONE_LATE, blocks=[tool_use(tool, given, call_id="e1")])
        )
        + "\n"
        + json.dumps(refused)
        + "\n"
    )
    assert "no time" in guard.check_ledger_done(s, ctx)


def test_written_again_after_the_last_prompt_is_done(tmp_path):
    """done -> working -> done with the same words: the latest edit dates them."""
    got = _verdict_with(
        tmp_path,
        (DONE_EARLY, "Edit", _edit(WORKING, DONE_LINE)),
        (DONE_EARLY, "Edit", _edit(DONE_LINE, WORKING)),
        (DONE_LATE, "Edit", _edit(WORKING, DONE_LINE)),
    )
    assert got is None


def test_an_edit_elsewhere_or_of_another_line_dates_nothing(tmp_path):
    elsewhere = dict(_edit(WORKING, DONE_LINE), file_path="/elsewhere/worker.md")
    got = _verdict_with(
        tmp_path,
        (DONE_LATE, "Edit", _edit("## Notes", "## Notes\n- a note")),
        (DONE_LATE, "Edit", elsewhere),
    )
    assert "no time" in got


def test_a_reused_pid_is_not_the_session_that_wrote_the_record(tmp_path):
    proc = _proc(tmp_path, {10: (1, ["claude"])})
    (proc / "10" / "stat").write_text(
        "10 (claude) S 1 " + " ".join(["0"] * 17) + " 5555 0 0\n"
    )
    assert guard.same_process(10, {"procStart": "5555"}, proc=proc)
    assert not guard.same_process(10, {"procStart": "1234"}, proc=proc)
    # An unknown format with /proc present cannot be checked, so it keeps; without /proc
    # (macOS writes a date there) there is nothing to compare.
    assert not guard.same_process(
        10, {"procStart": "Mon Oct 26 13:48:38 2026"}, proc=proc
    )
    assert guard.same_process(
        10, {"procStart": "Mon Oct 26 13:48:38 2026"}, proc=tmp_path / "none"
    )


def test_a_hook_script_under_dot_claude_is_not_a_claude():
    assert guard._is_claude([b"/root/.local/bin/claude", b"-n"])
    assert guard._is_claude([b"/home/u/.local/share/claude/versions/2.1.310"])
    assert guard._is_claude(
        [b"node", b"/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"]
    )
    assert not guard._is_claude([b"/bin/bash", b"/root/.claude/hooks/status.sh"])
    assert not guard._is_claude([b"python3", b"/x/claude_helper.py"])


CLI = "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"


@pytest.mark.parametrize(
    "line, claude",
    [
        (f"node --no-warnings {CLI} --resume x", True),
        (f"node --require /x/shim.js {CLI}", True),
        (f"node -r /x/shim.js --max-old-space-size=8192 {CLI}", True),
        ("node /usr/local/bin/claude", True),
        ("bun run /h/.claude/local/node_modules/@anthropic-ai/claude-code/cli.js", True),
        ("node /opt/claude-code-2.1.3/cli.js", True),
        ("node -r /x/claude-shim.js app.js", False),
        ("node /opt/claude-2.1.3/cli.js", True),
        ("node /x/claude-code@2.1.3/cli.js", True),
        ("node /x/claude-code-latest/cli.js", True),
        (f"node /nix/store/{'0a' * 16}-claude-code-1.0/bin/.claude-wrapped", True),
        ("node /x/@anthropic-ai/claude-agent-sdk/cli.js", True),
        (f"node --disable-warning ExperimentalWarning {CLI}", True),
        ("node /x/@anthropic-ai/sandbox-runtime/dist/cli.js", False),
        ("node /srv/my-claude/server.js", False),
        ("node /srv/claude-web-terminal/server.js", False),
        ("node -e console.log(1) /x/claude", False),
        ("node server.js --agent claude", False),
        ("node", False),
    ],
)
def test_node_runs_claude_only_when_its_script_is_claude_code(line, claude):
    """#590: a flag's value was read as the script, and any path with claude in it matched."""
    assert guard._is_claude([w.encode() for w in line.split()]) is claude


def test_a_check_with_a_name_that_is_not_text_still_has_a_name():
    class Odd:
        __name__ = 5

    assert guard._check_name(Odd()) == "5"


def test_a_tmux_server_holding_the_lookouts_value_is_reset(tmp_path):
    proc = _proc(tmp_path, {5: (1, ["tmux"]), 10: (5, ["claude"])})
    (proc / "5" / "comm").write_text("tmux: server\n")
    (proc / "5" / "oom_score_adj").write_text("-300\n")
    guard.oom_pass(settings=GuardSettings(), sessions=[_session(10)], proc=proc)
    assert (proc / "5" / "oom_score_adj").read_text() == "0"
    assert (proc / "10" / "oom_score_adj").read_text() == "800"


def test_revive_is_never_refused_by_the_gate(tmp_path, monkeypatch):
    # The derived cap on tw is 12 while 12-25 sessions run: a gated restart would leave
    # the lookout down until someone closed sessions by hand.
    config = tmp_path / "config.toml"
    config.write_text("[guard]\nmax_sessions = 1\n")
    home = _homes(tmp_path, ["idle", "idle"])
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)

    def fake_spawner(argv, *, cwd, name, home, **_):
        write_registry(
            home,
            {
                **registry_record(os.getpid(), "fresh", name=name),
                "bridgeSessionId": "session_N",
            },
        )

    monkeypatch.setattr(spawn_module, "default_spawner", lambda: (fake_spawner, "fake"))
    got = tools.revive(
        "cn-tw", cwd=str(tmp_path), prompt="brief", home=home, config=config
    )
    assert got["action"] == "fresh" and got["session_url"].endswith("session_N")


def test_a_remote_head_on_a_feature_branch_does_not_make_it_landed(repo):
    _git("checkout", "-qb", "feature", cwd=repo)
    (repo / "f.txt").write_text("f")
    _git("add", "f.txt", cwd=repo)
    _git("commit", "-qm", "f", cwd=repo)
    _git("push", "-q", "-u", "origin", "feature", cwd=repo)
    _git(
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/feature",
        cwd=repo,
    )
    assert any(
        "not merged" in r for r in guard.unlanded([str(repo)], since=time.time() - 60)
    )


def test_revive_finds_its_session_alive_under_another_name(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_registry(home, registry_record(os.getpid(), "live-id", name=""))
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: True)
    monkeypatch.setattr(
        guard,
        "last_session",
        lambda name, home=None: {
            "session_id": "live-id",
            "cwd": "/w",
            "active_at": time.time(),
            "bridge_session_id": "",
        },
    )
    calls = []
    monkeypatch.setattr(spawn_module, "spawn", lambda *a, **k: calls.append(k))
    got = tools.revive("cn-tw", cwd=str(tmp_path), home=home)
    assert got["action"] == "alive" and calls == []


def test_tmux_targets_are_exact_never_a_prefix():
    from crowsnest.spawn import tmux_exact

    assert tmux_exact("cn") == "=cn" and tmux_exact("cn", pane=True) == "=cn:"


def test_the_previous_link_is_read_from_the_transcript_after_a_clean_exit(tmp_path):
    # Measured on tw: a clean exit removes the registry record, the transcript keeps a
    # `bridge-session` record naming `cse_<id>` for the link `session_<id>`.
    home = tmp_path / "home"
    path = _transcript_for(home, "/w", "gone", age_hours=1)
    with path.open("a") as f:
        f.write(
            json.dumps(
                {
                    "type": "bridge-session",
                    "sessionId": "gone",
                    "bridgeSessionId": "cse_01Vz",
                }
            )
            + "\n"
        )
    os.utime(path, (time.time(), time.time()))
    got = guard.last_session("rv", home=home, names={"gone": "rv"})
    assert got["bridge_session_id"] == "cse_01Vz"
    assert guard.same_link(
        "https://claude.ai/code/session_01Vz", got["bridge_session_id"]
    )


# --------------------------------------------------------------------------------------
# Closing by name, and the selector that proposes the names (#193)


def _worker(repo, tmp_path, pid=101, *, name=None, said="", **kw):
    """A session resting in a clean checkout, its transcript ending in ``said``."""
    from fixtures import assistant

    records = [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}]
    if said:
        records.append(assistant(said, at="2026-01-01T00:01:00Z"))
    t = _transcript(tmp_path / f"t{pid}", records)
    name = f"w{pid}" if name is None else name
    return _session(pid, name=name, cwd=str(repo), transcript=str(t), **kw)


def _closing(tmp_path, closed):
    return {
        "closer": lambda s: closed.append(s.label) or "closed",
        "log_path": tmp_path / "reaped.jsonl",
        "settings": GuardSettings(),
    }


def test_naming_a_session_closes_it_however_recent_and_whatever_its_ledger_says(
    repo, tmp_path
):
    s = _worker(repo, tmp_path, status_since=NOW - 600)  # active ten minutes ago
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),  # no verdict: unclassified
        **_closing(tmp_path, closed),
    )
    assert closed == ["w101"] and got["unknown"] == {}
    assert got["plan"][0]["ledger"] == "unclassified"
    entry = json.loads((tmp_path / "reaped.jsonl").read_text())
    assert entry["by"] == "close" and "--resume sid-101" in entry["resume"]


@pytest.mark.parametrize("status", ["busy", "shell", "waiting"])
def test_naming_a_session_at_work_never_closes_it(repo, tmp_path, status):
    s = _worker(repo, tmp_path, status=status)
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        **_closing(tmp_path, closed),
    )
    assert closed == [] and got["plan"][0]["keep_because"] == [f"it is {status}"]


def test_naming_a_protected_session_a_parent_or_the_caller_never_closes_it(
    repo, tmp_path
):
    lookout = _worker(repo, tmp_path, 1, name="cn-tw")
    me = _worker(repo, tmp_path, 2, name="me")
    parent = _worker(repo, tmp_path, 3, name="mgr")
    closed = []
    guard.close(
        ["cn-tw", "me", "mgr"],
        sessions=[lookout, me, parent],
        ctx=_ctx(
            settings=GuardSettings(protect=frozenset({"cn-tw"})),
            callers=frozenset({me.session_id}),
            parents=frozenset({"mgr"}),
            touched_cache=tmp_path / "c",
        ),
        **_closing(tmp_path, closed),
    )
    assert closed == []


def test_naming_a_session_with_unlanded_work_never_closes_it(repo, tmp_path):
    (repo / "wip.py").write_text("x")  # untracked, and this session's own write
    s = _worker(repo, tmp_path)
    with open(s.transcript, "a") as f:
        f.write(json.dumps(_wrote(repo / "wip.py")) + "\n")
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        **_closing(tmp_path, closed),
    )
    assert closed == [] and "unlanded" in got["plan"][0]["keep_because"][0]


def test_a_name_must_match_one_session_whole_never_a_prefix(repo, tmp_path):
    a = _worker(repo, tmp_path, 1, name="better-1")
    b = _worker(repo, tmp_path, 2, name="twin")
    c = _worker(repo, tmp_path, 3, name="twin")
    closed = []
    got = guard.close(
        ["better", "twin", "nobody", "sid-3"],
        sessions=[a, b, c],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        **_closing(tmp_path, closed),
    )
    assert closed == ["twin"]  # sid-3, by its whole id
    assert set(got["unknown"]) == {"better", "twin", "nobody"}
    assert "name one by its id" in got["unknown"]["twin"]


def test_a_named_close_is_not_capped_and_a_dry_run_closes_nothing(repo, tmp_path):
    sessions = [_worker(repo, tmp_path, i) for i in range(1, 4)]
    names = [s.label for s in sessions]
    closed = []
    kw = _closing(tmp_path, closed)
    kw["settings"] = GuardSettings(max_closes=1)
    ctx = _ctx(touched_cache=tmp_path / "c")
    dry = guard.close(names, apply=False, sessions=sessions, ctx=ctx, **kw)
    assert closed == [] and dry["would_close"] == names and not dry["applied"]
    guard.close(names, sessions=sessions, ctx=ctx, **kw)
    assert closed == names


def test_a_named_close_counts_unnamed_children_when_it_finds_parents(
    repo, tmp_path, monkeypatch
):
    seen = {}

    def context(**k):
        seen["names"] = {s.label for s in k["sessions"]}
        return _ctx(touched_cache=tmp_path / "c")

    monkeypatch.setattr(guard, "_context", context)
    sessions = [_worker(repo, tmp_path, 1, name="mgr"), _worker(repo, tmp_path, 2)]
    guard.close(["mgr"], apply=False, sessions=sessions, settings=GuardSettings())
    assert seen["names"] == {"mgr", "w2"}


def test_finished_sorts_what_passes_by_what_the_ledger_says(repo, tmp_path):
    done = _worker(repo, tmp_path, 1, name="done")
    quiet = _worker(repo, tmp_path, 2, name="quiet", said="Merged. Nothing needs you.")
    asks = _worker(repo, tmp_path, 3, name="asks")
    stale = _worker(repo, tmp_path, 4, name="stale")
    busy = _worker(repo, tmp_path, 5, name="busy", status="busy")
    verdicts = {
        **_done(done),
        **_done(stale, said_at="2025-01-01T00:00:00Z"),  # before its last prompt
        asks.session_id: {"group": "needs_you", "said_at": ""},
        busy.session_id: {"group": "safe_to_close", "said_at": "2099-01-01T00:00:00Z"},
    }
    got = guard.finished(
        sessions=[done, quiet, asks, stale, busy],
        settings=GuardSettings(),
        ctx=_ctx(verdicts=verdicts, touched_cache=tmp_path / "c"),
    )
    assert got["finished"] == [done.session_id]
    assert got["review"] == [quiet.session_id, stale.session_id]
    assert got["command"] == f"crowsnest close --all-homes -- {done.session_id}"
    rows = {r["session"]["name"]: r for r in got["plan"]}
    assert rows["quiet"]["last_words"] == "Merged. Nothing needs you."
    assert rows["asks"]["keep_because"] == ["its ledger says needs_you"]
    assert rows["busy"]["keep_because"] == ["it is busy"]
    assert [n for n, r in rows.items() if r["close"]] == ["done"]


def test_what_a_session_may_still_have_to_do_is_shown_and_decides_nothing(repo, tmp_path):
    from crowsnest.__main__ import _finished_page

    done = _worker(repo, tmp_path, 1, name="done")
    quiet = _worker(repo, tmp_path, 2, name="quiet", said="Merged.")
    busy = _worker(repo, tmp_path, 3, name="busy", status="busy")

    def finished(**given):
        return guard.finished(
            sessions=[done, quiet, busy],
            settings=GuardSettings(),
            ctx=_ctx(verdicts=_done(done), touched_cache=tmp_path / "c"),
            **given,
        )

    def look(session):
        if session is quiet:
            raise OSError("no store")
        return {
            "steps": [{"rule": "issues", "next": "close or label U"}],
            "unknown": ["V"],
        }

    plain, shown = finished(), finished(closeout=look)
    rows = {r["session"]["name"]: r.pop("closeout", None) for r in shown["plan"]}
    assert shown == plain and shown["finished"] == [done.session_id]
    assert rows["done"] == look(done) and rows["busy"] is None
    assert rows["quiet"]["error"] == "OSError: no store"

    page = _finished_page(finished(closeout=look))
    assert (
        "close or label U" in page
        and "1 that could not be told" in page
        and "no store" in page
    )
    assert "Maybe still to do" not in _finished_page(plain)


def test_finished_takes_its_idle_window_from_the_caller(repo, tmp_path):
    s = _worker(repo, tmp_path)
    ctx = _ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    kw = {"sessions": [s], "settings": GuardSettings(), "words": lambda s: ""}
    # The transcript's only turn is from 2026-01-01, so idle is measured from it: make
    # the clock two hours after it to test the window, not the fixture's date.
    ctx.now = guard._epoch("2026-01-01T02:00:00Z")
    assert guard.finished(ctx=ctx, **kw)["finished"] == []
    assert guard.finished(ctx=ctx, idle_hours=1, **kw)["finished"] == ["sid-101"]
    for bad in ("nan", -1):
        with pytest.raises(ValueError, match="idle hours"):
            guard.finished(ctx=ctx, idle_hours=bad, **kw)


def test_the_resume_line_always_names_the_sessions_home(tmp_path):
    # A terminal may export another account's CLAUDE_CONFIG_DIR, so even the default
    # home is stated.
    s = _session(transcript=str(tmp_path / ".claude" / "projects" / "p" / "sid.jsonl"))
    home = tmp_path / ".claude"
    assert guard.resume_line(s) == (
        f"cd /nowhere && CLAUDE_CONFIG_DIR={home.as_posix()} claude --remote-control -n worker "
        "--resume sid-101"
    )


def test_a_proposal_names_ids_so_a_reused_name_closes_nothing(repo, tmp_path):
    old = _worker(repo, tmp_path, 1, name="w")
    got = guard.finished(
        sessions=[old],
        settings=GuardSettings(),
        ctx=_ctx(verdicts=_done(old), touched_cache=tmp_path / "c"),
    )
    assert got["command"] == "crowsnest close --all-homes -- sid-1"
    # The old session exits and a fresh one takes its name before the person answers.
    new = _worker(repo, tmp_path, 2, name="w", status_since=NOW - 60)
    closed = []
    answer = guard.close(
        got["finished"],
        sessions=[new],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        **_closing(tmp_path, closed),
    )
    assert closed == [] and set(answer["unknown"]) == {"sid-1"}


def test_an_unnamed_sessions_label_is_not_a_name_to_close_it_by(repo, tmp_path):
    s = _worker(repo, tmp_path, name="", session_id="abcdef0123456789")
    closed = []
    got = guard.close(
        [s.label, "abcdef0123456789"[:12]],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        **_closing(tmp_path, closed),
    )
    assert closed == [] and len(got["unknown"]) == 2


def test_one_close_that_raises_never_stops_the_others(repo, tmp_path):
    sessions = [_worker(repo, tmp_path, i) for i in (1, 2)]
    tried = []

    def closer(s):
        tried.append(s.label)
        if s.pid == 1:
            raise ProcessLookupError("gone")
        return "closed"

    got = guard.close(
        [s.label for s in sessions],
        sessions=sessions,
        ctx=_ctx(touched_cache=tmp_path / "c"),
        settings=GuardSettings(),
        closer=closer,
        log_path=tmp_path / "reaped.jsonl",
    )
    assert tried == ["w1", "w2"]
    assert [c["result"] for c in got["closed"]] == [
        "not closed: ProcessLookupError: gone",
        "closed",
    ]
    assert len((tmp_path / "reaped.jsonl").read_text().splitlines()) == 2


def test_a_stale_all_clear_is_for_review_even_when_done_is_not_required(repo, tmp_path):
    s = _worker(repo, tmp_path)
    settings = GuardSettings(require_done=False)
    got = guard.finished(
        sessions=[s],
        settings=settings,
        ctx=_ctx(
            settings=settings,
            verdicts=_done(s, said_at="2025-01-01T00:00:00Z"),
            touched_cache=tmp_path / "c",
        ),
        words=lambda s: "",
    )
    assert got["finished"] == [] and got["review"] == [s.session_id]


def test_the_named_and_selector_checks_are_the_reapers_by_exclusion():
    assert guard.NAMED_CHECKS == (
        guard.check_protected,
        guard.check_resting,
        guard.check_prompt_empty,
        guard.check_nothing_unlanded,
    )
    assert guard.SELECT_CHECKS == tuple(
        c for c in guard.DFLT_CHECKS if c is not guard.check_ledger_done
    )
    assert guard.DFLT_CHECKS[-1] is guard.NAMED_CHECKS[-1] is guard.SELECT_CHECKS[-1]


# --------------------------------------------------------------------------------------
# Homes: which sessions a reap covers, and whether its verdicts cover the same ones
# (crowsnest#230: `--home iq` and `--home main` returned the same 106 sessions, and every
# session of the account the lookout does not run in read "unclassified")


@pytest.fixture
def two_accounts(tmp_path, monkeypatch):
    """Two accounts, a session each, a ledger each saying it is done, and a config naming
    both: ``a`` is the running process's own home, ``b`` the other account's."""
    homes = {}
    # Real, live pids (the roster behind triage checks them itself): this process and its parent.
    for pid, key in ((os.getpid(), "a"), (os.getppid(), "b")):
        home = tmp_path / key
        write_registry(
            home,
            registry_record(pid, f"sid-{key}", name=f"w-{key}", cwd=str(tmp_path)),
        )
        homes[key] = home
    ledgers = tmp_path / "ledgers"
    ledgers.mkdir(parents=True)
    for key in homes:
        (ledgers / f"w-{key}.md").write_text(f"state: done - everything merged ({key})\n")
    config = tmp_path / "config.toml"
    config.write_text(
        "\n".join(
            [f"[[homes]]\nname = '{k}'\npath = '{h}'\n" for k, h in homes.items()]
            + [f"[report]\nledger_dir = '{ledgers}'\n"]
        )
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(homes["a"]))
    monkeypatch.setattr(guard, "claude_alive", lambda pid, **kw: True)
    return config, homes


def _names(rows):
    return sorted(r["session"]["name"] for r in rows)


def test_a_home_name_is_resolved_and_a_reap_covers_that_home_alone(two_accounts):
    config, homes = two_accounts
    assert _names(guard.plan(config=config)) == ["w-a", "w-b"]
    assert _names(guard.plan(config=config, home="a")) == ["w-a"]
    assert _names(guard.plan(config=config, home="b")) == ["w-b"]
    assert _names(guard.plan(config=config, home=homes["b"])) == ["w-b"]
    assert guard.reap(config=config, home="b")["plan"][0]["session"]["name"] == "w-b"


def test_a_session_s_sweep_covers_its_own_home_unless_told_otherwise(
    two_accounts, monkeypatch
):
    """#181: a lookout of one account, asked to close what can be closed, closed 53
    sessions of the other. Run by a session, the closing verbs cover its own home;
    `--all-homes` widens them; from a shell or a timer they cover every home, as before."""
    config, homes = two_accounts
    shell = tools.reap(config=config)
    assert (
        _names(shell["plan"]) == ["w-a", "w-b"] and shell["scope"] == "every local home"
    )
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "the-lookout")
    own = tools.reap(config=config)
    assert _names(own["plan"]) == ["w-a"] and own["scope"].startswith("your own home")
    assert _names(tools.reap(config=config, all_homes=True)["plan"]) == ["w-a", "w-b"]
    assert _names(tools.reap(config=config, home="b")["plan"]) == ["w-b"]
    with pytest.raises(ValueError, match="not both"):
        tools.reap(config=config, home="b", all_homes=True)
    # By name: the other home's session is not found, and the answer says how to reach it.
    got = tools.close(["w-b"], apply=False, config=config)
    assert got["unknown"] and "--all-homes" in got["unknown"]["w-b"]
    got = tools.close(["w-b"], apply=False, config=config, all_homes=True)
    assert not got["unknown"]
    assert _names(tools.finished(config=config)["plan"]) == ["w-a"]


def test_the_close_lines_finished_proposes_cover_the_homes_it_read(
    two_accounts, monkeypatch
):
    """#181 review: a proposed line run by a session would look in that session's home
    only; it names the homes the list read, so it closes the same sessions anywhere."""
    config, homes = two_accounts
    asked = []
    monkeypatch.setattr(
        guard, "finished", lambda **kw: asked.append(kw["home"]) or {"command": ""}
    )
    tools.finished(config=config)  # a shell: every home
    tools.finished(config=config, home="b")
    monkeypatch.setenv("CLAUDECODE", "1")
    tools.finished(config=config)  # a session: its own home, by its path
    assert asked == [None, "b", str(homes["a"])]
    own = shlex.quote(str(Path(homes["a"]).resolve()))  # absolute, quoted (Windows too)
    assert [guard.close_scope(h) for h in asked] == [
        "--all-homes",
        "--home b",
        f"--home {own}",
    ]


def test_the_digests_finished_list_covers_every_home_whoever_asks(
    two_accounts, monkeypatch
):
    """#608 review: the digest's section 4 covers what its triage read; run by a session
    it must not narrow to that session's own home."""
    config, homes = two_accounts
    asked = []
    monkeypatch.setattr(
        guard, "finished", lambda **kw: asked.append(kw["home"]) or {"command": ""}
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(homes["a"]))
    monkeypatch.setenv("CLAUDECODE", "1")
    tools.digest(all_homes=True, with_finished=True, config=config)
    tools.digest(home="b", with_finished=True, config=config)
    assert asked == [None, "b"]


def test_the_cli_hands_all_homes_to_each_closing_verb(monkeypatch, capsys):
    """#608 review: the flag must reach `tools` from `reap`, `close` and `--finished`."""
    from crowsnest import __main__ as cli

    got = {}
    plan = {"plan": [], "would_close": [], "closed": [], "scope": "every local home"}

    def keep(name, answer):
        return lambda *a, **kw: got.setdefault(name, kw) and answer

    monkeypatch.setattr(cli.tools, "reap", keep("reap", plan))
    monkeypatch.setattr(
        cli.tools,
        "close",
        keep("close", {**plan, "unknown": {}, "applied": False, "children": []}),
    )
    monkeypatch.setattr(
        cli.tools,
        "finished",
        keep(
            "finished",
            {**plan, "finished": [], "review": [], "archivable": [], "command": ""},
        ),
    )
    cli.main(["reap", "--all-homes"])
    cli.main(["close", "--all-homes", "--dry-run", "x"])
    cli.main(["close", "--finished", "--all-homes"])
    assert {k: v["all_homes"] for k, v in got.items()} == dict.fromkeys(
        ("reap", "close", "finished"), True
    )
    assert "every local home" in capsys.readouterr().out


def test_an_unknown_home_name_is_an_error_not_a_relative_directory(two_accounts):
    config, _ = two_accounts
    with pytest.raises(ValueError, match="unknown profile 'c'"):
        guard.plan(config=config, home="c")


def test_the_verdicts_cover_the_account_the_reaper_is_not_running_in(two_accounts):
    """Both ledgers say done. Whatever else keeps them, no row may read "unclassified"."""
    config, _ = two_accounts
    for home in (None, "a", "b"):
        for row in guard.plan(config=config, home=home):
            kept = " ".join(row["keep_because"])
            assert "unclassified" not in kept, (home, row["session"]["name"], kept)
            assert "ledger does not say" not in kept, (home, row["session"]["name"], kept)


def test_the_memory_gate_still_counts_every_account(two_accounts):
    """A machine's memory is shared: the gate and the OOM pass do not take a home's scope."""
    config, homes = two_accounts
    got = guard._local_sessions(home=homes["a"], config=config, is_alive=lambda pid: True)
    assert sorted(s.name for s in got) == ["w-a", "w-b"]


# --- rewatch (#177): the watchdog wakes a lookout that is not watching -----------------


def _lookout(tmp_path, **kw):
    home = tmp_path / "home"
    write_registry(home, registry_record(os.getpid(), "s1", name="cn-tw", **kw))
    return home


def _rewatch(tmp_path, home, table, sent, **kw):
    return tools.rewatch(
        "cn-tw",
        home=home,
        table=table,
        deliver=lambda session, text: sent.append(text),
        state_path=tmp_path / "rewatch.json",
        events_path=tmp_path / "events.jsonl",
        **kw,
    )


def _rewatch_with(tmp_path, home, table, deliver):
    return tools.rewatch(
        "cn-tw",
        home=home,
        table=table,
        deliver=deliver,
        now=0.0,
        state_path=tmp_path / "rewatch.json",
        events_path=tmp_path / "events.jsonl",
    )


def test_rewatch_leaves_a_watching_lookout_alone(tmp_path):
    home, sent = _lookout(tmp_path), []
    me = os.getpid()
    table = [(me, 1, "claude"), (50, me, "sh -c"), (51, 50, "crowsnest watch --brief")]
    got = _rewatch(tmp_path, home, table, sent)
    assert got["action"] == "watching" and got["watchers"] == [51] and sent == []


def test_rewatch_wakes_an_idle_lookout_with_no_watcher_once(tmp_path, monkeypatch):
    from crowsnest import switchboard

    home, sent = _lookout(tmp_path), []
    monkeypatch.setattr(switchboard, "same_process", lambda s: True)
    table = [(os.getpid(), 1, "claude"), (60, 1, "crowsnest watch")]  # not its child
    assert _rewatch(tmp_path, home, table, sent, now=10_000.0)["action"] == "woken"
    assert len(sent) == 1
    assert _rewatch(tmp_path, home, table, sent, now=10_060.0)["action"] == "waited"
    assert len(sent) == 1
    assert (
        _rewatch(tmp_path, home, table, sent, now=10_000.0 + 3600)["action"] == "waited"
    )


def _down(monkeypatch):
    from crowsnest import switchboard

    monkeypatch.setattr(switchboard, "same_process", lambda s: True)
    return [(os.getpid(), 1, "claude")]


def test_rewatch_backs_off_then_gives_up_and_tells_the_owner_once(tmp_path, monkeypatch):
    """#629: 60 identical nudges in two days; now the gap doubles, then one push, then silence."""
    home, sent, pushed = _lookout(tmp_path), [], []
    table = _down(monkeypatch)
    kw = dict(notify=lambda t, b: pushed.append(t) or True, min_minutes=30, max_nudges=3)
    t, woken = 0.0, []
    for _ in range(500):  # a day and a half of 5-minute ticks
        got = _rewatch(tmp_path, home, table, sent, now=t, **kw)
        if got["action"] == "woken":
            woken.append(t)
        t += 300
    assert (
        woken == [0.0, 1800.0, 5400.0]
    )  # then the last nudge gets its 2h gap before the push  # gaps 30 and 60 minutes: they double
    assert len(sent) == 3 and "rewatch-decline cn-tw" in sent[0]
    assert pushed == ["crowsnest: lookout not watching"]  # escalated exactly once
    assert got["action"] == "gave_up"


def test_rewatch_an_unchanged_incident_gives_one_message(tmp_path, monkeypatch):
    """A watch that stays off is said once; the owner hears of it once, and not before 7.5 hours."""
    home, sent, pushed, now = _lookout(tmp_path), [], [], [0.0]
    down, me = _down(monkeypatch), os.getpid()
    up = [(me, 1, "claude"), (51, me, "crowsnest watch")]

    def ticks(table, hours):
        for _ in range(int(hours * 12)):  # one every 5 minutes
            _rewatch(
                tmp_path,
                home,
                table,
                sent,
                now=now[0],
                notify=lambda t, b: pushed.append(now[0]) or True,
            )
            now[0] += 300

    ticks(down, 72)
    assert len(sent) == 1 and pushed == [7.5 * 3600]
    ticks(up, 0.1)  # the watch came back, and went off again: another incident
    ticks(down, 72)
    assert len(sent) == 2 and len(pushed) == 2


def _days(tmp_path, home, table, *, ran, hours=48, start=300.0, **kw):
    """Ticks every 5 minutes, with ``ran(now, sent)`` the last run of a watch; when each message and push came."""
    sent, pushed, now = [], [], [start]
    for _ in range(hours * 12):
        _rewatch(tmp_path, home, table, type("At", (), {"append": lambda self, t: sent.append(now[0])})(), now=now[0],
                 last_ran=lambda s: ran(now[0], sent), notify=lambda t, b: pushed.append(now[0]) or True, **kw)  # fmt: skip
        now[0] += 300
    return [(t - start) / 3600 for t in sent], [(t - start) / 3600 for t in pushed]


def test_rewatch_a_watch_that_ran_between_two_ticks_allows_one_more_nudge(
    tmp_path, monkeypatch
):
    """`watch --once` can start, print and end between two ticks: no tick sees it run."""
    home, table = _lookout(tmp_path), _down(monkeypatch)
    once = lambda now, sent: 400.0 if now > 400 else 0.0  # noqa: E731
    assert _days(tmp_path, home, table, ran=once) == ([0.0, 0.5], [7.5])


def test_rewatch_a_watch_that_dies_after_every_nudge_gives_few_messages_and_one_push(
    tmp_path, monkeypatch
):
    home, table = _lookout(tmp_path), _down(monkeypatch)
    dies = lambda now, sent: sent[-1] + 20 if sent and now > sent[-1] else 0.0  # noqa: E731
    assert _days(tmp_path, home, table, ran=dies) == ([0.0, 0.5, 1.5, 3.5], [7.5])


def test_rewatch_a_run_out_of_sight_is_the_same_streak(tmp_path, monkeypatch):
    home, table = _lookout(tmp_path), _down(monkeypatch)
    assert _days(tmp_path, home, table, ran=lambda now, sent: now) == (
        [0.0, 0.5, 1.5, 3.5],
        [7.5],
    )


def _seen(tmp_path, home, up, *, every=300, hours=48, start=300.0, **kw):
    """Ticks that find a watcher when ``up(minutes since the last nudge, minutes since the
    start)``; the hours at which each message and push came."""
    me, sent, pushed = os.getpid(), [], []
    down = [(me, 1, "claude")]
    for i in range(hours * 3600 // every):
        now = start + i * every
        since = (now - sent[-1]) / 60 if sent else None
        got = _rewatch(
            tmp_path,
            home,
            [*down, (51, me, "crowsnest watch")] if up(since, i * every / 60) else down,
            [],
            now=now,
            last_ran=lambda s: 0.0,
            notify=lambda t, b, now=now: pushed.append(now) or True,
            **kw,
        )
        if got["action"] == "woken":
            sent.append(now)
    return [(t - start) / 3600 for t in sent], [(t - start) / 3600 for t in pushed]


@pytest.mark.parametrize("every", [60, 300])
def test_rewatch_a_watch_seen_after_every_nudge_that_dies_is_one_incident(
    tmp_path, monkeypatch, every
):
    """#833: each sighting began a new incident, so it was nudged at every other tick."""
    home, _ = _lookout(tmp_path), _down(monkeypatch)
    dies = lambda since, t: since is not None and 0 < since <= 5  # noqa: E731
    assert _seen(tmp_path, home, dies, every=every) == ([0.0, 0.5, 1.5, 3.5], [7.5])


def test_rewatch_a_watch_that_lasts_ends_the_incident(tmp_path, monkeypatch):
    home, _ = _lookout(tmp_path), _down(monkeypatch)
    # up for an hour from 0:05, and off from then on: a nudge at once, and its own push
    hour = lambda since, t: 5 <= t < 65  # noqa: E731
    assert _seen(tmp_path, home, hour, hours=24)[0] == [0.0, 65 / 60]
    # and so for one that prints, ends and is started again by itself: found off by a tick
    # while its lookout works on what it printed
    state = tmp_path / "rewatch.json"
    state.unlink()
    down = [(os.getpid(), 1, "claude")]
    up = [*down, (51, os.getpid(), "crowsnest watch --once")]
    assert _rewatch(tmp_path, home, down, [], now=300.0)["action"] == "woken"
    assert _rewatch(tmp_path, home, up, [], now=600.0)["action"] == "watching"
    working = _lookout(tmp_path / "working", status="busy")
    assert _rewatch(tmp_path, working, down, [], now=1500.0)["action"] == "busy"
    assert _rewatch(tmp_path, home, up, [], now=2500.0)["action"] == "watching"
    assert state.read_text() == "{}"


def test_rewatch_a_sighting_ends_a_decline_but_not_the_streak(tmp_path, monkeypatch):
    home, sent, state = _lookout(tmp_path), [], tmp_path / "rewatch.json"
    down = _down(monkeypatch)
    up = [*down, (51, os.getpid(), "crowsnest watch")]
    kw = dict(last_ran=lambda s: 0.0)
    act = lambda table, now: _rewatch(tmp_path, home, table, sent, now=now, **kw)["action"]  # noqa: E731  # fmt: skip
    assert act(down, 300.0) == "woken" and act(up, 600.0) == "watching"
    tools.rewatch_decline("cn-tw", "no", home=home, state_path=state, now=900.0)
    # seen before the decline, not since
    assert act(down, 9000.0) == "declined"
    assert act(up, 9300.0) == "watching"
    assert act(down, 9600.0) == "woken"  # the second of the same streak
    assert act(down, 9600.0 + 1800) == "waited"


def test_rewatch_after_the_push_a_short_sighting_starts_the_owners_time_again(
    tmp_path, monkeypatch
):
    """Told at 7.5 hours; the watch is back at 20 for 25 minutes, and off for good."""
    home, _ = _lookout(tmp_path), _down(monkeypatch)
    messages, pushes = _seen(tmp_path, home, lambda s, t: 1200 <= t < 1225)
    assert messages == [0.0, pytest.approx(20 + 25 / 60)]
    assert pushes == [7.5, 27.5]


def test_rewatch_a_sighting_too_short_to_last_keeps_the_record(tmp_path, monkeypatch):
    import json

    home, down = _lookout(tmp_path), _down(monkeypatch)
    up = [*down, (51, os.getpid(), "crowsnest watch")]
    _rewatch(tmp_path, home, down, [], now=300.0)
    for now, kept in ((600.0, True), (600.0 + 29 * 60, True), (600.0 + 30 * 60, False)):
        assert _rewatch(tmp_path, home, up, [], now=now)["action"] == "watching"
        assert ("cn-tw" in json.loads((tmp_path / "rewatch.json").read_text())) is kept


@pytest.mark.parametrize("story", ["declined", "a long turn", "asleep"])
def test_rewatch_a_healthy_watch_once_is_no_news_for_the_owner(
    tmp_path, monkeypatch, story
):
    """It ends to be read and is started again while its lookout is busy: long after the
    first nudge, the first such gap is no reason to push."""
    down = _down(monkeypatch)
    up = [*down, (51, os.getpid(), "crowsnest watch --once")]
    idle, busy = _lookout(tmp_path / "idle"), _lookout(tmp_path / "busy", status="busy")
    state, pushed = tmp_path / "rewatch.json", []

    def tick(home, table, minutes):
        return _rewatch(
            tmp_path,
            home,
            table,
            [],
            now=300.0 + minutes * 60,
            last_ran=lambda s: 0.0,
            notify=lambda t, b: pushed.append(minutes) or True,
        )["action"]

    assert tick(idle, down, 0) == "woken"
    if story == "declined":
        tools.rewatch_decline("cn-tw", "no", home=idle, state_path=state, now=900.0)
        assert tick(idle, down, 600) == "declined"
    back = {"declined": 1440, "a long turn": 440, "asleep": 5}[story]
    assert tick(idle, up, back) == "watching"
    if story == "asleep":
        back = 605  # ten hours later the machine wakes
    assert tick(busy, down, back + 10) == "busy"
    assert tick(idle, up, back + 12) == "watching"
    assert pushed == []


def test_rewatch_a_watch_seen_a_moment_ago_is_nudged_before_the_owner_is_told(
    tmp_path, monkeypatch
):
    """Off since 0, seen at 7:24, off and idle at 7:35: over the owner's 7.5 hours."""
    home, _ = _lookout(tmp_path), _down(monkeypatch)
    messages, pushes = _seen(tmp_path, home, lambda s, t: 444 <= t < 455)
    assert messages[:2] == [0.0, pytest.approx(455 / 60)]
    assert pushes and pushes[0] >= 444 / 60 + 0.5


def test_rewatch_a_clock_set_back_is_no_run(tmp_path, monkeypatch):
    home, table = _lookout(tmp_path), _down(monkeypatch)
    assert _days(tmp_path, home, table, ran=lambda now, sent: 9e9) == ([0.0], [7.5])


@pytest.mark.parametrize("ends", ["a run no tick saw", "a restart"])
def test_rewatch_after_a_decline_ends_it_is_not_said_at_every_tick(
    tmp_path, monkeypatch, ends
):
    import json

    home, table, sent, state = (
        _lookout(tmp_path),
        _down(monkeypatch),
        [],
        tmp_path / "rewatch.json",
    )
    _rewatch(tmp_path, home, table, sent, now=300.0)
    tools.rewatch_decline("cn-tw", "no", home=home, state_path=state, now=600.0)
    # a run after the nudge and before the decline does not end the decline
    assert (
        _rewatch(tmp_path, home, table, sent, now=8000.0, last_ran=lambda s: 500.0)[
            "action"
        ]
        == "declined"
    )
    ran = lambda now, sent: 700.0  # noqa: E731
    if ends == "a restart":
        state.write_text(
            json.dumps({"cn-tw": {**json.loads(state.read_text())["cn-tw"], "pid": 1}})
        )
        ran = lambda now, sent: 0.0  # noqa: E731
    messages, pushes = _days(tmp_path, home, table, ran=ran, start=9000.0)
    assert messages == [0.0] and len(pushes) == 1


def test_rewatch_reads_the_cursor_a_watch_leaves(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from crowsnest import watch

    me = SimpleNamespace(session_id="s1", pid=7, proc_start="Mon")
    assert watch.last_ran(me, folder=tmp_path) == 0
    marks = [
        ("a", {"session": "s1"}, 50),
        (
            "b",
            {"session": "before a clear", "session_pid": 7, "session_start": "Mon"},
            70,
        ),
        ("c", {"session": "s2", "session_pid": 7, "session_start": "Sun"}, 90),
    ]
    for name, mark, at in marks:
        watch.write_cursor(tmp_path / f"{name}.json", mark)
        os.utime(tmp_path / f"{name}.json", (at, at))
    (tmp_path / "d.json").write_text("half a docum")
    assert watch.last_ran(me, folder=tmp_path) == 70
    assert (
        watch.last_ran(
            SimpleNamespace(session_id="s9", pid=7, proc_start=""), folder=tmp_path
        )
        == 0
    )
    # and the watchdog looks there by itself
    home, table, sent = _lookout(tmp_path), _down(monkeypatch), []
    _rewatch(tmp_path, home, table, sent, now=1000.0)
    kept = watch.cursor_path("cn-tw")
    watch.write_cursor(kept, {"session": "s1"})
    os.utime(kept, (1100, 1100))
    assert _rewatch(tmp_path, home, table, sent, now=1000.0 + 1800)["action"] == "woken"


def test_rewatch_cli_passes_the_owners_wait(monkeypatch):
    import crowsnest.__main__ as cli

    got = {}
    monkeypatch.setattr(
        tools,
        "rewatch",
        lambda name, **kw: got.update(kw) or {"name": name, "action": "waited"},
    )
    cli.rewatch("cn-tw", owner_minutes=5.0)
    assert got["owner_minutes"] == 5.0


def test_rewatch_the_owner_hears_of_it_counted_from_the_first_nudge(
    tmp_path, monkeypatch
):
    home, sent, pushed = _lookout(tmp_path), [], []
    table = _down(monkeypatch)
    kw = dict(notify=lambda t, b: pushed.append(b) or True, max_nudges=2)
    acts = [
        _rewatch(tmp_path, home, table, sent, now=t, **kw)["action"]
        for t in (300.0, 2100.0, 27_000.0, 27_300.0)
    ]
    assert (
        acts == ["woken", "woken", "waited", "gave_up"] and "after 2 nudges;" in pushed[0]
    )
    import json

    state = (
        tmp_path / "rewatch.json"
    )  # as an older version wrote it: no "first", two nudges sent
    state.write_text(
        json.dumps({"cn-tw": {"last": 100.0, "count": 2, "pid": os.getpid()}})
    )
    acts = [
        _rewatch(tmp_path, home, table, sent, now=t, notify=lambda t, b: True)["action"]
        for t in (27_000.0, 27_100.0)
    ]
    assert acts == ["waited", "gave_up"] and len(sent) == 2
    state.write_text(
        json.dumps({"cn-tw": {"last": 100.0, "count": 2, "pid": os.getpid()}})
    )
    _rewatch(
        tmp_path, home, table, sent, now=9000.0, max_nudges=4
    )  # its first is then the last one known
    assert json.loads(state.read_text())["cn-tw"]["first"] == 100.0
    record = json.loads(state.read_text())["cn-tw"]
    state.write_text(
        json.dumps({"cn-tw": {**record, "pid": 1}})
    )  # the session restarted since
    assert _rewatch(tmp_path, home, table, sent, now=27_200.0)["action"] == "woken"
    state.unlink()  # no nudge asked for is still one
    acts = [
        _rewatch(tmp_path, home, table, sent, now=t, max_nudges=0)["action"]
        for t in (300.0, 9000.0)
    ]
    assert acts == ["woken", "waited"]
    state.write_text(
        '{"cn-tw": 300.0}'
    )  # a number alone, of long ago: its nudge is the first of a streak
    assert _rewatch(tmp_path, home, table, sent, now=90_000.0)["action"] == "woken"
    assert json.loads(state.read_text())["cn-tw"]["first"] == 90_000.0


def test_rewatch_a_restart_after_a_real_nudge_is_another_incident(tmp_path, monkeypatch):
    import json

    home, sent, table = _lookout(tmp_path), [], _down(monkeypatch)
    _rewatch(tmp_path, home, table, sent, now=0.0)
    assert (
        json.loads((tmp_path / "rewatch.json").read_text())["cn-tw"]["pid"] == os.getpid()
    )


def test_rewatch_last_nudge_gets_its_gap_before_the_push(tmp_path, monkeypatch):
    home, sent, pushed = _lookout(tmp_path), [], []
    table = _down(monkeypatch)
    kw = dict(notify=lambda t, b: pushed.append(t) or True, min_minutes=30, max_nudges=1,
              owner_minutes=0)  # fmt: skip
    _rewatch(tmp_path, home, table, sent, now=0.0, **kw)
    assert _rewatch(tmp_path, home, table, sent, now=300.0, **kw)["action"] == "waited"
    assert pushed == []
    assert _rewatch(tmp_path, home, table, sent, now=1800.0, **kw)["action"] == "gave_up"
    assert len(pushed) == 1


def test_rewatch_decline_during_delivery_is_not_overwritten(tmp_path, monkeypatch):
    home = _lookout(tmp_path)
    table = _down(monkeypatch)
    state = tmp_path / "rewatch.json"
    deliver = lambda session, text: tools.rewatch_decline(  # noqa: E731
        "cn-tw", "no", home=home, state_path=state
    )
    _rewatch_with(tmp_path, home, table, deliver)
    assert _rewatch(tmp_path, home, table, [], now=1e9)["action"] == "declined"


def test_rewatch_malformed_state_does_not_crash(tmp_path, monkeypatch):
    home, sent = _lookout(tmp_path), []
    table = _down(monkeypatch)
    (tmp_path / "rewatch.json").write_text('{"cn-tw": {"count": "x", "last": null}}')
    assert _rewatch(tmp_path, home, table, sent, now=5.0)["action"] == "woken"


def test_rewatch_decline_cli_takes_the_flag_the_nudge_names(tmp_path):
    import subprocess, sys

    out = subprocess.run(
        [sys.executable, "-m", "crowsnest", "rewatch-decline", "--help"],
        capture_output=True,
        text=True,
    )
    assert "--reason" in out.stdout, out.stdout + out.stderr


def test_rewatch_gap_is_capped(tmp_path, monkeypatch):
    home, sent = _lookout(tmp_path), []
    table = _down(monkeypatch)
    kw = dict(min_minutes=30, max_minutes=60, max_nudges=9, notify=lambda t, b: True)
    times = []
    for minute in range(0, 600, 10):
        if (
            _rewatch(tmp_path, home, table, sent, now=minute * 60.0, **kw)["action"]
            == "woken"
        ):
            times.append(minute)
    assert times[:4] == [0, 30, 90, 150]  # 30, 60, then capped at 60


def test_rewatch_a_failed_push_is_retried_next_tick(tmp_path, monkeypatch):
    home, sent, tries = _lookout(tmp_path), [], []
    table = _down(monkeypatch)
    kw = dict(
        max_nudges=1,
        notify=lambda t, b: tries.append(1) or len(tries) > 1,
        owner_minutes=0,
    )
    _rewatch(tmp_path, home, table, sent, now=0.0, **kw)
    for t in (1800.0, 1801.0, 1802.0):
        _rewatch(tmp_path, home, table, sent, now=t, **kw)
    assert len(tries) == 2 and len(sent) == 1


def test_rewatch_decline_silences_until_the_watch_state_changes(tmp_path, monkeypatch):
    home, sent = _lookout(tmp_path), []
    table = _down(monkeypatch)
    state = tmp_path / "rewatch.json"
    assert _rewatch(tmp_path, home, table, sent, now=0.0)["action"] == "woken"
    with pytest.raises(ValueError):
        tools.rewatch_decline("cn-tw", "  ", home=home, state_path=state)
    tools.rewatch_decline("cn-tw", "reaper: only if asked", home=home, state_path=state)
    for t in (4000.0, 90_000.0):
        got = _rewatch(tmp_path, home, table, sent, now=t)
        assert got["action"] == "declined" and "only if asked" in got["reason"]
    assert len(sent) == 1
    me = os.getpid()  # the watch comes back: the record is cleared
    up = [(me, 1, "claude"), (51, me, "crowsnest watch")]
    assert _rewatch(tmp_path, home, up, sent)["action"] == "watching"
    assert _rewatch(tmp_path, home, table, sent, now=100_000.0)["action"] == "woken"


def test_rewatch_a_restarted_session_is_nudged_afresh(tmp_path, monkeypatch):
    home, sent = _lookout(tmp_path), []
    table = _down(monkeypatch)
    state = tmp_path / "rewatch.json"
    tools.rewatch_decline("cn-tw", "no", home=home, state_path=state)
    import json

    data = json.loads(state.read_text())
    data["cn-tw"]["pid"] = 1  # recorded against another process
    state.write_text(json.dumps(data))
    assert _rewatch(tmp_path, home, table, sent, now=0.0)["action"] == "woken"


def test_rewatch_reads_the_old_state_file(tmp_path, monkeypatch):
    home, sent = _lookout(tmp_path), []
    table = _down(monkeypatch)
    (tmp_path / "rewatch.json").write_text('{"cn-tw": 10000.0}')
    assert _rewatch(tmp_path, home, table, sent, now=10_060.0)["action"] == "waited"
    assert _rewatch(tmp_path, home, table, sent, now=10_000.0 + 3600)["action"] == "woken"


def test_rewatch_never_wakes_on_doubt(tmp_path):
    sent = []
    busy = _lookout(tmp_path, status="busy")
    table = [(os.getpid(), 1, "claude")]
    assert _rewatch(tmp_path, busy, table, sent)["action"] == "busy"
    idle = tmp_path / "other"
    write_registry(idle, registry_record(os.getpid(), "s1", name="cn-tw"))
    assert _rewatch(tmp_path, idle, [], sent)["action"] == "unknown"
    assert tools.rewatch("nobody", home=idle, table=table)["action"] == "absent"
    assert sent == []


def test_another_sessions_leftovers_in_a_shared_checkout_do_not_keep_it(repo, tmp_path):
    """#198: one dirty file and one unmerged branch in a shared checkout kept every session
    that had ever touched it. Only the session's own work keeps it now."""
    (repo / "theirs.py").write_text("x")
    _git("branch", "b8-theirs", cwd=repo)
    _git("checkout", "-q", "b8-theirs", cwd=repo)
    (repo / "b8.txt").write_text("b8")
    _git("add", "b8.txt", cwd=repo)
    _git("commit", "-qm", "b8", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    t = _transcript(tmp_path, [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}])
    s = _session(cwd=str(repo), transcript=str(t))
    ctx = _ctx(verdicts=_done(s), touched_cache=tmp_path / "c", prs=lambda slug, b: [])
    rows = guard.plan(sessions=[s], ctx=ctx)
    assert rows[0]["close"], rows[0]["keep_because"]
    with open(t, "a") as f:
        f.write(json.dumps(_wrote(repo / "theirs.py", tool="Edit")) + "\n")
    rows = guard.plan(
        sessions=[s], ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "d")
    )
    assert not rows[0]["close"] and "theirs.py" in rows[0]["keep_because"][0]


# --------------------------------------------------------------------------------------
# The done signal (#303): a session's own claim, verified by the closing check


def _claim(s, tmp_path, *, at="2026-01-01T00:05:00Z", state="done — PR merged"):
    """``s``'s claim, made after its last prompt, with its ledger saying ``state``."""
    from crowsnest.ledger import ledger_path, update_ledger

    folder = tmp_path / "ledgers"
    update_ledger(s.name, ledger_dir=folder, state=state)
    _append(s, _call(f"crowsnest archivable {state[7:]}", at=at))
    return {
        s.session_id: {
            "session_id": s.session_id,
            "name": s.name,
            "ledger": str(ledger_path(s.name, ledger_dir=folder)),
            "state": state,
            "at": at,
        }
    }


def _append(s, *records):
    with open(s.transcript, "a") as f:
        f.writelines(json.dumps(record) + "\n" for record in records)


def _call(command, *, at, **inputs):
    from fixtures import assistant, tool_use

    block = tool_use("Bash", {"command": command, **inputs}, call_id=f"c-{at}")
    return assistant(at=at, blocks=[block])


def _own_dirt(repo, s, pid):
    (repo / f"wip{pid}.py").write_text("x")
    with open(s.transcript, "a") as f:
        f.write(json.dumps(_wrote(repo / f"wip{pid}.py")) + "\n")


LATER = "2026-01-01T02:00:00Z"  # two hours after the fixtures' only turn


def test_a_claim_is_archivable_only_when_the_closing_check_agrees(repo, tmp_path):
    clean = _worker(repo, tmp_path, 1, name="clean")
    dirty = _worker(repo, tmp_path, 2, name="dirty")
    _own_dirt(repo, dirty, 2)
    quiet = _worker(repo, tmp_path, 3, name="quiet")
    claims = {**_claim(clean, tmp_path), **_claim(dirty, tmp_path)}
    ctx = _ctx(claims=claims, touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)  # idle 2h: far from the reaper's 24h
    got = guard.archivable([clean, dirty, quiet], ctx=ctx)
    assert got[clean.session_id] == {"archivable": True, "why": ""}
    assert got[dirty.session_id]["archivable"] is False
    assert "unlanded" in got[dirty.session_id]["why"]
    assert quiet.session_id not in got  # it said nothing, so nothing is judged


def _no_transcript_reads(monkeypatch, seen):
    """Make every reader of a transcript's contents note its call in ``seen`` (#638)."""
    from crowsnest import activity, ownwork

    def noting(name, real):
        def read(*a, **k):
            seen.append(name)
            return real(*a, **k)

        return read

    for module, name in (
        (activity, "_read_activity"),
        (activity, "tail_records"),
        (ownwork, "own_work"),
        (guard, "_since_claim"),
        (guard, "_checkouts"),
        (guard, "_first_stamp"),
    ):
        monkeypatch.setattr(module, name, noting(name, getattr(module, name)))


def test_archive_marks_reuse_what_unchanged_transcripts_and_checkouts_gave(
    repo, tmp_path, monkeypatch
):
    clean = _worker(repo, tmp_path, 1, name="clean")
    dirty = _worker(repo, tmp_path, 2, name="dirty")
    _own_dirt(repo, dirty, 2)
    claims = {**_claim(clean, tmp_path), **_claim(dirty, tmp_path)}
    store: dict = {}

    def marks():
        ctx = _ctx(claims=claims, touched_cache=tmp_path / "c", derived=store)
        ctx.now = guard._epoch(LATER)
        return guard.archivable([clean, dirty], ctx=ctx)

    first = marks()
    assert first[clean.session_id]["archivable"] is True
    assert "unlanded" in first[dirty.session_id]["why"]
    seen: list = []
    _no_transcript_reads(monkeypatch, seen)
    assert marks() == first and seen == []  # nothing changed: stats only

    _append(clean, {"timestamp": "2026-01-01T00:06:00Z", "type": "system"})
    assert marks() == first
    assert "own_work" in seen and "_since_claim" in seen  # its transcript moved
    seen.clear()
    assert marks() == first and seen == []

    # An edit in the working tree, by anyone, moves no git metadata: a keep stays, a pass
    # (what shows a session archivable) is read again.
    (repo / "a.txt").write_text("someone else's edit\n")
    marks()
    assert seen.count("own_work") == 1
    _git("checkout", "a.txt", cwd=repo)
    seen.clear()

    # A commit moves the checkout's git metadata: the unlanded verdict is read again.
    _git("add", "wip2.py", cwd=repo)
    _git("commit", "-qm", "wip", cwd=repo)
    marks()
    assert seen.count("own_work") == 2  # both sessions work in that checkout


def test_archive_marks_read_again_once_the_reuse_window_passed(
    repo, tmp_path, monkeypatch
):
    s = _worker(repo, tmp_path, 1, name="w")
    claims = _claim(s, tmp_path)
    store: dict = {}
    ctx = _ctx(claims=claims, touched_cache=tmp_path / "c", derived=store)
    ctx.now = guard._epoch(LATER)
    guard.archivable([s], ctx=ctx)
    seen: list = []
    _no_transcript_reads(monkeypatch, seen)
    ctx.now += 2 * guard.UNLANDED_REUSE_S + 1
    ctx.memo.clear()
    guard.archivable([s], ctx=ctx)
    assert seen.count("own_work") == 1  # what no local file shows, seen in time
    assert "_since_claim" not in seen  # a reading of the transcript alone stays


def test_a_pass_is_reused_for_minutes_only(repo, tmp_path, monkeypatch):
    """What shows a session archivable is read again after PASS_REUSE_S: a pull request
    marked ready on GitHub changes no local file."""
    s = _worker(repo, tmp_path, 1, name="w")
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c", derived={})
    ctx.now = guard._epoch(LATER)
    assert guard.archivable([s], ctx=ctx)[s.session_id]["archivable"] is True
    seen: list = []
    _no_transcript_reads(monkeypatch, seen)
    ctx.now += guard.PASS_REUSE_S - 1
    guard.archivable([s], ctx=ctx)
    assert seen == []
    ctx.now += 2
    ctx.memo.clear()
    guard.archivable([s], ctx=ctx)
    assert seen.count("own_work") == 1


def test_kept_answers_unwritten_for_days_are_pruned(tmp_path):
    store = guard.derived_store(tmp_path)
    store["unlanded-" + "a" * 40] = {"why": None}
    store["claim-" + "b" * 40] = {"why": None}
    old = time.time() - guard.DERIVED_KEEP_S - 60
    os.utime(tmp_path / f"{'claim-' + 'b' * 40}.json", (old, old))
    assert guard.prune_derived(tmp_path) == 1
    assert sorted(store) == ["unlanded-" + "a" * 40]


def test_the_reaper_reads_afresh_whatever_the_roster_kept(repo, tmp_path, monkeypatch):
    s = _worker(repo, tmp_path, 1, name="w")
    claims = _claim(s, tmp_path)
    ctx = _ctx(claims=claims, touched_cache=tmp_path / "c", derived={})
    ctx.now = guard._epoch(LATER)
    guard.archivable([s], ctx=ctx)
    seen: list = []
    _no_transcript_reads(monkeypatch, seen)
    fresh = _ctx(claims=claims, touched_cache=tmp_path / "c")  # derived=None
    fresh.now = ctx.now
    guard.archivable([s], ctx=fresh)
    assert "own_work" in seen and "_since_claim" in seen


def test_a_roster_with_nothing_changed_reads_no_transcript(repo, tmp_path, monkeypatch):
    """#638: a full roster (tails, archive marks) whose sessions' transcripts did not
    change costs stats, never a parse."""
    from crowsnest import tools

    clean = _worker(repo, tmp_path, 1, name="clean")
    dirty = _worker(repo, tmp_path, 2, name="dirty")
    _own_dirt(repo, dirty, 2)
    claims = {**_claim(clean, tmp_path), **_claim(dirty, tmp_path)}
    given = []

    def context(**k):
        given.append(k.get("derived"))
        ctx = _ctx(claims=claims, touched_cache=tmp_path / "c", derived=k["derived"])
        ctx.now = guard._epoch(LATER)
        return ctx

    monkeypatch.setattr(tools, "sessions", lambda **k: [clean, dirty])
    monkeypatch.setattr(guard, "archive_context", context)
    monkeypatch.setattr(tools, "_session_model", lambda pid, **k: ("", ""))
    first = tools.roster(archive=True, home=tmp_path)
    assert given[0] is not None  # the roster hands its archive marks a store
    seen: list = []
    _no_transcript_reads(monkeypatch, seen)
    again = tools.roster(archive=True, home=tmp_path)
    assert seen == []
    marks = [r.get("archive") for r in again["sessions"]]
    assert marks == [r.get("archive") for r in first["sessions"]]
    assert marks[0]["archivable"] is True and marks[1]["archivable"] is False


def test_a_claim_is_withdrawn_by_a_later_prompt_a_new_state_or_another_writer(
    repo, tmp_path
):
    s = _worker(repo, tmp_path, 1, name="w")
    ctx = _ctx(touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    # Claimed before its last prompt: it was given work since.
    ctx.claims = _claim(s, tmp_path, at="2025-12-31T00:00:00Z")
    assert "prompted after" in guard.archive_state(s, ctx)["why"]
    # Its ledger's state was rewritten after the claim.
    ctx.claims = _claim(s, tmp_path)
    from crowsnest.ledger import update_ledger

    update_ledger("w", ledger_dir=tmp_path / "ledgers", state="working — new issue")
    assert "state has changed" in guard.archive_state(s, ctx)["why"]
    # A new session that took the name inherits nothing: claims are by session id.
    update_ledger("w", ledger_dir=tmp_path / "ledgers", state="done — PR merged")
    heir = _worker(repo, tmp_path, 2, name="w")
    assert guard.archive_state(heir, ctx) is None


def test_a_claim_waits_out_a_short_quiet_period(repo, tmp_path):
    s = _worker(repo, tmp_path, 1, name="w")
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch("2026-01-01T00:06:00Z")
    got = guard.archive_state(s, ctx)
    assert not got["archivable"] and "archivable after 15m" in got["why"]


def test_finished_lists_archivable_sessions_first_however_recent(repo, tmp_path):
    claimed = _worker(repo, tmp_path, 1, name="claimed")
    dirty = _worker(repo, tmp_path, 2, name="dirty")
    _own_dirt(repo, dirty, 2)
    quiet = _worker(repo, tmp_path, 3, name="quiet")
    ctx = _ctx(
        verdicts=_done(claimed, dirty),
        claims={**_claim(claimed, tmp_path), **_claim(dirty, tmp_path)},
        touched_cache=tmp_path / "c",
        settings=GuardSettings(idle_hours=1),
    )
    ctx.now = guard._epoch(LATER)
    got = guard.finished(
        sessions=[quiet, claimed, dirty],
        settings=GuardSettings(idle_hours=1),
        ctx=ctx,
        words=lambda s: "",
    )
    assert got["archivable"] == [claimed.session_id]
    assert got["archive_command"] == (
        f"crowsnest close --all-homes --archivable -- {claimed.session_id}"
    )
    assert got["finished"] == [claimed.session_id]
    assert got["command"] == ""  # closed through --archivable, which re-verifies
    assert got["review"] == [quiet.session_id]
    rows = {r["session"]["name"]: r for r in got["plan"]}
    assert [n for n, r in rows.items() if r["archivable"]] == ["claimed"]
    assert "unlanded" in rows["dirty"]["keep_because"][0]
    # Not idle long enough to be finished, but archivable all the same.
    ctx.memo.clear()
    young = guard.finished(sessions=[claimed], ctx=ctx, idle_hours=24, words=lambda s: "")
    assert young["archivable"] == [claimed.session_id] and young["finished"] == []


def test_closing_as_archivable_verifies_the_claim_again(repo, tmp_path):
    s = _worker(repo, tmp_path, 1, name="w")
    closed = []
    kw = _closing(tmp_path, closed)
    ctx = _ctx(claims=_claim(s, tmp_path, at="2025-12-31T00:00:00Z"))
    ctx.now = guard._epoch(LATER)
    got = guard.close([s.session_id], sessions=[s], ctx=ctx, archivable=True, **kw)
    assert closed == [] and "prompted after" in got["plan"][0]["keep_because"][0]
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    guard.close([s.session_id], sessions=[s], ctx=ctx, archivable=True, **kw)
    assert closed == ["w"]


def test_the_roster_marks_archivable_only_where_the_check_agrees(
    repo, tmp_path, monkeypatch
):
    from crowsnest import tools
    from crowsnest.__main__ import _archive_mark

    clean = _worker(repo, tmp_path, 1, name="clean")
    dirty = _worker(repo, tmp_path, 2, name="dirty")
    _own_dirt(repo, dirty, 2)
    quiet = _worker(repo, tmp_path, 3, name="quiet")
    ctx = _ctx(
        claims={**_claim(clean, tmp_path), **_claim(dirty, tmp_path)},
        touched_cache=tmp_path / "c",
    )
    ctx.now = guard._epoch(LATER)
    monkeypatch.setattr(tools, "sessions", lambda **k: [clean, dirty, quiet])
    monkeypatch.setattr(guard, "archive_context", lambda **k: ctx)
    monkeypatch.setattr(tools, "_session_model", lambda pid, **k: ("", ""))
    got = tools.roster(activity=False, archive=True, home=tmp_path)
    rows = {r["label"]: r for r in got["sessions"]}
    assert rows["clean"]["archive"] == {"archivable": True, "why": ""}
    assert rows["dirty"]["archive"]["archivable"] is False
    assert "archive" not in rows["quiet"] and "archive_error" not in got
    assert _archive_mark(rows["clean"]) == "[archivable] "
    assert _archive_mark(rows["dirty"]).startswith("[said archivable; kept: unlanded")
    assert _archive_mark(rows["quiet"]) == ""
    plain = tools.roster(activity=False, home=tmp_path)["sessions"]
    assert all("archive" not in r for r in plain)  # off unless asked: it runs git

    def broken(**k):
        raise ValueError("bad [guard] table")

    monkeypatch.setattr(guard, "archive_context", broken)
    got = tools.roster(activity=False, archive=True, home=tmp_path)
    assert "bad [guard] table" in got["archive_error"]  # the roster itself still answers
    assert all("archive" not in r for r in got["sessions"])


def test_saying_archivable_writes_the_state_and_a_claim_by_session_id(tmp_path):
    from crowsnest import tools
    from crowsnest.ledger import read_ledger

    store = {}
    me = {"session_id": "sid-9", "name": "w9"}
    doc = tools.archivable("PR #3 merged", ledger_dir=tmp_path, store=store, session=me)
    assert read_ledger("w9", ledger_dir=tmp_path)["fields"]["state"] == (
        "done — PR #3 merged"
    )
    assert store["sid-9"] == doc and doc["state"] == "done — PR #3 merged"
    for bad, kw in (
        ("not merged yet", {"session": me}),
        ("", {"session": {"session_id": "", "name": ""}}),
    ):
        with pytest.raises(ValueError):
            tools.archivable(bad, ledger_dir=tmp_path, store={}, **kw)
    assert read_ledger("w9", ledger_dir=tmp_path)["fields"]["state"].startswith("done")


def test_archivable_accepts_a_failure_handed_to_an_issue_and_names_the_word(tmp_path):
    """#322: true evidence is not reworded; a refusal names what tripped it."""
    from crowsnest import tools

    me = {"session_id": "sid-8", "name": "w8"}
    got = tools.archivable(
        "both landed; the night-time red is filed as #1892",
        ledger_dir=tmp_path,
        store={},
        session=me,
    )
    assert got["state"].startswith("done")
    with pytest.raises(ValueError, match="it says 'red'"):
        tools.archivable(
            "landed; red, will file an issue", ledger_dir=tmp_path, store={}, session=me
        )


@pytest.mark.parametrize(
    "evidence",
    [
        "PR #7 merged, CI green; no open PRs/worktrees left",
        "PR #7 merged; nothing owed to the owner",
    ],
)
def test_archivable_accepts_evidence_that_nothing_remains(tmp_path, evidence):
    """#656: "no open PRs" and "nothing owed to the owner" say nothing is left."""
    from crowsnest import tools

    me = {"session_id": "sid-7", "name": "w7"}
    got = tools.archivable(evidence, ledger_dir=tmp_path, store={}, session=me)
    assert got["state"] == f"done — {evidence}"


def test_archivable_names_what_remains_as_recorded_references(tmp_path):
    """#826: what waits elsewhere is named beside the evidence, which stays strict."""
    from crowsnest import tools
    from crowsnest.ledger import read_ledger
    from crowsnest.triage import from_ledger

    kw = {"ledger_dir": tmp_path, "session": {"session_id": "sid-6", "name": "w6"}}
    got = tools.archivable(
        "14 PRs merged, CI green",
        recorded="o/r#14, https://github.com/o/_private/issues/9",
        store={},
        **kw,
    )
    assert got["state"] == (
        "done — 14 PRs merged, CI green [recorded: o/r#14, o/_private#9]"
    )
    assert "asks" not in got
    verdict = from_ledger({}, read_ledger("w6", ledger_dir=tmp_path))
    assert verdict.group == "safe_to_close"

    store = {}
    for said in (
        "not merged yet",
        "all merged; one is held",
        "all merged; one is open",
        "all merged except one",
        "all merged apart from one",
        "one left to merge",
    ):
        with pytest.raises(ValueError, match="--recorded"):
            tools.archivable(said, recorded="o/r#14", store=store, **kw)
    for ref in ("#14", "the owner", "o/r", "o/r#0", "https://example.org/o/r/issues/1"):
        with pytest.raises(ValueError, match="not a whole issue or PR reference"):
            tools.archivable("PR #3 merged", recorded=ref, store=store, **kw)
    assert store == {}


def test_archivable_says_when_the_ledger_still_asks_the_person(tmp_path):
    """#826: a claim the ledger's own open question cancels is not left to look good."""
    from crowsnest import tools
    from crowsnest.ledger import update_ledger

    me = {"session_id": "sid-5", "name": "w5"}
    kw = {"ledger_dir": tmp_path, "store": {}, "session": me}
    update_ledger("w5", ledger_dir=tmp_path, open_questions="squash or rebase?")
    assert "squash or rebase?" in tools.archivable("PR #3 merged", **kw)["asks"]
    update_ledger("w5", ledger_dir=tmp_path, open_questions="none")
    assert "asks" not in tools.archivable("PR #3 merged", **kw)


def test_input_after_a_claim_withdraws_it(repo, tmp_path):
    from fixtures import user

    after = "2026-01-01T00:07:00Z"
    shapes = {
        "peer": user(
            "<cross-session-message from='x'>also deploy</cross-session-message>",
            at=after,
            isMeta=True,
        ),
        "queued": {
            "type": "attachment",
            "timestamp": after,
            "attachment": {"type": "queued_command", "prompt": "wait for my answer"},
        },
        "notice": {
            "type": "attachment",
            "timestamp": after,
            "attachment": {"type": "queued_command", "prompt": "<task-notification>"},
        },
    }
    for pid, (shape, record) in enumerate(shapes.items(), start=1):
        s = _worker(repo, tmp_path, pid, name=shape)
        ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
        ctx.now = guard._epoch(LATER)
        assert guard.archive_state(s, ctx)["archivable"], shape
        _append(s, record)
        got = guard.archive_state(s, ctx)
        assert "given input after" in got["why"], shape
    # The harness's compaction summary restates the session, and asks nothing (#721); a
    # prompt after it still withdraws the claim.
    s = _worker(repo, tmp_path, 8, name="compacted")
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    summary = "This session is being continued from a previous conversation that ran out"
    _append(s, user(summary, at=after, isCompactSummary=True))
    assert guard.archive_state(s, ctx)["archivable"]
    _append(s, user("also deploy", at="2026-01-01T00:08:00Z"))
    assert not guard.archive_state(s, ctx)["archivable"]
    # A notice that is only quoted, by the summary, a tool's output or the session, or
    # the queue's copy of one, is not a job's report.
    s = _worker(repo, tmp_path, 10, name="compacted-at-work")
    _append(s, _call("sleep 999", at="2026-01-01T00:04:00Z", run_in_background=True))
    _append(s, user(f"{summary} <task-notification>", at=after, isCompactSummary=True))
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    assert "background job" in guard.archive_state(s, ctx)["why"]
    at, tag = "2026-01-01T00:04:30Z", "<task-notification>"
    result = [{"type": "tool_result", "tool_use_id": "x", "content": tag}]
    for quoted in (
        {"type": "user", "message": {"role": "user", "content": result}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": tag}]}},
        {"type": "queue-operation", "operation": "enqueue", "content": tag},
    ):
        _append(s, {**quoted, "timestamp": at})
    assert "background job" in guard.archive_state(s, ctx)["why"]
    # A hook's own note is not input: only the marks above make an isMeta record one.
    s = _worker(repo, tmp_path, 9, name="hooked")
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    _append(s, user("<system-reminder>hook ok</system-reminder>", at=after, isMeta=True))
    assert guard.archive_state(s, ctx)["archivable"]


def test_a_claim_with_a_background_job_unreported_is_kept(repo, tmp_path):
    s = _worker(repo, tmp_path, 1, name="w")
    _append(s, _call("sleep 999", at="2026-01-01T00:04:00Z", run_in_background=True))
    ctx = _ctx(claims=_claim(s, tmp_path), touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    assert "background job" in guard.archive_state(s, ctx)["why"]


def test_a_claim_not_made_by_the_sessions_own_turn_is_kept(repo, tmp_path):
    # A subagent or a child process shares the session id, not its transcript.
    s = _worker(repo, tmp_path, 1, name="w")
    claims = _claim(s, tmp_path)
    claims[s.session_id]["at"] = "2026-01-01T00:30:00Z"  # far from the shell call
    ctx = _ctx(claims=claims, touched_cache=tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    assert "not made by its own turn" in guard.archive_state(s, ctx)["why"]


def test_a_withdrawn_claim_is_not_done_for_the_reaper_either(repo, tmp_path):
    from fixtures import user

    s = _worker(repo, tmp_path, 1, name="w")
    claims = _claim(s, tmp_path)
    _append(s, user("<agent-message>more</agent-message>", at=LATER, isMeta=True))
    ctx = _ctx(verdicts=_done(s), claims=claims, touched_cache=tmp_path / "c")
    ctx.now = guard._epoch("2026-01-03T00:00:00Z")
    rows = guard.plan(sessions=[s], ctx=ctx)
    assert not rows[0]["close"]
    assert "given input after" in rows[0]["keep_because"][0]


def test_a_runs_why_is_logged_with_each_close_and_reaped_reads_it_back(tmp_path):
    """The nightly and memory timers say why they ran; `reaped` is what the brief reads."""
    log = tmp_path / "reaped.jsonl"
    s = _session(name="done-one")
    closed = guard._close_each(
        [s],
        settings=GuardSettings(),
        closer=lambda s: "closed",
        log_path=log,
        by="reap",
        why="memory",
    )
    assert closed[0]["why"] == "memory"
    old = {**closed[0], "at": "2000-01-01T00:00:00Z"}
    failed = {**closed[0], "name": "stuck", "result": "not closed: woke up"}
    with log.open("a") as f:
        f.write(json.dumps(old) + "\n" + json.dumps(failed) + "\nnot json\n")
    got = guard.reaped(hours=24, log_path=log)
    assert [c["name"] for c in got["closed"]] == ["done-one"]
    assert [c["name"] for c in got["not_closed"]] == ["stuck"]
    from crowsnest.__main__ import reaped_line

    assert reaped_line(got, hours=24) == (
        "1 session closed in the last 24h: 1 by the reaper (memory); 1 could not be closed."
    )


def test_a_close_without_why_writes_the_entry_it_always_wrote(tmp_path):
    log = tmp_path / "reaped.jsonl"
    guard._close_each(
        [_session()], settings=GuardSettings(), closer=lambda s: "closed",
        log_path=log, by="close",
    )  # fmt: skip
    assert "why" not in json.loads(log.read_text())


# --- coverage lane: what a close does when it cannot be sure -------------------------


def test_a_session_that_does_not_exit_is_reported_and_never_forced():
    s = _session()
    killed = []
    got = guard.sigterm_closer(
        s,
        reread=lambda _: _rec(s),
        kill=lambda pid, sig: killed.append((pid, sig)),
        is_alive=lambda p: True,
        wait=0.0,
    )
    assert got.startswith("signalled, but it had not exited")
    assert killed == [(s.pid, guard.signal.SIGTERM)]  # one SIGTERM, never a SIGKILL


def test_the_registry_record_is_re_read_from_the_sessions_home(tmp_path):
    home = tmp_path / "home"
    transcript = home / "projects" / "-w" / "t.jsonl"
    s = _session(transcript=str(transcript))
    assert guard._record(s) is None  # no record at all
    (home / "sessions").mkdir(parents=True)
    (home / "sessions" / f"{s.pid}.json").write_text("{broken")
    assert guard._record(s) is None  # unreadable
    (home / "sessions" / f"{s.pid}.json").write_text('{"sessionId": "x"}')
    assert guard._record(s) == {"sessionId": "x"}


def test_a_transcripts_first_timestamp_is_read_from_its_first_lines(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text('{"a": 1}\n{"timestamp": "2026-12-01T00:00:00Z"}\n')
    assert guard._first_stamp(path) == guard._epoch("2026-12-01T00:00:00Z")
    path.write_text('{"a": 1}\n')
    assert guard._first_stamp(path) is None
    assert guard._first_stamp(tmp_path / "missing.jsonl") is None


def test_the_sequential_walk_reports_progress_in_order():
    sessions = [_session(pid=p) for p in (1, 2, 3)]
    seen = []
    out = guard._reasons_each(
        sessions,
        object(),
        [lambda s, ctx: f"keep {s.pid}"],
        workers=1,
        timeout=None,
        progress=lambda n, total: seen.append((n, total)),
    )
    assert out == [["keep 1"], ["keep 2"], ["keep 3"]]
    assert seen == [(1, 3), (2, 3), (3, 3)]


def test_a_check_that_blows_up_in_a_worker_keeps_the_session():
    def explode(s, ctx):
        raise KeyboardInterrupt("not an Exception")  # BaseException: still kept

    ok, bad = _session(pid=1), _session(pid=2)
    out = guard._reasons_each(
        [ok, bad],
        object(),
        [lambda s, ctx: explode(s, ctx) if s.pid == 2 else None],
        workers=2,
        timeout=5.0,
    )
    assert out[0] == [] and "checks could not tell" in out[1][0]


def test_a_session_whose_checks_hang_is_kept_and_the_queue_goes_on():
    import threading

    release = threading.Event()

    def check(s, ctx):
        if s.pid == 1:
            release.wait(5)  # a stuck git call
        return None

    sessions = [_session(pid=1), _session(pid=2)]
    try:
        out = guard._reasons_each(sessions, object(), [check], workers=1, timeout=0.2)
    finally:
        release.set()
    assert out[0] and out[0][0].startswith(guard.TIMED_OUT)  # kept, never closed
    assert out[1] == []  # the replacement worker took the next one


# --------------------------------------------------------------------------------------
# close --with-children (#381)


class _Edge:
    def __init__(self, parent, child, child_id="", parent_id=""):
        self.parent, self.child = parent, child
        self.child_session_id, self.parent_session_id = child_id, parent_id


def _family(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    kid = _worker(repo, tmp_path, 2, name="kid")
    grandkid = _worker(repo, tmp_path, 3, name="grandkid")
    edges = [
        _Edge("mgr", "kid", kid.session_id, mgr.session_id),
        _Edge("kid", "grandkid", grandkid.session_id, kid.session_id),
    ]
    return mgr, kid, grandkid, edges


def _family_ctx(tmp_path, edges, live):
    names = {s.label for s in live}
    return _ctx(
        parents=frozenset(e.parent for e in edges if e.child in names),
        # every session but the named parent has said it is done
        verdicts=_done(*[s for s in live if s.label != "mgr"]),
        touched_cache=tmp_path / "c",
    )


def test_a_parent_is_kept_without_the_option_even_when_its_children_would_close(
    repo, tmp_path
):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid, grandkid]
    closed = []
    got = guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        **_closing(tmp_path, closed),
    )
    assert closed == [] and "children" not in got


def test_with_children_closes_the_children_deepest_first_then_the_parent(repo, tmp_path):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid, grandkid]
    closed = []
    got = guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid", "kid", "mgr"]
    assert got["children"] == ["grandkid", "kid"]
    assert [c["name"] for c in got["closed"]] == closed


def test_a_child_a_check_keeps_stays_and_keeps_its_parent(repo, tmp_path):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    busy = _worker(repo, tmp_path, 2, name="kid", status="busy")
    live = [mgr, busy, grandkid]
    closed = []
    got = guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid"]  # the busy child and so its parent stay
    kept = {
        r["session"]["name"]: r["keep_because"] for r in got["plan"] if not r["close"]
    }
    assert "kid" in kept and "mgr" in kept


def test_a_child_name_two_sessions_answer_to_is_never_guessed(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    one = _worker(repo, tmp_path, 2, name="kid")
    two = _worker(repo, tmp_path, 3, name="kid")
    edges = [_Edge("mgr", "kid")]  # an edge that names no id is never matched by name
    live = [mgr, one, two]
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []  # neither kid is closed, and so mgr stays


def test_a_dry_run_with_children_plans_the_whole_tree_and_closes_nothing(repo, tmp_path):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid, grandkid]
    closed = []
    got = guard.close(
        ["mgr"],
        apply=False,
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == [] and got["closed"] == []
    assert got["would_close"] == ["grandkid", "kid", "mgr"]


def test_a_child_whose_close_fails_keeps_its_parent_open(repo, tmp_path):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid]
    edges = edges[:1]
    closed = []

    def closer(s):
        closed.append(s.label)
        return "not closed: it woke up" if s.label == "kid" else "closed"

    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        closer=closer,
        log_path=tmp_path / "reaped.jsonl",
        settings=GuardSettings(),
    )
    assert closed == ["kid"]  # mgr was never offered to the closer


def test_a_new_session_that_took_a_gone_childs_name_is_not_its_child(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    stranger = _worker(repo, tmp_path, 2, name="kid")  # not the session the edge names
    edges = [_Edge("mgr", "kid", "sid-long-gone", mgr.session_id)]
    live = [mgr, stranger]
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert "kid" not in closed


def test_an_edge_from_another_session_of_the_parents_name_does_not_count(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    kid = _worker(repo, tmp_path, 2, name="kid")
    edges = [_Edge("mgr", "kid", kid.session_id, "sid-other-mgr")]
    live = [mgr, kid]
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert "kid" not in closed


def test_a_child_the_person_did_not_name_keeps_the_reapers_ledger_check(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    needy = _worker(repo, tmp_path, 3, name="needy")
    edges = [
        _Edge("mgr", "needy", needy.session_id, mgr.session_id),
    ]
    live = [mgr, needy]
    ctx = _ctx(
        parents=frozenset({"mgr"}),
        verdicts={
            needy.session_id: {"group": "needs_you", "said_at": "2099-01-01T00:00:00Z"},
        },
        touched_cache=tmp_path / "c",
    )
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=ctx,
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []  # the child's own ledger says needs_you, and so its parent stays


def test_the_contexts_own_parents_survive_the_option(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    closed = []
    guard.close(
        ["mgr"],
        sessions=[mgr],
        ctx=_ctx(parents=frozenset({"mgr"}), touched_cache=tmp_path / "c"),
        with_children=True,
        edges=lambda: [],
        **_closing(tmp_path, closed),
    )
    assert closed == []


def test_naming_a_parent_and_its_child_together_closes_the_child_then_the_parent(
    repo, tmp_path
):
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid]
    edges = edges[:1]
    closed = []
    guard.close(
        ["mgr", "kid"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["kid", "mgr"]


def test_a_session_reached_by_two_paths_closes_at_its_deepest_layer(repo, tmp_path):
    a = _worker(repo, tmp_path, 1, name="a")
    b = _worker(repo, tmp_path, 2, name="b")
    c = _worker(repo, tmp_path, 3, name="c")
    edges = [
        _Edge("a", "b", b.session_id, a.session_id),
        _Edge("a", "c", c.session_id, a.session_id),
        _Edge("b", "c", c.session_id, b.session_id),
    ]
    live = [a, b, c]
    closed = []
    guard.close(
        ["a"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["c", "b", "a"]


def test_an_edge_that_names_no_parent_id_does_not_count(repo, tmp_path):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    kid = _worker(repo, tmp_path, 2, name="kid")
    edges = [_Edge("mgr", "kid", kid.session_id)]
    live = [mgr, kid]
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []


def _live_ctx(tmp_path, edges, live, **kw):
    """A context as the reaper builds it: parents by name and by id, over every live
    session of the machine (``live``), not only the ones a run may close."""
    pairs = guard._pairs(live)
    kw.setdefault("touched_cache", tmp_path / "c")
    return _ctx(parents=guard._live_parents(edges, pairs), live=pairs, **kw)


@pytest.mark.parametrize("with_children", [False, True])
def test_a_parent_renamed_since_it_spawned_is_kept_for_its_live_child(
    repo, tmp_path, with_children
):
    """The edge says ``mgr``; the session is ``boss`` now (#42): its id still matches."""
    boss = _worker(repo, tmp_path, 1, name="boss")
    kid = _worker(repo, tmp_path, 2, name="kid", status="busy")
    edges = [_Edge("mgr", "kid", kid.session_id, boss.session_id)]
    live = [boss, kid]
    closed = []
    guard.close(
        ["boss"],
        sessions=live,
        ctx=_live_ctx(tmp_path, edges, live, verdicts=_done(boss)),
        with_children=with_children,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []


def test_a_parent_is_kept_for_a_live_child_in_another_home(repo, tmp_path):
    """``--home`` narrows what may close, never what is live: the child runs under
    another account on this machine, so its parent stays (#529)."""
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    kid = _worker(repo, tmp_path, 2, name="kid", status="busy")
    edges = [_Edge("mgr", "kid", kid.session_id, mgr.session_id)]
    closed = []
    guard.close(
        ["mgr"],
        sessions=[mgr],
        ctx=_live_ctx(tmp_path, edges, [mgr, kid], verdicts=_done(mgr)),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []


def test_a_parent_whose_children_this_run_closed_still_closes(repo, tmp_path):
    """The recompute frees a parent once its children are closed, from the run's own
    live set (so the fix above does not keep every parent for good)."""
    mgr, kid, grandkid, edges = _family(repo, tmp_path)
    live = [mgr, kid, grandkid]
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=_live_ctx(tmp_path, edges, live, verdicts=_done(*live)),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid", "kid", "mgr"]


def test_live_parents_reads_a_child_by_name_or_by_id():
    edges = [_Edge("mgr", "old-name", "kid-id", "mgr-id"), _Edge("a", "b")]
    assert guard._live_parents(edges, {("new-name", "kid-id")}) == {"mgr", "mgr-id"}
    assert guard._live_parents(edges, {("b", "b-id")}) == {"a"}
    assert guard._live_parents(edges, {("nobody", "x")}) == frozenset()
    assert guard._every_parent(edges) == {"mgr", "mgr-id", "a"}


@pytest.mark.parametrize("with_live", [True, False])
def test_closing_one_child_keeps_the_parent_of_a_live_namesake(repo, tmp_path, with_live):
    """Names are not unique: two children named ``worker``, one closable and one busy
    behind an older spawn line with no ids. Closing the first must not free ``mgr``."""
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    done = _worker(repo, tmp_path, 2, name="worker")
    busy = _worker(repo, tmp_path, 3, name="worker", status="busy")
    edges = [
        _Edge("mgr", "worker", done.session_id, mgr.session_id),
        _Edge("mgr", "worker"),
    ]
    live = [mgr, done, busy]
    ctx = (
        _live_ctx(tmp_path, edges, live, verdicts=_done(mgr, done))
        if with_live
        else _ctx(
            parents=frozenset({"mgr"}),
            verdicts=_done(mgr, done),
            touched_cache=tmp_path / "c",
        )
    )
    closed = []
    guard.close(
        ["mgr"],
        sessions=live,
        ctx=ctx,
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["worker"]


def test_homes_that_cannot_be_read_keep_every_parent(repo, tmp_path, monkeypatch):
    """Any failure reading the other homes is doubt, and on doubt the parent stays."""

    def boom(**kw):
        raise OverflowError("a record's pid is out of range")

    monkeypatch.setattr(guard, "_local_sessions", boom)
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    pairs, why = guard._live_pairs([mgr], config=None)
    assert pairs == guard._pairs([mgr]) and why == "OverflowError"
    edges = [_Edge("mgr", "kid", "kid-id", mgr.session_id)]
    closed = []
    guard.close(
        ["mgr"],
        sessions=[mgr],
        ctx=_ctx(
            parents=guard._every_parent(edges),
            live=pairs,
            live_error=why,
            verdicts=_done(mgr),
            touched_cache=tmp_path / "c",
        ),
        with_children=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == []


# --------------------------------------------------------------------------------------
# peek= on the surfaces (#381): another host's pane reader reaches the checks and the closer


def _typed(_session):
    return PANE_WITH.format("half-written instructions")


def test_close_reads_the_prompt_box_through_the_peek_it_is_given(repo, tmp_path):
    s = _worker(repo, tmp_path)
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        peek=_typed,
        **_closing(tmp_path, closed),
    )
    assert closed == []
    assert any("unsent" in r for r in got["plan"][0]["keep_because"])


def test_a_peek_replaces_the_contexts_own_reader(repo, tmp_path):
    s = _worker(repo, tmp_path)
    closed = []
    guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c", peek=lambda _s: PANE_WITH.format("")),
        peek=_typed,
        **_closing(tmp_path, closed),
    )
    assert (
        closed == []
    )  # the given reader saw the typed text, not the context's empty box


def test_without_a_peek_the_contexts_reader_stands(repo, tmp_path):
    s = _worker(repo, tmp_path)
    closed = []
    guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c", peek=lambda _s: PANE_WITH.format("")),
        **_closing(tmp_path, closed),
    )
    assert closed == ["w101"]


def test_plan_and_finished_read_through_the_peek(repo, tmp_path):
    s = _worker(repo, tmp_path)
    ctx = _ctx(touched_cache=tmp_path / "c", verdicts=_done(s))
    rows = guard.plan(sessions=[s], ctx=ctx, peek=_typed)
    assert rows[0]["close"] is False
    assert any("unsent" in r for r in rows[0]["keep_because"])
    got = guard.finished(sessions=[s], ctx=ctx, peek=_typed)
    assert s.session_id not in got["finished"]
    quiet = guard.finished(sessions=[s], ctx=ctx, peek=lambda _s: PANE_WITH.format(""))
    assert s.session_id in quiet["finished"]


def test_the_default_closer_re_reads_the_pane_through_the_given_peek(
    tmp_path, monkeypatch
):
    seen = []
    monkeypatch.setattr(
        guard,
        "sigterm_closer",
        lambda session, **kw: seen.append(kw["peek"](session)) or "kept: test",
    )
    guard._close_each(
        [_session(1)],
        settings=GuardSettings(),
        closer=None,
        log_path=tmp_path / "reaped.jsonl",
        by="test",
        peek=_typed,
    )
    assert "half-written" in seen[0]


def test_the_tools_surfaces_hand_the_peek_on(monkeypatch):
    got = {}
    for name in ("close", "reap", "finished"):
        monkeypatch.setattr(
            guard, name, lambda *a, _n=name, **kw: got.setdefault(_n, kw) or {}
        )

    def read(_s):
        return None

    tools.close(["x"], peek=read)
    tools.reap(peek=read)
    tools.finished(peek=read)
    assert all(got[n]["peek"] is read for n in ("close", "reap", "finished"))


# --------------------------------------------------------------------------------------
# close --include-shell (#532): a finished session left running a command


def test_include_shell_closes_a_named_session_running_a_command_once_its_ledger_says_done(
    repo, tmp_path
):
    s = _worker(repo, tmp_path, status="shell")
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c"),
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == ["w101"] and got["plan"][0]["close"]


def test_include_shell_keeps_a_session_running_a_command_whose_ledger_is_not_done(
    repo, tmp_path
):
    s = _worker(repo, tmp_path, status="shell")
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),  # no verdict: unclassified
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == []
    assert got["plan"][0]["keep_because"][0].startswith("it is running a command and ")


def _shell_row(label="w101", sid="s-shell"):
    return {
        "session_id": sid,
        "label": label,
        "status": "shell",
        "activity": {"in_flight": ["Bash: cat"]},
    }


def test_triage_calls_a_session_running_a_command_working_whatever_its_ledger_says(
    tmp_path,
):
    """Why #532 needed its own verdict: the registry outranks the ledger."""
    from crowsnest.ledger import update_ledger
    from crowsnest.triage import classify_row

    page = update_ledger("w101", state="done — PR #1 merged", ledger_dir=tmp_path)
    assert classify_row(_shell_row(), ledger=page)["group"] == "working"


def test_ledger_only_verdicts_read_a_shell_sessions_ledger_not_its_status(tmp_path):
    from crowsnest.ledger import update_ledger

    update_ledger("w101", state="done — PR #1 merged", ledger_dir=tmp_path)
    got = guard.ledger_only_verdicts([_shell_row()], ledger_dir=tmp_path)
    assert got["s-shell"]["group"] == "safe_to_close"
    assert got["s-shell"]["said_at"]  # the state's own stamp, so the reaper can date it


def test_ledger_only_verdicts_never_guess_done_from_silence(tmp_path):
    got = guard.ledger_only_verdicts([_shell_row()], ledger_dir=tmp_path)
    assert got["s-shell"]["group"] == "unclassified"
    assert guard.ledger_only_verdicts([], ledger_dir=tmp_path) == {}


def test_include_shell_reads_the_ledgers_verdict_not_triages_working(repo, tmp_path):
    """The real run's shape (#532): triage says `working` for a session running a
    command; its ledger says done. Before the fix it was kept as "(working)" forever."""
    s = _worker(repo, tmp_path, status="shell")
    working = {s.session_id: {"group": "working", "said_at": "", "source": "registry"}}
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(
            verdicts=working, ledger_verdicts=_done(s), touched_cache=tmp_path / "c"
        ),
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == ["w101"] and got["plan"][0]["close"]


def test_include_shell_keeps_a_command_started_after_the_all_clear(repo, tmp_path):
    from datetime import datetime, timezone

    """Adversarial review: the session wrote done, then started a command it will act
    on (a deploy, a watch); the all-clear never covered it."""
    s = _worker(repo, tmp_path, status="shell", status_since=NOW - 60)
    said = datetime.fromtimestamp(NOW - 3600, timezone.utc).isoformat()
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(
            verdicts=_done(s),
            ledger_verdicts=_done(s, said_at=said),
            touched_cache=tmp_path / "c",
        ),
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == []
    assert "older than the command it is running" in got["plan"][0]["keep_because"][0]


def test_include_shell_keeps_a_shell_session_whose_ledger_alone_is_not_done(
    repo, tmp_path
):
    s = _worker(repo, tmp_path, status="shell")
    unclassified = {s.session_id: {"group": "unclassified", "said_at": "", "source": ""}}
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(
            verdicts=_done(s), ledger_verdicts=unclassified, touched_cache=tmp_path / "c"
        ),
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == []
    assert "(unclassified)" in got["plan"][0]["keep_because"][0]


def test_the_reapers_context_holds_the_ledger_verdict_of_each_shell_session(
    monkeypatch, tmp_path
):
    from crowsnest import tools
    from crowsnest.ledger import update_ledger

    update_ledger("w101", state="done — PR #1 merged", ledger_dir=tmp_path)
    idle = {"session_id": "s-idle", "label": "w102", "status": "idle"}
    monkeypatch.setattr(
        tools,
        "triage",
        lambda **kw: {"groups": {"working": [_shell_row()], "unclassified": [idle]}},
    )
    monkeypatch.setattr(tools, "_configured_ledgers", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(guard, "_live_pairs", lambda *a, **kw: (frozenset(), ""))
    monkeypatch.setattr("crowsnest.lineage.from_records", lambda *a, **kw: [])
    ctx = guard._context(
        settings=GuardSettings(), home=None, config=None, sessions=[], peek=lambda s: None
    )
    assert ctx.verdicts["s-shell"]["group"] == "working"
    assert ctx.ledger_verdicts == {
        "s-shell": {**ctx.ledger_verdicts["s-shell"], "group": "safe_to_close"}
    }


@pytest.mark.parametrize("status", ["busy", "waiting"])
def test_include_shell_still_keeps_a_session_busy_or_waiting(repo, tmp_path, status):
    s = _worker(repo, tmp_path, status=status)
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(verdicts=_done(s), touched_cache=tmp_path / "c"),
        include_shell=True,
        **_closing(tmp_path, closed),
    )
    assert closed == [] and got["plan"][0]["keep_because"] == [f"it is {status}"]


def test_the_closer_accepts_shell_only_when_told():
    s = _session(status="shell")
    alive = {s.pid: True}

    def kill(pid, sig):
        alive[pid] = False

    common = dict(
        reread=lambda _: _rec(s, status="shell"),
        is_alive=lambda pid: alive.get(pid, False),
        wait=0.1,
    )
    import crowsnest.guard as g

    same = g.same_process
    g.same_process = lambda pid, rec: True
    try:
        kept = guard.sigterm_closer(s, kill=kill, **common)
        done = guard.sigterm_closer(
            s, kill=kill, resting=guard.RESTING_OR_SHELL, **common
        )
    finally:
        g.same_process = same
    assert kept == "kept: it became shell"
    assert done == "closed"


# --------------------------------------------------------------------------------------
# guard schedule (#381): the guard tick as a whenthen job, where systemd does not run it


class _FakeScheduler:
    def __init__(self):
        self.added = []

    def add(self, name, **kw):
        self.added.append((name, kw))
        return {"echo": f"{name}: every {kw['every']}", "warnings": []}


_REAL_TIMER_ACTIVE = guard.systemd_timer_active


def _no_guard_job(real):
    """The real reader when a test hands it a store, else 'no whenthen guard job'."""

    def read(**kw):
        return real(**kw) if "jobs" in kw else ""

    return read


@pytest.fixture(autouse=True)
def _no_systemd_guard_timer(monkeypatch):
    """No test may depend on whether this host runs crowsnest-guard.timer (#547)."""
    monkeypatch.setattr(guard, "systemd_timer_active", lambda **kw: False)
    monkeypatch.setattr(
        guard, "whenthen_guard_job", _no_guard_job(guard.whenthen_guard_job)
    )


def test_guard_schedule_adds_one_tick_job_every_five_minutes(tmp_path):
    sched = _FakeScheduler()
    cfg = tmp_path / "c.toml"
    cfg.write_text('[guard]\nreap = "apply"\n')
    out = guard.schedule_tick(confirmed_by="owner", scheduler=sched, config=cfg)
    ((name, kw),) = sched.added
    assert name == guard.GUARD_JOB == out["job"]
    assert kw["command"] == "crowsnest guard tick" and kw["every"] == "5m"
    assert kw["confirmed_by"] == "owner" and kw["overlap"] == "skip"
    assert out["mode"] == "apply"


def test_guard_schedule_needs_who_asked_unless_dry_run(tmp_path):
    sched = _FakeScheduler()
    cfg = tmp_path / "c.toml"
    cfg.write_text("")
    with pytest.raises(ValueError, match="--confirmed-by"):
        guard.schedule_tick(scheduler=sched, config=cfg)
    assert sched.added == []
    guard.schedule_tick(dry_run=True, scheduler=sched, config=cfg)
    assert sched.added[0][1]["dry_run"] is True


def test_node_running_claude_after_flags_is_claude():
    from crowsnest.guard import _is_claude

    assert _is_claude([b"node", b"--no-warnings", b"/x/claude-code/cli.js"])
    assert not _is_claude([b"node", b"--inspect", b"server.js"])


def test_guard_schedule_is_refused_beside_the_systemd_timer(tmp_path):
    # two guard runners would push every alert twice (#547)
    sched = _FakeScheduler()
    cfg = tmp_path / "c.toml"
    cfg.write_text("")
    with pytest.raises(ValueError, match="crowsnest-guard.timer"):
        guard.schedule_tick(
            confirmed_by="owner", scheduler=sched, config=cfg, timer_active=lambda: True
        )
    assert sched.added == []
    out = guard.schedule_tick(
        dry_run=True, scheduler=sched, config=cfg, timer_active=lambda: True
    )
    assert any("crowsnest-guard.timer" in w for w in out["warnings"])


def test_no_systemctl_means_no_timer(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert _REAL_TIMER_ACTIVE() is False


def test_an_enabled_but_stopped_timer_counts(monkeypatch):
    import subprocess as sp

    monkeypatch.setattr("shutil.which", lambda name: "/bin/systemctl")
    asked = []

    def run(argv, **kw):
        asked.append(argv[1])
        return sp.CompletedProcess(argv, 0 if argv[1] == "is-enabled" else 3)

    monkeypatch.setattr(guard.subprocess, "run", run)
    assert _REAL_TIMER_ACTIVE() is True
    assert asked == ["is-active", "is-enabled"]


def test_include_shell_with_children_keeps_a_child_running_a_command(repo, tmp_path):
    # the shell exception is for the sessions the person named, not their children (#547)
    mgr, _kid, grandkid, edges = _family(repo, tmp_path)
    kid = _worker(repo, tmp_path, 2, name="kid", status="shell")
    live = [mgr, kid, grandkid]
    closed = []
    got = guard.close(
        ["mgr"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        include_shell=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid"]  # kid keeps its command, so mgr stays its parent
    kept = {r["session"]["name"] for r in got["plan"] if not r["close"]}
    assert {"kid", "mgr"} <= kept


def test_include_shell_still_closes_a_named_child_running_a_command(repo, tmp_path):
    mgr, _kid, grandkid, edges = _family(repo, tmp_path)
    kid = _worker(repo, tmp_path, 2, name="kid", status="shell")
    live = [mgr, kid, grandkid]
    closed = []
    guard.close(
        ["kid"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        include_shell=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid", "kid"]


def test_a_named_session_below_another_named_one_keeps_its_overrides(repo, tmp_path):
    # naming mgr and kid: kid is named, so the shell exception is its own (#547 review)
    mgr, _kid, grandkid, edges = _family(repo, tmp_path)
    kid = _worker(repo, tmp_path, 2, name="kid", status="shell")
    live = [mgr, kid, grandkid]
    closed = []
    guard.close(
        ["mgr", "kid"],
        sessions=live,
        ctx=_family_ctx(tmp_path, edges, live),
        with_children=True,
        include_shell=True,
        edges=lambda: edges,
        **_closing(tmp_path, closed),
    )
    assert closed == ["grandkid", "kid", "mgr"]


# #552: the reverse order -- whenthen's guard job first, then the systemd units


def test_guard_units_warn_when_whenthen_already_runs_the_guard():
    got = tools.guard_units(running=lambda: "running")
    (warning,) = got["warnings"]
    assert "whenthen rm crowsnest-guard" in warning and got["units"]
    assert tools.guard_units(running=lambda: "")["warnings"] == []


def test_guard_units_refuse_to_write_beside_a_whenthen_guard_unless_forced(tmp_path):
    with pytest.raises(ValueError, match="--force"):
        tools.guard_units(to=str(tmp_path), running=lambda: "running")
    assert list(tmp_path.iterdir()) == []
    got = tools.guard_units(to=str(tmp_path), force=True, running=lambda: "running")
    assert len(got["written"]) == 2 and got["warnings"]


def test_the_guard_job_is_read_from_the_store():
    job = {"name": guard.GUARD_JOB}
    yes = lambda j: True  # noqa: E731
    assert guard.whenthen_guard_job(jobs={guard.GUARD_JOB: job}, belongs=yes) == "running"
    assert guard.whenthen_guard_job(jobs={}, belongs=yes) == ""
    paused = {guard.GUARD_JOB: {**job, "paused": True}}
    assert guard.whenthen_guard_job(jobs=paused, belongs=yes) == "paused"
    other = {guard.GUARD_JOB: job}
    assert guard.whenthen_guard_job(jobs=other, belongs=lambda j: False) == ""

    class Corrupt(dict):
        def __getitem__(self, key):
            raise ValueError("not JSON")

    corrupt = Corrupt({guard.GUARD_JOB: None})
    assert guard.whenthen_guard_job(jobs=corrupt, belongs=yes) == "running"
    not_a_record = {guard.GUARD_JOB: []}  # valid JSON, not an object
    assert guard.whenthen_guard_job(jobs=not_a_record, belongs=yes) == "running"


def test_a_paused_guard_job_warns_but_does_not_refuse(tmp_path):
    got = tools.guard_units(to=str(tmp_path), running=lambda: "paused")
    assert len(got["written"]) == 2 and "paused" in got["warnings"][0]


def test_the_cli_warns_on_stderr_and_keeps_stdout_pipe_safe(monkeypatch, capsys):
    from crowsnest.__main__ import main

    monkeypatch.setattr(guard, "whenthen_guard_job", lambda **kw: "running")
    main(["guard", "units"])
    out = capsys.readouterr()
    assert "warning: whenthen already runs the guard" in out.err
    assert "whenthen" not in out.out and "crowsnest-guard.timer" in out.out


def test_two_runners_are_noted_every_tick_and_pushed_once_a_spell(tmp_path, monkeypatch):
    """#552: systemd's timer and a whenthen guard job both ticking."""
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    pushes = []
    monkeypatch.setattr(
        guard, "notify", lambda url, title, body, **k: pushes.append(body) or True
    )
    settings = GuardSettings(reap="off", notify="https://ntfy.example/t")
    unit = lambda: "0::/system.slice/crowsnest-guard.service"  # noqa: E731
    why = guard.double_runner(environ={}, cgroup=unit, job=lambda: "running")
    twice = lambda: ("systemd", why)  # noqa: E731  -- a runner names itself (#594)

    first = guard.tick(settings=settings, double_runner_of=twice)
    again = guard.tick(settings=settings, double_runner_of=twice)
    assert first["double_runner"] == again["double_runner"] == why
    assert first["double_runner_pushed"] is True and "double_runner_pushed" not in again
    assert pushes == [why] and "whenthen rm crowsnest-guard" in why
    last = json.loads((tmp_path / "guard" / "last.json").read_text())
    assert last["double_runner"] == why

    ended = guard.tick(settings=settings, double_runner_of=lambda: ("systemd", ""))
    assert "double_runner" not in ended
    guard.tick(settings=settings, double_runner_of=twice)  # a new spell is pushed again
    assert pushes == [why, why]


def test_a_push_that_failed_is_tried_at_the_next_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    went = iter([False, True])
    monkeypatch.setattr(guard, "notify", lambda *a, **k: next(went))
    settings = GuardSettings(reap="off", notify="https://ntfy.example/t")
    tick = lambda: guard.tick(
        settings=settings, double_runner_of=lambda: ("systemd", "two")
    )  # noqa: E731
    assert tick()["double_runner_pushed"] is False
    assert tick()["double_runner_pushed"] is True
    assert "double_runner_pushed" not in tick()


def test_one_runner_leaves_the_tick_as_it_was(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    out = guard.tick(settings=GuardSettings(reap="off"), double_runner_of=lambda: None)
    assert "double_runner" not in out and "double_runner_pushed" not in out
    unit = lambda: "0::/system.slice/crowsnest-guard.service"  # noqa: E731
    assert guard.double_runner(environ={}, cgroup=unit, job=lambda: "") == ""
    # a shell under some other unit inherits INVOCATION_ID: still a person's tick
    other = lambda: "0::/user.slice/user-0.slice/gnome-terminal-server.service"  # noqa: E731
    assert guard.double_runner(environ={"INVOCATION_ID": "x"}, cgroup=other) is None


def test_the_runners_take_turns_and_the_spell_is_pushed_once(tmp_path, monkeypatch):
    """Review: each runner's tick says what it sees; a person's tick changes nothing."""
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    pushes = []
    monkeypatch.setattr(guard, "notify", lambda *a, **k: pushes.append(1) or True)
    settings = GuardSettings(reap="off", notify="https://ntfy.example/t")
    unit = lambda: "0::/system.slice/crowsnest-guard.service"  # noqa: E731
    by_systemd = lambda: guard.runner_verdict(  # noqa: E731
        environ={}, cgroup=unit, job=lambda: "running"
    )
    by_whenthen = lambda: guard.runner_verdict(  # noqa: E731
        environ={"WHENTHEN_JOB": "crowsnest-guard"}, cgroup=str, timer=lambda: True
    )
    for runner in (by_systemd, by_whenthen, lambda: None) * 3:
        guard.tick(settings=settings, double_runner_of=runner)
    assert pushes == [1]


def test_a_runner_blind_to_the_other_cannot_end_the_spell(tmp_path, monkeypatch):
    """Review 2: whenthen not importable where the timer's tick runs says "alone"."""
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    pushes = []
    monkeypatch.setattr(guard, "notify", lambda *a, **k: pushes.append(1) or True)
    settings = GuardSettings(notify="https://ntfy.example/t")
    say = lambda by, why, t: guard._say_double_runner_once(  # noqa: E731
        why, by=by, settings=settings, now=t
    )
    for t in range(0, 3000, 300):  # whenthen sees two, the blind timer says alone
        say("whenthen", "two", t)
        say("systemd", "", t + 150)
    assert pushes == [1]
    # the whenthen job is removed: its last "two" ages out, the spell ends ...
    late = 3000 + guard.VERDICT_FRESH_S + 1
    say("systemd", "", late)
    assert not json.loads((tmp_path / "guard" / "double_runner.json").read_text()).get(
        "pushed"
    )
    say("whenthen", "two", late + 300)  # ... and a new spell is pushed again
    assert pushes == [1, 1]


def test_a_state_that_cannot_be_kept_pushes_nothing(tmp_path, monkeypatch):
    """Review 3: a push no state remembers would go out every tick."""
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    pushes = []
    monkeypatch.setattr(guard, "notify", lambda *a, **k: pushes.append(1) or True)
    (tmp_path / "guard" / "double_runner.json").mkdir(
        parents=True
    )  # not writable as a file
    settings = GuardSettings(notify="https://ntfy.example/t")
    for t in range(0, 3000, 300):
        guard._say_double_runner_once("two", by="systemd", settings=settings, now=t)
    left = sorted(p.name for p in (tmp_path / "guard").iterdir())
    assert pushes == [] and [n for n in left if n != ".double_runner.lock"] == [
        "double_runner.json"
    ]  # no lock file where there is no fcntl (Windows)


def _two_processes_start_a_spell(tmp_path, monkeypatch):
    """Two runners' ticks in two processes, started together, each pushing slowly; the
    pushes they made, as a list of runner names."""
    import multiprocessing

    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    log = tmp_path / "pushes"

    def slow_push(*a, **k):
        with log.open("a") as out:
            out.write("1\n")
        time.sleep(0.3)  # a push takes a while: the other tick reads meanwhile
        return True

    monkeypatch.setattr(guard, "notify", slow_push)
    settings = GuardSettings(notify="https://ntfy.example/t")
    start = multiprocessing.get_context("fork").Barrier(2)

    def tick(by):
        start.wait()
        guard._say_double_runner_once("two", by=by, settings=settings, now=1000.0)

    fork = multiprocessing.get_context("fork")
    runs = [fork.Process(target=tick, args=(by,)) for by in ("systemd", "whenthen")]
    for run in runs:
        run.start()
    for run in runs:
        run.join(10)
    for run in runs:  # a child that hangs is never left behind
        if run.is_alive():
            run.terminate()
            run.join(2)
        if run.is_alive():
            run.kill()
    return log.read_text().split() if log.exists() else []


@pytest.mark.skipif(sys.platform == "win32", reason="no fork, no fcntl")
def test_overlapping_ticks_of_two_runners_push_once(tmp_path, monkeypatch):
    """#594: both runners' ticks start a spell at once; the lock makes it one push."""
    assert _two_processes_start_a_spell(tmp_path, monkeypatch) == ["1"]


@pytest.mark.skipif(sys.platform == "win32", reason="no fork, no fcntl")
def test_without_the_lock_overlapping_ticks_push_twice(tmp_path, monkeypatch):
    """The control: the test above sees the race the lock closes."""
    import contextlib

    monkeypatch.setattr(guard, "_held", lambda lock: contextlib.nullcontext())
    assert _two_processes_start_a_spell(tmp_path, monkeypatch) == ["1", "1"]


@pytest.mark.skipif(sys.platform == "win32", reason="no fcntl")
def test_a_filesystem_without_locks_runs_unheld(tmp_path, monkeypatch):
    import fcntl

    def no_locks(*a, **k):
        raise OSError(37, "No locks available")

    monkeypatch.setattr(fcntl, "flock", no_locks)
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    settings = GuardSettings(notify="https://ntfy.example/t")
    got = guard._say_double_runner_once("two", by="systemd", settings=settings)
    assert got == (True, "two")


def test_a_verdict_that_names_no_runner_records_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    settings = GuardSettings(notify="https://ntfy.example/t")
    assert guard._say_double_runner_once("two", by="", settings=settings) == (None, "")
    assert not (tmp_path / "guard" / "double_runner.json").exists()


def test_a_lone_runner_leaves_the_tick_as_it_was(tmp_path, monkeypatch):
    """#594: a runner that sees itself alone, as the tick gets it."""
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    out = guard.tick(
        settings=GuardSettings(reap="off"), double_runner_of=lambda: ("systemd", "")
    )
    assert "double_runner" not in out and "double_runner_pushed" not in out


def test_a_verdict_from_the_future_ages_out(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    settings = GuardSettings(notify="https://ntfy.example/t")
    say = lambda by, why, t: guard._say_double_runner_once(  # noqa: E731
        why, by=by, settings=settings, now=t
    )
    say("whenthen", "two", 100_000)  # the clock is then set back a day
    assert say("systemd", "", 100) == (None, "")
    state = json.loads((tmp_path / "guard" / "double_runner.json").read_text())
    assert set(state["verdicts"]) == {"systemd"} and not state.get("pushed")
    huge = '{"verdicts": {"whenthen": {"at": 1%s, "two": true}}, "since": 1%s}' % (
        "0" * 400,
        "0" * 400,
    )
    (tmp_path / "guard" / "double_runner.json").write_text(huge)
    assert say("systemd", "two", 200) == (True, "two")  # read as no time, not raised
    (tmp_path / "guard" / "double_runner.json").write_text("[" * 200_000)
    assert say("systemd", "two", 300) == (True, "two")  # too deep: read as nothing
    # a pushed spell holds whatever its reason says; a lone runner never pushes ""
    bad = {
        "verdicts": {"whenthen": {"at": 400, "two": True}},
        "pushed": True,
        "why": ["x"],
    }
    (tmp_path / "guard" / "double_runner.json").write_text(json.dumps(bad))
    assert [say("systemd", "", t) for t in (410, 420)] == [(None, "")] * 2
    bad = {"verdicts": {"whenthen": {"at": 500, "two": True}}}  # no reason kept
    (tmp_path / "guard" / "double_runner.json").write_text(json.dumps(bad))
    assert say("systemd", "", 510) == (True, guard.TWO_RUNNERS)
    odd = {"verdicts": {"whenthen": {"at": 600, "two": "no"}}}  # only true is two
    (tmp_path / "guard" / "double_runner.json").write_text(json.dumps(odd))
    assert say("systemd", "", 610) == (None, "")


def test_a_lone_runner_retrying_the_others_push_names_it(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    went = iter([False, True])
    monkeypatch.setattr(guard, "notify", lambda *a, **k: next(went))
    settings = GuardSettings(reap="off", notify="https://ntfy.example/t")
    guard.tick(settings=settings, double_runner_of=lambda: ("whenthen", "W"))
    out = guard.tick(settings=settings, double_runner_of=lambda: ("systemd", ""))
    assert out["double_runner"] == "W" and out["double_runner_pushed"] is True
    alone = guard.tick(settings=settings, double_runner_of=lambda: ("systemd", ""))
    assert "double_runner" not in alone and "double_runner_pushed" not in alone


def test_a_bad_state_file_never_breaks_the_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_local_sessions", lambda **k: [])
    monkeypatch.setattr(guard, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(guard, "notify", lambda *a, **k: True)
    (tmp_path / "guard").mkdir()
    (tmp_path / "guard" / "double_runner.json").write_text("[]")
    settings = GuardSettings(reap="off", notify="https://ntfy.example/t")
    out = guard.tick(settings=settings, double_runner_of=lambda: ("systemd", "two"))
    assert out["double_runner_pushed"] is True

    def broken():
        raise RuntimeError("no")

    out = guard.tick(settings=settings, double_runner_of=broken)
    assert (
        out["double_runner_error"] == "no" and (tmp_path / "guard" / "last.json").exists()
    )


def test_the_tick_line_names_two_runners(monkeypatch):
    from crowsnest import __main__ as cli

    out = {"at": "t", "sessions": 0, "cap": 0, "mode": "off", "memory": {}}
    out |= {"oom": {"set": [], "errors": []}, "double_runner": "two of them"}
    monkeypatch.setattr(
        cli.tools, "guard_tick", lambda **k: {**out, "double_runner_pushed": True}
    )
    # never renice the test run (and Windows has no os.nice to replace)
    monkeypatch.setattr(cli._os, "nice", lambda steps: 0, raising=False)
    assert "  two runners, pushed: two of them" in cli.guard_tick().splitlines()


# --------------------------------------- a child resting past the window keeps no parent


def _edge(parent, child):
    from types import SimpleNamespace

    return SimpleNamespace(
        parent=parent, parent_session_id=f"id-{parent}", child=child, child_session_id=""
    )


def _parents_seen(monkeypatch, tmp_path, sessions, edges):
    from crowsnest import tools

    monkeypatch.setattr(tools, "triage", lambda **kw: {"groups": {}})
    monkeypatch.setattr(tools, "_configured_ledgers", lambda *a, **kw: tmp_path)
    pairs = frozenset((s.label, s.session_id) for s in sessions)
    monkeypatch.setattr(guard, "_live_pairs", lambda *a, **kw: (pairs, ""))
    monkeypatch.setattr("crowsnest.lineage.from_records", lambda *a, **kw: edges)
    return guard._context(
        settings=GuardSettings(),
        home=None,
        config=None,
        sessions=sessions,
        peek=lambda s: None,
    )


def test_a_child_resting_past_the_window_no_longer_keeps_its_parent(
    repo, tmp_path, monkeypatch
):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    child = _worker(repo, tmp_path, 2, name="kid")  # last active 2026-01-01
    ctx = _parents_seen(monkeypatch, tmp_path, [mgr, child], [_edge("mgr", "kid")])
    assert ("kid", child.session_id) in ctx.settled
    assert guard.check_protected(mgr, ctx) is None


@pytest.mark.parametrize("status", ["busy", "waiting", "shell"])
def test_a_child_at_work_still_keeps_its_parent(repo, tmp_path, monkeypatch, status):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    child = _worker(repo, tmp_path, 2, name="kid", status=status)
    ctx = _parents_seen(monkeypatch, tmp_path, [mgr, child], [_edge("mgr", "kid")])
    assert ("kid", child.session_id) not in ctx.settled
    assert guard.check_protected(mgr, ctx) == "it spawned a session that is still alive"


def test_a_child_active_within_the_window_still_keeps_its_parent(
    repo, tmp_path, monkeypatch
):
    from datetime import datetime, timezone

    from fixtures import assistant

    recent = datetime.fromtimestamp(time.time() - 3600, timezone.utc).isoformat()
    t = _transcript(tmp_path / "recent", [assistant("on it", at=recent)])
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    child = _session(2, name="kid", cwd=str(repo), transcript=str(t))
    ctx = _parents_seen(monkeypatch, tmp_path, [mgr, child], [_edge("mgr", "kid")])
    assert ("kid", child.session_id) not in ctx.settled
    assert guard.check_protected(mgr, ctx) == "it spawned a session that is still alive"


def test_a_child_whose_transcript_cannot_be_read_keeps_its_parent(
    repo, tmp_path, monkeypatch
):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    child = _session(2, name="kid", transcript=str(tmp_path / "gone.jsonl"))
    ctx = _parents_seen(monkeypatch, tmp_path, [mgr, child], [_edge("mgr", "kid")])
    assert guard.check_protected(mgr, ctx) == "it spawned a session that is still alive"


def test_a_child_in_a_home_the_run_did_not_read_keeps_its_parent(
    repo, tmp_path, monkeypatch
):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    from crowsnest import tools

    monkeypatch.setattr(tools, "triage", lambda **kw: {"groups": {}})
    monkeypatch.setattr(tools, "_configured_ledgers", lambda *a, **kw: tmp_path)
    live = frozenset({("mgr", mgr.session_id), ("kid", "far-id")})  # kid: another home
    monkeypatch.setattr(guard, "_live_pairs", lambda *a, **kw: (live, ""))
    monkeypatch.setattr(
        "crowsnest.lineage.from_records", lambda *a, **kw: [_edge("mgr", "kid")]
    )
    ctx = guard._context(
        settings=GuardSettings(),
        home=None,
        config=None,
        sessions=[mgr],
        peek=lambda s: None,
    )
    assert guard.check_protected(mgr, ctx) == "it spawned a session that is still alive"


def test_a_child_whose_transcript_shows_no_turn_keeps_its_parent(
    repo, tmp_path, monkeypatch
):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    t = _transcript(
        tmp_path / "noturn",
        [{"type": "system", "timestamp": "2026-01-01T00:00:00Z"}],
        asked=False,
    )
    child = _session(2, name="kid", transcript=str(t), status_since=1.0)
    ctx = _parents_seen(monkeypatch, tmp_path, [mgr, child], [_edge("mgr", "kid")])
    assert ("kid", child.session_id) not in ctx.settled
    assert guard.check_protected(mgr, ctx) == "it spawned a session that is still alive"


def test_a_child_waiting_on_the_owner_keeps_its_parent(repo, tmp_path):
    child = _worker(repo, tmp_path, 2, name="kid")
    now = time.time()
    assert guard._settled([child], idle_hours=24, now=now)
    waiting = {child.session_id: {"group": "needs_you"}}
    assert not guard._settled([child], idle_hours=24, now=now, verdicts=waiting)


def test_checkouts_skip_other_apps_data_without_touching_it(tmp_path, monkeypatch):
    """A transcript that names a path in another app's container must not lead to a
    ``git`` run (or a ``stat``) there: macOS answers with a consent prompt that blocks
    the unattended job (the "python3.12 would like to access data from other apps" case)."""
    home = tmp_path / "home"
    container = home / "Library" / "Containers" / "com.example.app" / "Data"
    container.mkdir(parents=True)
    monkeypatch.setattr(guard.Path, "home", classmethod(lambda cls: home))
    calls = []
    monkeypatch.setattr(guard, "_git", lambda args, *, cwd: calls.append(cwd) or "")
    assert guard._checkouts([str(container), str(container / "gone" / "file")]) == {}
    assert calls == []


def test_a_guard_tick_never_overlaps_the_one_still_running(tmp_path, monkeypatch):
    """#638: under load a tick can outlast its interval; the next one skips."""
    pytest.importorskip("fcntl")  # no lock without it: a timer there runs one at a time
    from crowsnest import tools
    from crowsnest.locks import held

    ran = []
    monkeypatch.setattr(guard, "tick", lambda **k: ran.append(k) or {"at": "now"})
    lock = tmp_path / "tick.lock"
    with held(lock) as mine:
        assert mine
        got = tools.guard_tick(lock=lock)
    assert got["skipped"] and ran == []
    assert tools.guard_tick(lock=lock) == {"at": "now"} and len(ran) == 1


# --------------------------------------------------- close --verified, the override (#644)


def test_a_verified_close_closes_a_session_the_unlanded_check_would_keep(repo, tmp_path):
    (repo / "wip.py").write_text("x")  # untracked, and this session's own write
    s = _worker(repo, tmp_path)
    with open(s.transcript, "a") as f:
        f.write(json.dumps(_wrote(repo / "wip.py")) + "\n")
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        verified="  wip.py is scratch;\n PR 12 merged ",
        **_closing(tmp_path, closed),
    )
    assert closed == ["w101"] and got["verified"] == "wip.py is scratch; PR 12 merged"
    entry = json.loads((tmp_path / "reaped.jsonl").read_text())
    assert entry["why"] == "verified: wip.py is scratch; PR 12 merged"
    assert "--resume sid-101" in entry["resume"] and entry["by"] == "close"
    assert entry["verified_by"] == "shell"  # no session ran it (conftest clears the id)


def test_a_verified_dry_run_shows_what_it_overrides(repo, tmp_path):
    (repo / "wip.py").write_text("x")
    s = _worker(repo, tmp_path)
    with open(s.transcript, "a") as f:
        f.write(json.dumps(_wrote(repo / "wip.py")) + "\n")
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        verified="read it",
        apply=False,
        **_closing(tmp_path, closed),
    )
    assert closed == [] and got["plan"][0]["close"]
    assert "unlanded" in got["plan"][0]["overrides"]


def test_close_verified_takes_a_reason_of_several_words(
    monkeypatch,
):
    from crowsnest import __main__ as cli

    seen = {}

    def fake_close(names, **kw):
        seen.update(kw, names=names)
        return {
            "unknown": {},
            "plan": [],
            "closed": [],
            "would_close": [],
            "applied": False,
            "scope": "s",
            "verified": kw["verified"],
        }

    monkeypatch.setattr(cli.tools, "close", fake_close)
    monkeypatch.setattr(cli.sys, "stdout", __import__("io").StringIO())
    cli.main(["close", "w1", "--verified", "PR 12 merged, ledger done", "--dry-run"])
    assert seen["verified"] == "PR 12 merged, ledger done" and seen["names"] == ("w1",)


@pytest.mark.parametrize("status", ["busy", "shell", "waiting"])
def test_a_verified_close_still_keeps_a_session_at_work(repo, tmp_path, status):
    s = _worker(repo, tmp_path, status=status)
    closed = []
    got = guard.close(
        ["w101"],
        sessions=[s],
        ctx=_ctx(touched_cache=tmp_path / "c"),
        verified="read it",
        **_closing(tmp_path, closed),
    )
    assert closed == [] and got["plan"][0]["keep_because"] == [f"it is {status}"]


def test_a_verified_close_still_keeps_the_protected_the_caller_a_parent_and_typed_text(
    repo, tmp_path
):
    lookout = _worker(repo, tmp_path, 1, name="cn-tw")
    me = _worker(repo, tmp_path, 2, name="me")
    parent = _worker(repo, tmp_path, 3, name="mgr")
    typing = _worker(repo, tmp_path, 4, name="typing")
    ctx = _ctx(
        settings=GuardSettings(protect=frozenset({"cn-tw"})),
        callers=frozenset({me.session_id}),
        parents=frozenset({"mgr"}),
        touched_cache=tmp_path / "c",
    )
    assert guard.check_prompt_empty in guard.VERIFIED_CHECKS
    assert guard.check_nothing_unlanded not in guard.VERIFIED_CHECKS
    closed = []
    for name in ("cn-tw", "me", "mgr"):
        got = guard.close(
            [name],
            sessions=[lookout, me, parent, typing],
            ctx=ctx,
            verified="read it",
            **_closing(tmp_path, closed),
        )
        assert got["plan"][0]["keep_because"]
    assert closed == []


@pytest.mark.parametrize(
    "names, kw, says",
    [
        (["w101", "w102"], {}, "name exactly one"),
        (["w101"], {"archivable": True}, "one named session alone"),
        (["w101"], {"with_children": True}, "one named session alone"),
        (["w101"], {"checks": ()}, "one named session alone"),
        (["w101"], {"include_shell": True}, "one named session alone"),
        (["w101"], {"verified": "\n "}, "needs the reason"),
        (["w101"], {"verified": "x" * 301}, "at most 300"),
    ],
)
def test_a_verified_close_is_for_one_named_session_with_a_reason(
    repo, tmp_path, names, kw, says
):
    sessions = [_worker(repo, tmp_path, 101), _worker(repo, tmp_path, 102)]
    closed = []
    with pytest.raises(ValueError, match=says):
        guard.close(
            names,
            sessions=sessions,
            ctx=_ctx(touched_cache=tmp_path / "c"),
            **{"verified": "read it", **kw},
            **_closing(tmp_path, closed),
        )
    assert closed == []


def test_close_verified_is_refused_with_finished(monkeypatch):
    from crowsnest import __main__ as cli

    with pytest.raises(ValueError, match="not with --finished"):
        cli.close(finished=True, verified="read it")
    with pytest.raises(ValueError, match="needs the reason"):
        cli.close("w1", verified="  ")


def _plan_row(sid, name, home):
    return {
        "session": {
            "name": name, "pid": 1, "session_id": sid, "status": "idle",
            "cwd": "/w/" + name, "home": home, "idle_hours": 30.0,
        },
        "close": True,
        "keep_because": [],
    }  # fmt: skip


def test_a_finished_list_read_across_homes_names_each_rows_home():
    """#613: a reader must not take another account's rows for their own."""
    from crowsnest.__main__ import _finished_page

    result = {
        "plan": [_plan_row("s1", "mine", "iq"), _plan_row("s2", "theirs", "tw")],
        "finished": ["s1", "s2"], "review": [], "archivable": [],
        "idle_hours": 24, "scope": "every local home", "command": "",
    }  # fmt: skip
    page = _finished_page(result)
    assert "  iq  mine" in page and "  tw  theirs" in page
    one = {**result, "plan": [_plan_row("s1", "mine", "iq")], "finished": ["s1"]}
    assert "  mine " in _finished_page(one) and "iq  mine" not in _finished_page(one)


def test_a_plan_read_across_homes_names_each_sessions_home(two_accounts):
    """#613's review: the home must reach the rows, not only the page."""
    config, _ = two_accounts
    rows = guard.plan(config=config)
    assert sorted(r["session"]["home"] for r in rows) == ["a", "b"]
