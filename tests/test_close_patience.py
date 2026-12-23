"""A slow or deploy-rewritten checkout, and the session a person asks to close (#791)."""

import os
import subprocess

import pytest
from test_guard import _ctx, _done, _git, _session, _transcript, git_env, repo

from crowsnest import guard, ownwork
from crowsnest.config import GuardSettings

__all__ = ["git_env", "repo"]  # fixtures


@pytest.fixture
def slow_status(monkeypatch):
    """git answers at once, except ``git status``, which outlasts any limit it is given;
    the limits it was given are recorded."""
    given, real = [], subprocess.run

    def run(argv, **kw):
        if list(argv[:2]) == ["git", "status"]:
            given.append(kw["timeout"])
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return real(argv, **kw)

    monkeypatch.setattr(guard.subprocess, "run", run)
    return given


def _worked_in(repo, tmp_path):
    t = _transcript(tmp_path, [{"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)}])
    return _session(cwd=str(repo), transcript=str(t))


def test_a_git_command_that_times_out_names_its_checkout(repo, tmp_path, slow_status):
    s = _worked_in(repo, tmp_path)
    ctx = _ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    # twice: the second session is answered from the run's memory of the first
    for row in guard.plan(sessions=[s, s], ctx=ctx, workers=1):
        (why,) = row["keep_because"]
        assert f"git status in {os.path.realpath(repo)}" in why
        assert f"{guard.GIT_TIMEOUT:g}" in why
    assert slow_status == [guard.GIT_TIMEOUT]


def test_a_named_session_is_given_longer(repo, tmp_path, slow_status, monkeypatch):
    seen, real = [], guard._reasons_each

    def each(*args, **kw):
        seen.append(kw["timeout"])
        return real(*args, **kw)

    monkeypatch.setattr(guard, "_reasons_each", each)
    s = _worked_in(repo, tmp_path)
    ctx = _ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    out = guard.close([s.session_id], sessions=[s], ctx=ctx, apply=False)
    assert not out["would_close"]
    assert (
        seen == [guard.NAMED_TIMEOUT_S] and guard.NAMED_TIMEOUT_S > guard.PLAN_TIMEOUT_S
    )
    assert slow_status == [guard.NAMED_GIT_TIMEOUT]
    assert guard.NAMED_GIT_TIMEOUT > guard.GIT_TIMEOUT


@pytest.mark.parametrize("timeout", [None, 60.0])
def test_the_git_limit_ends_with_the_plan(timeout):
    seen = []
    guard.plan(
        sessions=[_session(1)],
        ctx=_ctx(),
        checks=(lambda s, ctx: seen.append(guard._GIT_LIMIT.get()),),
        workers=1,
        timeout=timeout,
        git_timeout=7.0,
    )
    assert seen == [7.0] and guard._GIT_LIMIT.get() == guard.GIT_TIMEOUT


def test_a_session_waits_for_anothers_scan_as_long_as_the_scan_may_take(
    repo, tmp_path, monkeypatch
):
    waits = []

    def own_unlanded(work, checkouts, *, scan_wait, **kw):
        waits.append(scan_wait)
        return []

    monkeypatch.setattr(ownwork, "own_unlanded", own_unlanded)
    s = _worked_in(repo, tmp_path)
    ctx = _ctx(verdicts=_done(s), touched_cache=tmp_path / "c")
    guard.plan(sessions=[s], ctx=ctx)
    guard.close([s.session_id], sessions=[s], ctx=ctx, apply=False)
    assert waits[0] == ownwork.SCAN_WAIT_S > guard.GIT_TIMEOUT
    assert waits[1] > guard.NAMED_GIT_TIMEOUT


def test_a_deploy_target_with_an_index_older_than_its_files_keeps_no_session(
    repo, tmp_path, git_env
):
    """A sync writes over the files and leaves the index: git then lists a change in every
    file, among them ones the session's own deploy command wrote."""
    site = tmp_path / "deploys" / "site"
    _git("init", "-q", "-b", "main", str(site), cwd=tmp_path)
    for name in ("a.html", "b.html"):
        (site / name).write_text("old")
    _git("add", ".", cwd=site)
    _git("commit", "-qm", "first", cwd=site)
    (site / "a.html").write_text("new")
    (site / "b.html").unlink()
    assert _git("status", "--porcelain", cwd=site)
    call = {"type": "tool_use", "id": "t1", "name": "Bash"}
    call["input"] = {"command": f"rsync -a --delete build/ {site}/"}
    t = _transcript(
        tmp_path,
        [
            {"timestamp": "2026-01-01T00:00:00Z", "cwd": str(repo)},
            {
                "timestamp": "2026-01-01T00:01:00Z",
                "cwd": str(repo),
                "message": {"content": [call]},
            },
        ],
    )
    s = _session(cwd=str(repo), transcript=str(t))

    def closes(*zones):
        ctx = _ctx(
            settings=GuardSettings(drop_zones=zones),
            verdicts=_done(s),
            touched_cache=tmp_path / "c",
        )
        return guard.plan(sessions=[s], ctx=ctx)[0]

    kept = closes()
    assert "uncommitted change" in kept["keep_because"][0]
    assert closes(str(site))["close"]
