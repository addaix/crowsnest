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
    "half in quotes": 'cd "{base}"/other && {work}',
    "a quoted variable and the rest": 'B={base}\ncd "$B"/other\n{work}',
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
    ownwork._worktree_since(str(wt))  # asked before, by the last read of this process
    if again:
        _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
        later = time.time() + 60
        os.utime(wt / ".git", (later, later))
    assert "fix-9134" in told.why()


def test_the_lines_of_a_file_are_known_under_both_its_names(tmp_path, repo, told):
    """What it wrote before the rename is pushed; what it wrote after is not."""
    other, new = _checkout(tmp_path, "other"), tmp_path / "renamed"
    how = {"old_string": "a = 1\n", "new_string": "a = 1\nb = 1\n"}
    told.call("Edit", file_path=str(other / "a.py"), at=-900, **how)
    (other / "a.py").write_text("a = 1\nb = 1\n")
    _git("commit", "-qam", "b", cwd=other)
    _git("push", "-q", cwd=other)
    other.rename(new)
    told.sh(f"mv {other} {new}", at=-600)
    told.sh("true", at=-450)
    how = {"old_string": "b = 1\n", "new_string": "b = 1\nc = 1\n"}
    told.call("Edit", file_path=str(new / "a.py"), at=-300, **how)
    (new / "a.py").write_text("a = 1\nb = 1\nc = 1\n")
    assert f"its own uncommitted change in {new}" in told.why()


@pytest.mark.parametrize(
    "moves",
    [
        ("mv b store", "mv store s2", "mv s2 s3"),
        ("mkdir old", "mv b old/", "mv old s3"),
        ("mv b s3",),
    ],
)
def test_a_folder_moved_into_another_that_moved_on(moves, tmp_path, repo, told):
    """``mv b store`` puts it in ``store`` where that is a folder."""
    other = _checkout(tmp_path, "b")
    told.sh(f"cd {other} && sed -i s/1/2/ a.py", at=-900)
    (other / "a.py").write_text("a = 2\n")
    (tmp_path / "s3").mkdir()
    other.rename(tmp_path / "s3" / "b")
    for n, move in enumerate(moves):
        told.sh(f"cd {tmp_path} && {move}", at=n - 600)
    told.sh("true", at=-300)
    assert f"its own uncommitted change in {tmp_path / 's3' / 'b'}" in told.why()


def test_one_temporary_file_moved_to_many_places_has_not_that_many_names(repo, told):
    for n in range(MAX_SPELLINGS + 40):
        (repo / f"m{n}.py").write_text("a = 1\n")
        told.sh(f"sed s/1/2/ m{n}.py > t && mv t m{n}.py", at=n - 900)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "all", cwd=repo)
    _git("push", "-q", cwd=repo)
    told.sh("git push", at=0)
    assert told.why() is None


MANY = range(2 * MAX_SPELLINGS)
LONG = {
    "whole paths, a line each": "for f in \\\n{files}\ndo sed -i s/1/2/ $f\ndone",
    "whole paths": "for f in {files}; do sed -i s/1/2/ $f; done",
    "from the folder above": "cd {base}; for f in {near}; do sed -i s/1/2/ $f; done",
    "folders": "cd {base}; for r in {names} b; do cp new.yml $r; done",
    "a cd with an option": "cd {base}; for r in {names} b; do (cd -- $r && make); done",
    "a cd in quotes": 'for r in {names} b; do (cd "{base}/$r" && make); done',
    "through a second name": 'for r in {names} b; do t="{base}/$r"; cp x $t/a.py; done',
}


@pytest.mark.parametrize("line", LONG.values(), ids=LONG)
def test_a_long_loop_that_reaches_a_checkout_keeps_the_session(
    line, tmp_path, repo, told
):
    other = _checkout(tmp_path, "b")
    files = [f"{other}/m{n}.py" for n in MANY] + [f"{other}/a.py"]
    names = " ".join(f"r{n}" for n in MANY)
    near = " ".join(f"b/m{n}.py" for n in MANY)
    told.sh(f"git -C {other} status", at=-900)
    told.sh(line.format(files=" ".join(files), near=near, names=names, base=tmp_path))
    (other / "a.py").write_text("a = 2\n")
    try:
        assert f"its own uncommitted change in {other}" in told.why()
    except RuntimeError as exc:  # a check that raises keeps
        assert "more than" in str(exc)


def test_a_command_run_after_the_rename_is_not_one_in_the_new_place(tmp_path, repo, told):
    old, new = _checkout(tmp_path, "b"), tmp_path / "c"
    old.rename(new)
    told.sh(f"git -C {old} log -1", at=-9)
    told.sh(f"mv {old} {new}", at=-6)
    told.sh(f"git -C {old} status", at=-3)
    said = [c.text for c in ownwork.own_work([told.transcript]).commands]
    assert f"git -C {new} log -1" in said and f"git -C {new} status" not in said


