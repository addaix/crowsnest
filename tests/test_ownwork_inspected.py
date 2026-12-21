"""What #663's review found a session could make while it seemed only to look: each
test asserts the session is kept, since closing one with its own work is the reaper's
expensive error. The cases are the review's probes, kept as they were found."""

import json
import os
import subprocess
from datetime import datetime, timedelta, timezone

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


def _work(tmp_path, *records, cwd=None, stamps=None):
    t = tmp_path / "t" / "sid.jsonl"
    t.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    stamp = {"timestamp": now.isoformat()}
    lines = [{**stamp, "cwd": str(cwd)}] if cwd else []
    for i, r in enumerate(records):
        s = {"timestamp": stamps[i].isoformat()} if stamps else stamp
        lines.append({**s, **({"cwd": str(cwd)} if cwd else {}), **r})
    t.write_text("".join(json.dumps(r) + "\n" for r in lines))
    return ownwork.own_work([t])


def _found(work, *dirs, since=0.0):
    checkouts = guard._checkouts([str(d) for d in dirs])
    return ownwork.own_unlanded(
        work,
        checkouts,
        since=since,
        git=guard._git,
        is_landed=lambda repo, rev: guard.on_default_branch(repo, rev),
        prs=lambda slug, branch: [],
        not_work=(),
    )


def _branch(repo, name):
    _git("checkout", "-qb", name, cwd=repo)
    (repo / f"{name}.txt").write_text(name)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", name, cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)


def _bash(tmp_path, text, cwd):
    return _work(tmp_path, _tool("Bash", command=text), cwd=cwd)


# --- branches made by code that branch_text now drops ---------------------------


def test_p1_cat_heredoc_piped_to_bash(repo, tmp_path):
    _branch(repo, "feat-p1")
    cmd = "cat <<'EOF' | bash\ngit checkout -b feat-p1\ngit commit -qm x\nEOF"
    assert _found(_bash(tmp_path, cmd, repo), repo), (
        "branch made in a piped script missed"
    )


def test_p2_script_written_by_heredoc_then_run(repo, tmp_path):
    _branch(repo, "feat-p2")
    cmd = (
        "cat > /tmp/do.sh <<'EOF'\ngit checkout -b feat-p2\ngit commit -qm x\n"
        "git checkout main\nEOF\nbash /tmp/do.sh"
    )
    assert _found(_bash(tmp_path, cmd, repo), repo), (
        "branch made by a heredoc script missed"
    )


def test_p3_printf_piped_to_xargs(repo, tmp_path):
    _branch(repo, "feat-p3")
    cmd = "printf '%s\\n' feat-p3 | xargs git branch"
    assert _found(_bash(tmp_path, cmd, repo), repo), "branch made via printf|xargs missed"


def test_p4_heredoc_delimiter_with_hyphen_swallows_rest(repo, tmp_path):
    _branch(repo, "feat-p4")
    cmd = "cat > notes <<END-1\nx\nEND-1\ngit checkout -b feat-p4 && git commit -qm x"
    assert _found(_bash(tmp_path, cmd, repo), repo), "rest of command swallowed"


def test_p5_cat_herestring_swallows_rest(repo, tmp_path):
    _branch(repo, "feat-p5")
    cmd = "cat <<<hello > /tmp/x\ngit checkout -b feat-p5"
    assert _found(_bash(tmp_path, cmd, repo), repo), "rest swallowed after <<<"


# --- writes narrowed to a redirect -----------------------------------------------


def test_p6_script_with_redirected_output_writes_in_checkout(repo, tmp_path):
    work = _bash(tmp_path, "./scripts/fmt.sh > /tmp/fmt.log 2>&1", repo)
    (repo / "a.txt").write_text("reformatted by the script\n")
    assert _found(work, repo), "a script's changes hidden by its output redirect"


def test_p6b_precommit_with_redirect(repo, tmp_path):
    work = _bash(tmp_path, "pre-commit run --all-files > /tmp/pc.log", repo)
    (repo / "a.txt").write_text("fixed by a hook\n")
    assert _found(work, repo), "pre-commit's changes hidden by its output redirect"


