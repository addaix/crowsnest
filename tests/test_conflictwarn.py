"""The early conflict warning (#305): when, whom, and the switch. Synthetic repos only."""

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from crowsnest import conflictwarn
from crowsnest.conflictwarn import OPENED, PUSHED, handle, hook_output, owners
from crowsnest.registry import LiveSession


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _checkout(path: Path, remote: str, branch: str = "main") -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", branch, str(path)], check=True)
    _git(path, "remote", "add", "origin", remote)
    _git(
        path,
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=T",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "start",
    )
    return path


def _session(sid, cwd, label="lane"):
    return LiveSession(1, sid, label, str(cwd), "", "busy", "", 0, 0, False, "", "")


def _config(tmp_path, body):
    path = tmp_path / "config.toml"
    path.write_text(body)
    return path


@dataclass
class _Collision:
    other: str
    kind: str
    files: tuple
    meta: dict


@dataclass
class _Report:
    collisions: tuple
    meta: dict = field(default_factory=dict)

    @property
    def conflicts(self):
        return tuple(c for c in self.collisions if c.kind == "conflict")

    @property
    def overlaps(self):
        return tuple(c for c in self.collisions if c.kind == "overlap")

    def to_jdict(self):
        return {"collisions": [c.other for c in self.collisions], "meta": self.meta}


@pytest.fixture
def fake_oracle(monkeypatch):
    calls = []
    report = _Report(
        collisions=(
            _Collision(
                "pr2", "conflict", ("app.py",), {"number": 2, "head_ref": "clash"}
            ),
            _Collision("pr3", "overlap", ("app.py",), {"number": 3, "head_ref": "near"}),
        ),
        meta={"number": 1, "title": "the opened one", "head_ref": "opened"},
    )

    def oracle(repo_spec, number, *, repo, head=""):
        calls.append((repo_spec, number, repo))
        oracle.heads.append(head)
        return report

    monkeypatch.setattr(
        conflictwarn,
        "_describe",
        lambda r: "CONFLICT with #2 on app.py.\nShares files with #3",
    )
    oracle.calls = calls
    oracle.heads = []
    oracle.report = report
    return oracle


def _opened_payload(
    cwd, url="https://github.com/o/r/pull/1", command="gh pr create --fill"
):
    return {
        "session_id": "opener-id",
        "cwd": str(cwd),
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": {"stdout": f"Creating pull request\n{url}\n", "stderr": ""},
    }


def test_off_by_default_nothing_runs(tmp_path, fake_oracle):
    result = handle(
        OPENED,
        _opened_payload(tmp_path),
        config=_config(tmp_path, ""),
        oracle=fake_oracle,
    )
    assert result["skipped"].startswith("off")
    assert fake_oracle.calls == []


def test_a_repository_not_enrolled_is_never_checked(tmp_path, fake_oracle):
    config = _config(tmp_path, '[conflict_warn]\nrepos = ["o/other"]\n')
    result = handle(OPENED, _opened_payload(tmp_path), config=config, oracle=fake_oracle)
    assert result == {"skipped": "o/r is not enrolled"}
    assert fake_oracle.calls == []