def test_a_glob_is_followed_into_so_many_folders_only(tmp_path, monkeypatch):
    for n in range(4):
        (tmp_path / f"d{n}" / "x").mkdir(parents=True)
    assert "d3/x" in spellings(f"ls {tmp_path}/*/x*")[0]
    monkeypatch.setattr("crowsnest.spellings._MOST_LISTED", 3)
    assert "d3/x" not in " ".join(spellings(f"ls {tmp_path}/*/x*"))


def test_what_is_known_of_a_folder_goes_with_it_when_it_is_renamed(tmp_path, repo, told):
    old, new = tmp_path / "w1", tmp_path / "w2"
    new.mkdir()
    told.cwd = old  # where it started
    told.records[0]["cwd"] = str(old)
    for at, folder, line in ((-9, old, "b = 1"), (-3, new, "c = 1")):
        how = {"old_string": "x\n", "new_string": line + "\n"}
        (new / "a.py").write_text(line + "\n")
        told.call("Edit", file_path=str(folder / "a.py"), at=at, **how)
    told.sh(f"mv {old} {new}", at=-6)
    work = ownwork.own_work([told.transcript])
    assert {"b = 1", "c = 1"} <= set(dict(work.lines)[str(new / "a.py")][0])
    assert work.home == str(new)


def test_a_folder_that_is_still_there_is_not_gone(tmp_path, repo, told):
    told.sh("cd docs && git status", at=-9)
    told.sh("cd nowhere && git status", at=-6)
    here, gone = ownwork.own_work([told.transcript]).commands
    assert not here.moves_to_gone and gone.moves_to_gone


def test_a_folder_apart_is_never_listed(tmp_path, repo, told, monkeypatch):
    for name in ("Mail", "Docs"):
        (tmp_path / "home" / name).mkdir(parents=True)
    seen, real = [], os.listdir
    monkeypatch.setattr(ownwork, "_apart", lambda p: "Mail" in str(p))
    monkeypatch.setattr(os, "listdir", lambda f: seen.append(str(f)) or real(f))
    told.sh(f"ls {tmp_path}/home/*/*")
    ownwork.own_work([told.transcript])
    assert str(tmp_path / "home" / "Docs") in seen
    assert not any("Mail" in f for f in seen)


def test_a_file_renamed_there_and_back_has_two_names(tmp_path, repo, told):
    for n in range(40):
        told.sh("mv a.py a.off && make; mv a.off a.py", at=n - 50)
    began = time.monotonic()
    work = ownwork.own_work([told.transcript])
    assert time.monotonic() - began < 2 and len(work.commands) < 200


def _in_the_background(told, line, *, ended):
    told.call("Bash", command=line, run_in_background=True, at=-600, result=STARTED)
    text = f"<task-notification><task-id>b1</task-id><status>{ended}</status></task-notification>"
    told._add(0, type="user", message={"role": "user", "content": text})


STARTED = "Command running in background with ID: b1."
#: Commands that move to a folder no word of theirs shows, or seem to.
UNREAD = {
    "a folder nothing can tell": ('cd "$(cat where.txt)" && make', True),
    "back from a folder of its own": ("cd docs && make && cd -", False),
    "pushd and popd": ("pushd docs >/dev/null\nmake\npopd", False),
    "a variable it gives": ("R={repo}/docs\ncd $R\nmake", False),
    "a script it writes": (
        'cat > run.sh <<\'EOF\'\ncd "$(dirname "$0")"\nmake\nEOF\nmake',
        False,
    ),
}


@pytest.mark.parametrize("line, doubt", UNREAD.values(), ids=UNREAD)
def test_only_a_folder_nothing_can_tell_takes_another_change(
    line, doubt, tmp_path, repo, told
):
    """Somebody else's change, in a checkout it looked at, while the command ran."""
    other = _checkout(tmp_path, "other")
    told.sh(f"git -C {other} status", at=-900)
    told.sh(line.format(repo=repo), at=-60, took=2 * TOOK)
    (other / "a.py").write_text("a = 2\n")
    assert (f"its own uncommitted change in {other}" in (told.why() or "")) is doubt


def test_what_ran_on_in_the_background_must_name_the_folder(tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    told.sh(f"git -C {other} status", at=-900)
    _in_the_background(told, 'cd "$(cat where.txt)" && make', ended="completed")
    (other / "a.py").write_text("a = 2\n")
    assert told.why() is None


@pytest.mark.parametrize("seen", ["for w in m; do\n  git -C {base}/$w log -1\ndone", ""])
def test_a_commit_on_main_is_found_beside_a_worktree_only_read(
    seen, tmp_path, repo, told
):
    """It commits on ``main``, moves to another branch, then looks at the worktree that
    has ``main`` now."""
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "two", cwd=repo)
    told.sh("git commit -qam two", took=TOOK)
    _git("switch", "-qc", "later", "origin/main", cwd=repo)
    told.sh("git switch -c later origin/main", at=TOOK)
    _git("worktree", "add", "-q", str(tmp_path / "m"), "main", cwd=repo)
    if seen:
        told.sh(seen.format(base=tmp_path), at=2 * TOOK)
    assert "commits it made on main of work are not landed" in told.why()


