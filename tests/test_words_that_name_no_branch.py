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

from crowsnest import guard, ownwork, spellings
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
    # a runner's name that is a word given to another command
    "git push origin next dev",
    "git rebase next dev",
    "git fetch origin make dev:dev",
    "gh pr create --base next --head dev",
    "./land.sh yarn dev",
    "just land dev",
    "make land dev",
    "npm run land -- dev",
    'git commit -am "make dev"',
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
    for file in (log, at / ".git" / "refs" / "heads" / "dev"):
        os.utime(file, (LONG_AGO, LONG_AGO))
    # nothing can make a file look unchanged for long: here the time it was given counts
    monkeypatch.setattr(ownwork, "_changed_at", lambda seen: seen.st_mtime)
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


def test_a_move_given_an_old_date_keeps_as_before(told, old, monkeypatch):  # noqa: F811
    """The reflog says the committer's date, and a script may set it."""
    (old / "a.py").write_text("a = 10\n")
    _git_at(LONG_AGO, "commit", "-qam", "new", cwd=old, monkeypatch=monkeypatch)
    told.sh(f"ls {old}").sh("make dev", at=10)
    assert "dev" in told.why()


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no change time")
def test_a_move_hidden_by_an_old_time_keeps(told, old, monkeypatch):  # noqa: F811
    (old / "a.py").write_text("a = 10\n")
    _git_at(LONG_AGO, "commit", "-qam", "new", cwd=old, monkeypatch=monkeypatch)
    _git("pack-refs", "--all", cwd=old)
    os.utime(old / ".git" / "logs" / "refs" / "heads" / "dev", (1.7e9, 1.7e9))
    told.sh(f"ls {old}").sh("make dev", at=10)
    assert told.why() is None  # by the time it was given
    monkeypatch.undo()
    assert "dev" in told.why()


def test_a_move_whose_reflog_was_expired_keeps_as_before(told, old):  # noqa: F811
    (old / "a.py").write_text("a = 10\n")
    _git("commit", "-qam", "new", cwd=old)
    _git("reflog", "expire", "--expire=now", "--all", cwd=old)
    _git("pack-refs", "--all", cwd=old)
    assert (old / ".git" / "logs" / "refs" / "heads" / "dev").read_text() == ""
    told.sh(f"ls {old}").sh("make dev", at=10)
    assert "dev" in told.why()


def test_a_session_whose_first_records_have_no_time_began_at_its_first_time(tmp_path):
    path = tmp_path / "t.jsonl"
    dated = '{"timestamp": "2026-01-01T00:00:00Z"}\n'
    later = '{"timestamp": "2026-01-02T00:00:00Z"}\n'
    path.write_text('{"type": "summary"}\n' * 60 + later + dated)
    assert guard._first_stamp(path) == guard._epoch("2026-01-01T00:00:00Z")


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


@pytest.mark.parametrize(
    "command",
    [
        "touch {}/{{{}}}/{{new,other}}.py",
        "sed -i s/1/2/ {}/{{{}}}/a.py",
    ],
)
def test_work_in_a_folder_of_a_long_list_in_braces_keeps(repo, tmp_path, told, command):  # noqa: F811
    at = _checkout(tmp_path, "d57")
    names = ",".join(["d57", *(f"a-folder-with-a-long-name-{i}" for i in range(100))])
    told.sh(command.format(tmp_path, names))
    assert told.why() is None
    (at / "a.py").write_text("a = 2\n")
    (at / "new.py").write_text("b = 1\n")
    assert "d57" in told.why()


@pytest.mark.parametrize(
    "command",
    [
        "for f in $(echo a.py); do sed -i s/1/2/ {}/{{{}}}/$f; done",
        'f=$(cat name); sed -i s/1/2/ "{}"/{{{}}}/"$f"',
        "sed -i s/1/2/ {}/{{{{q1,q2}},{}}}/$f",
        "sed -i s/1/2/ {}/{{{},'x'}}/a.py",
        "sed -i s/1/2/ {}/{{{},x\\\n}}/a.py",
        "sed -i s/1/2/ {}/{{{},d{{50..60}}}}/a.py",
        'sed -i s/1/2/ "{}"/{{{}}}/a.py',
        "bash -c 'sed -i s/1/2/ {}/{{{}}}/a.py'",
        "bash -c 'sed -i s/1/2/ {}/{{{}}}/a.py '",
        "bash -c 'cd /; sed -i s/1/2/ {}/{{{}}}/a.py ; true'",
        "ssh x 'sed -i s/1/2/ {}/{{{}}}/a.py ; true'",
        'sh -c "sed -i s/1/2/ {}/{{{}}}/a.py ; true"',
        "eval 'sed -i s/1/2/ {}/{{{}}}/a.py ; true'",
        "echo `sed -i s/1/2/ {}/{{{}}}/a.py ; true`",
        "sed -i s/1/2/ {}/{{{}}}*/a.py",
        "for x in {}/{{{}}}/?.py; do sed -i s/1/2/ $x; done",
        "export HOME={}; sed -i s/1/2/ ~/{{{}}}/a.py",
        "read HOME < {}/x; sed -i s/1/2/ ~/{{{}}}/a.py",
        "sed -i s/1/2/ {}/{{{},d}}{{56..58}}/a.py",
    ],
)
def test_a_long_list_in_braces_that_is_not_all_read_keeps(told, command):  # noqa: F811
    names = ",".join(["d57", *(f"a-folder-with-a-long-name-{i}" for i in range(100))])
    told.sh(command.format("/work/w", names))
    with pytest.raises(RuntimeError, match="--verified"):
        told.why()


def test_a_branch_named_by_two_lists_in_braces_is_read(repo, told):  # noqa: F811
    _git("switch", "-q", "-c", "feat/b3y", cwd=repo)
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "a = 2", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh(
        "for r in {a,b,c,d,e,f,g,h}{1,2,3,4,5,6,7,8}{x,y}; do git branch feat/$r wip; done"
    )
    assert "feat/b3y" in told.why()


def test_lists_in_braces_that_name_too_many_paths_are_not_written_out():
    names = ",".join(f"n{i}" for i in range(3_500))
    with pytest.raises(RuntimeError, match="paths"):
        spellings.every_braced(f"/w/{{{names}}}/{{{names}}}")


@pytest.mark.parametrize(
    "command",
    [
        "ls /tmp/{{a,{}}}/$f",
        "awk '{{a[$1]=$2,b=3}} {} END {{print n}}' a.py",
        """curl -d '{{"a":1,"b":"$c","text":"{}"}}' localhost""",
        'git log --format="{{%h,%s}} {} $x"',
    ],
)
def test_long_text_with_braces_in_quotes_is_no_list_of_files(repo, told, command):  # noqa: F811
    told.sh(f"cd {repo} && " + command.format("/x/ {n+=$2} " * 40))
    assert told.why() is None


@pytest.mark.parametrize("given", ["npm" + " -C =a" * 60 + ";", "npm -C " + "=" * 50_000])
def test_a_command_with_many_options_is_read_in_a_moment(given):
    began = time.process_time()
    OwnWork(commands=(Command(given),)).names_branch("dev", surely=True)
    assert time.process_time() - began < 5
