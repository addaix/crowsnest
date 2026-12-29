"""A commit made in another checkout than the one its command began in (``cd ../wt && git
commit``) does not claim the first (#840), unless that checkout's own logs leave a doubt."""

from __future__ import annotations

import os
import subprocess
import time

import pytest
from test_reaper_keeps_more import (  # noqa: F401
    Told,
    _checkout,
    _git,
    git_env,
    repo,
    told,
)


@pytest.fixture
def two(repo, tmp_path, told, monkeypatch):  # noqa: F811
    """The checkout the session began in, ``main`` with another session's commit that is not
    pushed, and a worktree beside it."""
    (repo / "Makefile").write_text("land:\n\tgit commit -qam made\n")
    (repo / "land.sh").write_text("git commit -qam scripted\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "tools", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "side", str(wt), cwd=repo)
    told.now += 1000  # the other session's commit was made long before
    then = int(told.now - 5000)
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"{then} +0000")
    (repo / "a.py").write_text("theirs = 1\n")
    _git("commit", "-qam", "theirs", cwd=repo)
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    for name in ("HEAD", "refs/heads/main"):
        log = repo / ".git" / "logs" / name
        lines = log.read_text().splitlines(keepends=True)
        log.write_text(lines[-1])
        os.utime(log, (then, then))
    return repo, wt


def _commits_there(told, wt, command="git commit --allow-empty -qm x"):  # noqa: F811
    """A command that begins in the first checkout and commits in the worktree, landed."""
    _git("commit", "--allow-empty", "-qm", "x", cwd=wt)
    _git("push", "-q", "origin", "side:main", "--force", cwd=wt)
    told.sh(f"cd {wt} && {command}")


def _commits_here(repo, command, now):  # noqa: F811
    """``command``, run in the first checkout now."""
    (repo / "a.py").write_text(f"mine = {now}\n")
    env = {**os.environ, "GIT_COMMITTER_DATE": f"{int(now)} +0000"}
    subprocess.run(command, shell=True, cwd=repo, env=env, check=True)
    for name in ("HEAD", "refs/heads/main"):
        os.utime(repo / ".git" / "logs" / name, (now, now))


def test_a_commit_made_beside_does_not_claim_the_checkout_it_began_in(two, told):  # noqa: F811
    _commits_there(told, two[1])
    assert told.why() is None


@pytest.mark.parametrize(
    "command",
    [
        "git commit -qam x",
        "sh land.sh",
        "make -s land",
        "git -c alias.ci='commit -qam x' ci",
    ],
)
def test_a_commit_made_where_it_began_keeps_whatever_made_it(two, told, command):  # noqa: F811
    repo, wt = two  # noqa: F811
    _commits_there(told, wt)
    _commits_here(repo, command, told.now + 60)
    told.sh(command, at=60)
    assert "main" in told.why()


@pytest.mark.parametrize("later", [200, 9000], ids=["soon", "much later"])
def test_a_commit_made_after_its_command_returned_keeps(two, told, later):  # noqa: F811
    """In the background, by another tool or in another terminal: no command ran then."""
    repo, wt = two  # noqa: F811
    _commits_there(told, wt)
    told.sh("nohup sh later.sh &", at=60)
    told.sh("ls", at=70)
    _commits_here(repo, "git commit -qam x", told.now + later)
    assert "main" in told.why()


def test_a_commit_just_before_the_session_began_keeps(two, told):  # noqa: F811
    """The clocks of the transcript and of git may differ."""
    repo, wt = two  # noqa: F811
    _commits_there(told, wt)
    _commits_here(repo, "git commit -qam x", told.now - 60)
    assert "main" in told.why()


@pytest.mark.parametrize("log", ["gone", "empty", "odd", "written since", "out of order"])
@pytest.mark.parametrize("name", ["HEAD", "refs/heads/main"])
def test_a_log_that_does_not_tell_keeps(two, told, log, name):  # noqa: F811
    repo, wt = two  # noqa: F811
    _commits_there(told, wt)
    path = repo / ".git" / "logs" / name
    text, then = path.read_text(), path.stat().st_mtime
    if log == "gone":
        path.rename(repo / ".git" / "away")
    elif log == "empty":
        path.write_text("")
    elif log == "odd":
        path.write_text("what is this\n")
    elif log == "out of order":
        path.write_text(text.replace(f"> {int(then)} ", f"> {int(then) + 99} ") + text)
    if log not in ("gone", "written since"):
        os.utime(path, (then, then))
    elif log == "written since":
        os.utime(path, (time.time(), time.time()))
    assert "main" in told.why()


def test_a_command_that_names_the_checkout_keeps(two, told):  # noqa: F811
    repo, wt = two  # noqa: F811
    _commits_there(
        told,
        wt,
        command=f"git commit --allow-empty -qm x && make -f {repo}/Makefile land",
    )
    assert "main" in told.why()
