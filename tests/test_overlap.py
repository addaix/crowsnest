"""The overlap check at dispatch (#306): inputs, the advice, the switch. Synthetic only."""

import subprocess
import time
from dataclasses import dataclass, field
from functools import partial

import pytest

from crowsnest import overlap, tools
from crowsnest.overlap import (
    check,
    from_checkouts,
    from_ledgers,
    from_open_changes,
    line,
    session_changed_files,
)
from crowsnest.registry import LiveSession

REPO = "acme/widget"
TRACKED = [
    "pkg/core.py",
    "pkg/api.py",
    "pkg/cli.py",
    "docs/guide.md",
    "README.md",
    ".claude/CLAUDE.md",
]
NOBODY = {"name": "", "session_id": "", "pid": 0}


@dataclass
class _Change:
    id: str
    meta: dict = field(default_factory=dict)


@dataclass
class _Collision:
    other: str
    shared: tuple


def _pr(number, branch, files=(), **meta):
    meta = {
        "number": number,
        "head_ref": branch,
        "base_ref": "main",
        "url": f"u/{number}",
        **meta,
    }
    return _Change(f"pr{number}", meta), tuple(files)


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
    changes_of=None,
    caller=NOBODY,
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

    sources = (
        partial(
            from_open_changes,
            changes_of=changes_of or (lambda spec, root, fetch: changes),
            overlaps_of=overlaps_of,
        ),
        partial(from_checkouts, session_files=lambda cwd: checkouts.get(cwd, [])),
        partial(from_ledgers, ledger_of=lambda name: ledgers.get(name, "")),
    )
    kwargs.setdefault("sources", sources)
    return check(
        "/w/main",
        sessions=list(sessions),
        caller=caller,
        root_of=lambda d: "/w/main",
        repo_of=lambda d: repos.get(d, REPO),
        branch_of=lambda d: branches.get(d, "main"),
        tracked_of=lambda root: TRACKED,
        **kwargs,
    )


def test_a_brief_that_names_no_file_costs_nothing():
    def boom(*a, **k):
        raise AssertionError("read the forge for a brief that names no file")

    out = _run(prompt="tidy things up", changes_of=boom)
    assert out["advice"] == "" and out["skipped"] == "the brief names no file"


def test_routing_documents_a_brief_names_are_read_not_touched():
    out = _run(
        [_pr(3, "seams", [".claude/CLAUDE.md", "README.md"])],
        prompt="Read .claude/CLAUDE.md and README.md first, then fix pkg/core.py",
    )
    assert out["files"] == ["pkg/core.py"] and out["advice"] == ""
    declared = _run([_pr(3, "seams", ["README.md"])], files=["README.md"])
    assert declared["advice"] == "stack on seams"


def test_a_pp_path_and_a_blob_url_name_tracked_files():
    out = _run(
        prompt="Edit $PP/t/widget/pkg/core.py and "
        "https://github.com/acme/widget/blob/main/pkg/api.py#L3; not /else/pkg/cli.py"
    )
    assert out["files"] == ["pkg/core.py", "pkg/api.py"]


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


def test_a_fork_change_is_waited_for_not_stacked_on():
    out = _run(
        [_pr(4, "main", ["pkg/core.py"], cross_repository=True)], files=["pkg/core.py"]
    )
    assert out["advice"] == "wait for #4"
    assert line(out).startswith("overlap: wait for #4  (#4: ")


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


def test_a_shared_checkout_is_one_item_not_one_per_session():
    out = _run(
        sessions=[_session("a", "/w/main"), _session("b", "/w/main")],
        checkouts={"/w/main": ["pkg/core.py"]},
        files=["pkg/core.py"],
    )
    assert out["advice"] == "wait for the checkout main (a, b)"


def test_the_session_asking_is_not_compared():
    me = _session("lookout", "/w/main", sid="me-id")
    kw = {
        "sessions": [me],
        "checkouts": {"/w/main": ["pkg/core.py"]},
        "files": ["pkg/core.py"],
    }
    assert _run(**kw, caller={"session_id": "me-id", "name": "lookout"})["advice"] == ""
    assert _run(**kw)["advice"] == "wait for lookout"


