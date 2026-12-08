"""#347: ``revive --trust`` and ``revive-killed --trust`` reach the resume.

A session that ran in a git worktree under bypass permissions never recorded folder
trust, so its resume was refused with "pass --trust", a flag only ``spawn`` had.
"""

from __future__ import annotations

from test_revive_model import CWD, _dead_session, spawn_module

from crowsnest import guard, tools


def _record(monkeypatch):
    calls = []

    def spawn(name, **kw):
        calls.append({"name": name, **kw})
        return {"name": name, "pid": 0, "session_id": kw.get("resume") or "", "how": "x"}

    monkeypatch.setattr(spawn_module, "spawn", spawn)
    return calls


def _revive(tmp_path, monkeypatch, **kw):
    _dead_session(tmp_path / "home", 901, "s1", "cn-x")
    monkeypatch.setattr(guard, "claude_alive", lambda pid, proc=None: False)
    calls = _record(monkeypatch)
    tools.revive(
        "cn-x", cwd=CWD, home=tmp_path / "home", config=tmp_path / "none.toml", **kw
    )
    return calls


def test_revive_passes_trust_to_the_resume(tmp_path, monkeypatch):
    calls = _revive(tmp_path, monkeypatch, trust=True)
    assert calls and calls[0]["resume"] == "s1" and calls[0]["trust"] is True


def test_revive_does_not_trust_by_default(tmp_path, monkeypatch):
    calls = _revive(tmp_path, monkeypatch)
    assert calls and all(c["trust"] is False for c in calls)


def test_revive_killed_passes_trust_to_each_resume(tmp_path, monkeypatch):
    killed = [
        {"name": n, "cwd": CWD, "session_id": sid, "home": str(tmp_path / "home")}
        for n, sid in (("a", "s1"), ("b", "s2"))
    ]
    monkeypatch.setattr(tools, "killed_sessions", lambda **kw: list(killed))
    calls = _record(monkeypatch)
    tools.revive_killed(config=tmp_path / "none.toml", trust=True)
    assert [c["resume"] for c in calls] == ["s1", "s2"]
    assert all(c["trust"] is True for c in calls)
