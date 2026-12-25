"""Attribution of unlanded work to the session that made it (#198).

Each rule has a test in both directions: the leftover the rule now ignores (another
session's, landed, held, gone, an app's data) keeps nothing, and the session's own
unlanded work of the same kind still keeps it. Synthetic repositories only, with a bare
repository as the remote and a fake pull-request lookup.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

from crowsnest import guard, ownwork


@pytest.fixture
def git_env(monkeypatch):
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }.items():
        monkeypatch.setenv(key, value)


def _git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, git_env):
    remote = tmp_path / "remote.git"
    _git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    work = tmp_path / "work"
    _git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    (work / "a.txt").write_text("a\n")
    _git("add", "a.txt", cwd=work)
    _git("commit", "-qm", "a", cwd=work)
    _git("remote", "add", "origin", str(remote), cwd=work)
    _git("push", "-q", "-u", "origin", "main", cwd=work)
    return work


def _tool(tool, **given):
    return {"message": {"content": [{"type": "tool_use", "name": tool, "input": given}]}}


def _work(tmp_path, *records, cwd=None):
    """A session's own acts from ``records``; every record ran in ``cwd``, as Claude Code
    writes it."""
    t = tmp_path / "t" / "sid.jsonl"
    t.parent.mkdir(parents=True, exist_ok=True)
    from datetime import datetime, timezone

    stamp = {"timestamp": datetime.now(timezone.utc).isoformat()}
    lines = [{**stamp, "cwd": str(cwd)}] if cwd else []
    lines += [{**stamp, **({"cwd": str(cwd)} if cwd else {}), **r} for r in records]
    t.write_text("".join(json.dumps(r) + "\n" for r in lines))
    return ownwork.own_work([t])


def _found(work, *dirs, prs=None, not_work=(), memo=None, git=guard._git):
    checkouts = guard._checkouts([str(d) for d in dirs])
    return ownwork.own_unlanded(
        work,
        checkouts,
        since=0.0,
        git=git,
        is_landed=lambda repo, rev: guard.on_default_branch(repo, rev),
        prs=prs or (lambda slug, branch: []),
        not_work=not_work,
        memo=memo,
    )


def _branch(repo, name, *, push=False):
    _git("checkout", "-qb", name, cwd=repo)
    (repo / f"{name}.txt").write_text(name)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", name, cwd=repo)
    tip = _git("rev-parse", "HEAD", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    return tip


# ------------------------------------------------------------------ uncommitted changes


def test_another_sessions_dirt_in_a_shared_checkout_keeps_nothing(repo, tmp_path):
    (repo / "theirs.py").write_text("x")
    work = _work(tmp_path, _tool("Bash", command=f"git -C {repo} status"), cwd=repo)
    assert _found(work, repo) == []


def test_a_file_its_edits_wrote_keeps_it(repo, tmp_path):
    (repo / "mine.py").write_text("x")
    work = _work(tmp_path, _tool("Edit", file_path=str(repo / "mine.py")), cwd=repo)
    assert "mine.py" in _found(work, repo)[0]


def _worktree_folder(repo, tmp_path):
    """A checkout holding another repository's worktree folder, with two older
    worktrees of other sessions in it (#615)."""
    other = tmp_path / "other"
    _git("init", "-q", "-b", "main", str(other), cwd=tmp_path)
    (other / "o.txt").write_text("o")
    _git("add", ".", cwd=other)
    _git("commit", "-qm", "o", cwd=other)
    folder = repo / "worktrees" / "t" / "other"
    for name in ("old1", "old2"):
        _git("worktree", "add", "-q", "--detach", str(folder / name), cwd=other)
        (folder / name / "scratch.txt").write_text(name)
    return other, folder


def test_a_folder_of_other_sessions_worktrees_is_not_its_change(repo, tmp_path):
    """#615: it made a worktree in the folder and removed it; the folder still holds
    others' worktrees, which git reports as one untracked folder of the checkout."""
    other, folder = _worktree_folder(repo, tmp_path)
    mine = folder / "mine"
    work = _work(
        tmp_path,
        _tool("Bash", command=f"git -C {other} worktree add {mine} -b mine"),
        _tool("Bash", command=f"cd {mine} && python -m pytest -q"),
        _tool("Bash", command=f"git -C {other} worktree remove {mine}"),
        cwd=repo,
    )
    assert work.wrote(os.path.realpath(folder.parent.parent), root=str(repo))
    assert _found(work, repo) == []


def test_a_file_it_wrote_beside_the_worktrees_keeps_it(repo, tmp_path):
    _, folder = _worktree_folder(repo, tmp_path)
    (folder / "notes.md").write_text("n")
    work = _work(tmp_path, _tool("Write", file_path=str(folder / "notes.md")), cwd=repo)
    assert "worktrees" in _found(work, repo)[0]


def test_files_it_copied_in_with_their_old_times_keep_it(repo, tmp_path):
    """Review of #615: ``cp -a`` keeps the files' times, so only the named folder shows
    they are the session's; beside other checkouts, and alone."""
    _, folder = _worktree_folder(repo, tmp_path)
    for target in (folder / "vendored", repo / "draft"):
        target.mkdir()
        (target / "v.py").write_text("v")
        os.utime(target / "v.py", (978_307_200, 978_307_200))
    for target in ("vendored", "draft"):
        named = folder / target if target == "vendored" else repo / target
        work = _work(
            tmp_path, _tool("Bash", command=f"cp -a /src/{target} {named}"), cwd=repo
        )
        assert _found(work, repo), target


def test_a_checkout_it_made_inside_another_is_judged_on_its_own(repo, tmp_path):
    """Review of #615: a nested checkout read as an app's data once the loop had seen
    its parent, and its unpushed commit was missed."""
    sub = repo / "sub"
    _git("clone", "-q", str(tmp_path / "remote.git"), str(sub), cwd=tmp_path)
    (sub / "s.txt").write_text("s")
    _git("add", ".", cwd=sub)
    _git("commit", "-qm", "s", cwd=sub)
    work = _work(
        tmp_path,
        _tool("Bash", command=f"cd {sub} && git add . && git commit -m s"),
        cwd=repo,
    )
    assert any("sub" in r for r in _found(work, repo, sub))


def test_a_checkout_it_cloned_into_an_untracked_folder_by_relative_paths_keeps_it(
    repo, tmp_path
):
    """Round 2 of #615: the nested checkout is named only relatively, so it is not
    among the folders touched; the outer untracked folder must keep the session."""
    src = tmp_path / "remote.git"
    (repo / "wts" / "x").mkdir(parents=True)
    _git("clone", "-q", str(src), "wts/x/a", cwd=repo)
    (repo / "wts" / "x" / "a" / "n.py").write_text("n")
    work = _work(
        tmp_path,
        _tool("Bash", command=f"mkdir -p wts/x && git clone {src} wts/x/a"),
        _tool("Bash", command="cp /src/n.py wts/x/a/n.py"),
        cwd=repo,
    )
    assert _found(work, repo)


def test_a_repository_a_script_made_in_an_untracked_folder_keeps_it(repo, tmp_path):
    """Round 3 of #615: a script that names no folder made a repository with commits
    nothing else judges; only linked worktrees (a ``.git`` file) are another's."""
    _, folder = _worktree_folder(repo, tmp_path)
    made = folder / "newproj"
    _git("init", "-q", "-b", "main", str(made), cwd=tmp_path)
    (made / "m.py").write_text("m")
    _git("add", ".", cwd=made)
    _git("commit", "-qm", "m", cwd=made)
    work = _work(tmp_path, _tool("Bash", command="python scaffold.py"), cwd=repo)
    assert _found(work, repo)


def test_a_clone_with_a_separate_git_dir_keeps_it(repo, tmp_path):
    """The verifier of #615's round 3: a ``.git`` file is not enough to be another
    session's worktree; only a linked worktree's (its git dir holds ``commondir``)."""
    _, folder = _worktree_folder(repo, tmp_path)
    made = folder / "split"
    _git(
        "clone", "-q", "--separate-git-dir", str(tmp_path / "split.git"),
        str(tmp_path / "remote.git"), str(made), cwd=tmp_path,
    )  # fmt: skip
    (made / "s.txt").write_text("s")
    _git("add", ".", cwd=made)
    _git("commit", "-qm", "s", cwd=made)
    work = _work(tmp_path, _tool("Bash", command="python scaffold.py"), cwd=repo)
    assert _found(work, repo)


def test_a_new_folder_it_filled_keeps_it(repo, tmp_path):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "m.py").write_text("x")
    work = _work(tmp_path, _tool("Write", file_path=str(repo / "pkg" / "m.py")), cwd=repo)
    assert "pkg" in _found(work, repo)[0]