def test_p6c_exec_redirect_then_writer(repo, tmp_path):
    work = _bash(tmp_path, "exec > /tmp/log\nsed -i s/a/b/ a.txt", repo)
    (repo / "a.txt").write_text("b\n")
    assert _found(work, repo)


# --- worktree HEAD -----------------------------------------------------------------


def _wt(repo, tmp_path, name="mine"):
    wt = tmp_path / name
    _git("worktree", "add", "-q", "-b", f"wt-{name}", str(wt), cwd=repo)
    return wt


def test_p7_commit_via_git_C_from_main(repo, tmp_path):
    wt = _wt(repo, tmp_path)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    work = _bash(tmp_path, f"git -C {wt} add -A && git -C {wt} commit -qm w", repo)
    assert any("HEAD" in r for r in _found(work, repo, wt))


def test_p8_cd_on_its_own_line_then_reset(repo, tmp_path):
    # the session moved the worktree's HEAD with a non-commit verb after a bare `cd`
    wt = _wt(repo, tmp_path)
    _git("checkout", "-q", "--detach", cwd=wt)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    # session: entered the worktree, cherry-picked nothing, just `git switch --detach`
    work = _bash(tmp_path, f"cd {wt}\ngit switch --detach HEAD", repo)
    assert any("HEAD" in r for r in _found(work, repo, wt))


def test_p9_branch_rename_with_listing_flag(repo, tmp_path):
    _branch(repo, "old-p9")
    _git("branch", "-m", "old-p9", "feat-p9", cwd=repo)
    work = _bash(tmp_path, "git branch -a -m old-p9 feat-p9", repo)
    assert _found(work, repo), "rename under -a read as a listing"


# --- stash -------------------------------------------------------------------------


def test_p10_stash_via_variable_cd(repo, tmp_path):
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)
    work = _bash(tmp_path, f"W={repo}; cd $W && git stash", tmp_path)
    assert any("stash" in r for r in _found(work, repo))


def test_p11_stash_reftable(tmp_path, git_env):
    r = tmp_path / "rt"
    try:
        _git("init", "-q", "--ref-format=reftable", "-b", "main", str(r), cwd=tmp_path)
    except subprocess.CalledProcessError:
        pytest.skip("git without reftable")
    (r / "a.txt").write_text("a\n")
    _git("add", ".", cwd=r)
    _git("commit", "-qm", "a", cwd=r)
    (r / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=r)
    work = _bash(tmp_path, "git stash", r)
    assert any("stash" in x for x in _found(work, r))


def test_p12_stash_since_same_second(repo, tmp_path):
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)
    log = (repo / ".git" / "logs" / "refs" / "stash").read_text()
    ts = int(log.split("> ", 1)[1].split(" ", 1)[0])
    work = _bash(tmp_path, "git stash", repo)
    assert any("stash" in x for x in _found(work, repo, since=ts + 0.5))


def test_a_background_writer_owns_what_it_writes_hours_later(repo, tmp_path):
    """A `run_in_background` call's window is not capped at LAST_WINDOW."""
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    work = _work(
        tmp_path,
        _tool("Bash", command="./scripts/long-job.sh --all", run_in_background=True),
        _tool("Bash", command="git status"),
        cwd=repo,
        stamps=[start, now],
    )
    (repo / "a.txt").write_text("written two hours in\n")
    stamp = (start + timedelta(hours=2)).timestamp()
    os.utime(repo / "a.txt", (stamp, stamp))
    assert _found(work, repo)


# --- the second review's probes ---------------------------------------------------


def _branch_away(repo, name):
    _branch(repo, name)


