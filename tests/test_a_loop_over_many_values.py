"""A command that loops over more values than are put in: one that only looks is no reason to
keep its session, any other is (#881). Repositories are made for real."""

from __future__ import annotations

import pytest
from test_reaper_keeps_more import (  # noqa: F401
    Told,
    _checkout,
    _git,
    git_env,
    repo,
    told,
)

from crowsnest.ownwork import surely_only_looks
from crowsnest.spellings import MAX_SPELLINGS

MANY = " ".join(f"d{i}" for i in range(100))
assert len(MANY.split()) > MAX_SPELLINGS

LOOKS = [
    "git -C {repo}/../$r status -sb",
    "cd {repo}/../$r && git log --oneline -3 && cd -",
    'cd "{repo}/../$r" 2>/dev/null || continue; git branch -a | wc -l',
    "echo == $r; ls {repo}/$r; cat {repo}/$r/README.md | head -5",
    "if [ -d {repo}/$r ]; then echo $r; fi",
    "n=$(git -C {repo}/../$r log --oneline | wc -l); echo $r $n",
    "(cd {repo}/../$r; gh pr list --state open)",
    "git -C {repo}/../$r stash list; git -C {repo}/../$r worktree list",
]

#: What may leave work somewhere, however little it looks like it.
MAY_LEAVE = [
    "git -C {repo} branch $r",
    "git -C {repo} branch $r origin/main 2>/dev/null",
    "git -C {repo} tag $r; git -C {repo} status",
    "git -C {repo}/../$r add -A",
    "git -C {repo}/../$r commit -qam wip",
    "git -C {repo} push origin HEAD:$r",
    "git -C {repo}/../$r stash",
    "git -C {repo}/../$r fetch",
    "git -C {repo} worktree add ../$r",
    "git -C {repo}/../$r config user.name x",
    "'git' -C {repo} branch $r",
    'g"i"t -C {repo} branch $r',
    "\\git -C {repo} branch $r",
    "/usr/bin/git -C {repo} branch $r",
    "G=git; $G -C {repo} branch $r",
    'echo "$(git -C {repo} branch $r)"',
    "echo `git -C {repo} branch $r`",
    "x=$(git -C {repo} branch $r)",
    "echo $r | xargs git -C {repo} branch",
    "echo git -C {repo} branch $r | sh",
    "bash -c 'git -C {repo} branch $r'",
    "eval git -C {repo} branch $r",
    "cd {repo}/../$r && ./gen.sh",
    "cd {repo}/../$r && make",
    "echo x > {repo}/$r",
    "cat {repo}/a.py | tee {repo}/$r",
    "sort -o {repo}/$r {repo}/a.py",
    "git -C {repo}/../$r diff --output={repo}/$r",
    "find {repo}/$r -name x -delete",
    "gh pr checkout $r",
    "gh repo clone o/$r",
    "gh pr create --head $r",
    "ssh box 'cd $r && git commit -am x'",
    "ssh box make -C $r",
    "git -C {repo} branch `echo fix-$r`",
    "git -C {repo} branch $(echo fix-$r)",
    "test() { touch $1/new.py; }; test {repo}/$r",
    "awk -f fix.awk {repo}/$r/a.py",
    "sed -n 'wnew.py' {repo}/$r/a.py",
    "git -C {repo} -c diff.external=./gen.sh diff main $r",
    "GIT_EXTERNAL_DIFF=./gen.sh git -C {repo} diff main $r",
    "git -C {repo} grep -O./gen.sh $r",
    "rg --pre ./gen.sh $r",
    "curl -s --trace {repo}/$r/new.txt http://localhost",
    ". {repo}/$r/bin/activate",
    'echo a\\"b; git -C {repo} branch $r; echo \\"c',
    "echo x # it's; \n git -C {repo} branch $r # it's",
    "read PATH; git -C {repo}/../$r status",
    # marks in quotes, and quotes in marks
    'echo "at `git -C {repo} branch $r`"',
    "echo $((`git -C {repo} branch $r; echo 1`))",
    "echo '$((' ; git -C {repo} branch $r; echo '))'",
    "echo '$(echo ' ; git -C {repo} branch $r; echo ' )'",
    """echo "${{x%%'"'}}"; git -C {repo} branch $r; echo "${{x%%'"'}}\"""",
    "echo ${{ git -C {repo} branch $r; }}",
    "echo ${{x@P}}",
    # what git is asked, word by word
    "git -C '{repo}/my log dir' branch $r",
    "git -C {repo} branch --list --no-list $r",
    "git -C {repo} diff main $r '--output=b.py'",
    "git -C {repo} diff main $r --outp=b.py",
    "git -C {repo} diff $r",
    "git -C {repo} diff {{main,$r,--output=b.py}}",
    "git -C {repo} diff main --out\\\nput=$r",
    "sed -n 1,5p '-i' {repo}/$r",
    "cd {repo}/$r && echo b >&2$x",
    "o=$(echo x --output={repo}/$r); git -C {repo} diff main..$o",
    "cd {repo}/$r && printf -vPATH %s {repo}/bin:$PATH && git status",
    "[ '-v' \"$r\" ]",
    "[ $r x ]",
]