def test_a_file_a_writing_shell_command_names_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("changed\n")
    work = _work(tmp_path, _tool("Bash", command="sed -i '' s/a/b/ a.txt"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


@pytest.mark.parametrize(
    "command", ["git add a.txt", "git checkout main -- a.txt", "make x | tee a.txt"]
)
def test_a_file_a_git_write_or_tee_names_keeps_it(repo, tmp_path, command):
    """#711: a missing ``|`` made ``tee`` and git's writing verbs match nothing."""
    (repo / "a.txt").write_text("changed\n")
    os.utime(repo / "a.txt", (1e9, 1e9))  # long before the command: only its name counts
    work = _work(tmp_path, _tool("Bash", command=command), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


def test_a_git_read_of_a_changed_file_keeps_nothing(repo, tmp_path):
    (repo / "a.txt").write_text("changed by someone else\n")
    os.utime(repo / "a.txt", (1e9, 1e9))
    work = _work(tmp_path, _tool("Bash", command="git diff a.txt | cat"), cwd=repo)
    assert _found(work, repo) == []


@pytest.mark.parametrize(
    "line, writes",
    [
        ("tee out.txt", True),
        ("git add .", True),
        ("git -C wts/x commit -m y", True),
        ("git stash", True),
        ("git log; git add .", True),
        ('git log -- "x ; git add y', True),  # an unbalanced quote hides nothing
        ("git status", False),
        ("git log --oneline", False),
        ("cat $(python fix.py)", True),
        ("ls `sed -i s/a/b/ a.txt`", True),
        ("git -C log/sub stash pop", True),
        ("git -c status.showUntrackedFiles=no checkout main -- a.txt", True),
        ("git -c core.pager=cat log --grep merge", False),
        ("git merge-base HEAD main", False),
        ("git log --grep merge -- a.txt", False),
        ("git diff main..fix-commit -- add.py", False),
        ("git -C wts/fix-merge status", False),
        ("git stash list", False),
    ],
)
def test_the_writing_verbs(line, writes):
    assert ownwork.writes(line) is writes


@pytest.mark.parametrize(
    "line, changes",
    [
        ("git add a.txt && git commit -m x", False),
        ("git -c commit.gpgsign=false commit -m x a.txt", False),
        ("git -c commit.gpgsign=false stash pop", True),
        ('git commit -m "$(python fix.py)"', True),
        ("git add a.txt && git checkout -- a.txt", True),
    ],
)
def test_what_may_change_a_files_content(line, changes):
    assert ownwork.writes(line, content=True) is changes


@pytest.mark.parametrize(
    "land",
    ["git add a.txt && git commit -m 'merge x' && git push", "git commit -m m a.txt"],
)
def test_staging_a_file_its_tools_edited_still_judges_it_by_its_lines(
    repo, tmp_path, land
):
    """#641's rule for the usual flow (edit, add, commit, push): another session's later
    line in the shared file is not this one's."""
    path = repo / "a.txt"
    path.write_text("a\nmine is here\n")
    _git("commit", "-qam", "mine", cwd=repo)
    _git("push", "-q", cwd=repo)
    path.write_text("a\nmine is here\ntheirs is not\n")
    edit = _tool(
        "Edit", file_path=str(path), old_string="a\n", new_string="a\nmine is here\n"
    )
    work = _work(tmp_path, edit, _tool("Bash", command=land), cwd=repo)
    assert _found(work, repo) == []


@pytest.mark.parametrize(
    "unit",
    ["git --no-pager ", "tmux new ", "screen ", "sed -", "find -", "ruff check --"],
)
def test_a_long_line_of_openers_is_read_in_linear_time(unit):
    """#694: ten times the line may take about ten times as long, never a hundred."""
    from time import process_time

    patterns = (
        ownwork._DETACHED,
        ownwork._COMMITS,
        ownwork._STASH_PUSH,
        ownwork.WRITE_VERB,
    )

    def took(n):
        best = float("inf")
        for _ in range(5):
            start = process_time()
            for p in patterns:
                p.search(unit * n)
            best = min(best, process_time() - start)
        return best

    # a clock that ticks every 16 ms (Windows) reads the short line as no time at all
    assert took(4000) < 40 * max(took(400), 0.005)


def test_a_file_it_only_read_keeps_nothing(repo, tmp_path):
    (repo / "a.txt").write_text("changed by someone else\n")
    work = _work(
        tmp_path,
        _tool("Read", file_path=str(repo / "a.txt")),
        _tool("Bash", command="cat a.txt && sed -n 1p a.txt"),
        cwd=repo,
    )
    assert _found(work, repo) == []


def test_an_untracked_folder_holding_its_write_keeps_it(repo, tmp_path):
    (repo / "pkg").mkdir()
    (repo / "pkg" / "new.py").write_text("x")
    work = _work(
        tmp_path, _tool("Write", file_path=str(repo / "pkg" / "new.py")), cwd=repo
    )
    assert _found(work, repo)


# --------------------------------------------------------------------------- branches


def test_another_sessions_unmerged_branch_keeps_nothing(repo, tmp_path):
    _branch(repo, "b8-theirs")
    work = _work(tmp_path, _tool("Bash", command="git branch -a"), cwd=repo)
    assert _found(work, repo) == []


def test_a_branch_its_commands_name_keeps_it_until_landed(repo, tmp_path):
    _branch(repo, "my-fix")
    work = _work(tmp_path, _tool("Bash", command="git checkout -b my-fix"), cwd=repo)
    assert "my-fix" in _found(work, repo)[0]


def test_a_branch_it_only_read_keeps_nothing(repo, tmp_path):
    """#583: a session that had the repository as an add-dir and read another session's
    branch with `git show` did not make it."""
    _branch(repo, "b8-theirs")
    reads = (
        "git show b8-theirs:a.txt 2>/dev/null && git log --oneline main..b8-theirs"
        f" | head; git -C {repo} diff main...b8-theirs; gh pr view b8-theirs"
    )
    work = _work(tmp_path, _tool("Bash", command=reads), cwd=repo)
    assert _found(work, repo) == []
    acted = _work(
        tmp_path, _tool("Bash", command="git show b8-theirs && git push origin b8-theirs")
    )
    assert "b8-theirs" in _found(acted, repo)[0]
    for hyphenated in ("git cherry-pick b8-theirs", "git show-branch b8-theirs"):
        acted = _work(tmp_path, _tool("Bash", command=hyphenated))
        assert _found(acted, repo), hyphenated  # not `git cherry` / `git show`


def test_a_squash_merged_branch_is_landed(repo, tmp_path):
    tip = _branch(repo, "my-fix")
    work = _work(tmp_path, _tool("Bash", command="git push -u origin my-fix"), cwd=repo)
    merged = [{"state": "MERGED", "headRefOid": tip}]
    assert _found(work, repo, prs=lambda slug, b: merged if b == "my-fix" else []) == []


def test_a_branch_moved_past_its_merged_pr_is_not_landed(repo, tmp_path):
    _branch(repo, "my-fix")
    work = _work(tmp_path, _tool("Bash", command="git push -u origin my-fix"), cwd=repo)
    merged = [{"state": "MERGED", "headRefOid": "0" * 40}]
    assert _found(work, repo, prs=lambda slug, b: merged)


@pytest.mark.parametrize(
    "pr",
    [
        {"state": "OPEN", "isDraft": True},
        {
            "state": "OPEN",
            "body": "Does X.\n\nHeld: waiting on DNS for the new host (owner).",
        },
        {"state": "OPEN", "title": "HELD for DNS: secrets on their own host"},
    ],
)
def test_a_held_pull_request_keeps_nothing(repo, tmp_path, pr):
    pr = {**pr, "headRefOid": _branch(repo, "held-work")}
    work = _work(
        tmp_path, _tool("Bash", command="gh pr create --head held-work"), cwd=repo
    )
    assert _found(work, repo, prs=lambda slug, b: [pr]) == []


def _rebase_here(repo, branch):
    """Move main on (pushed), then rebase ``branch`` onto it here, without pushing."""
    old = _git("rev-parse", branch, cwd=repo)
    (repo / "later.txt").write_text("main moved on\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "later", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    _git("rebase", "-q", "main", branch, cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    return old, _git("rev-parse", branch, cwd=repo)


HELD = {"state": "OPEN", "body": "Held: waits on the owner's review."}


def test_a_branch_rebased_here_is_held_by_its_held_pull_request(repo, tmp_path):
    """The pull request's head is the branch before a local rebase that was never
    pushed: the same change on a newer main, so closing loses nothing."""
    _branch(repo, "held-work")
    old, new = _rebase_here(repo, "held-work")
    assert old != new
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin held-work"), cwd=repo
    )
    pr = {**HELD, "headRefOid": old}
    assert _found(work, repo, prs=lambda slug, b: [pr]) == []


def test_a_rebased_branch_with_a_commit_of_its_own_keeps_it(repo, tmp_path):
    _branch(repo, "held-work")
    old, _ = _rebase_here(repo, "held-work")
    _git("checkout", "-q", "held-work", cwd=repo)
    (repo / "extra.txt").write_text("not in the pull request\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "extra", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin held-work"), cwd=repo
    )
    assert _found(work, repo, prs=lambda slug, b: [{**HELD, "headRefOid": old}])


def _held_branch_and_rebased_twin(repo, *, pr_file, pr_text, here_text, binary=False):
    """A held pull request's branch adding ``pr_text`` to ``pr_file``, and a local branch
    on a newer main whose own change writes ``here_text`` there instead."""
    write = (lambda f, t: f.write_bytes(t)) if binary else (lambda f, t: f.write_text(t))
    _git("checkout", "-qb", "held-work", cwd=repo)
    write(repo / pr_file, pr_text)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "pr", cwd=repo)
    old = _git("rev-parse", "HEAD", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    (repo / "later.txt").write_text("main moved on\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "later", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    _git("branch", "-qf", "held-work", "main", cwd=repo)
    _git("checkout", "-q", "held-work", cwd=repo)
    write(repo / pr_file, here_text)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "here", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    return old


@pytest.mark.parametrize(
    "pr_text, here_text, binary",
    [
        # the same line, at another position (adversarial review)
        ("import os\nb\nc\nd\n", "b\nc\nd\nimport os\n", False),
        # a binary file, different content (adversarial review)
        (b"\x00\x01A", b"\x00\x01B", True),
        # line endings
        ("x\r\n", "x\n", False),
    ],
)
def test_a_branch_that_only_looks_like_its_held_pull_request_keeps_it(
    repo, tmp_path, pr_text, here_text, binary
):
    old = _held_branch_and_rebased_twin(
        repo, pr_file="f.dat", pr_text=pr_text, here_text=here_text, binary=binary
    )
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin held-work"), cwd=repo
    )
    assert _found(work, repo, prs=lambda slug, b: [{**HELD, "headRefOid": old}])


def test_the_same_binary_change_rebased_is_held(repo, tmp_path):
    old = _held_branch_and_rebased_twin(
        repo, pr_file="f.dat", pr_text=b"\x00A", here_text=b"\x00A", binary=True
    )
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin held-work"), cwd=repo
    )
    assert _found(work, repo, prs=lambda slug, b: [{**HELD, "headRefOid": old}]) == []


def test_a_rebased_branch_whose_pull_request_is_not_held_keeps_it(repo, tmp_path):
    _branch(repo, "open-work")
    old, _ = _rebase_here(repo, "open-work")
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin open-work"), cwd=repo
    )
    pr = {"state": "OPEN", "body": "Fixes it.", "headRefOid": old}
    assert _found(work, repo, prs=lambda slug, b: [pr])


