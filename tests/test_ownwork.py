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
    t = tmp_path / "t" / "sid.jsonl"
    t.parent.mkdir(parents=True, exist_ok=True)
    lines = ([{"cwd": str(cwd)}] if cwd else []) + list(records)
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


def test_a_file_a_writing_shell_command_names_keeps_it(repo, tmp_path):
    (repo / "a.txt").write_text("changed\n")
    work = _work(tmp_path, _tool("Bash", command="sed -i '' s/a/b/ a.txt"), cwd=repo)
    assert "a.txt" in _found(work, repo)[0]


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
    _branch(repo, "held-work")
    work = _work(
        tmp_path, _tool("Bash", command="gh pr create --head held-work"), cwd=repo
    )
    assert _found(work, repo, prs=lambda slug, b: [pr]) == []


def test_an_open_pull_request_with_no_stated_hold_keeps_it(repo, tmp_path):
    _branch(repo, "open-work")
    work = _work(
        tmp_path, _tool("Bash", command="gh pr create --head open-work"), cwd=repo
    )
    pr = {"state": "OPEN", "isDraft": False, "body": "Fixes it.", "title": "Fix"}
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


def test_a_worktree_whose_directory_is_gone_keeps_nothing(repo, tmp_path):
    wt = tmp_path / "gone"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "g.txt").write_text("g")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "g", cwd=wt)
    import shutil

    shutil.rmtree(wt)
    work = _work(
        tmp_path, _tool("Bash", command=f"cd {wt} && git commit -am g"), cwd=repo
    )
    assert _found(work, repo, wt) == []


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
    status = [c for c in calls if c[1] == ("status", "--porcelain")]
    assert len(status) == 1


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
