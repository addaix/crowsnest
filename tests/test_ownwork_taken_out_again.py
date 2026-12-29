"""Finished work the reaper kept too long (#840): a line that an edit added and a later one
took out again, and a commit made in another checkout than the one the command began in.
Neither may let go of anything the checks before kept with a reason."""

from __future__ import annotations

import difflib
import os
import random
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

from crowsnest.composed import composed
from crowsnest.ownwork import OwnWork, _both, _edit_lines

# --- lines taken out again -------------------------------------------------------------


def _edited(told, path, old, new, **more):  # noqa: F811
    """One edit, made and told as Claude Code tells it."""
    text = path.read_text()
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))
    told.call("Edit", file_path=str(path), old_string=old, new_string=new)
    told.records[-1]["toolUseResult"] = {
        "filePath": str(path), "oldString": old, "newString": new, **more
    }  # fmt: skip


def _land(repo, text):  # noqa: F811
    """``text`` as the file on main, pushed."""
    (repo / "a.py").write_text(text)
    _git("commit", "-qam", "land", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)


BASE = "a = 1\nb = 2\nc = 3\n"


@pytest.fixture
def base(repo, told):  # noqa: F811
    _land(repo, BASE)
    return repo / "a.py"


def test_a_line_added_and_taken_out_again_keeps_nothing(base, told):  # noqa: F811
    _edited(told, base, "a = 1\n", "a = 1\nprint(a)\n")
    _edited(told, base, "b = 2", "b = 20")
    _edited(told, base, "print(a)\nb", "b")
    assert "a.py" in told.why()  # b = 20 is not in yet
    _land(base.parent, BASE.replace("b = 2", "b = 20"))
    base.write_text(base.read_text() + "theirs = 1\n")  # another session's line
    assert told.why() is None


@pytest.mark.parametrize(
    "after",
    [
        "a = 1\nb = 20\nprint(a)\nc = 3\n",  # it is there still
        "a = 1\nb = 2\nc = 3\n",  # what it changed was taken back since
    ],
)
def test_what_it_did_besides_still_keeps(base, told, after):  # noqa: F811
    _edited(told, base, "a = 1\n", "a = 1\nprint(a)\n")
    _edited(told, base, "print(a)\nb = 2", "b = 20")
    _land(base.parent, BASE.replace("b = 2", "b = 20"))
    base.write_text(after)
    assert "a.py" in told.why()


@pytest.mark.parametrize("more", ["failed", "no result", {"userModified": True}])
def test_an_edit_that_may_not_have_been_made_as_asked_keeps(base, told, more):  # noqa: F811
    _edited(told, base, "a = 1\n", "a = 1\nprint(a)\n")
    _edited(told, base, "print(a)\nb = 2", "b = 20")
    _land(base.parent, BASE.replace("b = 2", "b = 20"))
    base.write_text(base.read_text() + "theirs = 1\n")
    assert told.why() is None
    if more == "failed":
        told.records[-1]["message"]["content"][0]["is_error"] = True
    elif more == "no result":
        del told.records[-1]["toolUseResult"]
    else:
        told.records[-1]["toolUseResult"].update(more)
    assert "a.py" in told.why()


@pytest.mark.parametrize(
    "first, then",
    [
        ("    b()\n    c()\n", "    b()\n    b()\n    c()\n"),
        ("    b()\n    b()\n    c()\n", "    b()\n    c()\n"),
        ("foo(\n", "foo("),
        ("foo(", "foo(\n"),
    ],
    ids=["one more", "one less", "joined", "split"],
)
def test_a_change_that_landed_and_was_undone_is_the_sessions(first, then):
    """HEAD holds the first edit, the file no more: what is not landed is the second."""
    around = "def a():\n{}    x()\n"
    edits = ((first, then), (then, first))
    lines = None
    for old, new in edits:
        one = _edit_lines("Edit", {"old_string": old, "new_string": new})
        lines = _both(one, lines) if lines or one else None
    work = OwnWork(lines=(("f", lines),), edits=(("f", edits),))
    head, now = around.format(then), around.format(first)
    assert work.owns_dirt("f", *_diff(head, now), landed=head)


@pytest.mark.parametrize(
    "edits, left",
    [
        ([("a", "a\nT"), ("a\nT", "a")], []),
        ([("a", "a\nT"), ("T\nb", "b")], []),
        ([("b", "T\nb"), ("a\nT", "a")], []),
        ([("a", "a\n\nT\n"), ("\nT\n", "")], [("a", "a\n")]),
        ([("a", "a\n\nT\n"), ("\n\nT\n", "")], []),
        ([("a", "a\nT\n\n"), ("a\nT\n\n", "a\n")], [("a", "a\n")]),  # a blank line more
        ([("a\nb", "a\nT\nb"), ("\nT\n", "")], [("a\nb", "ab")]),  # two lines joined
        ([("a", "x y x"), ("x", "z")], None),
        ([("a", "aa"), ("aab", "b")], [("ab", "b")]),
    ],
)
def test_edits_of_one_place_are_put_together(edits, left):
    assert composed(edits) == left


