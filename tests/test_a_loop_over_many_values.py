"""A command that loops over more values than are put in: one that only looks is no reason to
keep its session, any other is (#881). Repositories are made for real."""

from __future__ import annotations

import pytest
from test_reaper_keeps_more import (  # noqa: F401
    Told,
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
]


def _loop(do, at):
    """``do`` for each of :data:`MANY`, its ``{repo}`` put in."""
    return f"for r in {MANY}; do {do.replace('{repo}', str(at))}; done"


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