def _loop(do, at):
    """``do`` for each of :data:`MANY`, its ``{repo}`` put in, as a shell writes it
    (Windows: no backslash)."""
    return f"for r in {MANY}; do {do.replace('{repo}', at.as_posix())}; done"


@pytest.mark.parametrize("do", LOOKS)
def test_a_long_loop_that_only_looks_keeps_nothing(repo, told, do):  # noqa: F811
    told.sh(_loop(do, repo))
    assert told.why() is None


@pytest.mark.parametrize("do", MAY_LEAVE)
def test_a_long_loop_that_may_leave_work_is_never_said_to_look(repo, do):  # noqa: F811
    assert not surely_only_looks(_loop(do, repo))


@pytest.mark.parametrize("left", ["d0", "d57", "d99"])
@pytest.mark.parametrize(
    "do",
    [
        "git -C {repo} branch fix-$r wip",
        "cd {repo} && git branch fix-$r wip",
        "git -C {repo} push -q origin wip:fix-$r && git -C {repo} branch fix-$r wip",
        "git -C {repo} branch $r-fix wip",
    ],
)
def test_a_branch_a_long_loop_made_keeps_the_session(repo, told, do, left):  # noqa: F811
    """Any one of them, not only the first."""
    _git("switch", "-q", "-c", "wip", cwd=repo)
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "a = 2", cwd=repo)
    name = f"{left}-fix" if "$r-fix" in do else f"fix-{left}"
    _git("branch", "-m", name, cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh(_loop(do, repo))
    assert name in told.why()


def test_the_refusal_says_which_command_and_what_to_do(repo, told):  # noqa: F811
    told.sh(_loop("cd {repo}/../$r && make", repo))
    with pytest.raises(RuntimeError) as said:
        told.why()
    at = told.records[1]["timestamp"][:16]
    for words in ("more than 64 values", at, str(repo), "--verified"):
        assert words in str(said.value)


@pytest.mark.parametrize("later", ["git switch -c mine", "git branch mine"])
def test_work_beside_a_long_loop_that_looks_still_keeps(repo, told, later):  # noqa: F811
    _git("switch", "-q", "-c", "mine", cwd=repo)
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "a = 2", cwd=repo)
    told.sh(_loop("git -C {repo}/../$r status", repo)).sh(later, at=60)
    assert "mine" in told.why()


@pytest.mark.parametrize("many", [60, 100])
@pytest.mark.parametrize(
    "later",
    [
        "cd $T/d57 && git commit -qam x",
        'cd "$(cat where)" && git switch -c land.sh && git commit -qam x',
        "./land.sh",
    ],
)
def test_later_work_where_a_long_loop_looked_keeps(repo, told, tmp_path, later, many):  # noqa: F811
    """The loop is what tells that the session was in ``d57``."""
    at = _checkout(tmp_path, "d57")
    names = " ".join(f"d{i}" for i in range(many))
    loop = f"for r in {names}; do git -C {tmp_path.as_posix()}/$r status -sb; done"
    _git("switch", "-q", "-c", "land.sh", cwd=at)
    (at / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "x", cwd=at)
    told.sh(loop, at=-30).sh(later, at=-5, took=30)  # the commit was made while it ran
    assert "d57" in told.why()


