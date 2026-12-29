"""Words spelled like a branch that name none (``/dev/null``, ``npm run dev``), and a long
list in braces that is no folder (#894). Repositories are made for real."""

from __future__ import annotations

import os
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

from crowsnest.ownwork import Command, OwnWork

#: When the branch of the checkout beside the session's was last committed on.
LONG_AGO = time.time() - 900 * 86400

NO_BRANCH = [
    "ls 2>/dev/null",
    "make lint > /dev/null 2>&1",
    "cat > /dev/null",
    "dd if=/dev/zero of=/dev/null count=1",
    'echo x > "/dev/stderr"',
    "npm run dev",
    "npm --prefix web run dev",
    "pnpm -C web dev",
    "pnpm --filter app run dev &",
    "yarn dev",
    "bun run dev",
    "make dev",
    "npx vite dev",
]

#: Those that never counted: a read, with no output or none kept.
ONLY_READS = ("ls 2>/dev/null", "cat > /dev/null")

NAMED = [
    "git switch dev",
    "git push origin dev 2>/dev/null",
    "npm run dev; git merge dev",
    "git push origin HEAD:dev",
    "git worktree add /w/dev",
    "B=dev; ./land.sh $B",
    "git checkout dev >/dev/null",
    "./land.sh dev",
    "npm run land dev",
    "git -C /dev/shm/dev reset -q",
    "for b in dev; do git branch -D $b; done",
]


def _git_at(when, *args, cwd, monkeypatch):
    with monkeypatch.context() as m:
        m.setenv("GIT_COMMITTER_DATE", f"{int(when)} +0000")
        m.setenv("GIT_AUTHOR_DATE", f"{int(when)} +0000")
        _git(*args, cwd=cwd)


@pytest.fixture
def old(tmp_path, git_env, monkeypatch):  # noqa: F811
    """A checkout left on its ``dev`` branch long ago, with a commit that never landed."""
    at = _checkout(tmp_path, "old")
    _git_at(LONG_AGO, "switch", "-q", "-c", "dev", cwd=at, monkeypatch=monkeypatch)
    (at / "a.py").write_text("a = 9\n")
    _git_at(LONG_AGO, "commit", "-qam", "old", cwd=at, monkeypatch=monkeypatch)
    log = at / ".git" / "logs" / "refs" / "heads" / "dev"
    assert log.read_text().count(f"> {int(LONG_AGO)} ") == 2
    return at


@pytest.mark.parametrize("command", NO_BRANCH)
def test_a_word_that_is_no_branch_keeps_nothing(told, old, command):  # noqa: F811
    told.sh(f"ls {old}").sh(command, at=10)
    assert told.why() is None


@pytest.mark.parametrize("command", NAMED)
def test_a_branch_a_command_names_still_keeps(told, old, command):  # noqa: F811
    told.sh(f"ls {old}").sh(command, at=10)
    assert "dev" in told.why()


@pytest.mark.parametrize("command", [c for c in NO_BRANCH if c not in ONLY_READS])
def test_a_branch_moved_since_the_session_began_keeps_as_before(told, old, command):  # noqa: F811
    """A script may be what moved it."""
    (old / "a.py").write_text("a = 10\n")
    _git("commit", "-qam", "new", cwd=old)
    told.sh(f"ls {old}").sh(command, at=10)
    assert "dev" in told.why()


@pytest.mark.parametrize("log", ["none", "not dated"])
def test_a_branch_whose_moves_cannot_be_read_keeps_as_before(told, old, log):  # noqa: F811
    at = old / ".git" / "logs" / "refs" / "heads" / "dev"
    if log == "none":
        os.rename(at, old / "gone.log")
        (old / ".git" / "info" / "exclude").write_text("gone.log\n")
    else:
        at.write_text("what is this\n")
    told.sh(f"ls {old}").sh("npm run dev", at=10)
    assert "dev" in told.why()


def test_a_branch_called_as_a_script_beside_another_word():
    work = OwnWork(commands=(Command("npm run build && git push origin build"),))
    assert work.names_branch("build", surely=True)
    work = OwnWork(commands=(Command("npm run build -- --base feat && ls 2>/dev/null"),))
    assert not work.names_branch("build", surely=True)
    assert not work.names_branch("dev", surely=True)
    assert work.names_branch("feat", surely=True) and work.names_branch("build")


@pytest.mark.parametrize(
    "command", ["ls {}/{{{}}}", "cat {}/{{{}}}/SKILL.md", "git -C {}/{{{}}} status"]
)
def test_a_long_list_in_braces_is_no_folder(repo, told, command):  # noqa: F811
    names = ",".join(f"a-folder-with-a-long-name-{i}" for i in range(40))
    told.sh(command.format(repo, names))
    assert told.why() is None
    (repo / "a.py").write_text("a = 2\n")  # and the folder above it is still looked at
    told.sh("python3 fix.py")
    assert "a.py" in told.why()