def test_a_held_pull_request_whose_head_is_not_here_keeps_it(repo, tmp_path):
    _branch(repo, "held-work")
    work = _work(
        tmp_path, _tool("Bash", command="git push -u origin held-work"), cwd=repo
    )
    pr = {**HELD, "headRefOid": "1" * 40}
    assert _found(work, repo, prs=lambda slug, b: [pr])


def test_an_open_pull_request_with_no_stated_hold_keeps_it(repo, tmp_path):
    tip = _branch(repo, "open-work")
    work = _work(
        tmp_path, _tool("Bash", command="gh pr create --head open-work"), cwd=repo
    )
    pr = {"state": "OPEN", "isDraft": False, "body": "Fixes it.", "title": "Fix"}
    pr["headRefOid"] = tip
    assert _found(work, repo, prs=lambda slug, b: [pr])


def test_a_worktree_it_entered_names_its_branch(repo, tmp_path):
    _branch(repo, "worktree-feat")
    work = _work(tmp_path, _tool("EnterWorktree", name="feat"), cwd=repo)
    assert "worktree-feat" in _found(work, repo)[0]


# -------------------------------------------------------------------------- worktrees


def test_the_head_of_a_worktree_it_ran_in_keeps_it(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "wt-branch", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    work = _work(tmp_path, cwd=wt)
    assert any("HEAD (wt-branch)" in r for r in _found(work, wt))


def test_another_sessions_worktree_keeps_nothing(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "wt-branch", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    work = _work(tmp_path, _tool("Bash", command="git worktree list"), cwd=repo)
    assert _found(work, repo, wt) == []


def _gone_worktree(repo, tmp_path):
    import shutil

    wt = tmp_path / "gone"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "g.txt").write_text("g")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "g", cwd=wt)
    shutil.rmtree(wt)
    return wt