def _diff(head, now):
    """The lines a diff adds and removes; which of two moved lines it names is its choice."""
    lines = [*difflib.ndiff(head.splitlines(), now.splitlines())]
    return [x[2:] for x in lines if x[0] == "+"], [x[2:] for x in lines if x[0] == "-"]


class Edits:
    """A file one session edits with an edit tool, another one adds lines to, and that
    lands now and then: what each check says, and what is true."""

    def __init__(self, rng):
        self.rng, self.n = rng, 0
        self.text = "".join(
            f"line{k} = {k}\n" + "\n" * rng.randrange(2) for k in range(6)
        )
        self.head, self.edits, self.added = self.text, [], []

    def edit(self, old, new):
        if old and old != new and self.text.count(old) == 1:
            self.text = self.text.replace(old, new)
            self.edits.append((old, new))

    def around(self, at, more=2):
        """The lines at ``at`` with some of those beside them, as an edit quotes them."""
        lines = self.text.splitlines(keepends=True)
        low = max(0, at - self.rng.randrange(more))
        high = min(len(lines), at + 1 + self.rng.randrange(more))
        return (
            "".join(lines[low:at]),
            "".join(lines[at : at + 1]),
            "".join(lines[at + 1 : high]),
        )

    def step(self):
        rng, lines = self.rng, self.text.splitlines(keepends=True)
        if not lines:
            return
        at = rng.randrange(len(lines))
        here = [k for k, line in enumerate(lines) if line.strip() in self.added]
        if here and rng.random() < 0.4:
            at = rng.choice(here)  # most often what it added itself
        before, line, after = self.around(at)
        kind = rng.choice(["add", "add", "change", "cut", "cut", "cut blank", "join", "move",
                           "theirs", "land", "part", "twice"])  # fmt: skip
        if kind == "add":
            self.n += 1
            self.added.append(f"new{self.n} = {self.n}")
            blank = "\n" * rng.randrange(2)
            self.edit(
                before + line + after, f"{before}{line}{blank}{self.added[-1]}\n{after}"
            )
        elif kind == "change":
            self.n += 1
            self.edit(before + line + after, f"{before}changed{self.n} = 0\n{after}")
        elif kind == "twice":
            self.edit(before + line + after, before + line + line + after)
        elif kind == "part" and "=" in line:
            self.edit(line.split("=")[0], line.split("=")[0].strip() + "x ")
        elif kind == "cut":
            self.edit(before + line + after, before + after)
        elif kind == "cut blank" and after.startswith("\n"):
            self.edit(before + line + after, before + after[1:])
        elif kind == "join":
            self.edit(before + line + after, before + line.rstrip("\n") + after)
        elif kind == "move" and after:
            self.edit(before + line + after, before + after + line)
        elif kind == "theirs":
            self.n += 1
            lines.insert(at, f"theirs{self.n} = 0\n")
            self.text = "".join(lines)
        elif kind == "land":
            self.head = self.text

    def is_mine(self):
        """Is anything but the other session's lines different from what landed?"""
        head, now = (
            [x for x in text.splitlines() if not x.startswith("theirs")]
            for text in (self.head, self.text)
        )
        return head != now

    def said(self, *, together):
        lines = None
        for k, (old, new) in enumerate(self.edits):
            one = _edit_lines("Edit", {"old_string": old, "new_string": new})
            lines = _both(one, lines) if k else one
        work = OwnWork(
            lines=(("f", lines),), edits=(("f", tuple(self.edits)),) if together else ()
        )
        return work.owns_dirt("f", *_diff(self.head, self.text), landed=self.head)


def test_no_sequence_of_edits_is_let_go_that_was_kept_with_a_reason():
    """Whatever is let go now and was not before has nothing of the session's in it."""
    rng = random.Random(840)
    more = 0
    for _ in range(9_000):
        file = Edits(rng)
        for _ in range(rng.randrange(2, 9)):
            file.step()
        if rng.random() < 0.5:
            file.head = file.text
            for _ in range(rng.randrange(3)):
                file.n += 1
                file.text += f"theirs{file.n} = 0\n"
        if not file.edits or file.head == file.text:
            continue
        before, now = file.said(together=False), file.said(together=True)
        assert before or not now  # nothing that was let go is kept
        if before and not now:
            more += 1
            assert not file.is_mine(), (file.edits, file.head, file.text)
    assert more > 100


# --- where a commit was made --------------------------------------------------------------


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