# echo/printf into a script that is then run: the heredoc fix's sibling
def test_q1_printf_to_script_then_bash(repo, tmp_path):
    _branch(repo, "feat-q1")
    cmd = "printf 'git checkout -b feat-q1\\ngit commit -qm x\\ngit checkout main\\n' > /tmp/q1.sh; bash /tmp/q1.sh"
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q1b_echo_to_script_with_and(repo, tmp_path):
    _branch(repo, "feat-q1b")
    cmd = "echo 'git checkout -b feat-q1b && git commit -qm x' > /tmp/q1b.sh && bash /tmp/q1b.sh"
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q2_echo_command_substitution(repo, tmp_path):
    _branch(repo, "feat-q2")
    cmd = "echo $(git checkout -q -b feat-q2 && git commit -qm x && git checkout -q main)"
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q2b_echo_backticks(repo, tmp_path):
    _branch(repo, "feat-q2b")
    cmd = 'echo "made `git branch feat-q2b`"'
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q3_backslash_heredoc_swallows_rest(repo, tmp_path):
    _branch(repo, "feat-q3")
    cmd = "cat > notes.md <<\\EOF\nx\nEOF\ngit checkout -b feat-q3 && git commit -qm x"
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q3b_heredoc_opener_inside_quoted_message(repo, tmp_path):
    _branch(repo, "feat-q3b")
    cmd = 'git commit --allow-empty -qm "x; cat > n.md <<EOF"\ngit checkout -b feat-q3b'
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_q4_stash_after_bare_cd_line(repo, tmp_path):
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    work = _bash(tmp_path, f"cd {repo}\ngit stash -q", elsewhere)
    assert any("stash" in r for r in _found(work, repo))


def test_q5_nohup_job_writes_after_an_hour(repo, tmp_path):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    work = _work(
        tmp_path,
        _tool("Bash", command="nohup python job.py > /tmp/job.log 2>&1 &"),
        _tool("Bash", command="git status"),
        cwd=repo,
        stamps=[start, now],
    )
    (repo / "a.txt").write_text("written two hours in\n")
    stamp = (start + timedelta(hours=2)).timestamp()
    os.utime(repo / "a.txt", (stamp, stamp))
    assert _found(work, repo)


def test_q6_branch_rename_bundled_Mf(repo, tmp_path):
    _branch(repo, "old-q6")
    _git("branch", "-a", "-Mf", "old-q6", "feat-q6", cwd=repo)
    work = _bash(tmp_path, "git branch -a -Mf old-q6 feat-q6", repo)
    assert _found(work, repo)


def test_q7_subshell_cd_reset_in_worktree(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    work = _bash(tmp_path, f"(cd {wt} && git switch --detach HEAD)", repo)
    assert any("HEAD" in r for r in _found(work, repo, wt))


def test_q7b_pushd_reset_in_worktree(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    work = _bash(tmp_path, f"pushd {wt}\ngit switch --detach HEAD\npopd", repo)
    assert any("HEAD" in r for r in _found(work, repo, wt))


def test_q8_stash_in_linked_worktree(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "wt-b", str(wt), cwd=repo)
    (wt / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=wt)
    work = _bash(tmp_path, "git stash -q", wt)
    assert any("stash" in r for r in _found(work, repo, wt))


def test_q9_sort_o_with_redirect(repo, tmp_path):
    work = _bash(tmp_path, "sort -o a.txt a.txt > /tmp/sort.log", repo)
    (repo / "a.txt").write_text("sorted\n")
    assert _found(work, repo)


# --- false keeps: these should NOT keep ---
@pytest.mark.parametrize(
    "listing",
    [
        "git branch -a --merged",
        "git branch -vv",
        "git branch -a --no-merged main",
        "git branch -r",
        "git branch --list 'feat*'",
        "git branch -a | grep feat-l",
    ],
)
def test_f1_listings_are_reads(repo, tmp_path, listing):
    _branch(repo, "feat-l")
    work = _bash(tmp_path, f"{listing}\ngit log feat-l", repo)
    assert not _found(work, repo), listing


def test_f2_readonly_audit_in_other_worktree(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "-b", "other", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    cmd = (
        f"cd {wt} && git status --short && git log --oneline origin/main..HEAD\n"
        f"git -C {wt} diff --stat\nls {wt}\ngit -C {wt} rev-list --count origin/main..HEAD 2>/dev/null"
    )
    assert not _found(_bash(tmp_path, cmd, repo), repo, wt)
