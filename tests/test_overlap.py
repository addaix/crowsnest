"""The overlap check at dispatch (#306): inputs, the advice, the switch. Synthetic only."""

import subprocess
from dataclasses import dataclass, field

from crowsnest import overlap, tools
from crowsnest.overlap import check, line, session_changed_files
from crowsnest.registry import LiveSession

REPO = "acme/widget"
TRACKED = ["pkg/core.py", "pkg/api.py", "pkg/cli.py", "docs/guide.md", "README.md"]


@dataclass
class _Change:
    id: str
    meta: dict = field(default_factory=dict)


@dataclass
class _Collision:
    other: str
    shared: tuple


def _pr(number, branch, files=(), **meta):
    change = _Change(
        f"pr{number}",
        {
            "number": number,
            "head_ref": branch,
            "base_ref": "main",
            "url": f"u/{number}",
            **meta,
        },
    )
    return change, tuple(files)


def _session(name, cwd="/w/lane", sid=None):
    return LiveSession(
        1, sid or f"{name}-id", name, cwd, "", "busy", "", 0, 0, False, "", ""
    )


def _run(
    prs=(),
    sessions=(),
    *,
    ledgers=None,
    checkouts=None,
    branches=None,
    repos=None,
    **kwargs,
):
    """``check`` over a synthetic repository, every seam stubbed."""
    changes = [c for c, _ in prs]
    files_by_id = {c.id: f for c, f in prs}
    ledgers = ledgers or {}
    checkouts = checkouts or {}
    branches = branches or {}
    repos = repos or {}

    def overlaps_of(root, wanted, others):
        return [
            _Collision(c.id, tuple(p for p in files_by_id[c.id] if p in wanted))
            for c in others
            if set(files_by_id[c.id]) & set(wanted)
        ]

    seams = {
        "changes_of": lambda spec, root, fetch: changes,
        "overlaps_of": overlaps_of,
    }
    seams.update(kwargs)
    return check(
        "/w/main",
        sessions=list(sessions),
        root_of=lambda d: "/w/main",
        repo_of=lambda d: repos.get(d, REPO),
        branch_of=lambda d: branches.get(d, "main"),
        tracked_of=lambda root: TRACKED,
        session_files=lambda cwd: checkouts.get(cwd, []),
        ledger_of=lambda name: ledgers.get(name, ""),
        **seams,
    )


def test_a_brief_that_names_no_file_costs_nothing():
    def boom(*a, **k):
        raise AssertionError("read the forge for a brief that names no file")

    out = _run(prompt="tidy things up", changes_of=boom)
    assert out["advice"] == "" and out["skipped"] == "the brief names no file"


def test_nothing_in_flight_overlaps():
    out = _run([_pr(3, "other", ["docs/guide.md"])], prompt="fix pkg/core.py")
    assert out["files"] == ["pkg/core.py"]
    assert out["advice"] == "" and out["items"] == []


def test_one_open_change_sharing_a_file_is_stacked_on():
    out = _run(
        [_pr(3, "feat-x", ["pkg/core.py", "pkg/api.py"])],
        prompt="Edit `core.py` (the only one) and add a test.",
    )
    assert out["advice"] == "stack on feat-x"
    (item,) = out["items"]
    assert item["shared"] == ["pkg/core.py"] and item["number"] == 3


def test_a_change_the_brief_links_to_is_a_dependency_whatever_its_files():
    out = _run(
        [_pr(3, "feat-x", ["docs/guide.md"])],
        prompt=f"after https://github.com/{REPO}/pull/3 lands, do the next step",
    )
    assert out["advice"] == "stack on feat-x"
    assert out["items"][0]["why"] == overlap.NAMED


def test_a_live_session_with_no_change_open_is_waited_for():
    out = _run(
        sessions=[_session("parser", "/w/lane")],
        checkouts={"/w/lane": ["pkg/api.py"]},
        branches={"/w/lane": "parser-lane"},
        files=["pkg/api.py"],
    )
    assert out["advice"] == "wait for parser"
    assert out["items"][0]["branch"] == "parser-lane"


def test_a_session_on_the_change_branch_owns_it_and_is_not_a_second_item():
    out = _run(
        [_pr(3, "feat-x", ["pkg/core.py"])],
        sessions=[_session("lane-a", "/w/a")],
        checkouts={"/w/a": ["pkg/core.py"]},
        branches={"/w/a": "feat-x"},
        files=["pkg/core.py"],
    )
    assert out["advice"] == "stack on feat-x"
    assert out["items"][0]["sessions"] == ["lane-a"]
    assert "worked by lane-a" in line(out)


