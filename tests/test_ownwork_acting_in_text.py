"""#663, third review: commands that act inside text or a listing, each a session kept for its own unlanded work."""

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


def _git(*args, cwd, check=True):
    return subprocess.run(
        ["git", *args], cwd=cwd, check=check, capture_output=True, text=True
    )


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


def _records(tmp_path, recs):
    t = tmp_path / "t" / "sid.jsonl"
    t.parent.mkdir(parents=True, exist_ok=True)
    t.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return ownwork.own_work([t])


def _work(tmp_path, *records, cwd=None, stamps=None):
    now = datetime.now(timezone.utc)
    stamp = {"timestamp": now.isoformat()}
    lines = [{**stamp, "cwd": str(cwd)}] if cwd else []
    for i, r in enumerate(records):
        s = {"timestamp": stamps[i].isoformat()} if stamps else stamp
        lines.append({**s, **({"cwd": str(cwd)} if cwd else {}), **r})
    return _records(tmp_path, lines)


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


# redirect_targets narrows `echo "$(script)" > log` to the log
def test_r1_echo_cmdsubst_script_redirect(repo, tmp_path):
    work = _bash(tmp_path, 'echo "$(./scripts/fmt.sh)" > /tmp/fmt.log', repo)
    (repo / "a.txt").write_text("reformatted\n")
    assert _found(work, repo)


def test_r1b_cat_procsubst_redirect(repo, tmp_path):
    work = _bash(tmp_path, "cat <(./scripts/fmt.sh) > /tmp/fmt.log", repo)
    (repo / "a.txt").write_text("reformatted\n")
    assert _found(work, repo)


def test_r1c_echo_backtick_redirect(repo, tmp_path):
    work = _bash(tmp_path, "echo `pre-commit run -a` > /tmp/pc.log", repo)
    (repo / "a.txt").write_text("reformatted\n")
    assert _found(work, repo)


# an unquoted heredoc body expands $(...) and backticks
def test_r2_unquoted_heredoc_cmdsubst(repo, tmp_path):
    _branch(repo, "feat-r2")
    cmd = (
        "cat > notes.md <<EOF\nmade $(git checkout -qb feat-r2 && git commit -qm x)\nEOF"
    )
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_r2b_unquoted_heredoc_backtick(repo, tmp_path):
    _branch(repo, "feat-r2b")
    cmd = "cat > notes.md <<EOF\nmade `git branch feat-r2b`\nEOF"
    assert _found(_bash(tmp_path, cmd, repo), repo)


# `2>&1` ends _SAYS_ALONE's span before the pipe
def test_r3_echo_stderr_dup_pipe(repo, tmp_path):
    _branch(repo, "feat-r3")
    cmd = "echo feat-r3 2>&1 | xargs git branch"
    assert _found(_bash(tmp_path, cmd, repo), repo)


# git branch -a/-r/-v with -t and a name: does git create, and do we keep?
@pytest.mark.parametrize(
    "args",
    [
        ["-a", "-t", "feat-r4", "main"],
        ["-r", "-t", "feat-r4", "main"],
        ["-v", "-t", "feat-r4", "main"],
        ["-a", "--no-track", "feat-r4", "main"],
        ["-l", "--no-track", "feat-r4", "main"],
        ["-a", "feat-r4", "main"],
        ["-v", "feat-r4", "main"],
        ["--list", "-t", "feat-r4", "main"],
    ],
)
def test_r4_branch_listing_flag_creates(repo, tmp_path, args):
    r = _git("branch", *args, cwd=repo, check=False)
    made = _git(
        "rev-parse", "--verify", "-q", "refs/heads/feat-r4", cwd=repo, check=False
    )
    if made.returncode:
        pytest.skip(f"git made no branch: {r.stderr.strip()[:80]}")
    (repo / "x.txt").write_text("x")
    _git("checkout", "-q", "feat-r4", cwd=repo)
    _git("add", ".", cwd=repo)
    _git("commit", "-qm", "x", cwd=repo)
    _git("checkout", "-q", "main", cwd=repo)
    work = _bash(tmp_path, "git branch " + " ".join(args), repo)
    assert _found(work, repo), f"git branch {' '.join(args)} made a branch"


