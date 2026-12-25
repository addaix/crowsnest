"""Work the reaper did not look for, or stopped looking at too soon, and a wait it read as
an all-clear (#781). Repositories are made for real and synthetic, as next door."""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone

import pytest
from test_reaper_keeps_more import (  # noqa: F401
    Told,
    _checkout,
    _git,
    git_env,
    repo,
    told,
)

from crowsnest import ownwork, triage
from crowsnest.activity import ended_tasks

#: How long a command that made something here is said to have run: a slow machine makes it
#: some seconds after the session's transcript was begun.
TOOK = 120

# --------------------------------------------------------------------------------------
# A wait that read as an all-clear


@pytest.mark.parametrize(
    "state",
    [
        "done: no issues open; #44 reopened",
        "done: no PRs open; #44 re-opened by the rerun",
        "done: no branch left; stash@{0} holds the fix",
        "done: no branch left; the fix is in stash@{0}",
        "done: no branch left; the fix sits in a stash",
        "done: no PR left; one commit on a detached HEAD",
        "done: actually no",
        "done: no",
        "done — well, no, wait",
        "done: merged #12; no, wait",
        "done: nope.",
        "done: merged #12 \u2014 no, wait",
        "done: nothing reopened to merge: #46",
        "done: none reopened for you to review: #46",
        "done: nothing re-opened",  # read so before, too
        "done: no PR left; the stash still has the fix",
        "done: no PR left; two commits left on a detached HEAD",
    ],
)
def test_a_no_does_not_answer_for_what_follows_it(state):
    assert triage._stated_status(state) is None


@pytest.mark.parametrize(
    "state",
    [
        "done: no issues open; #44 closed",
        "done: no issues reopened",
        "done: no branch left; stash@{0} dropped",
        "done: no branch left; stash@{1} was popped",
        "done: no branch or stash left",
        "done: PR #1 merged; regressions: no",
        "done: PR #1 merged, any regressions? no.",
        "done: no regressions",
        "done: nothing pending",
        "done: nothing reopened",
        "done \u2014 no, nothing pending",
        "done: merged #3. Regressions \u2014 no.",
        "done: merged #3. Any regressions?\nNo.",
        "done: tested on a detached HEAD, merged #3",
        "done: merged #3; the stash has been dropped",
        "done: merged #3; nothing left in the stash",
        "done: merged #3; nothing in my stash",
        "done: merged #3; the stash has no entries",
        "done: merged #3; no stash holds anything",
        "done: merged #3; dropped stash@{0}",
        "done: merged #3; popped stash@{0}",
        "done: merged #3; applied stash@{0} and dropped it",
        "done: merged #3; stash@{0} (dropped)",
        "done: merged #3; stash@{0} already dropped",
    ],
)
def test_an_all_clear_still_reads_as_one(state):
    assert triage._stated_status(state)


# --------------------------------------------------------------------------------------
# Commits no command names


def _commit(where, text, *how):
    (where / "a.py").write_text(text)
    _git("commit", "-qam", text.strip(), *how, cwd=where)


