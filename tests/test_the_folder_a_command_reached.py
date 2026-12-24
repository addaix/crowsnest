"""Work left in another checkout than the one the session sat in, where its command said
the folder in a way of its own: a variable of an earlier line, a loop, two ``cd`` steps, a
group, ``pushd``, a glob, or a name the checkout no longer has. Repositories are made for
real; the commands are only told."""

from __future__ import annotations

import os
import time

import pytest
from test_reaper_keeps_more import _checkout, _git, git_env, repo, told  # noqa: F401

from crowsnest import ownwork
from crowsnest.spellings import MAX_SPELLINGS, spellings

pytestmark = pytest.mark.skipif(os.name == "nt", reason="shell paths")

#: How long a command that made something here is said to have run (a slow machine).
TOOK = 120

#: Ways to be in the checkout ``other``, whose parent folder is ``{base}``.
REACHED = {
    "a variable": "R={other}\ncd $R\n{work}",
    "a variable, quoted": 'R="{other}"\ncd "$R" && {work}',
    "a variable of a variable": "BASE={base}\nR=$BASE/other\ncd ${{R}} && {work}",
    "an exported one": "export R={other}\ncd $R\n{work}",
    "a loop": "for r in repo other; do\n  cd {base}/$r && {work}\ndone",
    "a loop on one line": "for r in repo other; do (cd {base}/$r && {work}); done",
    "two steps": "cd {base} && cd other && {work}",
    "a subshell": "(cd {other}\n{work})",
    "a group": "{{ cd {other}\n{work}\n}}",
    "a branch": "if cd {other}; then\n{work}\nfi",
    "a comment": "cd {other}  # the other one\n{work}",
    "a quiet cd": "cd {other} >/dev/null 2>&1\n{work}",
    "pushd": "pushd {other} >/dev/null\n{work}\npopd",
}


def _told(way, work, tmp_path):
    return REACHED[way].format(other=tmp_path / "other", base=tmp_path, work=work)