def test_a_gone_worktree_it_never_worked_in_keeps_nothing(repo, tmp_path):
    wt = _gone_worktree(repo, tmp_path)
    work = _work(tmp_path, _tool("Bash", command="git worktree list"), cwd=repo)
    assert _found(work, repo, wt) == []


def test_a_gone_worktree_holding_its_own_commits_keeps_it(repo, tmp_path):
    """The commits are reachable only from the gone worktree's HEAD: pruning loses them."""
    wt = _gone_worktree(repo, tmp_path)
    work = _work(
        tmp_path, _tool("Bash", command=f"cd {wt} && git commit -am g"), cwd=repo
    )
    assert "is gone" in _found(work, repo, wt)[0]


def test_an_operation_in_progress_keeps_it(repo, tmp_path):
    (Path(_git("rev-parse", "--absolute-git-dir", cwd=repo)) / "MERGE_HEAD").write_text(
        "x"
    )
    work = _work(tmp_path, cwd=repo)
    assert "in progress" in _found(work, repo)[0]


# ------------------------------------------------------------------- an app's data


def test_an_apps_data_checkout_keeps_nothing(tmp_path, git_env):
    data = tmp_path / "share" / "equerry"
    data.mkdir(parents=True)
    _git("init", "-q", "-b", "main", str(data), cwd=tmp_path)
    _git("commit", "-q", "--allow-empty", "-m", "store", cwd=data)
    (data / "events.jsonl").write_text("{}\n")
    work = _work(tmp_path, _tool("Write", file_path=str(data / "events.jsonl")), cwd=data)
    assert _found(work, data, not_work=[os.path.realpath(tmp_path / "share")]) == []
    assert _found(work, data)  # outside a data root, the same write keeps it