def test_a_look_at_more_than_can_be_written_out_keeps(repo, told):  # noqa: F811
    names = " ".join(f"d{i}" for i in range(1_500))
    told.sh(f"for r in {names}; do git -C {repo.as_posix()}/../$r status -sb; done")
    with pytest.raises(RuntimeError, match="--verified"):
        told.why()


@pytest.mark.parametrize("many", [60, 100])
def test_a_branch_named_by_a_second_loop_is_read_or_the_session_kept(repo, told, many):  # noqa: F811
    _git("switch", "-q", "-c", "fix-b57", cwd=repo)
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "a = 2", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    look = " ".join(f"d{i}" for i in range(many))
    made = " ".join(f"b{i}" for i in range(many))
    told.sh(
        f"for r in {look}; do git -C {repo.as_posix()}/../$r status -sb; done;"
        f" for b in {made}; do git branch fix-$b wip; done"
    )
    if many <= 64:
        assert "fix-b57" in told.why()
    else:
        with pytest.raises(RuntimeError, match="--verified"):
            told.why()


def test_two_long_loops_that_look_keep_the_session(repo, told):  # noqa: F811
    """They are written out side by side, so not every folder would be."""
    a, b = (" ".join(f"{x}{i}" for i in range(70)) for x in "ab")
    told.sh(
        f"for o in {a}; do for r in {b}; do git -C {repo.as_posix()}/../$o/$r status; done; done"
    )
    with pytest.raises(RuntimeError, match="--verified"):
        told.why()


@pytest.mark.parametrize(
    "do",
    [
        "for o in {33}; do for d in $r/x $r/y; do git -C {repo}/../$o/$d status; done; done",
        "for o in {33}; do for f in $r/x/a $r/y/a; do head -3 {repo}/../$o/$f; done; done",
        "for o in {33}; do for d in x y; do git -C {repo}/../$o/$r/$d status; done; done",
        "for d in $r $r/docs; do git -C {repo}/../$d status; done",
        "ls {repo}/../$p/$r; p=$r; p=x",
    ],
)
def test_other_names_beside_a_long_loop_keep_the_session(repo, told, do):  # noqa: F811
    """Not each of their values would be put in with each folder."""
    told.sh(_loop(do.replace("{33}", " ".join(f"o{i}" for i in range(33))), repo))
    with pytest.raises(RuntimeError, match="--verified"):
        told.why()


@pytest.mark.parametrize(
    "do",
    [
        "git -C {at}/$(cat {at}/$r/name) status -sb",
        'git -C "{at}/$(cat {at}/$r/name)" status -sb',
        "cat {at}/$r/a.py; o=$(cat name); git -C {at}/$o log -1",
        "o=$(cat {at}/$r/name); p={at}/$o; cd $p && git status",
        "cat {at}/$r/a.py; read o; ls {at}/$o",
        "cat {at}/$r/a.py; read o; if [ -d {at}/$o ]; then echo yes; fi",
        "cat {at}/$r/a.py $o",
        "cat {at}/$r/a.py {at}/$1/a.py",
        "cat {at}/$r/a.py; git -C {at}/$o status; o=d57",
        "cat {at}/$r/a.py; o=d1; git -C {at}/$o status; o=$(cat name)",
        "cat {at}/$r/a.py; git -C {at}/d$((50+7)) status",
        "cat {at}/$r/a.py; for o in $(cat names); do head -3 {at}/$o/a.py; done",
    ],
)
def test_a_long_loop_that_looks_in_a_folder_it_does_not_tell_keeps(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
    do,
):
    """A later command may have worked there."""
    told.sh(f"for r in {MANY}; do {do.replace('{at}', tmp_path.as_posix())}; done")
    with pytest.raises(RuntimeError, match="--verified"):
        told.why()


@pytest.mark.parametrize(
    "do",
    [
        "n=$(git -C {at}/$r log --oneline | wc -l); echo $r $n",
        "p={at}/$r; q=$p/docs; git -C $p status; ls $q",
        's=$(gh pr view 7 --json state); cat {at}/$r/a.py; if [ "$s" = x ]; then echo $s; fi',
        "cat $HOME/x/$r/a.py",
    ],
)
def test_a_long_loop_that_tells_each_folder_it_looks_in_is_no_reason(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
    do,
):
    told.sh(f"for r in {MANY}; do {do.replace('{at}', tmp_path.as_posix())}; done")
    assert told.why() is None