def test_several_are_batched():
    out = _run(
        [_pr(3, "feat-x", ["pkg/core.py"])],
        sessions=[_session("docs", "/w/d")],
        ledgers={"docs": "- pkg/c*.py"},
        files=["pkg/core.py", "pkg/cli.py"],
    )
    assert out["advice"] == "batch with feat-x, docs"
    assert out["items"][1]["shared"] == ["pkg/core.py", "pkg/cli.py"]


def test_a_ledger_elsewhere_counts_only_its_rows_for_this_repository():
    elsewhere = _session("far", "/x/other")
    kw = {
        "sessions": [elsewhere],
        "repos": {"/x/other": "acme/other"},
        "files": ["pkg/core.py"],
    }
    assert _run(ledgers={"far": "- pkg/core.py"}, **kw)["advice"] == ""
    assert _run(ledgers={"far": "- widget:pkg/core.py"}, **kw)["advice"] == "wait for far"


def test_the_session_being_started_is_not_compared_with_itself():
    out = _run(
        sessions=[_session("new-one")],
        ledgers={"new-one": "- pkg/core.py"},
        files=["pkg/core.py"],
        name="new-one",
    )
    assert out["advice"] == ""


def test_globs_in_touches_expand_against_tracked_files():
    out = _run([_pr(4, "api", ["pkg/api.py"])], files=["pkg/*.py"])
    assert out["files"] == ["pkg/core.py", "pkg/api.py", "pkg/cli.py"]
    assert out["advice"] == "stack on api"


def test_a_forge_that_cannot_be_read_is_a_note_not_a_failure():
    def offline(*a, **k):
        raise OSError("gh: offline")

    out = _run(
        sessions=[_session("lane")],
        ledgers={"lane": "- pkg/core.py"},
        files=["pkg/core.py"],
        changes_of=offline,
    )
    assert out["advice"] == "wait for lane"
    assert out["notes"] == ["open changes not read: gh: offline"]


def test_check_never_raises():
    out = check("/w", root_of=lambda d: 1 / 0)
    assert out["advice"] == "" and out["skipped"].startswith("check failed")


def test_not_a_checkout_is_skipped(tmp_path):
    assert check(str(tmp_path))["skipped"] == "not a git checkout"


def test_the_switch_silences_spawn_but_not_the_explicit_command(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[dispatch_overlap]\nenabled = false\n")
    off = tools.dispatch_overlap("/w", files=["a.py"], config=config)
    assert off["skipped"].startswith("off")
    forced = tools.dispatch_overlap(
        str(tmp_path), files=["a.py"], config=config, force=True
    )
    assert forced["skipped"] == "not a git checkout"


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout


def test_a_checkout_changes_its_branch_and_its_uncommitted_paths(tmp_path):
    origin = tmp_path / "origin"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    (origin / "a.py").write_text("a\n")
    (origin / "b.py").write_text("b\n")
    who = ["-c", "user.email=t@example.com", "-c", "user.name=T"]
    _git(origin, "add", ".")
    _git(origin, *who, "commit", "-q", "-m", "start")
    lane = tmp_path / "lane"
    subprocess.run(["git", "clone", "-q", str(origin), str(lane)], check=True)
    _git(lane, "checkout", "-q", "-b", "lane")
    (lane / "a.py").write_text("changed\n")
    _git(lane, *who, "commit", "-qam", "lane work")
    (lane / "b.py").write_text("dirty\n")
    (lane / "new.py").write_text("new\n")
    assert sorted(session_changed_files(str(lane))) == ["a.py", "b.py", "new.py"]


def test_the_spawn_line_carries_the_advice(monkeypatch):
    from crowsnest import __main__ as cli

    monkeypatch.setattr(
        cli.tools,
        "dispatch_overlap",
        lambda *a, **k: {
            "advice": "wait for parser",
            "items": [{"kind": "session", "label": "parser", "shared": ["pkg/api.py"]}],
        },
    )
    monkeypatch.setattr(
        cli,
        "_spawn",
        lambda name, **k: {
            "name": name,
            "pid": 7,
            "session_id": "abcdef0123",
            "how": "tmux",
            "model": "sonnet",
            "home": "",
        },
    )
    out = cli.spawn("w", cwd="/w", prompt="edit pkg/api.py", model="sonnet")
    row, advice = out.splitlines()
    assert (
        row.startswith("w") and advice == "overlap: wait for parser  (parser: pkg/api.py)"
    )
