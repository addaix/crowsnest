"""Work the reaper did not look for, or stopped looking at too soon, and a wait it read as
an all-clear (#781). Repositories are made for real and synthetic, as next door."""

from __future__ import annotations

import os
import re
import sys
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


@pytest.mark.parametrize("name", ["fix-7", "a fix"])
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


# --------------------------------------------------------------------------------------
# What is not the session's: the checkout it started in, a line it took out again (#781)


@pytest.mark.parametrize(
    "where, command",
    [
        ("../wt", "cd {} && git add -A && git commit -m 'fix a.py'"),
        ("../wt", "cd {}\ngit commit -am x"),
        ("../wt", "git -C {} commit -am x"),
        (".claude/worktrees/wt", "cd {} && git commit -am x"),
        ("{repo}/.claude/worktrees/wt", "cd {} && git commit -am x"),
    ],
)
def test_a_commit_made_elsewhere_is_none_where_it_started(repo, told, where, command):  # noqa: F811
    where = where.format(repo=repo)
    (repo / ".git" / "info" / "exclude").write_text(".claude\n")
    _git("worktree", "add", "-q", "-b", "mine", str(repo / where), cwd=repo)
    # the shared checkout is left on another session's branch, not landed
    _git("switch", "-qc", "feat-theirs", cwd=repo)
    _commit(repo, "a = 2\n")
    told.sh(command.format(where), at=9 * TOOK)
    assert told.why() is None
    _commit(repo / where, "a = 3\n")
    assert "(mine) is not landed" in told.why()


@pytest.mark.parametrize(
    "command, result",
    [
        ("git commit -am x", "ok"),
        ("git add -A && cd docs && git commit -am x", "ok"),
        ("pushd ../wt && git commit -am x", "ok"),
        ("cd ../wt && ls\ngit commit -am x", NO_SUCH["zsh"]),
        ('cd ../wt && cd "$BACK" && git commit -am x', "ok"),
        ("cd ../wt && git -C {} commit -am x", "ok"),
        ("cd ../wt && git --git-dir={}/.git commit -am x", "ok"),
        ("cd ../wt && git commit -am x; cd ../work && git commit -am y", "ok"),
        # a job, a group, a script or a condition moves nothing for what follows it
        ("cd ../wt && sleep 0 &\ngit commit -am x", "ok"),
        ("cd ../wt && sleep 0 & git commit -am x", "ok"),
        ("(\ncd ../wt\nls\n)\ngit commit -am x", "ok"),
        ("cd ../wt && git commit -am x && (cd ../work && git commit -am y)", "ok"),
        ("cd ../wt && git commit -am x; { cd ../work; git commit -am y; }", "ok"),
        ("cd ../wt\nif cd ../work; then\ngit commit -am y\nfi", "ok"),
        ("cd ../wt && ls && cd ../work >/dev/null && git commit -am y", "ok"),
        ("cd ../wt && ls && cd '../my work' && git commit -am y", "ok"),
        ("[ -f ../wt/flag ] && cd ../wt; git commit -am x", "ok"),
        ("cd ../wt && ls && cd ../wt/docs; git commit -am x", "ok"),
        ("bash -c '\ncd ../wt\nls\n'\ngit commit -am x", "ok"),
        ("bash <<'E'\ncd ../wt\nls\nE\ngit commit -am x", "ok"),
        ("f() {\ncd ../wt\nls\n}\ngit commit -am x", "ok"),
        ("./release.sh; cd ../wt && git commit -am x", "ok"),
        ("./release.sh; git -C ../wt commit -am x", "ok"),
        ("export GIT_DIR=$PWD/.git; cd ../wt; git commit -am x", "ok"),
        # it did not move, in other words, or in none
        ("cd ../wt; git commit -am x", "sh: 1: cd: can't cd to ../wt"),
        ("cd ../wt; git commit -am x", "(eval):cd:1: operation not permitted: ../wt"),
        ("cd ../wt; git commit -am x", "bash: cd: ../wt: Aucun fichier de ce type"),
        ("exec 2>/dev/null; cd ../wt; git commit -am x", "ok"),
    ],
)
def test_a_commit_it_may_have_made_where_it_started(repo, told, command, result):  # noqa: F811
    _git("worktree", "add", "-q", "-b", "mine", str(repo.parent / "wt"), cwd=repo)
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 2\n")
    # not `format`: a brace here may be the shell's
    told.sh(command.replace("{}", str(repo)), at=9 * TOOK, result=result)
    assert "feat-computed" in told.why()


@pytest.mark.parametrize("how", ["no result", "background"])
def test_a_cd_nothing_says_worked(repo, told, how):  # noqa: F811
    _git("worktree", "add", "-q", "-b", "mine", str(repo.parent / "wt"), cwd=repo)
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 2\n")
    given = (
        {"took": None}
        if how == "no result"
        else {
            "took": TOOK,
            "run_in_background": True,
            "result": "Command running in background with ID: b1",
        }
    )
    told.sh("cd ../wt; git commit -am x", at=9 * TOOK, **given)
    assert "feat-computed" in told.why()