def test_commits_on_a_detached_head_it_moved_off(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    told.sh("git switch --detach && git commit -am 'a = 2'", took=TOOK).sh(
        "git switch main", at=2 * TOOK
    )
    assert "detached HEAD" in told.why()


def test_a_detached_commit_a_landed_branch_holds_keeps_nothing(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    _git("merge", "-q", "--ff-only", "HEAD@{1}", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)
    told.sh("git switch --detach && git commit -am 'a = 2'", took=TOOK).sh(
        "git switch main", at=2 * TOOK
    )
    assert told.why() is None


def test_a_detached_commit_merged_from_the_branch_it_pushed(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "main", cwd=repo)
    told.sh("git commit -am 'a = 2' && git push origin HEAD:refs/heads/fix-a", took=TOOK)
    assert "detached HEAD" in told.why()
    told.prs = lambda slug, branch: (
        [{"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}]
        if branch == "fix-a"
        else []
    )
    assert told.why() is None


@pytest.mark.parametrize(
    "command",
    ['git switch -c "$B" && git commit -am x', "gh pr checkout 7 && git commit -am x"],
)
def test_commits_on_a_branch_no_command_names(repo, told, command):  # noqa: F811
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    told.sh(command, took=TOOK).sh("git switch main", at=2 * TOOK)
    assert "feat-computed" in told.why()
    tip = _git("rev-parse", "feat-computed", cwd=repo).strip()
    merged = {"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}
    told.prs = lambda slug, branch: [merged] if branch == "feat-computed" else []
    assert told.why() is None


def _merged(told, tip, name):  # noqa: F811
    merged = {"state": "MERGED", "headRefOid": tip, "baseRefName": "main"}
    told.prs = lambda slug, branch: [merged] if branch == name else []


@pytest.mark.parametrize("amend", [False, True])
def test_a_detached_commit_taken_to_a_branch_that_was_merged(repo, told, amend):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 3\n", *["--amend"][:amend])
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git commit -am x && git switch -c "$B" && git commit -am y', took=TOOK)
    assert "feat-computed" in told.why()
    _merged(told, tip, "feat-computed")
    assert told.why() is None
    _git("branch", "-qD", "feat-computed", cwd=repo)
    told.prs = lambda slug, branch: []
    assert told.why() is None  # and a branch let go was let go


def test_a_detached_commit_taken_to_a_branch_that_waits(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-qc", "feat-computed", cwd=repo)  # nothing is made on the branch
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git commit -am x && git switch -c "$B"', took=TOOK)
    assert "detached HEAD" in told.why()


def _squashed(repo, ref):  # noqa: F811
    """``ref`` landed as one commit, as the forge squashes it."""
    _git("switch", "-q", "main", cwd=repo)
    _git("merge", "-q", "--squash", ref, cwd=repo)
    _git("commit", "-qm", "squashed", cwd=repo)
    _git("push", "-q", "origin", "main", cwd=repo)


@pytest.mark.parametrize("since", ["", "beside it", "over it"])
@pytest.mark.parametrize("commits", [1, 2])
def test_a_detached_commit_whose_content_landed(repo, told, commits, since):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    if commits == 2:
        _commit(repo, "a = 2\nb = 3\n")
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git commit -am x && git push origin "HEAD:refs/heads/$B"', took=TOOK)
    assert "detached HEAD" in told.why()
    _squashed(repo, tip)
    if since == "beside it":
        (repo / "c.py").write_text("c = 1\n")
        _git("add", "c.py", cwd=repo)
    elif since:
        (repo / "a.py").write_text("a = 9\n")
    if since:
        _git("commit", "-qam", "later", cwd=repo)
        _git("push", "-q", "origin", "main", cwd=repo)
    # written over since: nothing says it landed
    assert (told.why() is None) == (since != "over it")


LANDED = "def f():\n    if x:\n        g()\n        return 1\n\n\nskip = True\n"


@pytest.mark.parametrize("later", ["file", "hunk", "all", "indentation"])
def test_what_takes_back_a_part_of_a_landed_commit_is_work(repo, told, later):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    (repo / "debug.py").write_text("d = 1\n")
    _git("add", "debug.py", cwd=repo)
    _commit(repo, LANDED)
    first = _git("rev-parse", "HEAD", cwd=repo).strip()
    _squashed(repo, first)
    told.sh('git commit -am x && git push origin "HEAD:refs/heads/$B"', took=TOOK)
    assert told.why() is None
    _git("switch", "-q", "--detach", first, cwd=repo)
    if later == "file":
        _git("rm", "-q", "debug.py", cwd=repo)
        _git("commit", "-qm", "no debug", cwd=repo)
    elif later == "hunk":
        _commit(repo, LANDED.replace("skip = True\n", ""))
    elif later == "all":
        _git("revert", "--no-edit", "HEAD", cwd=repo)
    else:
        _commit(repo, LANDED.replace("        return", "    return"), "--amend")
    _git("switch", "-q", "main", cwd=repo)
    told.sh("git commit -am y || git revert HEAD", at=1, took=TOOK)
    assert "detached HEAD" in told.why()


def test_work_put_into_a_merge_commit_is_work(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    (repo / "b.py").write_text("b = 1\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-q", "--detach", "main", cwd=repo)
    _commit(repo, "a = 2\n")
    first = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("merge", "-q", "--no-commit", "feat-theirs", cwd=repo)
    (repo / "glue.py").write_text("g = 1\n")
    _git("add", "glue.py", cwd=repo)
    _git("commit", "-qm", "merged", cwd=repo)
    _squashed(repo, first)
    _squashed(repo, "feat-theirs")
    told.sh('git commit -am x && git merge --no-commit "$T" && git commit', took=TOOK)
    assert "detached HEAD" in told.why()


def test_only_the_default_branch_lands_a_commit(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "main", cwd=repo)
    _git("remote", "set-head", "origin", "main", cwd=repo)
    _git("update-ref", "refs/remotes/origin/release/main", tip, cwd=repo)
    told.sh("git commit -am x", took=TOOK)
    assert "detached HEAD" in told.why()


def test_a_detached_commit_in_a_pull_request_that_merged_further_on(repo, told):  # noqa: F811
    _git("switch", "-q", "--detach", cwd=repo)
    _commit(repo, "a = 2\n")
    first = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "--detach", "main", cwd=repo)
    _git("switch", "-q", "--detach", first, cwd=repo)
    _commit(repo, "a = 3\n")
    tip = _git("rev-parse", "HEAD", cwd=repo).strip()
    _git("switch", "-q", "main", cwd=repo)
    told.sh("git commit -am x && git push origin HEAD:refs/heads/fix-a", took=TOOK)
    _merged(told, first, "fix-a")
    assert "detached HEAD" in told.why()  # the second commit is not in it
    _merged(told, "f" * 40, "fix-a")
    assert "detached HEAD" in told.why()  # nor can a head that is not here be read
    _merged(told, tip, "fix-a")
    assert told.why() is None


def test_a_trial_cherry_pick_of_what_landed_since(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    (repo / "b.py").write_text("b = 1\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-q", "--detach", "main", cwd=repo)
    _git("commit", "-q", "--allow-empty", "-m", "moved on", cwd=repo)
    _git("cherry-pick", "feat-theirs", cwd=repo)
    told.sh('git commit --allow-empty -m m && git cherry-pick "$THEIRS"', took=TOOK)
    _squashed(repo, "feat-theirs")
    _git("branch", "-qD", "feat-theirs", cwd=repo)
    assert told.why() is None


def test_a_trial_merge_on_the_branch_of_a_pull_request(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    (repo / "b.py").write_text("b = 1\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("push", "-q", "origin", "main", cwd=repo)
    _git("switch", "-q", "feat-theirs", cwd=repo)
    # made long before, by somebody else
    log = repo / ".git" / "logs" / "refs" / "heads" / "feat-theirs"
    log.write_text(re.sub(r"> \d+ ", "> 1000000000 ", log.read_text()))
    _git("merge", "-q", "--no-edit", "main", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh("gh pr checkout 7 && git merge --no-edit origin/main && pytest", took=TOOK)
    assert told.why() is None


def test_a_commit_whose_subject_says_fast_forward(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-computed", cwd=repo)
    (repo / "a.py").write_text("a = 2\n")
    _git("commit", "-qam", "Fast-forward the queue", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git switch -c "$B" && git commit -am "Fast-forward the queue"', took=TOOK)
    assert "feat-computed" in told.why()


def test_a_trial_merge_is_no_work(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    (repo / "b.py").write_text("b = 1\n")
    _git("add", "b.py", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    _git("switch", "-q", "--detach", "main", cwd=repo)
    _git("merge", "-q", "--no-ff", "--no-edit", "feat-theirs", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git switch --detach main && git merge "$THEIRS" && pytest', took=TOOK)
    assert told.why() is None


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize(
    "how",
    [
        "cd {} && git commit -am x",
        "cd {} && git add -A\ngit commit -m x",
        "git -C {} commit -am x",
    ],
)
def test_a_command_in_a_worktree_inside_a_checkout_made_nothing_there(
    repo,  # noqa: F811
    told,  # noqa: F811
    how,
    gone,
):
    (repo / ".git" / "info" / "exclude").write_text(".claude\n")
    mine = repo / ".claude" / "worktrees" / "mine"
    _git("worktree", "add", "-q", "-b", "mine", str(mine), cwd=repo)
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    if gone:
        _git("worktree", "remove", str(mine), cwd=repo)
    told.sh(how.format(mine), took=TOOK)
    assert told.why() is None


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("command", ["git pull --ff-only && npm test", "git reset -q"])
def test_a_pull_made_no_commit_of_another_session(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
    command,
    gone,
):
    there = tmp_path / "theirs" if gone else repo
    if gone:
        _git("worktree", "add", "-q", "-b", "feat-theirs", str(there), cwd=repo)
    else:
        _git("switch", "-qc", "feat-theirs", cwd=repo)
    _commit(there, "a = 2\n")
    if gone:
        _git("worktree", "remove", str(there), cwd=repo)
    else:
        _git("switch", "-q", "main", cwd=repo)
    told.sh(command, took=TOOK)
    assert told.why() is None


def test_a_fast_forward_made_nothing(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-qc", "feat-computed", "main", cwd=repo)
    _git("merge", "-q", "--ff-only", "feat-theirs", cwd=repo)
    _git("branch", "-qD", "feat-theirs", cwd=repo)
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git switch "$B" && git merge "$THEIRS"', took=TOOK)
    assert told.why() is None


def test_a_commit_in_a_worktree_only_looked_at_since(repo, told, tmp_path):  # noqa: F811
    there = tmp_path / "fix-7"
    _git("worktree", "add", "-q", "-b", "feat-computed", str(there), cwd=repo)
    _commit(there, "a = 2\n")
    told.sh('cd "$W/fix-7" && git commit -am x', took=TOOK)
    told.sh(f"ls {there}", at=2 * TOOK)
    assert "feat-computed" in told.why()


@pytest.mark.parametrize(
    "command",
    [
        'git worktree add -b "$B" "$W" && cd "$W" && git commit -am x',
        "cd {} && git commit -am x && git push",
        "cd {} && git add -A\ngit commit -m x",
        "git -C {} commit -am x",
    ],
)
def test_commits_in_a_worktree_it_has_removed_since(repo, told, tmp_path, command):  # noqa: F811
    there = tmp_path / "gone"
    _git("worktree", "add", "-q", "-b", "feat-computed", str(there), cwd=repo)
    _commit(there, "a = 2\n")
    _git("worktree", "remove", str(there), cwd=repo)
    told.sh(command.format(there), took=TOOK)
    assert "feat-computed" in told.why()


def test_another_sessions_commits_made_beside_its_own_keep_nothing(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
):
    there = tmp_path / "theirs"
    _git("worktree", "add", "-q", "-b", "feat-theirs", str(there), cwd=repo)
    _commit(there, "a = 2\n")
    # its own command ran at the same time, in its own checkout, and made nothing there
    told.sh("git commit -am x", took=TOOK)
    assert told.why() is None
    # and a look at that branch a while later is no commit of its own
    told.sh("git log --all", at=9 * TOOK)
    assert told.why() is None


def test_a_commit_where_a_move_cannot_be_read_needs_its_folders_name(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
):
    there = tmp_path / "fix-7"
    _git("worktree", "add", "-q", "-b", "feat-computed", str(there), cwd=repo)
    _commit(there, "a = 2\n")
    told.sh('cd "$W/other" && git commit -am x', took=TOOK)
    assert told.why() is None  # made in the same minute, by somebody else
    told.sh('cd "$W/fix-7" && git commit -am x', took=TOOK)
    assert "feat-computed" in told.why()


#: Commands that commit in the session's own checkout, in the seconds in which another
#: session commits in the worktree ``{wt}``, whose folder is called ``fix``.
ELSEWHERE = {
    "a part of a word": 'cd "$W/mine" && pytest test_fix_it.py && git commit -qam x',
    "a word of the message": 'cd "$W/mine" && git commit -qam "a fix for all"',
    "a word it writes down": (
        "cat > n.md <<'E'\nthe fix is in\nE\ncd \"$W/mine\" && git commit -qam x"
    ),
    "a word of the message, moved by its own variable": (
        'D={repo}\ncd "$D" && git commit -qam "a fix for all"'
    ),
    "a move there for a look": ("cd {wt} && git log -3; cd {repo} && git commit -qam x"),
    "a part of a word, in a program that says read": (
        "cat > p.py <<'E'\n# it would read the file\nrun('test_fix_it.py')\nE\n"
        'cd "$W/mine" && python3 p.py && git commit -qam x'
    ),
    "a search there": "rg -n token {wt}; cd {repo} && git commit -qam x",
    "a look there": "git -C {wt} log -3\nls {wt}/src\ncd {repo} && git commit -qam x",
}


@pytest.mark.parametrize("command", ELSEWHERE.values(), ids=ELSEWHERE)
@pytest.mark.parametrize("branch", ["theirs", "main"])
def test_a_folder_it_only_read_or_whose_name_is_a_word_got_no_commit(
    repo,
    told,
    tmp_path,
    command,
    branch,  # noqa: F811
):
    wt = tmp_path / "wts" / "fix"
    if branch == "main":  # its own repository, with a commit on its default branch
        wt = _checkout(tmp_path, "fix")
    else:
        _git("worktree", "add", "-q", "-b", branch, str(wt), cwd=repo)
    _commit(wt, "two\n")
    told.sh(f"ls {wt}")
    told.sh(command.format(wt=wt, repo=repo))
    assert told.why() is None


#: Commands that may have made the commit in ``{wt}``.
THERE = {
    "a move that names it": 'cd "$W/fix" && git commit -qam x',
    "quoted apart": 'cd "$W"/"fix" && git commit -qam x',
    "a name found": 'cd "$(git worktree list | grep fix | cut -d" " -f1)" && git commit -qam x',
    "a name kept": "N=$(ls $W | grep fix)\ncd $W/$N && git commit -qam x",
    "a list kept": 'L="mine fix"\nfor n in $L; do (cd $W/$n && git commit -qam x); done',
    "a shell of its own": "bash -c 'cd \"$W/fix\" && git commit -qam x'",
    "looked at, then moved to": "ls {wt} && cd $_ && git commit -qam x",
    "a work tree of git's": "git --git-dir={wt}/.git --work-tree={wt} commit -qam x",
    "a script of its own run there": (
        "cd {wt} && ./save.sh\ncd {repo} && git commit --allow-empty -qm x"
    ),
    "found, then handed on": ("ls -d {wt} | xargs -I% git -C % commit -qam x"),
    "found, then handed to a shell": (
        "ls -d {wt} | xargs -I% sh -c 'cd % && git commit -qam x'"
    ),
    "found, then looped over": (
        "ls -d {wt} | while read d; do (cd $d && git commit -qam x); done"
    ),
    "searched, then looped over": (
        "for d in $(ls -d {wt}); do git -C $d commit -qam x; done"
    ),
    "a list read": (
        "while read n; do (cd $W/$n && git commit -qam x); done <<E\nmine\nfix\nE"
    ),
    "a list read of several words": (
        'read -r a b <<< "mine fix"\ncd $W/$b && git commit -qam x'
    ),
    "a list handed on": (
        "echo 'mine fix' | tr ' ' '\\n' | while read n; do cd $W/$n; git commit -qam x; done"
    ),
    "a list written down first": (
        "cat > l <<E\nmine\nfix\nE\nwhile read n; do (cd $W/$n && git commit -qam x); done < l"
    ),
    "a list of rows written down first": (
        "cat > l <<E\nfix one\nE\nwhile read n s; do (cd $W/$n && git commit -qm $s); done < l"
    ),
    "an array": 'A=(mine fix)\ncd "$W/${{A[1]}}" && git commit -qam x',
    "words set": 'set -- "mine fix"\nfor n in $1; do (cd $W/$n && git commit -qam x); done',
    "a script it writes and runs": (
        "cat > r.sh <<'E'\nfor n in mine fix; do\ncd $W/$n && git commit -qam x\n"
        "done\nE\nbash r.sh"
    ),
    "a name after an escape": (
        "printf 'mine\\nfix\\n' | while read n; do (cd \"$W/$n\" && git commit -qam x); done"
    ),
    "a name cut from a word": (
        'for b in wt-fix; do (cd "$W/${{b#wt-}}" && git commit -qam x); done'
    ),
    "a name a command cuts": ('cd "$W/$(basename fix.git .git)" && git commit -qam x'),
    "a script it wrote and ran, by a variable of the shell's": (
        "cat > r.sh <<'E'\ncd \"$W/fix\"\ngit commit -qam x\nE\nbash r.sh"
    ),
    "lines handed to a shell": 'echo "set -e\ncd $W/fix\ngit commit -qam x" | bash',
    "found, then handed to a program": (
        "ls -d {wt} | python3 -c 'import sys, subprocess\n"
        'for d in sys.stdin: subprocess.run(["git", "commit"], cwd=d.strip())\''
    ),
    "kept in a name a read has": "head=$(git -C {wt} commit -qam x; echo done)",
    "words cut up": (
        'echo "mine fix" | tr " " "\\n" | xargs -I% git -C "$W/%" commit -qam x'
    ),
    "words of a program": (
        'cd "$W" && python3 -c "import os\nfor n in \'mine fix\'.split():'
        " os.system(f'cd {{n}} && git commit -qam x')\""
    ),
    "a name used before": (
        "W={wts}\nfor n in 1 2; do echo $n; done\n"
        "echo 'mine fix' | tr ' ' '\\n' | while read n; do (cd $W/$n && git commit -qam x); done"
    ),
    "a loop's output handed on": (
        "for n in mine fix\ndo\n  ls -d {wts}/$n\ndone | python3 -c 'import sys, subprocess\n"
        'for d in sys.stdin: subprocess.run(["git", "commit"], cwd=d.strip())\''
    ),
    "a group's output kept": (
        "{{\nls -d {wt}\n}} > l\npython3 commit.py l && git commit --allow-empty -qm x"
    ),
    "a function's output handed on": (
        "dirs() {{\nls -d {wt}\n}}\ndirs | python3 commit.py; git commit --allow-empty -qm x"
    ),
    "a list in a text file, read by a program": (
        'cat > l.json <<E\n{{"repos": ["mine", "fix"]}}\nE\ncd "$W" && python3 - <<\'P\'\n'
        "import json, subprocess\nfor n in json.load(open('l.json'))['repos']:\n"
        "    subprocess.run(['git', 'commit', '-qam', 'x'], cwd=n)\nP"
    ),
    "a name a program cuts": (
        "cd $W && python3 - <<'E'\nimport subprocess\n"
        "subprocess.run('git commit -qam x', shell=True, cwd='feat-fix'[5:])\nE"
    ),
    "a list changed and kept": (
        "ls -d {wt} | tr -d ' ' > l\npython3 commit.py l; git commit --allow-empty -qm x"
    ),
    "a message that is none": 'C="git commit -qam"; cd $W/fix && $C "x"',
    "nor is this one": 'C="git commit -qam "; cd $W/fix && $C"x"',
    "a function that prints a script": (
        "gen() {{\ncat <<'E'\ncd $W/fix\ngit commit -qam x\nE\n}}\ngen | bash"
    ),
    "a text file run": "cat > s.txt <<'E'\ncd $W/fix\ngit commit -qam x\nE\nbash s.txt",
    "looked at, then a program": (
        "git -C {wt} status -s\npython3 - <<'E'\nimport subprocess\n"
        "for n in ['mine', 'fix']:\n    subprocess.run(['git', 'commit', '-qam', 'x'],"
        " cwd=f'{wts}/{{n}}')\nE"
    ),
    "a name cut by a program it wrote": (
        "cat > c.py <<'E'\nimport subprocess\n"
        "subprocess.run(['git', 'commit', '-qam', 'x'], cwd='feat-fix'[5:])\nE\n"
        "cd $W && python3 c.py"
    ),
    "a loop over a file, handed on": (
        "while :; do\nls -d {wt}\nbreak\ndone < l | python3 commit.py; git commit -qm x"
    ),
    "a list sorted into a file": (
        "ls -d {wt} | sort -u -o l\npython3 commit.py l; git commit --allow-empty -qm x"
    ),
    "a folder with a point after it": 'cd "$W/fix/." && git commit -qam x',
    "a script given it": "./commit-all.sh {wt} && git commit --allow-empty -qm x",
}


@pytest.mark.parametrize("command", THERE.values(), ids=THERE)
def test_a_folder_named_whole_may_have_got_the_commit(repo, told, tmp_path, command):  # noqa: F811
    wt = tmp_path / "wts" / "fix"
    _git("worktree", "add", "-q", "-b", "work", str(wt), cwd=repo)
    _commit(wt, "two\n")
    told.sh(command.format(wt=wt, wts=wt.parent, repo=repo))
    assert "is not landed" in told.why() or "are not landed" in told.why()


def test_a_branch_committed_on_long_before_its_command_keeps_nothing(
    repo,  # noqa: F811
    told,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setenv("GIT_COMMITTER_DATE", f"@{int(time.time()) - 9000} +0000")
    _git("switch", "-qc", "feat-old", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    told.sh('git switch -c "$B" && git commit -am x', took=TOOK)
    assert told.why() is None


def test_a_session_that_commits_nothing_reads_no_reflog(repo, told, monkeypatch):  # noqa: F811
    def never(*args):
        raise AssertionError("read the reflog")

    monkeypatch.setattr(ownwork, "_moves", never)
    told.sh("git status")
    assert told.why() is None


# --------------------------------------------------------------------------------------
# What went on in the background


def _notice(told, *, at, body):  # noqa: F811
    text = f"<task-notification>\n{body}\n</task-notification>"
    told._add(at, type="user", message={"role": "user", "content": text})


def _changed(path, at):
    path.write_text("made\n")
    os.utime(path, (at, at))


@pytest.mark.parametrize("by", ["tool-use-id", "task-id"])
def test_what_a_background_command_wrote_long_after_the_next_call(repo, told, by):  # noqa: F811
    told.now -= 3000
    told.sh(
        "./gen.sh",
        run_in_background=True,
        result="Command running in background with ID: bx1. Output is in f",
    )
    call = told.records[-2]["message"]["content"][0]["id"]
    told.sh("git status", at=20)
    _changed(repo / "a.py", told.now + 1500)
    assert told.why() is None  # nothing says yet that it ran so long
    name = {"tool-use-id": call, "task-id": "bx1"}[by]
    _notice(told, at=900, body=f"<{by}>{name}</{by}>\n<event>a line</event>")
    assert told.why() is None  # an event is no end
    _notice(told, at=1600, body=f"<{by}>{name}</{by}>\n<status>completed</status>")
    assert "a.py" in told.why()


def test_a_command_sent_to_the_background_when_it_took_too_long(repo, told):  # noqa: F811
    told.now -= 3000
    told.sh("./gen.sh", took=120, result="moved to the background (ID: bx1)")
    call = told.records[-2]["message"]["content"][0]["id"]
    told.sh("git status", at=130)
    _changed(repo / "a.py", told.now + 1500)
    assert told.why() is None
    done = f"<tool-use-id>{call}</tool-use-id><status>completed</status>"
    _notice(told, at=1600, body=done)
    assert "a.py" in told.why()


def test_a_change_after_the_background_command_ended_is_not_its_own(repo, told):  # noqa: F811
    told.now -= 3000
    told.sh("./gen.sh", run_in_background=True)
    call = told.records[-2]["message"]["content"][0]["id"]
    done = f"<tool-use-id>{call}</tool-use-id><status>completed</status>"
    _notice(told, at=600, body=done)
    told.sh("git status", at=700)
    _changed(repo / "a.py", told.now + 1500)
    assert told.why() is None


# --------------------------------------------------------------------------------------
# What a text substitutes runs


@pytest.mark.parametrize(
    "command",
    [
        "cat <<EOF\nmade by $(./gen.sh)\nEOF",
        "cat <<EOF\nmade by `./gen.sh`\nEOF",
        "cat <<EOF\nmade by $(cd docs\n./gen.sh)\nEOF",
        'gh pr comment 3 --body "One\nmade by $(./gen.sh)"',
        'gh pr comment 3 --body "One\nmade by `./gen.sh`\nthree"',
    ],
)
def test_a_file_a_substitution_in_a_text_wrote(repo, told, command):  # noqa: F811
    (repo / "a.py").write_text("a = 3\n")
    told.sh(command, at=-1, took=TOOK)
    assert "a.py" in told.why()


@pytest.mark.parametrize(
    "command",
    [
        "cat <<'EOF'\nmade by $(./gen.sh)\nEOF",
        "cat <<\\EOF\nmade by `./gen.sh`\nEOF",
        "cat <<EOF\nmade by \\$(./gen.sh) and \\`./gen.sh\\`\nEOF",
        "cat <<EOF\n$((1 + 2)) of $(git log -1)\nEOF",
        "gh pr comment 3 --body 'One\nmade by $(./gen.sh)'",
        'gh pr comment 3 --body "One\nmade by \\`./gen.sh\\`"',
        "cat <<EOF\nrun ./gen.sh\nEOF",
    ],
)
def test_a_text_that_runs_nothing_wrote_nothing(repo, told, command):  # noqa: F811
    (repo / "a.py").write_text("a = 3\n")
    told.sh(command, at=-1, took=TOOK)
    assert told.why() is None


def test_a_long_text_is_read_in_a_moment():
    began = time.process_time()
    for line in ("$(" * 50_000, "`" * 100_001, "\\" * 100_001, "$(a 'b" * 20_000):
        ownwork._runs_in_text([line, line])
    assert time.process_time() - began < 5


def test_the_times_of_the_reflog_are_read_as_epoch_seconds(repo):  # noqa: F811
    run = ownwork._Run(git=_git_of, is_landed=lambda *a: False, prs=Told.prs)
    _git("switch", "-qc", "x", cwd=repo)
    before = datetime.now(timezone.utc).timestamp()
    _commit(repo, "a = 9\n")
    ((when, commit, verb),) = ownwork._moves(run, repo / ".git").made["x"]
    assert abs(when - before) < 60 and verb == "commit"
    assert commit == _git("rev-parse", "x", cwd=repo).strip()
    assert ownwork._moves(run, repo / ".git").places[commit] == {os.path.realpath(repo)}


def _git_of(args, *, cwd):
    return _git(*args, cwd=cwd)


def test_many_notices_that_never_close_are_read_in_a_moment():
    text = "<task-notification><status>completed</status>" * 40_000
    record = {"type": "user", "message": {"role": "user", "content": text}}
    began = time.process_time()
    assert ended_tasks(record) == []
    assert time.process_time() - began < 2


# --------------------------------------------------------------------------------------
# Where a commit was made: a `cd` that failed, a worktree moved since (#803)

NO_SUCH = {
    "zsh": "(eval):cd:1: no such file or directory: dosc",
    "bash": "bash: line 1: cd: dosc: No such file or directory",
}


@pytest.mark.parametrize("said", NO_SUCH.values(), ids=NO_SUCH)
@pytest.mark.parametrize(
    "command",
    [
        'cd dosc && ls\ngit switch -c "$B"\ngit commit -am x',
        'cd dosc; git switch -c "$B"; git commit -am x',
        'cd docs && ls\ncd ../dosc\ngit switch -c "$B" && git commit -am x',
    ],
)
def test_a_commit_after_a_cd_that_failed(repo, told, command, said):  # noqa: F811
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    told.sh(command, took=TOOK, result=said)
    assert "feat-computed" in told.why()


def test_a_cd_that_worked_made_no_commit_where_it_started(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    _commit(repo, "a = 2\n")
    _git("switch", "-q", "main", cwd=repo)
    # the folder is gone since, and nothing says the `cd` failed
    told.sh("cd .claude/worktrees/mine && ls\ngit commit -am x", took=TOOK)
    assert told.why() is None


@pytest.mark.parametrize("name", ["fix-7", "a fix", "feat+x"])
@pytest.mark.parametrize(
    "how", ["cd '{}' && git commit -am x", "cd '{}/docs' && git commit -am x"]
)
def test_commits_in_a_worktree_moved_since(repo, told, tmp_path, how, name):  # noqa: F811
    made, now = tmp_path / name, tmp_path / "elsewhere"
    _git("worktree", "add", "-q", "-b", "feat-computed", str(made), cwd=repo)
    _commit(made, "a = 2\n")
    _git("worktree", "move", str(made), str(now), cwd=repo)
    if " " in name:  # a folder read whole only from the session's own `cwd`
        told.cwd = made
        told.sh("git commit -am x", took=TOOK)
        told.cwd = repo
        told.sh("git status", at=2 * TOOK)
    else:
        told.sh(how.format(made), took=TOOK)
    assert "feat-computed" in told.why()


def test_another_sessions_worktree_moved_since_keeps_nothing(
    repo,  # noqa: F811
    told,  # noqa: F811
    tmp_path,
):
    made, now = tmp_path / "theirs", tmp_path / "elsewhere"
    _git("worktree", "add", "-q", "-b", "feat-theirs", str(made), cwd=repo)
    _commit(made, "a = 2\n")
    _git("worktree", "move", str(made), str(now), cwd=repo)
    told.sh(f"cd {tmp_path / 'mine'} && git commit -am x", took=TOOK)
    assert told.why() is None


@pytest.mark.parametrize("moved", [True, False])
def test_a_number_git_put_after_a_taken_name(repo, told, tmp_path, moved):  # noqa: F811
    """Git calls a second worktree made in a folder `w1` "w11"; a worktree in a folder
    `w11` was never in `w1`."""
    if moved:
        first, made = tmp_path / "a" / "w1", tmp_path / "b" / "w1"
        _git("worktree", "add", "-q", "--detach", str(first), cwd=repo)
        _git("worktree", "add", "-q", "-b", "feat-computed", str(made), cwd=repo)
        _commit(made, "a = 2\n")
        _git("worktree", "move", str(made), str(tmp_path / "elsewhere"), cwd=repo)
    else:
        made = tmp_path / "b" / "w1"
        _git(
            "worktree",
            "add",
            "-q",
            "-b",
            "feat-computed",
            str(tmp_path / "w11"),
            cwd=repo,
        )
        _commit(tmp_path / "w11", "a = 2\n")
    told.sh(f"cd {made} && git commit -am x", took=TOOK)
    assert ("feat-computed" in (told.why() or "")) is moved