# ------------------------------------------------------------------------- the run


def test_a_shared_checkout_is_asked_once_per_run(repo, tmp_path):
    calls = []

    def counting(args, *, cwd):
        calls.append((str(cwd), tuple(args)))
        return guard._git(args, cwd=cwd)

    memo: dict = {}
    for i in range(3):
        work = _work(tmp_path / str(i), cwd=repo)
        _found(work, repo, memo=memo, git=counting)
    status = [c for c in calls if c[1] == ("status", "--porcelain", "-z")]
    assert len(status) == 1


def test_a_word_is_resolved_once_however_many_checkouts_ask(
    repo, tmp_path, git_env, monkeypatch
):
    """The unlanded check asks every command about every checkout and every changed
    path. Resolving its words each time (a ``realpath`` per word) took a session with a
    long transcript past the close checks' timeout under load; each (word, folder) is
    resolved once a read, and the answers are the same."""
    others = []
    for name in ("o1", "o2", "o3"):
        other = tmp_path / name
        _git("init", "-q", "-b", "main", str(other), cwd=tmp_path)
        others.append(other)
    (repo / "mine.txt").write_text("x\n")
    records = [
        _tool("Bash", command="git status && echo hi > mine.txt && ls a.txt")
        for _ in range(5)
    ]
    work = _work(tmp_path, *records, cwd=repo)
    seen = []
    real = ownwork._resolve

    def counting(token, cwd):
        seen.append((token, cwd))
        return real(token, cwd)

    monkeypatch.setattr(ownwork, "_resolve", counting)
    found = _found(work, repo, *others)
    assert any("mine.txt" in f for f in found)
    assert len(seen) == len(set(seen))


def test_tool_results_attribute_nothing(repo, tmp_path):
    _branch(repo, "b5-other")
    result = {
        "message": {"content": [{"type": "tool_result", "content": "  b5-other\n* main"}]}
    }
    work = _work(tmp_path, result, cwd=repo)
    assert not work.names_branch("b5-other")
    assert _found(work, repo) == []


def test_a_shared_main_checkout_left_on_another_sessions_branch_keeps_nothing(
    repo, tmp_path
):
    _git("checkout", "-qb", "feat/theirs", cwd=repo)
    (repo / "t.txt").write_text("t")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "t", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git log -1"), cwd=repo)
    assert _found(work, repo) == []
    mine = _work(
        tmp_path / "m", _tool("Bash", command="git switch -c feat/theirs"), cwd=repo
    )
    assert _found(mine, repo)


def test_unpushed_commits_it_made_on_main_keep_it(repo, tmp_path):
    (repo / "a.txt").write_text("b\n")
    _git("commit", "-qam", "b", cwd=repo)
    mine = _work(tmp_path, _tool("Bash", command="git commit -am b"), cwd=repo)
    assert "HEAD (main) is not landed" in _found(mine, repo)[0]
    reader = _work(tmp_path / "r", _tool("Bash", command="git log"), cwd=repo)
    assert _found(reader, repo) == []


# ------------------------------------------- the adversarial review's ways to lose work


def test_a_relative_write_from_a_subfolder_keeps_it(repo, tmp_path):
    (repo / "sub" / "pkg").mkdir(parents=True)
    (repo / "sub" / "pkg" / "mod.py").write_text("x")
    work = _work(
        tmp_path, _tool("Bash", command="sed -i '' s/x/y/ pkg/mod.py"), cwd=repo / "sub"
    )
    assert _found(work, repo)


def test_an_absolute_write_through_a_symlinked_tmp_keeps_it(repo, tmp_path):
    """macOS: ``/var`` is ``/private/var``; git and realpath give one, a command the other."""
    (repo / "a.txt").write_text("changed\n")
    spelled = str(repo / "a.txt").replace("/private/var/", "/var/")
    work = _work(tmp_path, _tool("Bash", command=f"sed -i '' s/a/b/ {spelled}"), cwd=repo)
    assert _found(work, repo)


def test_an_untracked_folder_made_by_the_shell_keeps_it(repo, tmp_path):
    (repo / "newpkg").mkdir()
    (repo / "newpkg" / "a.py").write_text("x")
    work = _work(
        tmp_path,
        _tool("Bash", command="mkdir -p newpkg/ && cat > newpkg/a.py <<'EOF'\nx\nEOF"),
        cwd=repo,
    )
    assert _found(work, repo)


def test_a_file_written_by_a_script_after_it_ran_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("by python\n")
    script = "python - <<'EOF'\nopen('a.txt', 'w').write('by python')\nEOF"
    work = _work(tmp_path, _tool("Bash", command=script), cwd=repo)
    assert _found(work, repo)