@pytest.mark.skipif(sys.platform != "darwin", reason="a file system that ignores case")
def test_where_it_started_under_another_spelling(repo, told):  # noqa: F811
    _git("switch", "-qc", "feat-computed", cwd=repo)
    _commit(repo, "a = 2\n")
    told.sh(f"cd ../{repo.name.upper()} && git commit -am x", at=9 * TOOK)
    assert "feat-computed" in told.why()


def test_a_folder_that_was_a_worktree_is_the_checkouts_again(repo, told, tmp_path):  # noqa: F811
    _git("worktree", "add", "-q", "--detach", str(repo / "sub"), cwd=repo)
    (repo / "sub").rename(tmp_path / "away")
    (repo / "sub").mkdir()
    (repo / "sub" / "f.py").write_text("f = 1\n")
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "b", cwd=repo)
    told.call("Edit", file_path=str(repo / "sub/f.py"), old_string="", new_string="f = 1")
    told.sh("cd sub && git add . && git commit -m b", at=9 * TOOK)
    assert "(main) is not landed" in told.why()


def _edit(told, path, old, new, *, at, failed=False):  # noqa: F811
    told.call("Edit", file_path=str(path), old_string=old, new_string=new, at=at)
    if failed:
        told.records[-1]["message"]["content"][0]["is_error"] = True


def _others_line(repo, landed):  # noqa: F811
    """``a.py`` as it landed, with a line of another session's on top of it."""
    if landed != "a = 1\n":
        _commit(repo, landed)
        _git("push", "-q", "origin", "main", cwd=repo)
    (repo / "a.py").write_text(landed + "theirs = 9\n")


@pytest.mark.parametrize("anew", ["a = 1", "a = 1\nkept = 3"])
def test_a_line_it_took_out_again_is_not_waited_for(repo, told, anew):  # noqa: F811
    _others_line(repo, anew + "\n")
    _edit(told, repo / "a.py", "a = 1", "a = 1\ntried = 2", at=-60)
    _edit(told, repo / "a.py", "a = 1\ntried = 2", anew, at=-50)
    assert told.why() is None


def test_a_line_changed_twice_is_waited_for_as_it_ended(repo, told):  # noqa: F811
    _others_line(repo, "a = 1\nmine = 3\n")
    _edit(told, repo / "a.py", "a = 1", "a = 1\nmine = 2", at=-60)
    _edit(told, repo / "a.py", "mine = 2", "mine = 3", at=-50)
    assert told.why() is None
    _edit(told, repo / "a.py", "mine = 3", "mine = 4", at=-40)  # and this never landed
    assert "a.py" in told.why()


@pytest.mark.parametrize(
    "edits",
    [
        # it put the line in twice, and took it out once
        [("a = 1", "a = 1\nx = 2"), ("a = 1", "x = 2\na = 1"), ("a = 1\nx = 2", "a = 1")],
        # it came back
        [("a = 1", "a = 1\nx = 2"), ("a = 1\nx = 2", "a = 1"), ("a = 1", "a = 1\nx = 2")],
        # it took out a line that is not its own, which another line went with
        [("a = 1", "a = 1\nx = 2"), ("a = 1\nx = 2\nb = 1", "a = 1")],
        # it only changed the order
        [("a = 1", "a = 1\nx = 2"), ("a = 1\nx = 2", "x = 2\na = 1")],
    ],
)
def test_a_line_that_may_still_be_there_is_waited_for(repo, told, edits):  # noqa: F811
    # `x = 2` is there, rewritten by a formatter: neither landed nor among the changes
    _others_line(repo, "a = 1\n")
    (repo / "a.py").write_text("a = 1\nx = int(2)\n")
    for i, (old, new) in enumerate(edits):
        _edit(told, repo / "a.py", old, new, at=i - 60)
    assert "a.py" in told.why()


def test_an_edit_that_failed_took_nothing_out(repo, told):  # noqa: F811
    _others_line(repo, "a = 1\n")
    (repo / "a.py").write_text("a = 1\nx = int(2)\n")
    _edit(told, repo / "a.py", "a = 1", "a = 1\nx = 2", at=-60)
    _edit(told, repo / "a.py", "a = 1\nx = 2", "a = 1", at=-50, failed=True)
    assert "a.py" in told.why()


def test_a_block_it_moved_is_its_change(repo, told):  # noqa: F811
    first, last = "def g(x):\n    return x + 1", "LIMIT = 3"
    _others_line(repo, f"{first}\n{last}\nend = 4\n")
    (repo / "a.py").write_text(f"{last}\nend = 4\n{first}\n")
    _edit(told, repo / "a.py", "end = 4", f"end = 4\n{first}", at=-60)
    _edit(told, repo / "a.py", f"{first}\n{last}", last, at=-50)
    assert "a.py" in told.why()