def test_an_opened_pr_tells_the_opener_and_the_live_owner_of_the_other(
    tmp_path, fake_oracle
):
    clone = _checkout(tmp_path / "app", "git@github.com:o/r.git")
    lane = _checkout(tmp_path / "lane", "https://github.com/o/r.git", branch="clash")
    elsewhere = _checkout(tmp_path / "x", "https://github.com/o/x.git", branch="clash")
    told = []
    sessions = [
        _session("opener-id", clone, "opener"),
        _session("lane-id", lane, "clash-lane"),
        _session("x-id", elsewhere, "same-branch-other-repo"),
    ]
    result = handle(
        OPENED,
        _opened_payload(tmp_path / "home", command=f"cd {clone} && gh pr create --fill"),
        config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/*"]\n'),
        oracle=fake_oracle,
        sessions=sessions,
        tell=lambda s, text, **kw: told.append((s.label, text, kw)),
        accepts=lambda s: True,
        told_path=tmp_path / "told.json",
    )
    assert fake_oracle.calls == [("o/r", 1, str(clone))]
    assert [t[0] for t in told] == ["clash-lane"], (
        "only the session on the other PR's branch"
    )
    assert "conflicts textually with your #2 on app.py" in told[0][1]
    assert told[0][2]["sender"] == conflictwarn.SENDER and told[0][2]["busy_ok"]
    context = hook_output(result)["hookSpecificOutput"]
    assert context["hookEventName"] == "PostToolUse"
    assert "CONFLICT with #2" in context["additionalContext"]
    assert "clash-lane" in context["additionalContext"]


def test_a_push_looks_its_pr_up_by_branch(tmp_path, fake_oracle):
    clone = _checkout(tmp_path / "app", "https://github.com/o/r", branch="opened")
    asked = []

    def find_pr(spec, branch):
        asked.append((spec, branch))
        return 1

    payload = {
        "session_id": "s",
        "cwd": str(clone),
        "tool_input": {"command": "git push -u origin opened"},
    }
    result = handle(
        PUSHED,
        payload,
        config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\n'),
        find_pr=find_pr,
        oracle=fake_oracle,
        sessions=[],
        tell=lambda *a, **k: None,
    )
    assert asked == [("o/r", "opened")]
    assert result["pr"] == 1 and "context" in result
    assert fake_oracle.heads == [_git(clone, "rev-parse", "HEAD")], "the pushed commit"


def test_on_push_false_leaves_pushes_alone(tmp_path, fake_oracle):
    config = _config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\non_push = false\n')
    result = handle(
        PUSHED,
        {"cwd": str(tmp_path), "tool_input": {"command": "git push"}},
        config=config,
        oracle=fake_oracle,
    )
    assert "on_push" in result["skipped"]


def test_a_failing_oracle_never_breaks_the_turn(tmp_path):
    clone = _checkout(tmp_path / "app", "https://github.com/o/r")

    def broken(*a, **k):
        raise RuntimeError("gh is down")

    result = handle(
        OPENED,
        _opened_payload(clone),
        config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\n'),
        oracle=broken,
    )
    assert result["skipped"].startswith("failed") and hook_output(result) is None


def test_owners_reads_each_directory_once():
    reads = []

    def branch_of(cwd):
        reads.append(cwd)
        return "clash"

    sessions = [
        _session("a", "/w/lane"),
        _session("b", "/w/lane"),
        _session("me", "/w/me"),
    ]
    found = owners(
        "o/r",
        {"clash": "pr2"},
        sessions,
        exclude="me",
        branch_of=branch_of,
        repo_of=lambda c: "o/r",
    )
    assert [s.session_id for s in found["pr2"]] == ["a", "b"]
    assert reads == ["/w/lane"]


def test_with_the_real_oracle(tmp_path, monkeypatch):
    """The shapes crowsnest reads are mergeset's own (skips where mergeset predates them)."""
    collide = pytest.importorskip("mergeset.collide")
    monkeypatch.setattr(conflictwarn, "_describe", collide.describe)
    repo = _checkout(tmp_path / "app", "https://github.com/o/r")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "T")
    (repo / "app.py").write_text("one\ntwo\nthree\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    for name, text in (
        ("opened", "one\nOPENED\nthree\n"),
        ("clash", "one\nCLASH\nthree\n"),
    ):
        _git(repo, "checkout", "-q", "-b", name, "main")
        (repo / "app.py").write_text(text)
        _git(repo, "commit", "-qam", name)
    _git(repo, "checkout", "-q", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", "main")
    prs = [
        {
            "number": n,
            "title": b,
            "headRefName": b,
            "headRefOid": _git(repo, "rev-parse", b),
            "baseRefName": "main",
        }
        for n, b in ((1, "opened"), (2, "clash"))
    ]

    def oracle(spec, number, *, repo):
        return collide.pr_collisions(
            spec, number, repo=repo, fetch=False, pull_requests=prs
        )

    result = handle(
        OPENED,
        _opened_payload(repo),
        config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\n'),
        oracle=oracle,
        sessions=[],
    )
    assert "CONFLICT with #2 (clash) on app.py." in result["context"]
    assert json.loads(json.dumps(result["report"]))["collisions"][0]["kind"] == "conflict"


def _told_twice(tmp_path, fake_oracle, *, sessions, accepts=lambda s: True):
    clone = _checkout(tmp_path / "app", "https://github.com/o/r")
    told = []
    for _ in range(2):
        handle(
            OPENED,
            _opened_payload(clone),
            config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\n'),
            oracle=fake_oracle,
            sessions=sessions(clone),
            tell=lambda s, text, **kw: told.append(s.label),
            accepts=accepts,
            told_path=tmp_path / "told.json",
        )
    return told


def test_the_same_collision_is_told_once_not_on_every_push(tmp_path, fake_oracle):
    lane = _checkout(tmp_path / "lane", "https://github.com/o/r", branch="clash")
    told = _told_twice(
        tmp_path, fake_oracle, sessions=lambda clone: [_session("l", lane, "clash-lane")]
    )
    assert told == ["clash-lane"]


def test_a_session_that_takes_no_messages_is_not_told(tmp_path, fake_oracle):
    lane = _checkout(tmp_path / "lane", "https://github.com/o/r", branch="clash")
    told = _told_twice(
        tmp_path,
        fake_oracle,
        sessions=lambda clone: [_session("l", lane, "clash-lane")],
        accepts=lambda s: False,
    )
    assert told == []


def test_a_fork_pr_is_never_matched_to_a_session_by_its_branch_name(
    tmp_path, fake_oracle
):
    """A fork's head is often `main`: every session on main would read as its owner."""
    fake_oracle.report.collisions[0].meta.update(head_ref="main", cross_repository=True)
    fake_oracle.report.collisions[1].meta.update(head_ref="main")
    fake_oracle.report.meta["base_ref"] = "main"
    on_main = _checkout(tmp_path / "lookout", "https://github.com/o/r", branch="main")
    told = _told_twice(
        tmp_path, fake_oracle, sessions=lambda clone: [_session("m", on_main, "lookout")]
    )
    assert told == []


@pytest.mark.parametrize(
    "kind, command",
    [
        (OPENED, "gh pr view 1"),
        (PUSHED, "git push -u origin x && gh pr create --fill"),
        (PUSHED, "git push origin --delete old"),
        (PUSHED, "git log --oneline"),
    ],
)
def test_only_the_trigger_commands_run_the_check(tmp_path, fake_oracle, kind, command):
    clone = _checkout(tmp_path / "app", "https://github.com/o/r")
    result = handle(
        kind,
        _opened_payload(clone, command=command),
        config=_config(tmp_path, '[conflict_warn]\nrepos = ["o/r"]\n'),
        oracle=fake_oracle,
        find_pr=lambda spec, branch: 1,
    )
    assert "skipped" in result and fake_oracle.calls == []