def test_a_commit_in_a_folder_nothing_can_tell_that_it_names(tmp_path, repo, told):
    other = _checkout(tmp_path, "other")
    told.sh(f"git -C {other} status", at=-900)
    (other / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "two", cwd=other)
    told.sh('cd "$(cat base.txt)/other" && git commit -qam two', took=TOOK)
    assert "commits it made on main of other are not landed" in told.why()


@pytest.mark.parametrize(
    "line",
    [
        'for w in {wts}/*/; do echo "== $w"; git -C $w status -sb; done',
        "for w in {wts}/*/; do\n  cd $w && git log -1\ndone",
        "for w in {wts}/*; do (cd $w && git status -sb); done",
        "for w in {wts}/*; do [ -d $w ] && git -C $w log -1; done",
        'for w in w1; do\n  b=$(git -C {wts}/$w branch --show-current)\n  echo "$w $b"\ndone',
        "for n in {many}; do echo $n; gh api repos/o/r/issues/$n; done",
    ],
)
def test_a_survey_of_worktrees_claims_none(line, tmp_path, repo, told):
    wts = tmp_path / "wts"
    _git("worktree", "add", "-q", "-b", "theirs", str(wts / "w1"), cwd=repo)
    (wts / "w1" / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "theirs", cwd=wts / "w1")
    many = " ".join(map(str, range(700, 700 + 2 * MAX_SPELLINGS)))
    told.sh(line.format(wts=wts, many=many))
    assert told.why() is None


def test_a_loop_that_works_in_a_worktree_claims_it(tmp_path, repo, told):
    wts = tmp_path / "wts"
    _git("worktree", "add", "-q", "-b", "own", str(wts / "w1"), cwd=repo)
    (wts / "w1" / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "own", cwd=wts / "w1")
    told.sh(f"for w in {wts}/*/; do echo $w; (cd $w && make); done")
    assert "HEAD (own) is not landed" in told.why()


def test_a_worktree_it_started_in_is_its_own_after_a_move(tmp_path, repo, told):
    old, new = tmp_path / "w1", tmp_path / "w2"
    _git("worktree", "add", "-q", "-b", "own", str(old), cwd=repo)
    (old / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "own", cwd=old)
    told.cwd = old
    told.records[0]["cwd"] = str(old)
    told.sh("git status", at=-9)
    _git("worktree", "move", str(old), str(new), cwd=repo)
    told.cwd = repo
    told.sh(f"git worktree move {old} {new}")
    assert "HEAD (own) is not landed" in told.why()


# The spellings themselves --------------------------------------------------------------


def test_two_loops_are_put_in_together():
    text = "for a in 1 2; do for b in x y; do cd /r/$a/$b && make; done; done"
    said = {s.split("cd ")[1].split(" ")[0] for s in spellings(text)}
    assert said == {"/r/1/x", "/r/1/y", "/r/2/x", "/r/2/y"}


def test_too_many_values_are_never_left_out_in_silence():
    many = " ".join(f"d{i}" for i in range(MAX_SPELLINGS + 1))
    with pytest.raises(RuntimeError, match="more than 64 values"):
        spellings(f"for r in {many}; do cd /x/$r && make; done")


def test_a_long_loop_counts_only_where_it_names_a_folder(tmp_path):
    many = " ".join(f"{i}" for i in range(2 * MAX_SPELLINGS))
    (tmp_path / "d").mkdir()
    lines = ["echo $n", "gh api repos/o/r/issues/$n", "curl https://x.org/d/$n"]
    lines += [
        't="issue $n"; echo "$t"',
        "gh api x > /tmp/$n.json",
        "echo $n " + "aB3" * 40_000,
    ]
    for line in lines:
        said = spellings(f"for n in {many}; do {line}; done", cwd=str(tmp_path))
        assert len(said) == 1
    (tmp_path / ".git").mkdir()
    for line in ("rm d/$n", "cd $n", "git -C /x/$n pull", 'pushd "$n"'):
        with pytest.raises(RuntimeError, match="more than 64 values"):
            spellings(f"for n in {many}; do {line}; done", cwd=str(tmp_path))


def test_a_glob_lists_no_folder_that_may_not_be_looked_in(tmp_path, monkeypatch):
    for name in ("Mail", "Docs"):
        (tmp_path / name / "in").mkdir(parents=True)
    seen, real = [], os.listdir
    monkeypatch.setattr(os, "listdir", lambda f: seen.append(str(f)) or real(f))
    said = spellings(
        f"ls {tmp_path}/*/i*", may_look=lambda f: os.path.basename(f) != "Mail"
    )
    assert str(tmp_path / "Docs" / "in") in said[0] and "Mail" not in said[0]
    assert str(tmp_path / "Mail") not in seen and str(tmp_path / "Docs") in seen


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
