"""#347's second observation: a resumed process that exits seconds later is not "resumed".

With ``confirm`` seconds (off by default), ``revive`` and ``revive-killed`` watch each
resumed pid for that long, resume once more when it exits (what a second call did by
hand), and report a resume that does not hold as not resumed.
"""

from __future__ import annotations

import pytest
from test_revive_model import CWD, _dead_session, _flag, spawn_module
from test_revive_model import started as _started  # noqa: F401

from crowsnest import guard, registry, tools

#: The pids a test's ``alive`` says exited: the registry reads them as dead too, as it
#: reads a real process that exited.
EXITED: set[int] = set()


@pytest.fixture
def started(monkeypatch, _started):  # noqa: F811
    EXITED.clear()
    monkeypatch.setattr(
        spawn_module,
        "live_sessions",
        lambda **kw: registry.live_sessions(
            is_alive=lambda pid: pid >= 5000 and pid not in EXITED, **kw
        ),
    )
    return _started


def _never_asked(pid):
    raise AssertionError("the check ran with confirm off")


def _dies(*pids):
    """An ``alive`` that says the given pids exited."""
    doomed = set(pids)

    def alive(pid):
        # it registered, then exits once looked at, as the process seen after a boot did
        if pid in doomed:
            EXITED.add(pid)
        return pid not in EXITED

    return alive


def _revive(tmp_path, started, **kw):
    return tools.revive(
        "cn-x",
        cwd=CWD,
        home=tmp_path / "home",
        config=tmp_path / "none.toml",
        spawner=started,
        **kw,
    )


def _setup(tmp_path, monkeypatch):
    _dead_session(tmp_path / "home", 901, "s1", "cn-x")
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)


def test_off_by_default_revive_says_resumed_without_watching(
    tmp_path,
    monkeypatch,
    started,
):
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, alive=_never_asked)
    assert got["action"] == "resumed" and len(started.argvs) == 1
    assert "retried" not in got


def test_a_resume_that_stays_up_is_resumed_once(tmp_path, monkeypatch, started):
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, confirm=0.05, alive=_dies())
    assert got["action"] == "resumed" and got["pid"] == 5001
    assert len(started.argvs) == 1 and "retried" not in got


def test_a_resume_that_exits_is_tried_once_more(tmp_path, monkeypatch, started):
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, confirm=0.05, alive=_dies(5001))
    assert [_flag(a, "--resume") for a in started.argvs] == ["s1", "s1"]
    assert got["action"] == "resumed" and got["pid"] == 5002
    assert got["retried"] == 5001


def test_a_resume_that_exits_twice_fails_and_keeps_its_link(
    tmp_path, monkeypatch, started
):
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, confirm=0.05, alive=_dies(5001, 5002))
    # nothing fresh: a fresh start would replace the session and its link for good
    assert [_flag(a, "--resume") for a in started.argvs] == ["s1", "s1"]
    assert got["action"] == "failed" and got["pid"] == 0
    assert "5001" in got["how"] and "5002" in got["how"]


def test_a_session_the_registry_still_lists_is_never_started_twice(
    tmp_path, monkeypatch, started
):
    """The check misreads (a zombie, a reused pid): the registry says live, so no retry."""
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, confirm=0.05, alive=lambda pid: pid != 5001)
    assert len(started.argvs) == 1 and got["action"] == "resumed", got


def test_a_refused_second_start_is_a_failure_not_an_error():
    calls, resets = [], []

    def start():
        calls.append(1)
        if len(calls) == 2:
            raise ValueError("a live session is already named 'x'")
        return {"pid": 7}

    got = tools._resume_confirmed(
        start, confirm=0.01, alive=lambda pid: False, reset=lambda: resets.append(1)
    )
    assert got["pid"] == 0 and got["unheld"] and "refused" in got["how"]
    assert resets == [1]


def test_the_gates_refusal_on_a_second_start_still_raises():
    from crowsnest.guard import SpawnRefused

    calls = []

    def start():
        calls.append(1)
        if len(calls) == 2:
            raise SpawnRefused("full")
        return {"pid": 7}

    with pytest.raises(SpawnRefused):
        tools._resume_confirmed(start, confirm=0.01, alive=lambda pid: False)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, 121, True])
def test_confirm_is_finite_and_bounded(tmp_path, bad):
    with pytest.raises(ValueError, match="confirm"):
        tools.revive("cn-x", cwd=CWD, home=tmp_path / "home", confirm=bad)
    with pytest.raises(ValueError, match="confirm"):
        tools.revive_killed(home=tmp_path / "home", dry_run=True, confirm=bad)


@pytest.mark.skipif(
    not hasattr(__import__("os"), "WNOHANG"),
    reason="a zombie child is POSIX's: Windows has no waitpid(WNOHANG) to reap one",
)
def test_an_exited_child_of_this_process_reads_as_gone():
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    import time

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and tools.resumed_alive(child.pid):
        time.sleep(0.05)
    assert not tools.resumed_alive(child.pid)


def test_revive_killed_lists_a_resume_that_does_not_hold_as_failed(
    tmp_path,
    started,
):
    home = tmp_path / "home"
    _dead_session(home, 901, "a", "worker-a")
    _dead_session(home, 902, "b", "worker-b")

    def dead(pid):
        return pid >= 5000

    cfg = tmp_path / "none.toml"
    # the first session's two tries (5001, 5002) exit; the second one's (5003) holds
    got = tools.revive_killed(
        home=home,
        config=cfg,
        spawner=started,
        is_alive=dead,
        confirm=0.05,
        alive=_dies(5001, 5002),
    )
    ((ok,), (failed,)) = got["started"], got["failed"]
    assert {ok["name"], failed["name"]} == {"worker-a", "worker-b"}
    assert ok["pid"] == 5003 and failed["pid"] == 0
    assert (
        "exited" in failed["how"] and "5001" in failed["how"] and "5002" in failed["how"]
    )
    off = tools.revive_killed(home=home, config=cfg, dry_run=True, is_alive=dead)
    assert off["started"] == []


def test_the_cli_takes_confirm_for_both(monkeypatch):
    from crowsnest import __main__ as cli

    seen = {}

    def fake_revive(name, **kw):
        seen["revive"] = kw
        return {
            "action": "resumed",
            "name": name,
            "pid": 1,
            "session_url": "",
            "same_link": True,
            "retried": 7,
        }

    def fake_killed(**kw):
        seen["killed"] = kw
        return {"before": [], "started": [], "failed": [], "refused": [], "after": []}

    monkeypatch.setattr(tools, "revive", fake_revive)
    monkeypatch.setattr(tools, "revive_killed", fake_killed)
    out = cli.revive("cn-x", cwd="/w", confirm=5)
    assert seen["revive"]["confirm"] == 5 and "second try" in out
    cli.revive_killed(dry_run=True, confirm=5)
    assert seen["killed"]["confirm"] == 5

    def fake_started(**kw):
        return {
            "before": [],
            "started": [{"name": "w", "pid": 9, "retried": 8}],
            "failed": [],
            "refused": [],
            "after": [],
        }

    monkeypatch.setattr(tools, "revive_killed", fake_started)
    assert "on a second try: pid 8 exited" in cli.revive_killed(confirm=5)