def test_a_command_that_cds_into_its_worktree_writes_nothing_in_the_checkout(
    repo, tmp_path
):
    """#583: a session started in the shared checkout and working in a worktree runs
    `cd <worktree> && ...`; another session's uncommitted file in the checkout, changed
    while that ran, is not its own."""
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (repo / "a.txt").write_text("another session's edit\n")
    work = _work(
        tmp_path,
        _tool("Bash", command=f"cd {worktree} && python -m pytest -q > log.txt"),
        cwd=repo,
    )
    assert _found(work, repo) == []
    # A relative write after the cd is the worktree's file, not the checkout's.
    sed = _work(
        tmp_path,
        _tool("Bash", command=f"cd {worktree} && sed -i '' s/a/b/ a.txt"),
        cwd=repo,
    )
    assert _found(sed, repo) == []
    # Only `&&` moves it: after `;` or on the next line the rest runs where it started
    # when the `cd` fails, and so does a line that `cd`s twice.
    for moved in (
        f"cd {worktree}; python -m pytest -q",
        f"cd {worktree}\npython -m pytest -q",
        f"cd {worktree} && cd - && python -m pytest -q",
    ):
        work = _work(tmp_path, _tool("Bash", command=moved), cwd=repo)
        assert _found(work, repo), moved
    # Without the cd, the same command still keeps it (a script may write anywhere).
    here = _work(tmp_path, _tool("Bash", command="python -m pytest -q"), cwd=repo)
    assert _found(here, repo)


def test_a_cd_inside_the_checkout_still_writes_at_its_root(repo, tmp_path):
    """An npm workspace's install, run from a package folder, writes the lock at the
    root: a `cd` that stays inside the checkout keeps the root in scope."""
    (repo / "pkg").mkdir()
    (repo / "a.txt").write_text("written by the install\n")
    work = _work(tmp_path, _tool("Bash", command="cd pkg && npm install foo"), cwd=repo)
    assert _found(work, repo)