# a job detached with `& echo $!` (not end-of-line &) writes 2h later
def test_r5_amp_then_echo_pid(repo, tmp_path):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    work = _work(
        tmp_path,
        _tool("Bash", command="./scripts/job.sh > /tmp/job.log 2>&1 & echo $!"),
        _tool("Bash", command="git status"),
        cwd=repo,
        stamps=[start, now],
    )
    (repo / "a.txt").write_text("written two hours in\n")
    stamp = (start + timedelta(hours=2)).timestamp()
    os.utime(repo / "a.txt", (stamp, stamp))
    assert _found(work, repo)


def test_r5b_subshell_amp(repo, tmp_path):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    work = _work(
        tmp_path,
        _tool("Bash", command="(./scripts/job.sh > /tmp/job.log 2>&1 &)"),
        _tool("Bash", command="git status"),
        cwd=repo,
        stamps=[start, now],
    )
    (repo / "a.txt").write_text("written two hours in\n")
    stamp = (start + timedelta(hours=2)).timestamp()
    os.utime(repo / "a.txt", (stamp, stamp))
    assert _found(work, repo)


# stash through an env var from elsewhere, repo touched by an edit
def test_r6_stash_via_env_var(repo, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)
    now = datetime.now(timezone.utc).isoformat()
    work = _records(
        tmp_path,
        [
            {"timestamp": now, "cwd": str(elsewhere)},
            {
                "timestamp": now,
                "cwd": str(elsewhere),
                **_tool("Edit", file_path=str(repo / "b.txt")),
            },
            {
                "timestamp": now,
                "cwd": str(elsewhere),
                **_tool("Bash", command='cd "$REPO" && git stash -q'),
            },
        ],
    )
    assert any("stash" in r for r in _found(work, repo))


# `cd -` back into the worktree after a bare cd, then move its HEAD
def test_r7_cd_dash_back(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    other = tmp_path / "other"
    other.mkdir()
    now = datetime.now(timezone.utc).isoformat()
    work = _records(
        tmp_path,
        [
            {"timestamp": now, "cwd": str(repo)},
            {
                "timestamp": now,
                "cwd": str(wt),
                **_tool(
                    "Bash", command=f"cd {other}\nls\ncd -\ngit switch -q --detach HEAD"
                ),
            },
        ],
    )
    assert any("HEAD" in r for r in _found(work, repo, wt))


# quoted `<<` with escaped quotes read as a heredoc, closed by a later real one
def test_r8_escaped_quote_heredoc_swallow(repo, tmp_path):
    _branch(repo, "feat-r8")
    cmd = (
        'git commit --allow-empty -qm "say \\"hi\\" \\"; cat > n.md <<EOF"\n'
        "git checkout -b feat-r8\n"
        "cat > /tmp/r.md <<EOF\nreport\nEOF"
    )
    assert _found(_bash(tmp_path, cmd, repo), repo)


@pytest.mark.parametrize(
    ("line", "reads"),
    [
        ("git branch -v", True),
        ("git branch -vv", True),
        ("git branch --verbose", True),
        ("git branch -av", True),
        ("git branch -v --merged", True),
        ("git branch -v feat main", False),
        ("git branch -vv -t feat main", False),
        ("git branch --verbose feat", False),
    ],
)
def test_a_verbose_listing_is_a_read_only_when_no_name_follows(line, reads):
    assert bool(ownwork._READS.match(line)) is reads


@pytest.mark.parametrize(
    ("command", "detached"),
    [
        ("./job.sh > log 2>&1 & echo $!", True),
        ("( job & )", True),
        ("job &", True),
        ("a && b", False),
        ("x > log 2>&1", False),
        ("y &> log", False),
        ("a |& b", False),
    ],
)
def test_a_lone_ampersand_anywhere_detaches(command, detached):
    assert bool(ownwork._DETACHED.search(command)) is detached


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("echo hi > a.md; git status", " ; git status"),
        ("echo feat 2>&1 | xargs git branch", "echo feat 2>&1 | xargs git branch"),
        ("echo x &> do.sh", "echo x &> do.sh"),
        ("echo a && git checkout -b z", " && git checkout -b z"),
    ],
)
def test_an_echo_is_text_only_when_it_ends_at_a_separator(text, left):
    assert ownwork._SAYS_ALONE.sub(ownwork._said_or_kept, text) == left


