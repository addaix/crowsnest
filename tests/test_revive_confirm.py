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


def test_a_resume_that_exits_twice_is_not_resumed(tmp_path, monkeypatch, started):
    _setup(tmp_path, monkeypatch)
    got = _revive(tmp_path, started, confirm=0.05, alive=_dies(5001, 5002))
    # a resume that does not hold is one that never registered: a fresh start follows
    assert [_flag(a, "--resume") for a in started.argvs] == ["s1", "s1", None]
    assert got["action"] == "fresh" and got["pid"] == 5003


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