def test_a_cd_through_a_symlink_inside_the_checkout_stays_in_it(repo, tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (repo / "pkg").symlink_to(outside)
    (repo / "a.txt").write_text("written by the install\n")
    work = _work(tmp_path, _tool("Bash", command="cd pkg && npm install foo"), cwd=repo)
    assert _found(work, repo)


def test_a_separator_inside_quotes_does_not_hide_a_branch():
    """#583 review 3: `&` or `|` in a quoted title made the rest of the line a read."""
    for line in (
        'gh pr create --title "docs & git status" --head feat-x',
        'gh pr create --body "see | git log" --head feat-x',
        "gh pr create --body 'a; git show' --head feat-x",
        # an unbalanced quote must not swallow the rest (#583 fix check)
        "git log --oneline -3  # what's new\ngit push -u origin feat-x",
        "git log $'it\\'s' && git push origin feat-x",
    ):
        work = ownwork.OwnWork(commands=(ownwork.Command(line),))
        assert work.names_branch("feat-x"), line


def test_a_branch_named_after_a_lone_ampersand_is_named():
    work = ownwork.OwnWork(commands=(ownwork.Command("git log B & git switch -c B2"),))
    assert work.names_branch("B2") and not work.names_branch("B")


def test_a_branch_it_checked_out_without_naming_it_keeps_it_once_it_commits(
    repo, tmp_path
):
    _git("checkout", "-qb", "pr-17-head", cwd=repo)
    (repo / "a.txt").write_text("fix\n")
    _git("commit", "-qam", "fix", cwd=repo)
    work = _work(
        tmp_path,
        _tool("Bash", command="gh pr checkout 17 && git commit -am fix"),
        cwd=repo,
    )
    assert any("pr-17-head" in r for r in _found(work, repo))


def test_a_draft_pr_behind_its_local_tip_holds_nothing(repo, tmp_path):
    first = _branch(repo, "held-work")
    _git("checkout", "-q", "held-work", cwd=repo)
    (repo / "more.txt").write_text("more")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "more", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git push origin held-work"), cwd=repo)
    draft = {"state": "OPEN", "isDraft": True, "headRefOid": first}
    assert _found(work, repo, prs=lambda slug, b: [draft])


def test_a_forks_draft_of_the_same_name_holds_nothing(repo, tmp_path):
    tip = _branch(repo, "fix-readme")
    _git("remote", "set-url", "origin", "git@github.com:me/proj.git", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git checkout fix-readme"), cwd=repo)
    theirs = {
        "state": "OPEN",
        "isDraft": True,
        "headRefOid": tip,
        "headRepositoryOwner": {"login": "someone-else"},
    }
    assert _found(work, repo, prs=lambda slug, b: [theirs])


def test_a_forks_pr_merged_at_this_very_tip_landed_it(repo, tmp_path):
    """The commit itself is on main: whose fork carried it does not matter (as priv#443)."""
    tip = _branch(repo, "fix-readme")
    _git("remote", "set-url", "origin", "git@github.com:me/proj.git", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git checkout fix-readme"), cwd=repo)
    merged = {
        "state": "MERGED",
        "headRefOid": tip,
        "baseRefName": "main",
        "headRepositoryOwner": {"login": "someone-else"},
    }
    assert _found(work, repo, prs=lambda slug, b: [merged]) == []


@pytest.mark.parametrize(
    ("title", "body", "held"),
    [
        ("HELD for DNS: secrets on their own host", "", True),
        ("[Held] waiting on review", "", True),
        ("Held-out validation split", "", False),
        ("Held back the old parser", "", False),
        ("Fix", "**Held:** no", False),
        ("Fix", "Held: waiting on the owner's DNS change", True),
    ],
)
def test_what_counts_as_a_stated_hold(title, body, held):
    pr = {"state": "OPEN", "isDraft": False, "title": title, "body": body}
    assert ownwork.is_held(pr) is held


def test_a_stash_through_global_options_counts():
    work = ownwork.OwnWork(commands=(ownwork.Command("git -c core.x=y stash"),))
    assert work.stashed()
    assert not ownwork.OwnWork(commands=(ownwork.Command("git stash list"),)).stashed()


def test_a_data_home_that_holds_the_home_folder_is_ignored(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(Path.home()))
    assert ownwork.data_roots() != (os.path.realpath(Path.home()),)


def test_a_change_long_after_its_writing_command_is_not_its_own(repo, tmp_path):
    """A heredoc to ``$D/x`` names no path we can read, so it covers its cwd -- but only
    while it ran: another session's edit days later is that session's (attn-discover)."""
    work = _work(
        tmp_path, _tool("Bash", command="cat > $D/notes.md <<'EOF'\nx\nEOF"), cwd=repo
    )
    (repo / "a.txt").write_text("someone else, later\n")
    later = os.path.getmtime(repo / "a.txt") + 3 * 86400
    os.utime(repo / "a.txt", (later, later))
    assert _found(work, repo) == []


def test_a_pr_merged_into_a_stacked_branch_is_not_landed(repo, tmp_path):
    tip = _branch(repo, "feat-b")
    work = _work(tmp_path, _tool("Bash", command="git push -u origin feat-b"), cwd=repo)
    stacked = [{"state": "MERGED", "headRefOid": tip, "baseRefName": "feat-a"}]
    assert _found(work, repo, prs=lambda slug, b: stacked)
    into_main = [{**stacked[0], "baseRefName": "main"}]
    assert _found(work, repo, prs=lambda slug, b: into_main) == []


def test_each_checkout_is_named_as_it_is_begun_even_from_memo(repo, tmp_path):
    """#558: a second session reading a shared checkout from the memo asks git nothing, so
    only ``step`` can say where its checks are."""
    work = _work(tmp_path, _tool("Bash", command=f"git -C {repo} status"), cwd=repo)
    checkouts = guard._checkouts([str(repo)])
    memo, asked = {}, []

    def git(args, *, cwd):
        asked.append(args[0])
        return guard._git(args, cwd=cwd)

    for _ in range(2):
        steps = []
        ownwork.own_unlanded(
            work, checkouts, since=0.0, git=git, memo=memo, step=steps.append,
            is_landed=lambda r, rev: guard.on_default_branch(r, rev),
            prs=lambda slug, branch: [],
        )  # fmt: skip
        assert steps == [
            f"listing the worktrees of {repo}",
            f"checking its work in {repo}",
        ]
        this_run, asked[:] = list(asked), []
    assert this_run == [] and memo  # the second run was answered from the memo


def test_a_package_managers_checkout_is_a_tool_root_never_the_home(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)  # HOME is not read on Windows
    roots = ownwork.tool_roots()
    assert os.path.realpath(tmp_path / ".pyenv") in roots
    assert os.path.realpath(tmp_path) not in roots
    monkeypatch.setattr(ownwork, "TOOL_HOMES", ("", "."))
    assert ownwork.tool_roots() == ()


def test_in_a_tool_home_an_uncommitted_change_keeps_nothing(repo, tmp_path):
    (repo / "a.txt").write_text("a tool's own edit\n")
    work = _work(tmp_path, _tool("Bash", command="echo x >> a.txt"), cwd=repo)
    assert _found(work, repo)  # outside a tool home it is the session's
    checkouts = guard._checkouts([str(repo)])
    found = ownwork.own_unlanded(
        work,
        checkouts,
        since=0.0,
        git=guard._git,
        is_landed=lambda r, rev: guard.on_default_branch(r, rev),
        prs=lambda slug, b: [],
        not_work=(),
        tool_homes=[os.path.realpath(repo)],
    )
    assert found == []


def test_in_a_tool_home_a_commit_of_its_own_still_keeps_the_session(repo, tmp_path):
    (repo / "b.txt").write_text("a formula bump\n")
    _git("add", "b.txt", cwd=repo)
    _git("commit", "-qm", "bump", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git commit -am bump"), cwd=repo)
    checkouts = guard._checkouts([str(repo)])
    found = ownwork.own_unlanded(
        work,
        checkouts,
        since=0.0,
        git=guard._git,
        is_landed=lambda r, rev: guard.on_default_branch(r, rev),
        prs=lambda slug, b: [],
        not_work=(),
        tool_homes=[os.path.realpath(repo)],
    )
    assert found, "an unpushed commit in a tool home was not seen"


# ------------------------------------------------------- looked at, not made (#663)


def test_a_branch_named_only_in_a_report_it_wrote_keeps_nothing(repo, tmp_path):
    _branch(repo, "b9-theirs")
    report = (
        "cat > /tmp/report.md <<'EOF'\n| b9-theirs | not landed |\nEOF\n"
        'echo "- b9-theirs: still open" >> notes.md'
    )
    work = _work(tmp_path, _tool("Bash", command=report), cwd=tmp_path)
    assert _found(work, repo) == []
    # a heredoc run as a script is code, not text
    script = "bash <<'EOF'\ngit push origin b9-theirs\nEOF"
    acted = _work(tmp_path, _tool("Bash", command=script), cwd=tmp_path)
    assert "b9-theirs" in _found(acted, repo)[0]


def test_a_branch_in_a_listing_it_ran_keeps_nothing(repo, tmp_path):
    _branch(repo, "b9-theirs")
    listing = (
        f"git -C {repo} branch -a | grep b9-theirs; git branch --list b9-theirs; "
        "git branch -vv; git worktree list; git stash list; git reflog b9-theirs"
    )
    work = _work(tmp_path, _tool("Bash", command=listing), cwd=repo)
    assert _found(work, repo) == []
    for acting in ("git branch b9-theirs main", "git branch -m b9-theirs b9-mine"):
        assert _work(tmp_path, _tool("Bash", command=acting)).names_branch("b9-theirs")


def _their_worktree(repo, tmp_path):
    wt = tmp_path / "theirs"
    _git("worktree", "add", "-q", "-b", "wt-theirs", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    return wt


def test_reads_in_another_sessions_worktree_keep_nothing(repo, tmp_path):
    wt = _their_worktree(repo, tmp_path)
    reads = (
        f"ls {wt} && cd {wt} && git status && git log --oneline -3\n"
        f"git -C {wt} diff main; find {wt} -name '*.txt'; stat {wt}/w.txt"
    )
    work = _work(tmp_path, _tool("Bash", command=reads), cwd=repo)
    assert _found(work, repo, wt) == []


def test_a_command_that_acts_in_a_worktree_still_makes_it_its_own(repo, tmp_path):
    wt = _their_worktree(repo, tmp_path)
    for acting in (f"cd {wt} && make test", f"touch {wt}/x"):
        work = _work(tmp_path, _tool("Bash", command=acting), cwd=repo)
        assert any("HEAD (wt-theirs)" in r for r in _found(work, repo, wt)), acting


def test_a_stash_round_trip_keeps_nothing_and_an_old_entry_is_not_its_own(repo, tmp_path):
    (repo / "a.txt").write_text("old\n")
    _git("stash", "-q", cwd=repo)  # someone else's entry, before the session
    stash_log = repo / ".git" / "logs" / "refs" / "stash"
    old = stash_log.read_text()
    stash_log.write_text(old.replace(old.split("> ", 1)[1].split(" ", 1)[0], "1000"))
    round_trip = "git stash -q && pytest -q; git stash pop -q"
    work = _work(tmp_path, _tool("Bash", command=round_trip), cwd=repo)
    checkouts = guard._checkouts([str(repo)])
    since = 2000.0

    def found(work):
        return ownwork.own_unlanded(
            work,
            checkouts,
            since=since,
            git=guard._git,
            is_landed=lambda r, rev: guard.on_default_branch(r, rev),
            prs=lambda slug, branch: [],
            not_work=(),
        )

    assert not any("stash" in r for r in found(work))
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)  # the session's, left in the list
    assert any("stash" in r for r in found(work))
    # a stash pushed in another repository is not this one's
    elsewhere = _work(tmp_path, _tool("Bash", command="git stash"), cwd=tmp_path / "t")
    assert not any("stash" in r for r in found(elsewhere))


def test_a_file_it_only_read_into_a_redirect_is_not_its_change(repo, tmp_path):
    work = _work(
        tmp_path, _tool("Bash", command="grep a a.txt > /tmp/hits.txt"), cwd=repo
    )
    (repo / "a.txt").write_text("someone else\n")
    assert _found(work, repo) == []
    wrote = _work(tmp_path, _tool("Bash", command="grep a a.txt > a.txt.new"), cwd=repo)
    (repo / "a.txt.new").write_text("x\n")
    assert any("a.txt.new" in r for r in _found(wrote, repo))


def test_a_long_wait_after_a_command_is_not_its_write(repo, tmp_path):
    """A writing command's window ends at the next call, and never past LAST_WINDOW."""
    from datetime import datetime, timedelta, timezone

    t = tmp_path / "t" / "wait.jsonl"
    t.parent.mkdir(parents=True, exist_ok=True)
    start = datetime.now(timezone.utc) - timedelta(hours=5)
    records = [
        {"timestamp": start.isoformat(), "cwd": str(repo),
         **_tool("Bash", command="uv run pytest -q")},
        {"timestamp": (start + timedelta(hours=4)).isoformat(), "cwd": str(repo),
         **_tool("Bash", command="git status")},
    ]  # fmt: skip
    t.write_text("".join(json.dumps(r) + "\n" for r in records))
    work = ownwork.own_work([t])
    (repo / "a.txt").write_text("written two hours into the wait\n")
    two_hours = (start + timedelta(hours=2)).timestamp()
    os.utime(repo / "a.txt", (two_hours, two_hours))
    assert _found(work, repo) == []


def test_a_branch_that_has_the_name_of_a_tag_is_still_its_branch(repo, tmp_path):
    _branch(repo, "feat")
    _git("tag", "feat", "main", cwd=repo)
    work = _work(tmp_path, _tool("Bash", command="git switch -c feat"), cwd=repo)
    assert any("branch feat" in reason for reason in _found(work, repo))


def test_a_checkout_with_no_commit_yet_is_not_read_as_landed(tmp_path):
    new = tmp_path / "new"
    _git("init", "-q", "-b", "main", str(new), cwd=tmp_path)
    work = _work(tmp_path, _tool("Bash", command="git commit -m x"), cwd=new)
    with pytest.raises(RuntimeError):
        _found(work, new)


def test_the_head_of_a_worktree_put_in_anothers_place_is_its_own(repo, tmp_path):
    """Moved by hand, git's listing still names the other one's commit at that path."""
    a, b = tmp_path / "a", tmp_path / "b"
    for tree in (a, b):
        _git("worktree", "add", "-q", "-b", f"feat-{tree.name}", str(tree), cwd=repo)
    b.rename(tmp_path / "put-away")
    a.rename(b)
    (b / "mine.txt").write_text("x")
    _git("add", ".", cwd=b)
    _git("commit", "-q", "-m", "mine", cwd=b)
    done = _tool("Bash", command="git add . && git commit -m mine")
    found = _found(_work(tmp_path, done, cwd=b), b)
    assert any("HEAD" in reason and "is not landed" in reason for reason in found)