# the fourth reading (a fresh verifier of the third's fixes)


def test_a_backslash_in_single_quotes_escapes_nothing(repo, tmp_path):
    _branch(repo, "feat-p1")
    cmd = "cat > a.md 'x\\' '<<EOF'\ngit checkout -b feat-p1\nEOF"
    assert _found(_bash(tmp_path, cmd, repo), repo)


def test_an_unresolvable_cd_keeps_the_folder_it_left(repo, tmp_path):
    wt = tmp_path / "wt"
    _git("worktree", "add", "-q", "--detach", str(wt), cwd=repo)
    (wt / "w.txt").write_text("w")
    _git("add", ".", cwd=wt)
    _git("commit", "-qm", "w", cwd=wt)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    now = datetime.now(timezone.utc).isoformat()
    work = _records(
        tmp_path,
        [
            {"timestamp": now, "cwd": str(elsewhere)},
            {
                "timestamp": now,
                "cwd": str(elsewhere),
                **_tool("Bash", command=f'cd {wt}\ncd "$SUB"\nmake build'),
            },
        ],
    )
    assert any("HEAD" in r for r in _found(work, repo, wt))


def test_a_stash_after_an_unresolvable_cd_on_an_earlier_line_counts(repo, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (repo / "a.txt").write_text("mine\n")
    _git("stash", "-q", cwd=repo)
    now = datetime.now(timezone.utc).isoformat()
    work = _records(
        tmp_path,
        [
            {"timestamp": now, "cwd": str(elsewhere)},
            {
                "timestamp": now,
                "cwd": str(elsewhere),
                **_tool("Edit", file_path=str(repo / "b.txt")),
            },
            {
                "timestamp": now,
                "cwd": str(elsewhere),
                **_tool("Bash", command='cd "$REPO"\ngit stash -q'),
            },
        ],
    )
    assert any("stash" in r for r in _found(work, repo))


def test_an_echo_span_is_linear_time():
    import time

    text = "echo " + "&>" * 40 + "|x"
    began = time.monotonic()
    ownwork._SAYS_ALONE.sub(ownwork._said_or_kept, text)
    assert time.monotonic() - began < 0.5


@pytest.mark.parametrize(
    "line",
    [
        "git branch -v --contains abc123",
        "git branch -vv --no-merged main",
        "git branch -v --merged",
    ],
)
def test_a_verbose_listing_by_commit_is_a_read(line):
    assert ownwork._READS.match(line)


# the fifth reading


def test_a_long_verbose_listing_is_linear_time():
    import time

    began = time.monotonic()
    ownwork._READS.match("git branch -v" + " --merged" * 40 + " feat x")
    assert time.monotonic() - began < 0.5


@pytest.mark.parametrize(
    "first",
    [
        "cat > a.md $'it\\'s <<EOF'",
        "cat notes.md # see <<EOF",
        "cat > a.md \\<<EOF",
    ],
)
def test_what_only_looks_like_a_heredoc_swallows_nothing(repo, tmp_path, first):
    _branch(repo, "feat-x")
    cmd = f"{first}\ngit checkout -b feat-x\nEOF"
    assert _found(_bash(tmp_path, cmd, repo), repo)


# the sixth reading


def test_an_escaped_dollar_opens_a_plain_quote(repo, tmp_path):
    _branch(repo, "feat-x")
    cmd = "cat > a.md \\$'\\'' <<EOF\n'; git checkout -b feat-x\nEOF"
    assert _found(_bash(tmp_path, cmd, repo), repo)


@pytest.mark.parametrize(
    "line", ["git branch -v --merged=main", "git branch -vv --contains=abc123"]
)
def test_a_verbose_listing_with_an_equals_value_is_a_read(line):
    assert ownwork._READS.match(line)


def test_git_options_are_linear_time():
    import time

    began = time.monotonic()
    ownwork._READS.match("git" + " -C --x" * 30 + " ;x")
    ownwork._READS.match("git" + " -C a" * 30 + " ;x")
    assert time.monotonic() - began < 0.5