def test_a_session_on_the_change_branch_owns_it_and_is_not_a_second_item():
    out = _run(
        [_pr(3, "feat-x", ["pkg/core.py"])],
        sessions=[_session("lane-a", "/w/a")],
        checkouts={"/w/a": ["pkg/core.py"]},
        ledgers={"lane-a": "- pkg/core.py"},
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


@pytest.mark.parametrize(
    "row",
    [
        "pkg/core.py:120",
        "./pkg/core.py",
        "widget:pkg/core.py",
        "acme/widget:pkg/core.py",
        "$PP/t/widget/pkg/core.py",
    ],
)
def test_ledger_rows_in_every_form_the_contract_allows(row):
    out = _run(
        sessions=[_session("lane")], ledgers={"lane": f"- {row}"}, files=["pkg/core.py"]
    )
    assert out["advice"] == "wait for lane"


def test_a_ledger_glob_stays_inside_its_folder():
    out = _run(
        sessions=[_session("lane")],
        ledgers={"lane": "- pkg/*.py"},
        files=["pkg/x/deep.py"],
    )
    assert out["advice"] == ""


def test_a_ledger_elsewhere_counts_only_its_rows_for_this_repository():
    elsewhere = _session("far", "/x/other")
    kw = {
        "sessions": [elsewhere],
        "repos": {"/x/other": "acme/other"},
        "files": ["pkg/core.py"],
    }
    assert _run(ledgers={"far": "- pkg/core.py"}, **kw)["advice"] == ""
    assert _run(ledgers={"far": "- other:pkg/core.py"}, **kw)["advice"] == ""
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


def test_a_new_source_is_one_more_reader():
    def queued(ctx):
        return [{"kind": "change", "label": "queued-x", "shared": list(ctx.wanted)}]

    out = _run(files=["pkg/core.py"], sources=(queued,))
    assert out["advice"] == "stack on queued-x"


def test_check_never_raises():
    out = check("/w", root_of=lambda d: 1 / 0)
    assert out["advice"] == "" and out["skipped"].startswith("check failed")


def test_check_gives_up_at_its_budget():
    def slow(ctx):
        time.sleep(5)
        return [{"kind": "change", "label": "late", "shared": []}]

    started = time.monotonic()
    out = _run(files=["pkg/core.py"], sources=(slow,), budget=0.2)
    assert time.monotonic() - started < 2
    assert out["skipped"] == "out of time (0s)" and out["advice"] == ""


def test_not_a_checkout_is_skipped(tmp_path):
    assert check(str(tmp_path), caller=NOBODY)["skipped"] == "not a git checkout"


def test_the_switch_silences_spawn_but_not_the_explicit_command(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[dispatch_overlap]\nenabled = false\n")
    off = tools.dispatch_overlap("/w", files=["a.py"], config=config)
    assert off["skipped"].startswith("off")
    forced = tools.dispatch_overlap(
        str(tmp_path), files=["a.py"], config=config, force=True, caller=NOBODY
    )
    assert forced["skipped"] == "not a git checkout"


def test_a_config_it_cannot_read_never_stops_a_spawn(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[dispatch_overlap]\nenable = false\n")
    out = tools.dispatch_overlap("/w", files=["a.py"], config=config)
    assert out["advice"] == "" and out["skipped"].startswith("config not read")


def _git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


WHO = ("-c", "user.email=t@example.com", "-c", "user.name=T")


def _origin(tmp_path):
    origin = tmp_path / "origin"
    subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True)
    (origin / "a.py").write_text("a\n")
    (origin / "b.py").write_text("b\n")
    _git(origin, "add", ".")
    _git(origin, *WHO, "commit", "-q", "-m", "start")
    return origin


def test_a_checkout_changes_its_branch_and_its_uncommitted_paths(tmp_path):
    lane = tmp_path / "lane"
    subprocess.run(["git", "clone", "-q", str(_origin(tmp_path)), str(lane)], check=True)
    _git(lane, "checkout", "-q", "-b", "lane")
    (lane / "a.py").write_text("changed\n")
    _git(lane, *WHO, "commit", "-qam", "lane work")
    (lane / "b.py").write_text("dirty\n")
    (lane / "new").mkdir()
    (lane / "new" / "n.py").write_text("new\n")
    assert sorted(session_changed_files(str(lane))) == ["a.py", "b.py", "new/n.py"]


def test_against_mergesets_own_changes_and_oracle(tmp_path):
    """The default ``overlaps_of`` and mergeset's real ``Change``/``Collision`` shape."""
    collide = pytest.importorskip("mergeset.collide")  # the `integrate` extra
    open_changes = collide.open_changes

    origin = _origin(tmp_path)
    _git(origin, "checkout", "-q", "-b", "feat")
    (origin / "a.py").write_text("feat\n")
    _git(origin, *WHO, "commit", "-qam", "feat")
    head = _git(origin, "rev-parse", "HEAD")
    _git(origin, "checkout", "-q", "main")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    prs = [
        {
            "number": 5,
            "headRefName": "feat",
            "baseRefName": "main",
            "headRefOid": head,
            "isCrossRepository": False,
            "url": "u/5",
        }
    ]

    def changes_of(spec, root, fetch):
        return open_changes(spec, repo=root, fetch=False, pull_requests=prs)

    sources = (partial(from_open_changes, changes_of=changes_of),)
    out = check(
        str(clone),
        files=["a.py"],
        sources=sources,
        sessions=[],
        caller=NOBODY,
        repo_of=lambda d: REPO,
    )
    assert out["advice"] == "stack on feat", out
    assert out["items"][0]["shared"] == ["a.py"] and out["items"][0]["number"] == 5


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
    assert row.startswith("w")
    assert advice == "overlap: wait for parser  (parser: pkg/api.py)"


def test_a_refused_spawn_pays_nothing_for_the_check(monkeypatch):
    from crowsnest import __main__ as cli

    def refused(name, **k):
        raise ValueError("machine full")

    def boom(*a, **k):
        raise AssertionError("checked the overlap of a spawn that was refused")

    monkeypatch.setattr(cli, "_spawn", refused)
    monkeypatch.setattr(cli.tools, "dispatch_overlap", boom)
    with pytest.raises(ValueError, match="machine full"):
        cli.spawn("w", cwd="/w", prompt="edit pkg/api.py", model="sonnet")