@pytest.mark.parametrize("way", REACHED)
def test_an_edit_there_keeps_the_session(way, tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    told.sh(_told(way, "sed -i s/1/2/ a.py", tmp_path))
    assert f"its own uncommitted change in {other}" in told.why()


@pytest.mark.parametrize("way", REACHED)
def test_a_commit_there_on_main_keeps_the_session(way, tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "two", cwd=other)
    told.sh(_told(way, "git commit -qam two", tmp_path), took=TOOK)
    assert f"{other}'s HEAD (main) is not landed" in told.why()


# a redirect to nowhere after a `cd` is taken for a write that ran there, as it was before
@pytest.mark.parametrize("way", sorted(set(REACHED) - {"a quiet cd", "pushd"}))
def test_a_look_there_keeps_nothing(way, tmp_path, repo, told):
    """Another session's change, in a checkout this one only read."""
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    told.sh(_told(way, "git log -1", tmp_path))
    assert told.why() is None


@pytest.mark.parametrize(
    "line",
    [
        "R={other}\nsed -i s/1/2/ $R/a.py",
        "R={other}\ncat > $R/a.py <<EOF\na = 2\nEOF",
        "for r in repo other; do\n  sed -i s/1/2/ {base}/$r/a.py\ndone",
        "for r in {base}/*/; do\n  sed -i s/1/2/ $r/a.py\ndone",
        "sed -i s/1/2/ {other}/*.py",
        "sed -i s/1/2/ {other}/{{a,c}}.py",
    ],
)
def test_a_file_named_from_elsewhere_is_its_own(line, tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    (other / "a.py").write_text("a = 2\n")
    told.sh(line.format(other=other, base=tmp_path))
    assert f"its own uncommitted change in {other}" in told.why()


def test_a_folder_with_a_space_is_read_whole(tmp_path, repo, told):
    other = _checkout(tmp_path, "my lib")
    (other / "a.py").write_text("a = 2\n")
    told.sh(f"cd '{other}' && sed -i s/1/2/ a.py")
    assert f"its own uncommitted change in {other}" in told.why()


def test_a_folder_nothing_can_tell_is_doubt_while_the_command_ran(tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    told.sh(f"git -C {other} status")
    (other / "a.py").write_text("a = 2\n")
    told.sh('cd "$(cat where.txt)"\nsed -i s/1/2/ a.py', took=TOOK)
    assert f"its own uncommitted change in {other}" in told.why()


def test_a_folder_nothing_can_tell_is_no_doubt_at_another_time(tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    told.sh(f"git -C {other} status", at=-900)
    told.sh('cd "$(cat where.txt)"\nsed -i s/1/2/ a.py', at=-600)
    (other / "a.py").write_text("a = 2\n")  # somebody else, ten minutes after
    assert told.why() is None


@pytest.mark.parametrize("work", ["an edit", "a commit"])
@pytest.mark.parametrize(
    "rename", ["mv {old} {new}", "cd {base} && mv other renamed", "mv {old}/ {new}"]
)
def test_a_checkout_renamed_since_is_still_looked_at(work, rename, tmp_path, repo, told):
    other, new = _checkout(tmp_path, "other"), tmp_path / "renamed"
    (other / "a.py").write_text("a = 2\n")
    if work == "an edit":
        told.call(
            "Edit", file_path=str(other / "a.py"), old_string="1", new_string="2", at=-9
        )
    else:
        _git("commit", "-qam", "two", cwd=other)
        told.sh(f"cd {other} && git commit -qam two", at=-9, took=TOOK)
    other.rename(new)
    told.sh(rename.format(old=other, new=new, base=tmp_path))
    told.sh(f"git -C {new} log -1", at=1)
    assert str(new) in told.why()


def test_a_worktree_moved_since_keeps_its_uncommitted_change(tmp_path, repo, told):
    old, new = tmp_path / "w1", tmp_path / "w2"
    _git("worktree", "add", "-q", "--detach", str(old), cwd=repo)
    (old / "a.py").write_text("a = 2\n")
    told.sh(f"cd {old} && sed -i s/1/2/ a.py", at=-9)
    _git("worktree", "move", str(old), str(new), cwd=repo)
    told.sh(f"git worktree move {old} {new}")
    assert f"its own uncommitted change in {new}" in told.why()


@pytest.mark.parametrize("again", [True, False])
def test_a_commit_in_a_worktree_whose_path_was_used_again(again, tmp_path, repo, told):
    """Its branch, whose name a command computed, is all that holds the commit."""
    wt = tmp_path / "pr"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    _git("switch", "-qc", "fix-9134", cwd=wt)
    (wt / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "two", cwd=wt)
    _git("worktree", "remove", str(wt), cwd=repo)
    told.sh(
        f'cd {wt} && git switch -c "fix-$(date +%s)" && sed -i s/1/2/ a.py'
        " && git commit -qam two",
        at=-5,
        took=5,
    )
    told.sh("git status", at=1)
    if again:
        _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
        later = time.time() + 60
        os.utime(wt / ".git", (later, later))
    assert "fix-9134" in told.why()


# The spellings themselves --------------------------------------------------------------


def test_two_loops_are_put_in_together():
    text = "for a in 1 2; do for b in x y; do cd /r/$a/$b && make; done; done"
    said = {s.split("cd ")[1].split(" ")[0] for s in spellings(text)}
    assert said == {"/r/1/x", "/r/1/y", "/r/2/x", "/r/2/y"}


def test_too_many_values_are_never_left_out_in_silence():
    many = " ".join(f"d{i}" for i in range(MAX_SPELLINGS + 1))
    with pytest.raises(RuntimeError, match="more than 64 values"):
        spellings(f"for r in {many}; do cd /x/$r && make; done")


def test_a_value_taken_from_another_command_is_left_as_it_is():
    assert spellings("R=$(mktemp -d)\ncd $R\nmake") == []
    assert all("cd $r" in s for s in spellings("for r in $(ls); do cd $r; done"))


@pytest.mark.parametrize(
    "text",
    ["$" * 20_000, "cd " * 9_000, "R=" * 9_000, "{a," * 9_000, "(" * 20_000 + "cd x"]
    + ["for x in " * 4_000, "'/ " * 9_000, "a/* " * 60],
)
def test_a_long_command_is_read_in_a_moment(text, tmp_path):
    began = time.monotonic()
    spellings(text, cwd=str(tmp_path))
    assert time.monotonic() - began < 2


def test_a_command_is_judged_as_written_too(tmp_path, repo, told):
    """After ``)`` the shell is back where it was."""
    other = _checkout(tmp_path, "other")
    (repo / "a.py").write_text("a = 2\n")
    told.sh(f"(cd {other}\ngit log -1)\nsed -i s/1/2/ a.py")
    assert f"its own uncommitted change in {repo}" in told.why()
    work = ownwork.own_work([told.transcript])
    assert len(work.commands) == 2 and work.commands[0].text.startswith("(cd ")
