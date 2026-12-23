"""Work the reaper did not look for, or stopped looking at too soon, and a wait it read as
an all-clear (#781). Repositories are made for real and synthetic, as next door."""

from __future__ import annotations

import os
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


def test_commits_in_a_worktree_it_has_removed_since(repo, told, tmp_path):  # noqa: F811
    there = tmp_path / "gone"
    _git("worktree", "add", "-q", "-b", "feat-computed", str(there), cwd=repo)
    _commit(there, "a = 2\n")
    _git("worktree", "remove", str(there), cwd=repo)
    told.sh('git worktree add -b "$B" "$W" && cd "$W" && git commit -am x', took=TOOK)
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
    ((when, commit),) = ownwork._moves(run, repo / ".git").made["x"]
    assert abs(when - before) < 60 and commit == _git("rev-parse", "x", cwd=repo).strip()
    assert ownwork._moves(run, repo / ".git").places[commit] == {os.path.realpath(repo)}


def _git_of(args, *, cwd):
    return _git(*args, cwd=cwd)
