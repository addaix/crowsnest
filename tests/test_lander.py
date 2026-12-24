"""The standing lander (#304), against real git repositories and a forge that squash-merges
into a bare ``origin`` the way the forge does: what ends up on the default branch must be
the tree that was validated, one commit per change, and every change gets its reply."""

from __future__ import annotations

import functools
import json
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("mergeset")

from mergeset import callable_validation

from crowsnest import lander, queues
from crowsnest.config import LanderSettings
from crowsnest.queues import read_all


def sh(cwd, *args) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _mergeset_data(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGESET_DATA_DIR", str(tmp_path / "mergeset"))
    monkeypatch.setattr(lander, "CLAIM_SETTLE_S", 0)


@dataclass
class World:
    origin: Path
    checkout: Path
    work: Path

    def branch(self, name: str, files: dict, *, base: str = "main") -> str:
        """Push a branch with ``files`` written on ``base``; its head sha."""
        sh(self.work, "fetch", "-q", "origin")
        sh(self.work, "checkout", "-q", "-B", name, f"origin/{base}")
        for path, text in files.items():
            (self.work / path).write_text(text)
        sh(self.work, "add", "-A")
        sh(self.work, "commit", "-q", "-m", f"{name}")
        sh(self.work, "push", "-q", "-f", "origin", name)
        return sh(self.work, "rev-parse", "HEAD")

    def main(self) -> str:
        return sh(self.origin, "rev-parse", "main")

    def file_on_main(self, path: str) -> str:
        return sh(self.origin, "show", f"main:{path}")


@pytest.fixture
def world(tmp_path) -> World:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True)
    for k, v in {"user.email": "t@example.com", "user.name": "t"}.items():
        sh(work, "config", k, v)
    sh(work, "checkout", "-q", "-b", "main")
    for name in ("a.txt", "b.txt", "c.txt", "shared.txt"):
        (work / name).write_text(f"{name}\n")
    sh(work, "add", "-A")
    sh(work, "commit", "-q", "-m", "base")
    sh(work, "push", "-q", "origin", "main")
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    for k, v in {"user.email": "t@example.com", "user.name": "t"}.items():
        sh(checkout, "config", k, v)
    return World(origin, checkout, work)


class FakeForge:
    """A forge over the bare ``origin``: squash merges compute the merge tree and commit
    it on main, as the real one does."""

    def __init__(self, world: World, *, on: bool = True):
        self.world = world
        self.vars = {
            lander.SWITCH_VARIABLE: lander.ON if on else lander.OFF,
            lander.HEARTBEAT_VARIABLE: "2999-01-01T00:00:00+00:00",
            lander.HOST_VARIABLE: "thisbox 2999-01-01T00:00:00+00:00",
        }
        self.prs: dict[int, dict] = {}
        self.labels: dict[int, set] = {}
        self.comments_: dict[int, list] = {}
        self.deleted: list[str] = []
        self.retargeted: list[tuple] = []
        self.squashed: list[int] = []
        self.closed: list[int] = []
        self.before_squash = None
        self.refuse: dict[int, str] = {}

    def add_pr(
        self,
        number,
        branch,
        head,
        *,
        base="main",
        title=None,
        draft=False,
        body="",
        handed=None,
        label=True,
    ):
        self.prs[number] = {
            "number": number,
            "title": title or f"change {number}",
            "state": "OPEN",
            "isDraft": draft,
            "headRefName": branch,
            "headRefOid": head,
            "baseRefName": base,
            "body": body,
            "isCrossRepository": False,
            "url": f"https://example.com/pull/{number}",
        }
        self.labels[number] = {"lander"} if label else set()
        self.comments_[number] = []
        if handed:
            self.comments_[number].append(
                f"{lander.HANDOFF_MARK} session=s{number} name=lane-{number} host=elsewhere at={handed} -->"
            )

    # the forge's protocol
    def variable(self, name):
        return self.vars.get(name, "")

    def set_variable(self, name, value):
        self.vars[name] = value

    def default_branch(self):
        return "main"

    def queued(self, label):
        return [
            dict(p)
            for n, p in sorted(self.prs.items())
            if p["state"] == "OPEN" and label in self.labels[n]
        ]

    def pr(self, number):
        return {**self.prs[number], "labels": [{"name": x} for x in self.labels[number]]}

    def comments(self, number):
        return list(self.comments_[number])

    def add_label(self, number, label):
        self.labels[number].add(label)

    def remove_label(self, number, label):
        self.labels[number].discard(label)

    def comment(self, number, body):
        self.comments_[number].append(body)

    def retarget(self, number, base):
        self.retargeted.append((number, base))
        self.prs[number]["baseRefName"] = base

    def children(self, branch):
        return [
            n
            for n, p in self.prs.items()
            if p["state"] == "OPEN" and p["baseRefName"] == branch
        ]

    def close(self, number):
        self.closed.append(number)
        self.prs[number]["state"] = "CLOSED"

    def squash(self, number, *, head_sha, subject, body=""):
        if self.before_squash:
            self.before_squash(number)
        if number in self.refuse:
            raise lander.LanderError(self.refuse[number])
        pr = self.prs[number]
        assert pr["headRefOid"] == head_sha
        main = self.world.main()
        tree = sh(
            self.world.origin, "merge-tree", "--write-tree", main, head_sha
        ).splitlines()[0]
        commit = sh(self.world.origin, "commit-tree", tree, "-p", main, "-m", subject)
        sh(self.world.origin, "update-ref", "refs/heads/main", commit, main)
        pr["state"] = "MERGED"
        self.squashed.append(number)

    def delete_branch(self, branch):
        self.deleted.append(branch)

    # what a test reads
    def said(self, number) -> str:
        return "\n".join(self.comments_[number])


class Ready:
    """A depends report with nothing declared."""

    ready = True
    errors = ()
    blocked = ()
    waiting = ()


def no_depends(repo, number, body):
    return Ready()


def told_list():
    told = []

    def tell(handoff, text, **kw):
        told.append((handoff.get("session"), text))
        return "told"

    return told, tell


def files_ok(*, forbidden=("bad",)):
    """A validator: a tree fails when any file holds a forbidden word."""

    def check(worktree):
        for path in Path(worktree).glob("*.txt"):
            if any(word in path.read_text() for word in forbidden):
                return False
        return True

    check.fingerprint = "files_ok:" + ",".join(forbidden)
    return callable_validation(check)


def settings(world, **kw) -> LanderSettings:
    return LanderSettings(
        checkout=str(world.checkout), validate="unused", min_batch=1, **kw
    )


def run_tick(
    world, forge, tmp_path, *, validate=None, depends=no_depends, tell=None, **kw
):
    told, default_tell = told_list()
    kw.setdefault("host", "thisbox")
    out = lander.tick(
        "o/app",
        settings=kw.pop("settings", None) or settings(world),
        forge=forge,
        validate=validate or files_ok(),
        depends=depends,
        tell=tell or default_tell,
        state_dir=tmp_path / "lander",
        queues_dir=tmp_path / "queues",
        **kw,
    )
    return out, told


# --------------------------------------------------------------------------- hand-off


def test_hand_off_refuses_when_the_repository_is_not_enrolled(world):
    forge = FakeForge(world, on=False)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    out = lander.hand_off(
        1, "o/app", forge=forge, session={"session_id": "s", "name": "n"}
    )
    assert not out["queued"] and "land it yourself" in out["why"]
    assert forge.labels[1] == set() and forge.comments_[1] == []


def test_hand_off_labels_and_leaves_a_marker_the_tick_reads_back(world):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    out = lander.hand_off(
        1,
        "o/app",
        forge=forge,
        session={"session_id": "abc", "name": "lane 2"},
        host="mac",
    )
    assert out["queued"] and "do not merge it yourself" in out["why"]
    assert forge.labels[1] == {"lander"}
    marker = lander.parse_handoff(forge.comments(1))
    assert (
        marker["session"] == "abc"
        and marker["name"] == "lane_2"
        and marker["host"] == "mac"
    )


def test_hand_off_refuses_a_draft(world):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), draft=True, label=False)
    out = lander.hand_off(1, "o/app", forge=forge, session={})
    assert not out["queued"] and "draft" in out["why"]


def test_hand_off_refuses_a_depends_on_line_the_tick_could_not_read(world):
    """#675: refused at hand-off, with the tick's own words, not hours later."""
    pytest.importorskip("mergeset")
    forge = FakeForge(world)
    body = "Stacked.\n\nDepends-On: #12 (stacked: the other branch is merged in)\n"
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), body=body, label=False)
    out = lander.hand_off(1, "o/app", forge=forge, session={})
    assert not out["queued"] and "cannot read" in out["why"] and "(stacked" in out["why"]
    assert forge.labels[1] == set() and forge.comments_[1] == []
    forge.prs[1]["body"] = "Stacked.\n\nDepends-On: #12\n"
    assert lander.hand_off(1, "o/app", forge=forge, session={})["queued"]
    # handed off, then the line went bad: handing off again takes it out of the queue
    forge.prs[1]["body"] = body
    out = lander.hand_off(1, "o/app", forge=forge, session={}, tell=told_list()[1])
    assert not out["queued"] and "-R o/app" in out["why"]
    assert forge.labels[1] == set()


def test_a_queued_pr_whose_line_went_bad_is_sent_back_with_a_reply(world):
    """#683: a comment on it, and its session told."""
    pytest.importorskip("mergeset")
    forge = FakeForge(world)
    body = "Depends-On: #12 (stacked: the other branch is merged in)\n"
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head, body=body, handed="2026-12-03T10:01:00+00:00")
    heard, tell = told_list()
    out = lander.hand_off(1, "o/app", forge=forge, session={}, tell=tell)
    assert not out["queued"] and forge.labels[1] == set()
    assert "Sent back" in forge.said(1) and "(stacked" in forge.said(1)
    assert [who for who, _ in heard] == ["s1"]


@pytest.mark.parametrize("marker", ["s1", "-", "gone", ""])
def test_the_session_handing_off_again_is_not_told_what_it_reads(
    world, monkeypatch, marker
):
    """By the marker, or as the one that has the branch checked out."""
    pytest.importorskip("mergeset")
    from types import SimpleNamespace

    from crowsnest import conflictwarn, guard, switchboard

    asking = SimpleNamespace(session_id="s1", cwd=str(world.checkout))
    other = SimpleNamespace(session_id="s2", cwd=str(world.checkout))
    told = []
    monkeypatch.setattr(guard, "_local_sessions", lambda **kw: [asking, other])
    monkeypatch.setattr(conflictwarn, "_accepts", lambda s: True)
    monkeypatch.setattr(conflictwarn, "owners", lambda r, b, ss: {"f1": list(ss)})
    monkeypatch.setattr(switchboard, "tell", lambda s, *a, **k: told.append(s.session_id))
    forge = FakeForge(world)
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head, body="Depends-On: #12 (stacked: x)\n")
    if marker:
        forge.comments_[1].append(f"{lander.HANDOFF_MARK} session={marker} -->")
    lander.hand_off(1, "o/app", forge=forge, session={"session_id": "s1"})
    assert told == ([] if marker == "s1" else ["s2"])


def test_a_label_the_forge_will_not_remove_is_said_in_the_refusal(world):
    pytest.importorskip("mergeset")
    forge = FakeForge(world)
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head, body="Depends-On: #12 (stacked: x)\n")

    def refuse(number, label):
        raise lander.LanderError("gh: HTTP 502")

    forge.remove_label = refuse
    out = lander.hand_off(1, "o/app", forge=forge, session={}, tell=told_list()[1])
    assert not out["queued"] and "still in the queue" in out["why"]
    assert "HTTP 502" in out["why"] and "Sent back" not in forge.said(1)


def test_a_refusal_that_empties_the_queue_says_so_and_whether_the_comment_went(world):
    pytest.importorskip("mergeset")
    forge = FakeForge(world)
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head, body="Depends-On: #12 (stacked: x)\n")
    ask = {"forge": forge, "session": {}, "tell": told_list()[1]}
    said = lander.hand_off(1, "o/app", **ask)["why"]
    assert "taken out of the queue, with a comment on it" in said

    def broken(number, text):
        raise lander.LanderError("gh: HTTP 502")

    forge.add_label(1, lander.LABEL)
    forge.comment = broken
    said = lander.hand_off(1, "o/app", **ask)["why"]
    assert "taken out of the queue, but the comment saying so failed" in said


# --------------------------------------------------------------------------- ticks


def test_a_batch_lands_each_change_as_one_commit_and_main_is_the_validated_tree(
    world, tmp_path
):
    forge = FakeForge(world)
    base = world.main()
    for n, name in ((1, "a.txt"), (2, "b.txt"), (3, "c.txt")):
        forge.add_pr(
            n,
            f"f{n}",
            world.branch(f"f{n}", {name: f"changed {n}\n"}),
            handed=f"2026-12-03T10:0{n}:00+00:00",
        )
    out, told = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert sorted(x["id"] for x in out["landed"]) == ["#1", "#2", "#3"]
    # one squash commit per change, in a line on the old base
    commits = sh(world.origin, "rev-list", f"{base}..main").split()
    assert len(commits) == 3
    assert [world.file_on_main(f) for f in ("a.txt", "b.txt", "c.txt")] == [
        "changed 1",
        "changed 2",
        "changed 3",
    ]
    for n in (1, 2, 3):
        assert "**Landed**" in forge.said(n) and forge.labels[n] == set()
    assert sorted(forge.deleted) == ["f1", "f2", "f3"]
    assert len(told) == 3 and all("Landed" in t for _, t in told)
    # the queue status (#201) and the measurement line
    (doc,) = read_all("lander-o-app", queues_dir=tmp_path / "queues")
    assert (
        doc["state"] == "landed"
        and doc["counts"]["landed_today"] == 3
        and not doc["stopped"]
    )
    runs = (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()
    row = json.loads(runs[-1])
    assert row["outcome"] == "landed" and sorted(row["landed"]) == ["#1", "#2", "#3"]
    assert row["checked_base"] is True and row["evaluations"] >= 1


def test_the_next_batch_skips_the_base_check_when_main_is_the_last_gated_tree(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    run_tick(world, forge, tmp_path)
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed"
    rows = [
        json.loads(r)
        for r in (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()
    ]
    assert [r["checked_base"] for r in rows] == [True, False]


def test_a_change_that_fails_alone_is_sent_back_and_the_rest_land(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "bad\n"}))
    forge.add_pr(3, "f3", world.branch("f3", {"c.txt": "fine too\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert sorted(x["id"] for x in out["landed"]) == ["#1", "#3"]
    assert [x["id"] for x in out["sent_back"]] == ["#2"]
    assert "**Sent back**" in forge.said(2) and "fails validation alone" in forge.said(2)
    assert forge.labels[2] == set() and forge.prs[2]["state"] == "OPEN"
    assert world.file_on_main("b.txt") == "b.txt"


def test_a_textual_conflict_lands_one_and_sends_the_other_back_naming_it(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"shared.txt": "one\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"shared.txt": "two\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert len(out["landed"]) == 1 and len(out["sent_back"]) == 1
    back = out["sent_back"][0]["id"]
    kept = out["landed"][0]["id"]
    said = forge.said(int(back[1:]))
    assert f"conflicts with {kept}" in said and "`shared.txt`" in said


def test_a_red_base_holds_everything_and_blames_no_change(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, told = run_tick(world, forge, tmp_path, validate=files_ok(forbidden=("b.txt",)))
    assert out["state"] == "base-red" and not out["landed"] and not out["sent_back"]
    assert forge.labels[1] == {"lander"} and forge.squashed == [] and told == []


def _moving_main(world, files):
    """An ``analyze`` after which ``main`` moves by one commit writing ``files``: a merge
    that did not go through the lander, while the batch was validated."""
    from mergeset import analyze as real

    def analyze(*a, **kw):
        result = real(*a, **kw)
        world.branch("hotfix", files)
        sh(
            world.origin,
            "update-ref",
            "refs/heads/main",
            sh(world.origin, "rev-parse", "hotfix"),
        )
        return result

    return analyze


def test_main_moving_during_validation_rebases_checks_again_and_lands(world, tmp_path):
    """#592: a move that changes none of the batch's files costs one more gate run, not
    the whole run."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    analyze = _moving_main(world, {"c.txt": "hotfix\n"})
    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "landed" and [x["id"] for x in out["landed"]] == ["#1"]
    assert (
        world.file_on_main("a.txt") == "one" and world.file_on_main("c.txt") == "hotfix"
    )
    runs = (tmp_path / "lander").rglob("runs.jsonl")
    assert any('"rebased"' in r.read_text() for r in runs)


def test_main_moving_over_the_batchs_files_lands_nothing_and_says_so(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    analyze = _moving_main(world, {"a.txt": "hot\n"})
    out, told = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "halted" and "moved" in out["note"]
    assert forge.squashed == [] and forge.labels[1] == {"lander"}
    said = forge.said(1)
    assert "Still queued" in said and "next tick" in said
    assert [x["id"] for x in out["requeued"]] == ["#1"]
    assert told == []  # nothing for its session to do: nothing wakes it


def _moves_each_time(world, *changes):
    """An ``analyze`` after which ``main`` moves once per call, by ``changes[k]``."""
    from mergeset import analyze as real

    calls = []

    def analyze(*a, **kw):
        result = real(*a, **kw)
        calls.append(1)
        name = f"hot{len(calls)}"
        world.branch(name, changes[len(calls) - 1])
        sh(
            world.origin,
            "update-ref",
            "refs/heads/main",
            sh(world.origin, "rev-parse", name),
        )
        return result

    return analyze


def test_still_queued_is_said_once_per_head(world, tmp_path):
    """Review of #592: a branch that moves under every run must not pile up comments."""
    lines = [f"{k}\n" for k in range(1, 7)]
    world.branch("prep", {"a.txt": "".join(lines)})
    sh(
        world.origin,
        "update-ref",
        "refs/heads/main",
        sh(world.origin, "rev-parse", "prep"),
    )
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "".join(["X\n", *lines[1:]])}))
    # each move edits the file's last line: it still merges, but shares the batch's file
    analyze = _moves_each_time(
        world,
        {"a.txt": "".join([*lines[:-1], "Y\n"])},
        {"a.txt": "".join([*lines[:-1], "Z\n"])},
    )
    for _ in range(2):
        out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
        assert out["state"] == "halted" and forge.labels[1] == {"lander"}
    said = forge.said(1)
    assert said.count("Still queued") == 1 and "nothing to do" in said
    assert "change `a.txt`, which this batch changes too" in said


def _six_line_main(world):
    lines = [f"{k}\n" for k in range(1, 7)]
    world.branch("prep", {"a.txt": "".join(lines)})
    sh(
        world.origin,
        "update-ref",
        "refs/heads/main",
        sh(world.origin, "rev-parse", "prep"),
    )
    return lines


def test_a_conflict_is_said_again_for_a_head_told_nothing_to_do(world, tmp_path):
    """#592 fix check: "nothing to do" once, then a move it conflicts with: the warning
    that it will likely come back is said, though the head is the same."""
    lines = _six_line_main(world)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "".join(["X\n", *lines[1:]])}))
    analyze = _moves_each_time(
        world,
        {"a.txt": "".join([*lines[:-1], "Y\n"])},  # shares the file, merges
        {"a.txt": "".join(["W\n", *lines[1:-1], "Y\n"])},  # conflicts with X
    )
    for _ in range(2):
        run_tick(world, forge, tmp_path, analyze=analyze)
    said = forge.said(1)
    assert said.count("Still queued") == 2
    assert "nothing to do" in said and "likely send it back" in said


def test_a_still_queued_failure_is_kept_and_never_raised(world, tmp_path, monkeypatch):
    """#592 fix check: the Still-queued replies come after every Landed reply and never
    raise out of the tick, whatever fails in them."""
    lines = _six_line_main(world)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "".join(["X\n", *lines[1:]])}))
    analyze = _moves_each_time(world, {"a.txt": "".join([*lines[:-1], "Y\n"])})

    def broken(*a, **kw):
        raise RuntimeError("the state file is on fire")

    monkeypatch.setattr(lander, "_update_state", broken)
    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "halted"
    assert "on fire" in str(out.get("requeue_error") or out)


def test_a_batch_that_conflicts_with_the_move_is_told_it_will_likely_come_back(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(
        world, forge, tmp_path, analyze=_moving_main(world, {"a.txt": "hot\n"})
    )
    said = forge.said(1)
    assert "does not merge cleanly" in said and "likely send it back" in said
    assert "nothing to do" not in said


def test_the_rebase_gate_run_is_counted_and_a_changed_pr_names_the_stop(world, tmp_path):
    """#592 round 3: tests for round 2's fixes that had none."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    seen = []
    moving = _moving_main(world, {"c.txt": "hotfix\n"})

    def analyze(*a, **kw):
        result = moving(*a, **kw)
        seen.append(result.evaluations_this_run)
        return result

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "landed"
    (row,) = [
        json.loads(x)
        for f in (tmp_path / "lander").rglob("runs.jsonl")
        for x in f.read_text().splitlines()
    ]
    assert row["evaluations"] == seen[0] + 1  # the analysis, and the one rebase gate run
    # A PR pushed while main moved: the stop says so, not "the default branch moved".
    forge2, tmp2 = FakeForge(world), tmp_path / "b"
    forge2.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    moving2 = _moving_main(world, {"c.txt": "hotfix 2\n"})

    def analyze2(*a, **kw):
        result = moving2(*a, **kw)
        forge2.prs[2]["headRefOid"] = world.branch("f2", {"b.txt": "two, more\n"})
        return result

    out, _ = run_tick(world, forge2, tmp2, analyze=analyze2)
    assert out["state"] == "halted" and "#2 changed" in out["note"]


def test_a_still_queued_comment_that_failed_is_posted_on_the_next_tick(world, tmp_path):
    lines = [f"{k}\n" for k in range(1, 7)]
    world.branch("prep", {"a.txt": "".join(lines)})
    sh(
        world.origin,
        "update-ref",
        "refs/heads/main",
        sh(world.origin, "rev-parse", "prep"),
    )
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "".join(["X\n", *lines[1:]])}))
    analyze = _moves_each_time(
        world,
        {"a.txt": "".join([*lines[:-1], "Y\n"])},
        {"a.txt": "".join([*lines[:-1], "Z\n"])},
    )
    post = forge.comment

    def down(number, body):
        raise lander.LanderError("the forge is down")

    forge.comment = down
    run_tick(world, forge, tmp_path, analyze=analyze)
    assert "Still queued" not in forge.said(1)
    forge.comment = post
    run_tick(world, forge, tmp_path, analyze=analyze)
    assert forge.said(1).count("Still queued") == 1


def test_after_a_rebased_landing_nothing_dropped_is_sent_back(world, tmp_path):
    """Review of #592: #2 failed alone on the old base, which lacked the fix that moved
    `main`; it stays queued rather than being sent back on the old base's evidence."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"d.txt": "two\n"}))

    def check(worktree):
        p = Path(worktree)
        return not ((p / "d.txt").exists() and not (p / "fix.txt").exists())

    check.fingerprint = "needs-fix"
    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        analyze=_moving_main(world, {"fix.txt": "fix\n"}),
        validate=callable_validation(check),
    )
    assert [x["id"] for x in out["landed"]] == ["#1"]
    assert forge.labels[2] == {"lander"} and "Sent back" not in forge.said(2)
    assert [x["id"] for x in out["held"]] == ["#2"]


def test_a_gate_that_raises_on_the_moved_base_is_a_reason_not_a_crash(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    calls = []

    moving, analysed = _moving_main(world, {"c.txt": "hotfix\n"}), []

    def analyze(*a, **kw):
        result = moving(*a, **kw)
        analysed.append(len(calls))
        return result

    def check(worktree):
        calls.append(worktree)
        if analysed:
            raise RuntimeError("boom in /srv/checkout")
        return True

    check.fingerprint = "boom-after-analysis"
    out, _ = run_tick(
        world, forge, tmp_path, analyze=analyze, validate=callable_validation(check)
    )
    assert out["state"] == "halted" and forge.squashed == []
    assert "could not be run" in forge.said(1) and "(RuntimeError)" in forge.said(1)
    # #716: its text can name local folders, so it stays in this machine's records
    assert "boom" not in forge.said(1) and "/srv" not in forge.said(1)
    assert out["requeue_detail"] == "RuntimeError: boom in /srv/checkout"
    (runs,) = (tmp_path / "lander").rglob("runs.jsonl")
    assert "boom in /srv/checkout" in runs.read_text()


def test_a_change_taken_out_while_main_moved_costs_no_gate_run(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    moving = _moving_main(world, {"c.txt": "hotfix\n"})

    calls, analysed = [], []

    def analyze(*a, **kw):
        result = moving(*a, **kw)
        forge.labels[1].discard("lander")
        analysed.append(len(calls))
        return result

    def check(worktree):
        calls.append(worktree)
        return True

    check.fingerprint = "counted"
    out, _ = run_tick(
        world, forge, tmp_path, analyze=analyze, validate=callable_validation(check)
    )
    assert out["state"] == "halted" and forge.squashed == []
    assert len(calls) == analysed[0]  # no gate run after the analysis
    assert "Still queued" not in forge.said(1)


def test_a_batch_that_fails_its_gate_on_the_moved_base_stays_queued(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    analyze = _moving_main(world, {"c.txt": "bad\n"})
    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "halted" and forge.squashed == []
    assert forge.labels[1] == {"lander"}
    assert "its gate fails on the new default branch" in forge.said(1)


def test_a_head_pushed_during_validation_lands_nothing(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    def analyze(*a, **kw):
        result = real(*a, **kw)
        forge.prs[1]["headRefOid"] = world.branch("f1", {"a.txt": "one, then more\n"})
        return result

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "halted" and "#1 changed" in out["note"]
    assert forge.squashed == [] and forge.labels[1] == {"lander"}


def test_a_forge_that_merges_something_else_halts_the_landing(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(
        1,
        "f1",
        world.branch("f1", {"a.txt": "one\n"}),
        handed="2026-12-03T10:01:00+00:00",
    )
    forge.add_pr(
        2,
        "f2",
        world.branch("f2", {"b.txt": "two\n"}),
        handed="2026-12-03T10:02:00+00:00",
    )

    def sneak(number):  # somebody merges straight to main between the lander's merges
        if number == 2:
            head = world.branch("sneak", {"c.txt": "sneaked\n"})
            sh(world.origin, "update-ref", "refs/heads/main", head)

    forge.before_squash = sneak
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "halted"
    assert forge.squashed == [1, 2] and [x["id"] for x in out["landed"]] == ["#1", "#2"]
    assert "stopped landing" in out["note"]


def test_a_stack_lands_bottom_up_and_every_change_reads_merged(world, tmp_path):
    # #649: a change landed inside its tip's squash read as closed, not merged, and a
    # deploy waiter stalled on it
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"b.txt": "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2] and forge.closed == []
    assert forge.prs[1]["state"] == forge.prs[2]["state"] == "MERGED"
    assert (2, "main") in forge.retargeted
    assert (
        world.file_on_main("a.txt") == "parent" and world.file_on_main("b.txt") == "child"
    )
    assert "stacked on #1, which landed just before it" in forge.said(2)
    assert "**Landed** as" in forge.said(1)


def test_a_stack_lands_where_the_forge_retargets_the_child_itself(world, tmp_path):
    # a repository that deletes merged branches: the parent's merge moves the child
    # onto main before the lander does
    class Retargeting(FakeForge):
        def squash(self, number, **kw):
            super().squash(number, **kw)
            branch = self.prs[number]["headRefName"]
            for pr in self.prs.values():
                if pr["state"] == "OPEN" and pr["baseRefName"] == branch:
                    pr["baseRefName"] = "main"

    forge = Retargeting(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"b.txt": "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2]


def test_a_stack_child_retargeted_by_hand_still_stops(world, tmp_path):
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"b.txt": "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")

    def elsewhere(number):
        if number == 1:
            forge.prs[2]["baseRefName"] = "release"

    forge.before_squash = elsewhere
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [1] and "retargeted after validation" in out["note"]


def test_a_three_change_stack_lands_bottom_up(world, tmp_path):
    forge = FakeForge(world)
    one = world.branch("p", {"a.txt": "one\n"})
    two = world.branch("c", {"b.txt": "two\n"}, base="p")
    three = world.branch("g", {"c.txt": "three\n"}, base="c")
    forge.add_pr(1, "p", one, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", two, base="p", handed="2026-12-03T10:02:00+00:00")
    forge.add_pr(3, "g", three, base="c", handed="2026-12-03T10:03:00+00:00")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2, 3] and forge.closed == []
    assert [world.file_on_main(f) for f in ("a.txt", "b.txt", "c.txt")] == [
        "one",
        "two",
        "three",
    ]


def test_a_small_batch_waits_for_company_until_the_oldest_waited_long_enough(
    world, tmp_path
):
    from datetime import datetime, timezone

    forge = FakeForge(world)
    forge.add_pr(
        1,
        "f1",
        world.branch("f1", {"a.txt": "one\n"}),
        handed="2026-12-03T10:00:00+00:00",
    )
    s = LanderSettings(
        checkout=str(world.checkout), validate="x", min_batch=2, wait_minutes=30.0
    )
    early = datetime(2026, 12, 3, 10, 10, tzinfo=timezone.utc)
    out, _ = run_tick(world, forge, tmp_path, settings=s, now=early)
    assert out["state"] == "waiting" and forge.squashed == []
    late = datetime(2026, 12, 3, 10, 40, tzinfo=timezone.utc)
    out, _ = run_tick(world, forge, tmp_path, settings=s, now=late)
    assert out["state"] == "landed"


def test_waiting_depends_on_holds_and_unmeetable_sends_back(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))

    @dataclass
    class Dep:
        ref: str
        reason: str

    class Waits(Ready):
        ready = False
        waiting = (Dep("o/lib#4", "not merged yet"),)

    class Broken(Ready):
        ready = False
        errors = ("cannot read 'x' in a Depends-On line",)

    def depends(repo, number, body):
        return {1: Waits(), 2: Broken()}[number]

    out, _ = run_tick(world, forge, tmp_path, depends=depends)
    assert out["state"] == "idle"
    assert out["held"] == [{"id": "#1", "why": "waits for o/lib#4: not merged yet"}]
    assert [x["id"] for x in out["sent_back"]] == ["#2"] and forge.labels[1] == {"lander"}


def test_off_does_nothing_and_switching_off_sends_the_queue_back(world, tmp_path):
    forge = FakeForge(world, on=False)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "off" and forge.squashed == []
    (doc,) = read_all("lander-o-app", queues_dir=tmp_path / "queues")
    assert doc["stopped"] is True
    forge.vars[lander.SWITCH_VARIABLE] = lander.ON
    _, tell = told_list()
    out = lander.switch("o/app", False, forge=forge, tell=tell)
    assert forge.vars[lander.SWITCH_VARIABLE] == lander.OFF
    assert [x["id"] for x in out["sent_back"]] == ["#1"] and "turned off" in forge.said(1)


def test_a_second_tick_while_one_runs_is_busy(world, tmp_path):
    forge = FakeForge(world)
    folder = lander._state_dir("o/app", tmp_path / "lander")
    with lander._one_at_a_time(folder) as mine:
        assert mine
        out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "busy"


def test_why_dropped_says_nothing_for_an_undecided_change():
    from types import SimpleNamespace

    nothing = SimpleNamespace(singleton_conflicts={}, textual_conflicts=[], conflicts=[])
    assert lander.why_dropped("#1", nothing) == ""


def test_a_batch_that_fixes_a_red_base_lands(world, tmp_path):
    forge = FakeForge(world)
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "main", "origin/main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "break main")
    sh(world.work, "push", "-q", "origin", "main")
    forge.add_pr(1, "fix", world.branch("fix", {"c.txt": "repaired\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed" and world.file_on_main("c.txt") == "repaired"
    row = json.loads(
        (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()[-1]
    )
    assert row["fixed_base"] is True


@pytest.mark.parametrize("batch", [0, 5])
def test_a_fix_beside_a_bad_change_lands_on_a_red_base(world, tmp_path, batch):
    """``batch = 0`` takes every ready change, also when each is tried alone."""
    forge = FakeForge(world)
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "main", "origin/main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "break main")
    sh(world.work, "push", "-q", "origin", "main")
    forge.add_pr(1, "fix", world.branch("fix", {"c.txt": "repaired\n"}))
    forge.add_pr(2, "worse", world.branch("worse", {"a.txt": "bad\n"}))
    out, _ = run_tick(world, forge, tmp_path, settings=settings(world, batch=batch))
    assert out["state"] == "landed" and world.file_on_main("c.txt") == "repaired"


def test_a_red_base_tries_each_change_once_over_ticks_cut_short(world, tmp_path):
    forge = FakeForge(world)
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "main", "origin/main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "break main")
    sh(world.work, "push", "-q", "origin", "main")
    for n in (1, 2, 3):
        head = world.branch(f"f{n}", {f"n{n}.txt": "x\n"})
        forge.add_pr(n, f"f{n}", head)
    seen = []

    def gate(path):
        seen.append(sorted(p.name for p in Path(path).glob("n?.txt")))
        if len(seen) == 5:  # in the second change that is tried alone
            raise lander.GateDeferred("the tick is over its time", "the tick")
        return (Path(path) / "c.txt").read_text() != "bad\n"

    def tick():
        how = {"validate": callable_validation(gate)}
        return run_tick(world, forge, tmp_path, settings=settings(world, batch=0), **how)[
            0
        ]

    out = tick()
    assert out["state"] == "waiting", out
    assert tick()["state"] == "base-red"
    whole, newest = ["n1.txt", "n2.txt", "n3.txt"], ["n3.txt"]
    assert seen.count(whole) == 1 and seen.count(newest) == 1, seen
    assert {tuple(s) for s in seen} >= {("n1.txt",), ("n2.txt",)}
    folder = lander._state_dir("o/app", tmp_path / "lander")
    assert (folder / "state.json").exists()
    assert not lander._read_state(folder).get("red_tries")


def _red_main(world, forge, changes):
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "main", "origin/main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "break main")
    sh(world.work, "push", "-q", "origin", "main")
    for n, files in changes.items():
        forge.add_pr(n, f"f{n}", world.branch(f"f{n}", files))


def test_a_fix_lands_on_a_red_base_though_every_tick_is_cut_short(world, tmp_path):
    """The oldest of eight mends the base and the fifth is bad: the whole set costs one
    run, and each tick goes on where the one before was cut."""
    forge = FakeForge(world)
    files = {n: {f"n{n}.txt": "x\n"} for n in range(1, 9)}
    files[1]["c.txt"], files[5]["a.txt"] = "repaired\n", "bad\n"
    _red_main(world, forge, files)
    seen, left = [], [0]

    def gate(path):
        if left[0] == 0:
            raise lander.GateDeferred("the tick is over its time", "the tick")
        left[0] -= 1
        seen.append(sorted(p.name for p in Path(path).glob("n?.txt")))
        return not any(
            (Path(path) / f).read_text() == "bad\n" for f in ("a.txt", "c.txt")
        )

    for _ in range(6):
        left[0] = 4
        out, _ = run_tick(
            world,
            forge,
            tmp_path,
            settings=settings(world, batch=0),
            validate=callable_validation(gate),
        )
        if out["state"] == "landed":
            break
    assert out["state"] == "landed" and world.file_on_main("c.txt") == "repaired"
    assert seen.count(sorted(f"n{n}.txt" for n in files)) == 1, seen


@pytest.mark.parametrize("kept", [["x"], "x", {"heads": 5}, {"heads": {"a": 1}}])
def test_a_damaged_list_of_tries_or_none_at_all_stops_no_fix(
    world, tmp_path, kept, monkeypatch
):
    forge = FakeForge(world)
    _red_main(world, forge, {1: {"c.txt": "repaired\n"}, 2: {"a.txt": "bad\n"}})
    base = sh(world.work, "rev-parse", "origin/main").strip()
    kept = {**kept, "base": base} if isinstance(kept, dict) else kept
    folder = lander._state_dir("o/app", tmp_path / "lander")
    lander._update_state(folder, red_tries=kept)
    real = lander._update_state

    def full(folder, **changes):
        if "red_tries" in changes:
            raise OSError(28, "No space left on device")
        return real(folder, **changes)

    monkeypatch.setattr(lander, "_update_state", full)
    out, _ = run_tick(world, forge, tmp_path, settings=settings(world, batch=0))
    assert out["state"] == "landed" and world.file_on_main("c.txt") == "repaired"


def test_only_a_conflict_reads_as_a_conflict(world):
    checkout = str(world.checkout)
    one = world.branch("one", {"a.txt": "one\n"})
    two = world.branch("two", {"a.txt": "two\n"})
    sh(world.checkout, "fetch", "-q", "origin")
    assert lander.merge_tree(checkout, one, two) is None
    with pytest.raises(lander.Unreproducible):
        lander.expected_trees(checkout, one, [("#2", two)])
    missing = "1" * 40
    with pytest.raises(lander.LanderError) as failed:
        lander.expected_trees(checkout, one, [("#2", missing)])
    assert not isinstance(failed.value, lander.Unreproducible)


def test_a_git_that_fails_while_landing_sends_nobody_back(world, tmp_path, monkeypatch):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real = lander._run

    def killed(argv, **kw):
        if "merge-tree" in argv:
            raise lander.Unanswered("git: timed out")
        return real(argv, **kw)

    monkeypatch.setattr(lander, "_run", killed)
    out, told = run_tick(world, forge, tmp_path)
    assert (out["state"], out["sent_back"], told) == ("halted", [], [])
    monkeypatch.setattr(lander, "_run", real)
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed" and world.file_on_main("a.txt") == "one"


def test_a_dry_run_measures_a_repository_not_yet_enrolled_and_writes_nothing(
    world, tmp_path
):
    forge = FakeForge(world, on=False)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "bad\n"}), label=False)
    before = world.main()
    out, told = run_tick(world, forge, tmp_path, dry_run=True, only=[1, 2])
    assert out["state"] == "dry-run" and out["would_land"] == ["#1"]
    assert (
        out["would_send_back"][0]["id"] == "#2"
        and "fails validation alone" in out["would_send_back"][0]["why"]
    )
    assert world.main() == before and forge.squashed == [] and told == []
    assert forge.comments_ == {1: [], 2: []} and forge.labels == {1: set(), 2: set()}
    assert read_all(queues_dir=tmp_path / "queues") == []
    row = json.loads(
        (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()[-1]
    )
    assert row["dry_run"] is True and row["would_land"] == ["#1"]


# --------------------------------------------------------------------------- the review's cases


def test_a_stack_whose_child_rewrites_its_parents_line_lands_and_does_not_wedge(
    world, tmp_path
):
    # Squash the parent, then merge the child: a conflict. The child's squash, which
    # carries the parent, is not (finding 1 of the review).
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"a.txt": "child\n"}, base="p")
    forge.add_pr(10, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(9, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    # bottom-up would conflict (as the forge would): it lands as one squash, as before
    assert forge.squashed == [9] and forge.closed == [10]
    assert world.file_on_main("a.txt") == "child"
    assert "inside #9's squash commit" in forge.said(10)


def test_a_child_lagging_its_parent_is_sent_back_rather_than_wedging(world, tmp_path):
    forge = FakeForge(world)
    old_parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"a.txt": "child\n"}, base="p")
    parent = world.branch("p", {"a.txt": "parent, revised\n"})  # moved on after the child
    assert old_parent != parent
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    first, _ = run_tick(world, forge, tmp_path)
    assert first["state"] in {"landed", "halted", "idle"}, first
    second, _ = run_tick(world, forge, tmp_path)
    # whatever the first tick did, the queue moves: nothing is stuck on the same error
    assert second["state"] != "error" and first["state"] != "error"
    queued = [
        n
        for n, p in forge.prs.items()
        if p["state"] == "OPEN" and "lander" in forge.labels[n]
    ]
    assert len(queued) < 2


@pytest.mark.parametrize(
    "command, unanswered",
    [
        ("echo 'gh: Pull Request is not mergeable (HTTP 405)' >&2; exit 1", False),
        ("echo 'error connecting to 10.0.0.7' >&2; exit 1", True),
        ("echo 'gh: Bad credentials (HTTP 401)' >&2; exit 1", True),
        ("echo 'gh: Server Error (HTTP 502)' >&2; exit 1", True),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="a shell script stands in for gh")
def test_a_call_the_forge_never_answered_is_told_apart(
    tmp_path, monkeypatch, command, unanswered
):
    fake = tmp_path / "bin" / "gh"
    fake.parent.mkdir()
    fake.write_text(f"#!/bin/sh\n{command}\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(lander.LanderError) as raised:
        lander._run(["gh", "api"])
    assert isinstance(raised.value, lander.Unanswered) is unanswered


def test_a_merge_the_forge_never_answered_is_no_refusal(world, tmp_path, monkeypatch):
    """The change stays queued, and this machine's words stay off its pull request."""
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    tries = []

    def lost(number, **kwargs):
        tries.append(number)
        raise lander.Unanswered("gh api -X PUT failed: error connecting to 10.0.0.7")

    monkeypatch.setattr(forge, "squash", lost)
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "halted" and not out["sent_back"]
    assert [h["id"] for h in out["held"]] == ["#1"] and forge.labels[1] == {"lander"}
    assert len(tries) == lander.SQUASH_RETRIES + 1 and "10.0.0.7" not in forge.said(1)


def test_a_lost_answer_that_merged_is_landed_whatever_the_next_try_says(
    world, tmp_path, monkeypatch
):
    """The merge shows only after the lander looked; the second try then gets a 405."""
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real, tries = forge.squash, []

    def squash(number, **kwargs):
        tries.append(number)
        if len(tries) == 1:
            raise lander.Unanswered("gh: The read operation timed out")
        real(number, **kwargs)  # what the first request did, showing only now
        raise lander.LanderError("gh api failed: gh: Not mergeable (HTTP 405)")

    monkeypatch.setattr(forge, "squash", squash)
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"] and not out["sent_back"]
    assert "**Landed**" in forge.said(1) and "Sent back" not in forge.said(1)


def test_a_refusal_after_a_lost_answer_is_still_a_refusal(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    said = [
        lander.Unanswered("gh: The read operation timed out"),
        lander.LanderError("gh api failed: gh: Not mergeable (HTTP 405)"),
    ]

    def squash(number, **kwargs):
        raise said.pop(0) if len(said) > 1 else said[0]

    monkeypatch.setattr(forge, "squash", squash)
    out, _ = run_tick(world, forge, tmp_path)
    # the lost try may still be merging it: held now, refused by the next tick
    assert out["sent_back"] == [] and [x["id"] for x in out["held"]] == ["#1"]
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["sent_back"]] == ["#1"]


def test_a_merge_that_ends_after_the_tick_is_never_sent_back(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real, tries = forge.squash, []

    def squash(number, **kwargs):
        tries.append(kwargs)
        if len(tries) == 1:
            raise lander.Unanswered("gh: context deadline exceeded")
        raise lander.LanderError("gh: Merge already in progress (HTTP 405)")

    monkeypatch.setattr(forge, "squash", squash)
    out, _ = run_tick(world, forge, tmp_path)
    real(1, **tries[0])
    assert out["sent_back"] == [] and forge.prs[1]["state"] == "MERGED"
    assert not any("Sent back" in c for c in forge.said(1))


@pytest.mark.parametrize(
    "kept", [[1], "x", {"#1": "x"}, {"#1": {"head": "HEAD", "count": None}}]
)
@pytest.mark.parametrize("answers", [True, False])
def test_a_state_nobody_can_read_stops_no_tick(
    world, tmp_path, monkeypatch, kept, answers
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head)
    lander._update_state(
        lander._state_dir("o/app", tmp_path / "lander"),
        unmerged=json.loads(json.dumps(kept).replace("HEAD", head)),
    )

    def squash(number, **kwargs):
        raise lander.Unanswered("no answer")

    if not answers:
        monkeypatch.setattr(forge, "squash", squash)
    out, _ = run_tick(world, forge, tmp_path)
    if answers:
        assert [x["id"] for x in out["landed"]] == ["#1"]
    else:
        assert [x["id"] for x in out["held"]] == ["#1"] and not out["sent_back"]


@pytest.mark.parametrize(
    "words, quoted",
    [
        ("gh: `ci.yml` needs the `workflow` scope (HTTP 403)", "`workflow` scope"),
        ("error connecting to 10.0.0.7", ""),
    ],
)
def test_a_merge_never_answered_stops_the_queue_for_a_few_ticks_only(
    world, tmp_path, monkeypatch, words, quoted
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge = FakeForge(world)
    for n, name in ((1, "one"), (2, "two")):
        head = world.branch(f"f{n}", {f"{name}.txt": f"{name}\n"})
        forge.add_pr(n, f"f{n}", head, handed=f"2026-12-0{n}T00:00:00+00:00")
    real = forge.squash

    def squash(number, **kwargs):
        if number == 1:
            raise lander.Unanswered(f"gh api -X PUT failed: {words}")
        return real(number, **kwargs)

    monkeypatch.setattr(forge, "squash", squash)
    for _ in range(lander.MERGE_TICKS - 1):
        out, _ = run_tick(world, forge, tmp_path)
        assert not out["sent_back"] and forge.squashed == []
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["sent_back"]] == ["#1"] and forge.labels[1] == set()
    assert "did not merge it in 3 ticks" in forge.said(1) and quoted in forge.said(1)
    assert "10.0.0.7" not in forge.said(1)
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#2"]
    assert not lander._read_state(tmp_path / "lander" / "o--app").get("unmerged")


def lose_the_merge(forge, monkeypatch, number=1):
    """A forge that merges ``number`` without answering, then cannot be read at all.
    Returns what brings it back."""
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    real_squash, real_pr, down = forge.squash, forge.pr, []

    def squash(n, **kwargs):
        real_squash(n, **kwargs)
        down.append(n)
        raise lander.Unanswered("gh: The read operation timed out")

    def pr(n):
        if down:
            raise lander.LanderError("gh: no route to host")
        return real_pr(n)

    monkeypatch.setattr(forge, "squash", squash)
    monkeypatch.setattr(forge, "pr", pr)
    monkeypatch.setattr(
        lander, "tree_of", lambda *a, _real=lander.tree_of: "" if down else _real(*a)
    )
    return down.clear


def test_a_merge_nobody_saw_gets_its_reply_at_the_next_tick(world, tmp_path, monkeypatch):
    """#730: the merge went through, the answer was lost and so was every read after."""
    forge = FakeForge(world)
    head = world.branch("f1", {"a.txt": "one\n"})
    forge.add_pr(1, "f1", head, handed="2026-12-01T00:00:00+00:00")
    back = lose_the_merge(forge, monkeypatch)
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [1] and not out["landed"] and "Landed" not in forge.said(1)
    # still down at the next tick: it is not forgotten
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["landed"]
    back()
    out, told = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"]
    assert forge.said(1).count("**Landed**") == 1 and len(told) == 1
    assert forge.labels[1] == set() and forge.deleted == ["f1"]
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["landed"] and forge.said(1).count("**Landed**") == 1


def test_a_merge_still_unread_while_another_lands_is_not_forgotten(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    back = lose_the_merge(forge, monkeypatch)
    run_tick(world, forge, tmp_path)
    back()
    monkeypatch.undo()
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    read, once = forge.pr, [1]

    def pr(n):
        if n in once:
            once.remove(n)
            raise lander.LanderError("gh: HTTP 502")
        return read(n)

    monkeypatch.setattr(forge, "pr", pr)
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#2"] and out["settle_errors"]
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"] and forge.labels[1] == set()


def test_a_branch_pushed_to_since_the_merge_is_not_deleted(world, tmp_path, monkeypatch):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    back = lose_the_merge(forge, monkeypatch)
    run_tick(world, forge, tmp_path)
    back()
    world.branch("f1", {"c.txt": "more\n"}, base="f1")  # its session was told nothing
    run_tick(world, forge, tmp_path)
    assert forge.said(1).count("**Landed**") == 1 and forge.deleted == []


def test_what_landed_inside_an_unseen_squash_is_closed_not_sent_back(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"a.txt": "child\n"}, base="p")
    forge.add_pr(10, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(9, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    back = lose_the_merge(forge, monkeypatch, number=9)
    run_tick(world, forge, tmp_path)
    assert forge.squashed == [9] and "Landed" not in forge.said(9)
    back()
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#9", "#10"] and not out["sent_back"]
    assert "inside #9's squash commit" in forge.said(10) and forge.closed == [10]
    assert sorted(forge.deleted) == ["c", "p"]


@pytest.mark.parametrize("fails", ["pr 9", "pr 10", "comments 9", "open 9"])
def test_what_may_have_landed_inside_an_unread_merge_waits(
    world, tmp_path, monkeypatch, fails
):
    """One failed read at the next tick, and the parent must not be sent back for a
    conflict with its own squash."""
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"a.txt": "child\n"}, base="p")
    forge.add_pr(10, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(9, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    back = lose_the_merge(forge, monkeypatch, number=9)
    run_tick(world, forge, tmp_path)
    back()
    what, number = fails.split()
    name = "comments" if what == "comments" else "pr"
    read, once = getattr(forge, name), [int(number)]

    def flaky(n):
        if n not in once:
            return read(n)
        once.remove(n)
        if what == "open":  # a stale read: merged a moment later
            return {**read(n), "state": "OPEN"}
        raise lander.LanderError("gh: HTTP 502")

    monkeypatch.setattr(forge, name, flaky)
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["sent_back"] and not out["landed"]
    assert [h["id"] for h in out["held"]] == ["#10"]
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#9", "#10"] and forge.closed == [10]


def test_a_merge_that_can_never_be_read_is_forgotten_in_the_end(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)  # which knows no #7
    folder = lander._state_dir("o/app", tmp_path / "lander")
    lander._update_state(folder, unmerged={"#7": {"head": "x", "count": 1}, "odd": 3})
    run_tick(world, forge, tmp_path)
    left = lander._read_state(folder)["unmerged"]
    assert list(left) == ["#7"] and left["#7"]["head"] == "x"
    left["#7"]["unread_since"] = "2026-01-01T00:00:00+00:00"
    lander._update_state(folder, unmerged=left)
    out, _ = run_tick(world, forge, tmp_path)
    assert out["settle_errors"] and not lander._read_state(folder)["unmerged"]


def test_a_step_that_fails_while_settling_loses_no_reply(world, tmp_path, monkeypatch):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    back = lose_the_merge(forge, monkeypatch)
    run_tick(world, forge, tmp_path)
    back()

    def children(branch):
        raise ValueError("not JSON")

    monkeypatch.setattr(forge, "children", children)
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] != "error" and forge.said(1).count("**Landed**") == 1
    assert forge.labels[1] == set()


@pytest.mark.parametrize("state, label", [("CLOSED", True), ("MERGED", False)])
def test_a_change_seen_to_by_someone_else_is_forgotten_in_silence(
    world, tmp_path, state, label
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=label)
    forge.prs[1]["state"] = state
    folder = lander._state_dir("o/app", tmp_path / "lander")
    lander._update_state(folder, unmerged={"#1": {"head": "x", "count": 1}})
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["landed"] and not forge.said(1)
    assert not lander._read_state(folder).get("unmerged")


def test_a_change_merged_into_another_branch_is_not_said_to_have_landed(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), base="release")
    forge.prs[1]["state"] = "MERGED"
    folder = lander._state_dir("o/app", tmp_path / "lander")
    lander._update_state(folder, unmerged={"#1": {"head": "x", "count": 1}})
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["landed"] and not forge.said(1) and forge.deleted == []


def test_a_refusal_is_quoted_in_the_forges_words_alone(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.refuse[1] = "gh api -X PUT failed: gh: Not mergeable (HTTP 405)"
    run_tick(world, forge, tmp_path)
    assert "refused to merge it: Not mergeable (HTTP 405)" in forge.said(1)


def test_a_merge_the_forge_refuses_sends_that_change_back_and_keeps_what_landed(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(
        1,
        "f1",
        world.branch("f1", {"a.txt": "one\n"}),
        handed="2026-12-03T10:01:00+00:00",
    )
    forge.add_pr(
        2,
        "f2",
        world.branch("f2", {"b.txt": "two\n"}),
        handed="2026-12-03T10:02:00+00:00",
    )
    forge.refuse[2] = "405 Required status check is failing"
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "halted"
    assert [x["id"] for x in out["landed"]] == ["#1"] and "**Landed**" in forge.said(1)
    assert [x["id"] for x in out["sent_back"]] == ["#2"]
    assert "Required status check" in forge.said(2) and forge.labels[2] == set()


def test_a_failure_after_a_merge_still_replies_for_what_landed(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real = forge.children

    def broken(branch):
        raise lander.LanderError("gh timed out")

    forge.children = broken
    out, _ = run_tick(world, forge, tmp_path)
    forge.children = real
    assert out["state"] == "landed" and "**Landed**" in forge.said(1)
    assert forge.labels[1] == set() and out["landed"][0]["cleanup_errors"]


def test_switching_off_during_validation_lands_nothing(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    def analyze(*a, **kw):
        result = real(*a, **kw)
        forge.vars[lander.SWITCH_VARIABLE] = lander.OFF
        return result

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "halted" and "switched off" in out["note"]
    assert forge.squashed == []


def test_a_change_that_fails_alone_on_an_unchecked_base_is_held_not_sent_back(
    world, tmp_path
):
    # The base check was skipped (main is the tree the last batch gated); then the
    # environment drifted. Nothing alone is blamed until the base is checked again.
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    run_tick(world, forge, tmp_path)
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    out, _ = run_tick(world, forge, tmp_path, validate=files_ok(forbidden=("one",)))
    assert out["sent_back"] == [] and [h["id"] for h in out["held"]] == ["#2"], out
    assert lander._read_state(tmp_path / "lander" / "o--app").get("gated") == {}


@pytest.mark.parametrize(
    "subjects, checked",
    [
        (["Updated version to 0.0.2 [skip ci]"], False),
        (["bump [skip ci]", "bump again [CI skip]"], False),
        (["bump [skip ci]", "someone's own push"], True),
        (["someone's own push", "bump [skip ci]"], True),
        ([f"bump {n} [skip ci]" for n in range(lander.MOST_UNCHECKED + 1)], True),
    ],
)
def test_a_version_bump_after_the_merge_does_not_get_the_base_gated_again(
    world, tmp_path, subjects, checked
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    run_tick(world, forge, tmp_path)
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "bump", "origin/main")
    for n, subject in enumerate(subjects):
        (world.work / "version").write_text(f"{n}\n")
        sh(world.work, "add", "-A")
        sh(world.work, "commit", "-q", "-m", subject)
    sh(world.work, "push", "-q", "origin", "bump:main")
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#2"]
    log = (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["checked_base"] is checked


def test_a_subject_that_is_not_utf_8_costs_a_check_of_the_base_not_the_tick(
    world, tmp_path
):
    tree = sh(world.origin, "rev-parse", "main^{tree}")
    parent = sh(world.origin, "rev-parse", "main")
    who = b"A <a@b.c> 1767000000 +0000"
    raw = b"tree %s\nparent %s\nauthor %s\ncommitter %s\n\ncaf\xe9 fix\n" % (
        tree.encode(),
        parent.encode(),
        who,
        who,
    )
    made = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        cwd=world.origin,
        input=raw,
        capture_output=True,
        check=True,
    )
    sha = made.stdout.decode().strip()
    sh(world.origin, "update-ref", "refs/heads/main", sha)
    sh(world.checkout, "fetch", "-q", "origin")
    assert lander._as_checked(str(world.checkout), "origin/main") == [tree]


def test_a_red_base_lands_a_fix_that_is_not_in_the_oldest_batch(world, tmp_path):
    forge = FakeForge(world)
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "main", "origin/main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "break main")
    sh(world.work, "push", "-q", "origin", "main")
    forge.add_pr(
        1,
        "f1",
        world.branch("f1", {"a.txt": "one\n"}),
        handed="2026-12-03T10:01:00+00:00",
    )
    forge.add_pr(
        2,
        "fix",
        world.branch("fix", {"c.txt": "repaired\n"}),
        handed="2026-12-03T10:02:00+00:00",
    )
    out, _ = run_tick(world, forge, tmp_path, settings=settings(world, batch=1))
    assert out["state"] == "landed", out
    assert [x["id"] for x in out["landed"]] == ["#2"] and forge.labels[1] == {"lander"}


def test_hand_off_refuses_when_the_lander_has_stopped_ticking(world):
    forge = FakeForge(world)
    forge.vars[lander.HEARTBEAT_VARIABLE] = "2020-01-01T00:00:00+00:00"
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    out = lander.hand_off(1, "o/app", forge=forge, session={})
    assert not out["queued"] and "has not ticked" in out["why"]


def test_a_tick_stamps_the_heartbeat_and_says_validating_before_the_long_run(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.vars[lander.HEARTBEAT_VARIABLE] = ""
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    seen = {}

    def analyze(*a, **kw):
        (seen["doc"],) = read_all("lander-o-app", queues_dir=tmp_path / "queues")
        return real(*a, **kw)

    run_tick(world, forge, tmp_path, analyze=analyze)
    assert seen["doc"]["state"] == "validating" and not seen["doc"]["stopped"]
    assert lander._parse(forge.vars[lander.HEARTBEAT_VARIABLE]) is not None


def test_a_bad_table_is_an_error_before_anything_is_paid_for(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path, settings=settings(world, landing="rebase"))
    assert out["state"] == "error" and "landing" in out["note"] and forge.squashed == []


def test_why_dropped_does_not_blame_a_pair_whose_other_member_did_not_land():
    from types import SimpleNamespace

    analysis = SimpleNamespace(
        singleton_conflicts={},
        textual_conflicts=[("#1", "#2", ["x.txt"])],
        conflicts=[frozenset({"#1", "#3"})],
        log=None,
    )
    assert lander.why_dropped("#1", analysis, landed=["#4"]) == ""
    assert "conflicts with #2" in lander.why_dropped("#1", analysis, landed=["#2"])
    assert "together with #3" in lander.why_dropped("#1", analysis, landed=["#3"])


def test_a_failing_gate_is_run_again_before_it_is_believed(tmp_path):
    # Measured on the pilot: a README-only change failed a UI timing test under load.
    count = tmp_path / "runs"
    s = LanderSettings(checkout=".", validate=f"echo x >> {count}; exit 1", retries=1)
    outcome = lander._default_validate(s)(str(tmp_path))
    assert not outcome.ok and len(count.read_text().splitlines()) == 2
    once = LanderSettings(checkout=".", validate=f"echo y >> {count}; exit 1", retries=0)
    lander._default_validate(once)(str(tmp_path))
    assert count.read_text().splitlines().count("y") == 1


def test_a_red_base_is_not_checked_again_until_something_changes(world, tmp_path):
    # Measured on the pilot: a red base cost about eight gate runs a tick, every tick.
    from datetime import datetime, timedelta, timezone

    from mergeset import analyze as real

    calls = []

    def analyze(*a, **kw):
        calls.append(kw.get("check_base"))
        return real(*a, **kw)

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    red = files_ok(forbidden=("b.txt",))  # main itself fails
    t0 = datetime(2026, 12, 4, 1, 0, tzinfo=timezone.utc)
    out, _ = run_tick(world, forge, tmp_path, validate=red, analyze=analyze, now=t0)
    assert out["state"] == "base-red" and calls
    n = len(calls)
    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        validate=red,
        analyze=analyze,
        now=t0 + timedelta(minutes=15),
    )
    assert out["state"] == "base-red" and len(calls) == n and "move" in out["waiting_on"]
    forge.add_pr(2, "f2", world.branch("f2", {"c.txt": "two\n"}))  # a new hand-off
    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        validate=red,
        analyze=analyze,
        now=t0 + timedelta(minutes=30),
    )
    assert len(calls) > n
    m = len(calls)
    out, _ = run_tick(
        world, forge, tmp_path, validate=red, analyze=analyze, now=t0 + timedelta(hours=3)
    )
    assert len(calls) > m  # the recheck interval passed


def test_a_long_gate_keeps_the_heartbeat_fresh(world, tmp_path, monkeypatch):
    """#569: a gate outlasting the stale window made the lander look absent mid-run."""
    import threading

    forge = FakeForge(world)
    forge.vars[lander.HEARTBEAT_VARIABLE] = ""
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    monkeypatch.setattr(lander, "BEAT_EVERY_S", 0.01)
    stamps, beat = [], threading.Event()
    stamp = forge.set_variable

    def set_variable(name, value):
        stamp(name, value)
        if name == lander.HEARTBEAT_VARIABLE:
            stamps.append(value)
            if len(stamps) >= 3:  # the tick's own stamp, then two while the gate runs
                beat.set()

    forge.set_variable = set_variable

    def analyze(*a, **kw):
        assert beat.wait(10), "no heartbeat while the gate ran"
        return real(*a, **kw)

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "landed", out
    after = len(stamps)
    import time

    time.sleep(0.1)
    assert len(stamps) == after  # the beat stopped with the gate


def test_the_beat_stops_while_nothing_moves_and_resumes_when_it_does():
    """Review: a gate stuck in an unbounded step must go stale again."""
    import time

    stamps = []

    class Forge:
        def set_variable(self, name, value):
            stamps.append(value)

    moving = [True]
    with lander._beating(Forge(), every_s=0.01, alive=lambda: moving[0]):
        time.sleep(0.15)
        moving[0] = False
        time.sleep(0.05)
        stuck = len(stamps)
        time.sleep(0.2)
        assert stuck > 0 and len(stamps) == stuck  # no beat while nothing moved
        moving[0] = True
        time.sleep(0.15)
        assert len(stamps) > stuck


def test_a_watched_gate_notes_progress_and_keeps_what_mergeset_reads():
    from mergeset.validation import (
        ValidationOutcome,
        fingerprint_of,
        narrowed_validation,
    )

    progress = lander._Progress()

    class Gate:  # attributes on the class, as a callable object may hold them
        validator_fingerprint = "command:abc"
        component_local = True

        def __call__(self, worktree):
            return ValidationOutcome(True)

        def narrow(self, outcome):
            def screen(worktree):
                progress.at -= 1000  # as if the narrowed run took long
                return ValidationOutcome(False)

            return screen

    watched = lander._watched(Gate(), progress)
    assert fingerprint_of(watched) == "command:abc" and watched.component_local
    progress.at -= 100
    assert watched("wt").ok and progress.quiet_s() < 1
    screen = narrowed_validation(watched, ValidationOutcome(False, failing_tests=["t"]))
    progress.at -= 100
    screen("wt")  # the narrowed check mergeset runs is watched too
    assert progress.quiet_s() < 1


def test_the_tick_hands_analyze_a_watched_gate_and_a_quiet_gate_stops_the_beat(
    world, tmp_path, monkeypatch
):
    import time

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    monkeypatch.setattr(lander, "BEAT_EVERY_S", 0.01)
    monkeypatch.setattr(lander, "quiet_limit_s", lambda settings: 0.15)
    from mergeset import analyze as real

    stamps = []
    stamp = forge.set_variable
    forge.set_variable = lambda n, v: (stamps.append(v), stamp(n, v))
    seen = {}

    def analyze(*a, **kw):
        time.sleep(0.4)  # no gate run: the beat stops
        quiet = len(stamps)
        time.sleep(0.2)
        seen["quiet"] = len(stamps) - quiet
        kw["validate"](str(world.work))  # a run: the beat goes on
        time.sleep(0.1)
        seen["moving"] = len(stamps) - quiet - seen["quiet"]
        return real(*a, **kw)

    run_tick(world, forge, tmp_path, analyze=analyze)
    assert seen["quiet"] == 0 and seen["moving"] > 0


def test_a_dry_run_never_beats(world, tmp_path, monkeypatch):
    import time

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    before = forge.vars[lander.HEARTBEAT_VARIABLE]
    monkeypatch.setattr(lander, "BEAT_EVERY_S", 0.01)
    from mergeset import analyze as real

    def slow(*a, **kw):
        time.sleep(0.2)
        return real(*a, **kw)

    writes = []
    real_init = lander.DryForge.__init__

    def init(self, *a, **kw):
        real_init(self, *a, **kw)
        writes.append(self.writes)  # the list it records its writes in

    monkeypatch.setattr(lander.DryForge, "__init__", init)
    out, _ = run_tick(world, forge, tmp_path, dry_run=True, analyze=slow, only=[1])
    assert out["state"] == "dry-run", out  # the gate ran
    assert forge.vars[lander.HEARTBEAT_VARIABLE] == before
    stamps = [
        w
        for w in writes[0]
        if w[0] == "set_variable" and w[1][0] == lander.HEARTBEAT_VARIABLE
    ]
    assert writes and stamps == []  # not even recorded: the dry run's beat is off


# ------------------------------------------------------- pacing the gate runs of a tick


def test_a_load_that_rises_during_the_tick_stops_it_before_its_next_gate_run(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    loads = iter([10.0] + [100.0] * 50)  # under max_load when the tick starts, then not
    runs = []
    gate = files_ok()

    def counted(worktree):
        runs.append(worktree)
        return gate(worktree)

    out, told = run_tick(
        world,
        forge,
        tmp_path,
        validate=counted,
        load=lambda: next(loads),
        settings=settings(world, max_load=40.0),
    )
    assert out["state"] == "waiting", out
    assert "load to fall under 40" in out["waiting_on"] and "rose to 100" in out["note"]
    assert runs == [] and out["landed"] == [] and out["sent_back"] == [] and told == []
    rows = [
        json.loads(line)
        for line in (tmp_path / "lander" / "o--app" / "runs.jsonl")
        .read_text()
        .splitlines()
    ]
    assert rows[-1]["outcome"] == "deferred" and rows[-1]["members"] == ["#1"]
    with lander._one_at_a_time(tmp_path / "lander" / "o--app") as mine:
        assert mine  # the stopped tick let go of its lock


def test_a_deferred_batch_is_told_once_per_head_on_its_prs(world, tmp_path):
    """#607: a gate put off is said on each PR, with the step and since when, once."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    loaded = settings(world, max_load=40.0)

    def tick():
        loads = iter([10.0] + [100.0] * 50)
        return run_tick(
            world, forge, tmp_path, load=lambda: next(loads), settings=loaded
        )[0]

    def said(n):
        return [c for c in forge.comments_[n] if "put off" in c]

    out = tick()
    assert out["state"] == "waiting", out
    for n in (1, 2):
        assert len(said(n)) == 1, forge.comments_[n]
        assert "rose to 100" in said(n)[0]
        assert "It waits for the machine's load to fall under 40" in said(n)[0]
    assert [r["id"] for r in out["deferred"]] == ["#1", "#2"]
    tick()  # still loaded: nothing said again
    assert len(said(1)) == len(said(2)) == 1
    forge.prs[1]["headRefOid"] = world.branch("f1b", {"a.txt": "one more\n"})
    tick()  # a new head is told again, the other is not
    assert len(said(1)) == 2 and len(said(2)) == 1


def test_a_comment_that_fails_on_a_deferral_is_tried_next_tick(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real = forge.comment
    forge.comment = lambda n, body: (_ for _ in ()).throw(lander.LanderError("down"))
    loads = iter([10.0] + [100.0] * 50)
    out, _ = run_tick(
        world, forge, tmp_path, load=lambda: next(loads),
        settings=settings(world, max_load=40.0),
    )  # fmt: skip
    assert out["state"] == "waiting" and out["deferred"][0]["comment_error"] == "down"
    forge.comment = real
    loads = iter([10.0] + [100.0] * 50)
    run_tick(
        world, forge, tmp_path, load=lambda: next(loads),
        settings=settings(world, max_load=40.0),
    )  # fmt: skip
    assert len([c for c in forge.comments_[1] if "put off" in c]) == 1


def test_the_gate_sees_exactly_the_tree_a_rebased_batch_lands_as(world):
    """#607: the order of ``heads`` decides the tree. A parent that took its change back
    and a child still on the older parent give another tree the other way round."""
    old = world.main()
    git = functools.partial(sh, world.checkout)

    def on(at, **files):
        git("checkout", "-q", "--detach", at)
        for name, text in files.items():
            (world.checkout / f"{name}.txt").write_text(text)
        git("add", "-A")
        git("commit", "-q", "-m", "x")
        return git("rev-parse", "HEAD").strip()

    start = on(old, f="a\n")
    parent = on(start, f="b\n")
    child = on(parent, c="c\n")
    parent = on(parent, f="a\n", p="p\n")
    first = on(start, f="b\n", d="d\n")
    moved = on(start, n="n\n")
    gated = []

    def gate(worktree):
        git("-C", str(worktree), "add", "-A")
        gated.append(git("-C", str(worktree), "write-tree").strip())
        return files_ok()(worktree)

    tree, why = lander.rebased_tree(
        str(world.checkout),
        old=start,
        new=moved,
        heads=[("#1", first), ("#9", parent), ("#10", child)],
        validate=gate,
    )
    assert not why and gated == [tree]


def test_a_rebased_batch_that_fails_costs_one_gate_run(world):
    """The landing step looks for no culprit: the batch waits for the next tick."""
    base = world.main()
    heads = [
        (f"#{i}", world.branch(f"r{i}", {f"r{i}.txt": "bad\n" if i == 3 else "ok\n"}))
        for i in range(1, 6)
    ]
    world.branch("hotfix", {"c.txt": "hot\n"})
    sh(world.checkout, "fetch", "-q", "origin")
    moved = sh(world.checkout, "rev-parse", "origin/hotfix").strip()
    runs = []

    def gate(worktree):
        runs.append(worktree)
        return files_ok()(worktree)

    tree, why = lander.rebased_tree(
        str(world.checkout), old=base, new=moved, heads=heads, validate=gate
    )
    assert not tree and "gate fails" in why and len(runs) == 1


def test_rebased_tree_says_why_the_merged_tree_could_not_be_built(world):
    """#607 point 3: a reuse worktree that is not one is said, not hidden."""
    base = world.main()
    head = world.branch("f9", {"z.txt": "z\n"})
    sh(world.checkout, "fetch", "-q", "origin")
    kept = []
    tree, why = lander.rebased_tree(
        str(world.checkout), old=base, new=base, heads=[("#9", head)],
        validate=lambda wt: None, worktree="/nonexistent/reuse", note=kept.append,
    )  # fmt: skip
    assert tree == "" and "reuse worktree is missing" in why, why
    assert "/nonexistent" not in why  # a local path never reaches a public comment
    assert "/nonexistent/reuse" in "".join(kept)


def test_a_tick_past_its_time_starts_no_more_gate_runs(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path, settings=settings(world, tick_minutes=1e-9))
    assert out["state"] == "waiting" and "used its time" in out["waiting_on"], out
    assert out["landed"] == [] and forge.squashed == []


def test_paced_checks_before_every_run_and_never_stops_one_under_way():
    clock = [0.0]
    loads = [0.0]
    calls = []

    class Gate:
        validator_fingerprint = "g"

        def __call__(self, worktree):
            calls.append(worktree)
            clock[0] += 50 * 60  # a run of 50 minutes is never cut short
            return "ok"

        def narrow(self, outcome):
            return Gate()

    paced = lander._paced(
        Gate(),
        settings=LanderSettings(timeout_minutes=120, tick_minutes=120, max_load=40),
        load=lambda: loads[0],
        started=0.0,
        clock=lambda: clock[0],
    )
    assert paced.validator_fingerprint == "g"  # mergeset still reuses cached results
    assert paced("a") == "ok" and paced("b") == "ok" and paced("c") == "ok"
    with pytest.raises(lander.GateDeferred, match="spent 150 of its 120"):
        paced("d")  # 150 minutes spent: the fourth run is not started
    assert calls == ["a", "b", "c"]
    clock[0] = 0.0
    loads[0] = 41.0
    with pytest.raises(lander.GateDeferred, match="rose to 41"):
        paced.narrow("outcome")("e")  # a narrowed check is paced too
    assert calls == ["a", "b", "c"]


def test_bad_pacing_settings_are_refused_before_anything_runs():
    bad = LanderSettings(checkout="x", validate="y", tick_minutes=-1)
    assert "tick_minutes" in lander._check_settings("o/app", bad)


def test_the_landing_recheck_is_never_paced(world, tmp_path, monkeypatch):
    load = {"now": 0.0}
    seen = {}
    real = lander._land

    def spy(*a, **kw):
        load["now"] = 100.0  # the load rises once the analysis is over
        seen["outcome"] = kw["recheck"](str(world.work))  # must not be refused
        return real(*a, **kw)

    monkeypatch.setattr(lander, "_land", spy)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        load=lambda: load["now"],
        settings=settings(world, max_load=40.0),
    )
    assert "outcome" in seen, out
    assert [r["id"] for r in out["landed"]] == ["#1"], out


def test_by_default_a_tick_may_spend_every_evaluation_it_is_allowed():
    s = LanderSettings(timeout_minutes=60, max_evaluations=4)
    assert lander.tick_budget_s(s) == 60 * 5 * 60


# --------------------------------------------------------------------------- one box (#635)


def test_a_tick_refuses_while_another_box_carries_the_repository(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    now = lander._now()
    forge.vars[lander.HOST_VARIABLE] = "otherbox"
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(now)
    out, told = run_tick(world, forge, tmp_path, host="thisbox", now=now)
    assert out["state"] == "elsewhere"
    assert "otherbox carries this lander" in out["note"]
    assert forge.squashed == [] and told == []
    assert forge.vars[lander.HOST_VARIABLE] == "otherbox"  # never stamped over


def test_a_dry_run_is_never_refused_for_another_box(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    now = lander._now()
    forge.vars[lander.HOST_VARIABLE] = "otherbox"
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(now)
    out, _ = run_tick(
        world, forge, tmp_path, host="thisbox", now=now, dry_run=True, only=[1]
    )
    assert out["state"] == "dry-run", out


def test_a_tick_takes_over_once_the_other_box_has_gone_quiet(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    now = lander._now()
    window = lander.other_box_window_s(settings(world))
    forge.vars[lander.HOST_VARIABLE] = "otherbox"
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(
        now - lander.timedelta(seconds=window + 60)
    )
    out, _ = run_tick(world, forge, tmp_path, host="thisbox", now=now)
    assert out["state"] == "landed", out
    assert lander.owner_of(forge) == "thisbox"


def test_a_single_branch_checkout_is_refused_before_anything_runs(world, tmp_path):
    sh(
        world.checkout,
        "config",
        "--replace-all",
        "remote.origin.fetch",
        "+refs/heads/main:refs/remotes/origin/main",
    )
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "error"
    assert "fetches only some branches" in out["note"]
    assert forge.vars[lander.HOST_VARIABLE] == "thisbox 2999-01-01T00:00:00+00:00"


def test_a_missing_checkout_is_refused(tmp_path):
    assert "does not exist" in lander.checkout_problem(str(tmp_path / "nowhere"))


def test_the_default_analysis_needs_mergeset():
    assert "mergeset is not installed" in lander.tooling_problem(find_spec=lambda _: None)
    assert lander.tooling_problem(find_spec=lambda _: object()) == ""


def test_a_heartbeat_newer_than_this_boxs_claim_means_an_unnamed_lander_ticks(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    now = lander._now()
    claimed = now - lander.timedelta(minutes=20)
    forge.vars[lander.HOST_VARIABLE] = lander.host_stamp("thisbox", claimed)
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(now - lander.timedelta(minutes=5))
    out, _ = run_tick(world, forge, tmp_path, host="thisbox", now=now)
    assert out["state"] == "elsewhere"
    assert "names no box" in out["note"]


def test_this_boxs_own_claim_never_stops_it(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    now = lander._now()
    at = now - lander.timedelta(minutes=5)
    forge.vars[lander.HOST_VARIABLE] = lander.host_stamp("thisbox", at)
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(at)
    out, _ = run_tick(world, forge, tmp_path, host="thisbox", now=now)
    assert out["state"] == "landed", out


def test_a_claim_made_at_the_same_time_by_another_box_wins(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real = forge.set_variable

    def racing(name, value):
        real(name, value)
        if name == lander.HEARTBEAT_VARIABLE:  # the other box writes right after us
            real(lander.HOST_VARIABLE, lander.host_stamp("otherbox", lander._now()))

    forge.set_variable = racing
    out, _ = run_tick(world, forge, tmp_path, host="thisbox")
    assert out["state"] == "elsewhere"
    assert "otherbox claimed this lander" in out["note"]
    assert forge.squashed == []


def test_a_lander_taken_over_mid_run_lands_nothing_more(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def taken(_worktree):
        forge.vars[lander.HOST_VARIABLE] = lander.host_stamp("otherbox", lander._now())
        return True

    taken.fingerprint = "taken"
    out, _ = run_tick(
        world, forge, tmp_path, host="thisbox", validate=callable_validation(taken)
    )
    assert forge.squashed == []
    assert "otherbox took this lander over" in json.dumps(out)


def test_git_that_cannot_read_the_checkout_is_named(tmp_path, monkeypatch):
    folder = tmp_path / "plain"
    folder.mkdir()
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "no-such-git-dir"))
    assert lander.checkout_problem(str(folder)).startswith("git cannot read the checkout")


def test_a_mirror_refspec_is_every_branch(world):
    sh(world.checkout, "config", "--replace-all", "remote.origin.fetch", "+refs/*:refs/*")
    assert lander.checkout_problem(str(world.checkout)) == ""


def test_a_fresh_heartbeat_no_box_claimed_is_an_older_lander_ticking(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    del forge.vars[lander.HOST_VARIABLE]
    now = lander._now()
    forge.vars[lander.HEARTBEAT_VARIABLE] = lander._iso(now - lander.timedelta(minutes=5))
    out, _ = run_tick(world, forge, tmp_path, now=now)
    assert out["state"] == "elsewhere" and "names no box" in out["note"]


def test_a_box_that_lost_the_lander_never_beats_it_back(world):
    import time as _time

    forge = FakeForge(world)
    forge.vars[lander.HOST_VARIABLE] = lander.host_stamp("otherbox", lander._now())
    before = dict(forge.vars)
    with lander._beating(forge, every_s=0.01, host="thisbox"):
        _time.sleep(0.1)
    assert forge.vars == before


# --------------------------------------------------------------------------- fail-first


def test_batch_zero_takes_every_ready_change_and_is_accepted():
    assert (
        lander._check_settings(
            "o/app", LanderSettings(checkout=".", validate="x", batch=0)
        )
        == ""
    )
    assert "batch must be 0" in lander._check_settings(
        "o/app", LanderSettings(checkout=".", validate="x", batch=-1)
    )
    assert "risk must be one of" in lander._check_settings(
        "o/app", LanderSettings(checkout=".", validate="x", risk="ci")
    )


def test_fail_first_settings_reach_mergeset_only_when_set(world, tmp_path):
    from mergeset import analyze as real_analyze

    seen = []

    def analyze(*args, **kwargs):
        seen.append(kwargs)
        return real_analyze(*args, **kwargs)

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    run_tick(world, forge, tmp_path, analyze=analyze)
    assert not {"fail_first", "risk", "decompose"} & set(seen[0])

    forge2 = FakeForge(world)
    forge2.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    on = settings(world, fail_first=True, risk="history", decompose=False, batch=0)
    seen.clear()
    out, _ = run_tick(world, forge2, tmp_path / "2", analyze=analyze, settings=on)
    assert seen[0]["fail_first"] is True and seen[0]["risk"] == "history"
    assert seen[0]["decompose"] is False
    assert out["state"] == "landed"


def test_a_setup_command_makes_the_gate_two_stages_with_the_install_fingerprinted(
    tmp_path,
):
    count = tmp_path / "installs"
    (tmp_path / "lock").write_text("v1")
    s = LanderSettings(
        checkout=".",
        validate="true",
        setup=f"echo i >> {count}",
        setup_fingerprint="lock",
        narrow="echo {files}",
        retries=0,
    )
    validate = lander._default_validate(s)
    assert validate(str(tmp_path)).ok and validate(str(tmp_path)).ok
    assert count.read_text().splitlines() == ["i"]  # installed once, then skipped
    assert [r.name for r in validate(str(tmp_path)).stages] == ["setup", "gate"]
    from mergeset.validation import rerun_validation

    assert rerun_validation(validate, files=["t/a.test.ts"]) is not None


def test_a_watched_gate_keeps_its_rerun_and_watches_the_probe(tmp_path):
    from mergeset.validation import command_validation, rerun_validation

    touched = []
    gate = command_validation("true", narrow="true {files}")
    watched = lander._around(
        gate, before=lambda: touched.append("start"), after=lambda: touched.append("end")
    )
    probe = rerun_validation(watched, files=["t/a.test.ts"])
    assert probe is not None and probe(str(tmp_path)).ok
    assert touched == ["start", "end"]


# --------------------------------------------------------------------------- deadline (#645)


def _slow(seconds, *, ok=True, seen=None):
    """A gate that takes ``seconds`` and then answers ``ok``; ``seen`` gets the queue
    status documents it finds while running."""

    def check(worktree):
        if seen is not None:
            seen.extend(read_all(queues_dir=seen_dir[0]))
        time.sleep(seconds)
        return ok

    seen_dir = [None]
    check.fingerprint = f"slow:{seconds}:{ok}"
    gate = callable_validation(check)
    return gate, seen_dir


def test_a_tick_past_its_deadline_stops_lands_nothing_and_sends_nothing_back(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    stopped = []
    gate, _ = _slow(1.0, ok=False)  # the run the deadline stops comes back failed
    out, told = run_tick(
        world,
        forge,
        tmp_path,
        validate=gate,
        deadline_s=0.3,
        stop=lambda: stopped.append(1) or [4242],
        watch_every=0.05,
    )
    assert out["state"] == "waiting", out
    assert "passed its deadline" in out["note"] and "while validating" in out["note"]
    assert out["landed"] == [] and out["sent_back"] == [] and told == []
    assert stopped  # stopped, and again at each look while the run was still going
    assert forge.labels[1] == {"lander"} and "Sent back" not in forge.said(1)


def test_a_gate_run_past_its_own_limit_is_stopped_though_the_tick_has_time(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    stopped = []
    gate, _ = _slow(1.0, ok=False)
    out, told = run_tick(
        world,
        forge,
        tmp_path,
        validate=gate,
        run_s=0.3,
        stop=lambda: stopped.append(1) or [4242],
        watch_every=0.05,
    )
    assert out["state"] == "waiting", out
    assert "a gate run passed its limit" in out["note"]
    assert out["landed"] == out["sent_back"] == [] and told == [] and stopped


def test_a_retry_after_a_stop_is_stopped_too():
    calls = []
    with lander._Deadline(0.1, stop=lambda: calls.append(1) or [7], every=0.02) as dl:
        dl.enter("validating")
        dl.run_began()
        time.sleep(0.3)  # the first attempt, stopped, then a retry of it still running
    assert len(calls) > 2 and dl.stopped == [7]


def test_between_gate_runs_a_late_tick_stops_nothing_and_starts_no_run():
    calls = []
    with lander._Deadline(0.05, stop=lambda: calls.append(1) or [7], every=0.02) as dl:
        dl.enter("validating")  # the analysis's own git calls run now, no gate call
        time.sleep(0.2)
        assert calls == [] and dl.overran.is_set()
        with pytest.raises(lander.GateDeferred):
            dl.run_began()


def test_the_stop_never_signals_the_ticks_own_process_group():
    own = os.getpgrp()
    signalled = lander.stop_descendants(
        grace=0.1, listing=lambda: [(999_999_991, own), (999_999_992, own)]
    )
    assert signalled == []


def test_a_setup_stage_doubles_a_gate_calls_limit():
    plain = lander.run_deadline_s(LanderSettings())
    staged = lander.run_deadline_s(LanderSettings(setup="npm ci"))
    assert staged - lander.RUN_GRACE_S == 2 * (plain - lander.RUN_GRACE_S)


def test_an_unrelated_error_after_a_stop_is_still_an_error(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    gate, _ = _slow(1.0)

    def analyze(*a, **k):  # hung past the deadline, then a bug of its own
        time.sleep(0.4)
        raise KeyError("a bug, not a stopped process")

    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        validate=gate,
        analyze=analyze,
        deadline_s=0.3,
        stop=list,
        watch_every=0.05,
    )
    assert out["state"] == "error" and "KeyError" in out["note"]


def test_a_tick_within_its_deadline_is_untouched(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    stopped = []
    out, _ = run_tick(world, forge, tmp_path, stop=lambda: stopped.append(1) or [])
    assert out["state"] == "landed" and stopped == []


def test_the_status_carries_the_deadline_while_validating_and_drops_it_after(
    world, tmp_path
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    seen = []
    gate, where = _slow(0.0, seen=seen)
    where[0] = tmp_path / "queues"
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert out["state"] == "landed"
    during = [d for d in seen if d.get("state") == "validating"]
    assert during and during[0]["stage"] == "validating"
    deadline = datetime.fromisoformat(during[0]["deadline"])
    tick = lander.tick_deadline_s(LanderSettings(checkout=str(world.checkout)))
    assert deadline - datetime.now(timezone.utc) < timedelta(seconds=tick + 60)
    assert during[0]["gate_run"]["n"] == 1 and during[-1]["gate_run"]["n"] == len(during)
    for doc in during:
        began, since = doc["began"], doc["gate_run"]["since"]
        assert datetime.fromisoformat(began) <= datetime.fromisoformat(since)
    (after,) = read_all(queues_dir=tmp_path / "queues")
    assert not {"deadline", "stage", "began", "gate_run"} & set(after)


def test_the_status_says_landing_only_while_something_lands(world, tmp_path, monkeypatch):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "fine\n"}))
    seen, real = [], forge.squash

    def squash(number, **kwargs):
        seen.extend(read_all(queues_dir=tmp_path / "queues"))
        return real(number, **kwargs)

    monkeypatch.setattr(forge, "squash", squash)
    run_tick(world, forge, tmp_path)
    (during,) = seen
    assert during["state"] == "landing" and during["waiting_on"] == "landing 1 change"
    assert not {"deadline", "gate_run"} & set(during)

    # a plan with nothing in it lands nothing, and never says it does
    said = []
    real_write = queues.write_status
    monkeypatch.setattr(
        queues,
        "write_status",
        lambda n, s, **k: said.append(s["state"]) or real_write(n, s, **k),
    )
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "bad\n"}))
    out, _ = run_tick(world, forge, tmp_path)
    assert [h["id"] for h in out["held"]] == ["#2"] and out["landed"] == []
    assert said and "landing" not in said


# --------------------------------------------------------------------------- #649's review


def _stack(world, forge):
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"b.txt": "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")


def test_a_stack_whose_top_was_unqueued_does_not_land_its_bottom_alone(world, tmp_path):
    forge = FakeForge(world)
    _stack(world, forge)
    # the top of the stack is unlabelled while the gate runs: the listing saw it
    listed = forge.pr

    def pr(number):
        got = listed(number)
        return {**got, "labels": []} if number == 2 else got

    forge.pr = pr
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [] and "taken out of the queue" in out["note"], out


def test_a_stack_whose_top_was_pushed_does_not_land_its_bottom_alone(world, tmp_path):
    forge = FakeForge(world)
    _stack(world, forge)
    listed = forge.pr

    def pr(number):
        got = listed(number)
        return {**got, "headRefOid": "0" * 40} if number == 2 else got

    forge.pr = pr
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [], out


def test_a_child_refused_right_after_its_parent_waits_and_is_not_sent_back(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    forge.refuse[2] = "405 Base branch was modified"
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [1]
    assert [h["id"] for h in out["held"]] == ["#2"] and not out["sent_back"]
    assert forge.prs[2]["state"] == "OPEN"


def test_a_child_refused_once_after_its_parent_lands_on_a_retry(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    tries = []

    def once(number):
        if number == 2:
            tries.append(number)
            if len(tries) == 1:
                forge.refuse[2] = "405 Base branch was modified"
            else:
                forge.refuse.pop(2, None)

    forge.before_squash = once
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2] and len(tries) == 2


def test_an_independent_change_the_forge_refuses_is_still_sent_back(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.refuse[1] = "not mergeable"
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [] and [s["id"] for s in out["sent_back"]] == ["#1"]


def test_a_retry_never_squashes_onto_a_base_someone_moved(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)

    tries = []

    def pushed(number):
        if number != 2:
            return
        tries.append(number)
        forge.refuse.pop(2, None)  # a second try would go through
        if len(tries) == 1:
            forge.refuse[2] = "405 Base branch was modified"
            world.branch("hotfix", {"other.txt": "someone\n"})
            moved = sh(world.origin, "rev-parse", "hotfix")
            sh(world.origin, "update-ref", "refs/heads/main", moved)

    forge.before_squash = pushed
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [1] and forge.prs[2]["state"] == "OPEN"
    assert [h["id"] for h in out["held"]] == ["#2"] and not out["sent_back"]


def test_a_retry_after_a_try_that_merged_counts_it_landed(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    real = forge.squash

    def timed_out(number, **kw):
        if number == 2 and forge.prs[2]["state"] == "OPEN":
            real(number, **kw)  # the forge merged it, the call timed out
            raise lander.LanderError("timed out")
        if number == 2:
            raise lander.LanderError("not mergeable: already merged")
        return real(number, **kw)

    forge.squash = timed_out
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2] and not out["held"] and not out["sent_back"]
    assert "**Landed**" in forge.said(2)


def test_the_last_try_that_merged_after_a_timeout_counts_it_landed(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    real = forge.squash
    tries = []

    def late(number, **kw):
        if number != 2:
            return real(number, **kw)
        tries.append(number)
        if len(tries) <= lander.SQUASH_RETRIES:
            raise lander.LanderError("405 Base branch was modified")
        real(number, **kw)  # the last try merges, then times out
        raise lander.LanderError("timed out")

    forge.squash = late
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2] and not out["held"]
    assert "**Landed**" in forge.said(2)


def test_a_merge_seen_on_the_branch_before_the_change_reads_merged(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    real = forge.squash
    listed = forge.pr

    def timed_out(number, **kw):
        if number == 2 and forge.prs[2]["state"] == "OPEN":
            real(number, **kw)
            raise lander.LanderError("timed out")
        return real(number, **kw)

    def lagging(number):
        got = listed(number)
        return {**got, "state": "OPEN"} if number == 2 else got

    forge.squash = timed_out
    forge.pr = lagging
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2] and not out["held"]


def test_a_change_that_cannot_be_read_after_a_refusal_is_held(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    forge.refuse[2] = "405 Base branch was modified"
    listed = forge.pr

    refused = []

    def broken(number):
        if number == 2 and refused:
            raise ValueError("not JSON")
        return listed(number)

    forge.before_squash = lambda number: refused.append(number) if number == 2 else None
    forge.pr = broken
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.squashed == [1] and [h["id"] for h in out["held"]] == ["#2"]
    assert "**Landed**" in forge.said(1)


def test_a_push_with_the_childs_tree_is_not_taken_for_its_merge(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    forge.refuse[2] = "405 Base branch was modified"
    pushed = []

    def same_tree(number):
        if number == 2 and not pushed:
            pushed.append(number)
            main = world.main()
            tree = sh(world.origin, "rev-parse", f"{forge.prs[2]['headRefOid']}^{{tree}}")
            commit = sh(world.origin, "commit-tree", tree, "-p", main, "-m", "a push")
            sh(world.origin, "update-ref", "refs/heads/main", commit, main)

    forge.before_squash = same_tree
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.prs[2]["state"] == "OPEN" and [h["id"] for h in out["held"]] == ["#2"]
    assert "**Landed**" not in forge.said(2)


def _merged_with_subject(world, forge, subject, *, state):
    """A squash of #2 that the forge made but refused to say so, with ``subject``."""

    def merge(number):
        if number == 2 and forge.prs[2]["state"] == "OPEN":
            main = world.main()
            tree = sh(world.origin, "rev-parse", f"{forge.prs[2]['headRefOid']}^{{tree}}")
            commit = sh(world.origin, "commit-tree", tree, "-p", main, "-m", subject)
            sh(world.origin, "update-ref", "refs/heads/main", commit, main)
            forge.prs[2]["state"] = state

    return merge


def test_a_merge_under_a_title_the_forge_rewrote_counts_when_the_pr_says_merged(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    forge.refuse[2] = "405 Base branch was modified"
    forge.before_squash = _merged_with_subject(world, forge, "rewritten", state="MERGED")
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["held"], out
    assert "**Landed**" in forge.said(2)


def test_a_merge_whose_title_git_folded_still_counts(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0.0)
    forge = FakeForge(world)
    _stack(world, forge)
    forge.prs[2]["title"] = "two\nlines  here"
    forge.refuse[2] = "405 Base branch was modified"
    forge.before_squash = _merged_with_subject(
        world, forge, "two\nlines  here (#2)", state="OPEN"
    )
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["held"], out


# ----------------------------------------------------------- the machine, not the code


VITEST_FULL_DISK = """
 FAIL  src/web/a.test.ts [ src/web/a.test.ts ]
Error: ENOSPC: no space left on device, open '/tmp/a1b2c3/web/3f9e'
 \u276f Object.writeFileSync node:fs:2412:20

 Test Files  1 failed | 3120 passed (3121)
      Tests  28110 passed (28110)

Node.js v22.11.0
"""


def _outcome(log, returncode=1):
    from mergeset.base import ValidationOutcome

    return ValidationOutcome(
        ok=returncode == 0,
        failing_files=["src/web/a.test.ts"] if returncode else [],
        stdout_tail=log,
        returncode=returncode,
    )


def _failing_gate(log):
    def gate(worktree):
        gate.runs += 1
        return _outcome(log)

    gate.runs, gate.validator_fingerprint = 0, "always-fails"
    return gate


def test_a_gate_that_fails_only_for_a_full_disk_leaves_the_default_branch_alone(
    world, tmp_path
):
    """#717: no red base, no change blamed or tried; the queue waits on the machine."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    gate = _failing_gate(VITEST_FULL_DISK)
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert out["state"] == "waiting" and gate.runs == 1, out
    assert "disk or temporary folder is full" in out["waiting_on"]
    state = json.loads(next((tmp_path / "lander").rglob("state.json")).read_text())
    assert not state.get("red") and state["machine_failures"]["count"] == 1
    assert forge.labels[1] == {"lander"} and "Sent back" not in forge.said(1)
    assert "/tmp" not in forge.said(1)


@pytest.mark.parametrize(
    "text, said",
    [
        ("open '/tmp/a1/web/3f' failed", "open '…/3f' failed"),
        ("at ~/src/app/x.py:12", "at …/x.py:12"),
        (r"C:\Users\me\x.py is gone", "…/x.py is gone"),
        ("GET /health answered 500", "GET /health answered 500"),
        ("git@github.com:o/app.git and o/app#3", "git@github.com:o/app.git and o/app#3"),
        ("gh: https://api.github.com/repos/o/app: 502", None),
        ("at file:///srv/me/app/src/a.js:3:1", "at …/a.js:3:1"),
        ("ENOENT:/srv/me/x cwd:/srv/you/py", "ENOENT:…/x cwd:…/py"),
        ("PATH=/a/b:/srv/me/bin:/c/d", "PATH=…/b:…/bin:…/d"),
        ("open '/Users/My Name/dev/app/x.js'", "open '…/x.js'"),
        ("open /home/my name/dev/x.js:3", "open …/x.js:3"),
        (r"\\server\share\me\x.py", "…/x.py"),
        ("in /srv/x/", "in …/x"),
        ("GET /api/v1/users answered 500", None),
        ("../../../srv/me/checks/test_x.py failed", "…/test_x.py failed"),
        ("cc -I/srv/me/include x.c", "cc -I…/include x.c"),
        ("gcc -B/srv/me/bin -o/srv/me/x", "gcc -B…/bin -o…/x"),
        ("open vscode://file/srv/me/x.py:3:1", "open …/x.py:3:1"),
        ("see https://file/a/b and http://files/a/b", None),
        ("git+https://file/a/b.git HTTPS://file/a/b s3://file/a/b", None),
        ("tool -a/-b/-c or -v/--verbose/--loud", None),
        ("['cc', '-I/srv/me/include']", "['cc', '-I…/include']"),
        ("-I/srv/me/include x.c", "-I…/include x.c"),
        ("cc -isystem/srv/me/include x.c", "cc -isystem…/include x.c"),
        ("idea://open?file=/srv/me/x.py", "idea://open?file=…/x.py"),
        ("vscode://file//srv/me/x.py VSCODE://FILE/srv/me/y.py", "…/x.py …/y.py"),
        ("open 'vscode://file/srv/me/My Projects/a/x.py'", "open '…/x.py'"),
        ("http://localhost:5173/@fs/srv/me/x.js", "http://localhost:5173/@fs/…/x.js"),
        ("see ./a/b.py and a-b/c.py", None),
        (r"</b></p> is not \d+\w+ at tests/a/b.py", None),
    ],
)
def test_a_quoted_log_line_names_no_folder(text, said):
    found = lander.without_folders(text, home="/home/my name")
    assert found == (text if said is None else said)


def test_the_forges_words_and_the_tests_names_name_no_folder(world, tmp_path):
    from types import SimpleNamespace as N

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    forge.refuse[1] = "gh api failed: gh: Hook /srv/me/hooks/x.sh said no (HTTP 405)"
    run_tick(world, forge, tmp_path)
    assert "Hook …/x.sh said no" in forge.said(1)

    outcome = N(ok=False, failing_tests=["/srv/me/t/test_x.py::a"], stdout_tail="")
    log = N(rows=[N(subset=("#1",), validation=outcome)])
    assert lander._failure_of(N(log=log), ("#1",)) == ": `…/test_x.py::a`"


def test_what_a_gate_left_never_keeps_the_next_one_from_starting(
    world, tmp_path, monkeypatch
):
    """A gate that fills the disk with its own temporary files, on a small disk."""
    from types import SimpleNamespace as N

    from crowsnest import gatehost

    disk = tmp_path / "disk"
    disk.mkdir()
    monkeypatch.setattr(gatehost, "ON_DISK", str(disk))
    monkeypatch.setattr(gatehost, "held_in_memory", lambda f: str(f) != str(disk))
    monkeypatch.setattr(os, "getuid", lambda: 7, raising=False) if os.name == "nt" else 0

    def usage(path):
        return N(free=0 if list(disk.rglob("big")) else 100 * gatehost.GB)

    given = {**gatehost.room_problem.__kwdefaults__, "usage": usage}
    monkeypatch.setattr(gatehost.room_problem, "__kwdefaults__", given)
    # a killed tick left its files behind; this one's gate leaves some too
    left = gatehost.dflt_tmpdir("o/app")
    left.mkdir(parents=True, mode=0o700)
    left.parent.chmod(0o700)
    (left / "big").write_text("x")

    def check(worktree):
        (Path(os.environ["TMPDIR"]) / "big").write_text("x")
        return True

    check.fingerprint = "leaves-files"
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path, validate=callable_validation(check))
    assert out["state"] == "landed", out


def test_a_failure_put_down_to_the_machine_is_believed_after_a_few_ticks(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    gate = _failing_gate(VITEST_FULL_DISK)
    states = [
        run_tick(world, forge, tmp_path, validate=gate)[0]["state"]
        for _ in range(lander.MACHINE_TRIES + 1)
    ]
    assert states == ["waiting"] * lander.MACHINE_TRIES + ["base-red"]
    state = json.loads(next((tmp_path / "lander").rglob("state.json")).read_text())
    assert state["red"] and not state["machine_failures"]


def _count(tmp_path):
    state = json.loads(next((tmp_path / "lander").rglob("state.json")).read_text())
    return (state.get("machine_failures") or {}).get("count", 0)


def test_machine_failures_long_apart_are_not_a_row(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    gate, now = _failing_gate(VITEST_FULL_DISK), datetime.now(timezone.utc)
    for _ in range(lander.MACHINE_TRIES):
        run_tick(world, forge, tmp_path, validate=gate, now=now)
    later = now + timedelta(days=30)
    out, _ = run_tick(world, forge, tmp_path, validate=gate, now=later)
    assert out["state"] == "waiting" and _count(tmp_path) == 1


def test_a_verdict_in_the_same_tick_clears_the_count_first(world, tmp_path):
    """The recheck after main moved fails for the machine: one in a row, not three."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    folder = lander._state_dir("o/app", tmp_path / "lander")
    now = datetime.now(timezone.utc)
    lander._update_state(folder, machine_failures={"count": 2, "at": lander._iso(now)})

    def gate(worktree):
        moved = (Path(worktree) / "c.txt").read_text() == "hotfix\n"
        return _outcome(VITEST_FULL_DISK) if moved else _outcome("ok", 0)

    gate.validator_fingerprint = "fails-once-moved"
    moving = _moving_main(world, {"c.txt": "hotfix\n"})
    run_tick(world, forge, tmp_path, validate=gate, analyze=moving, now=now)
    assert _count(tmp_path) == 1


def test_a_dry_run_leaves_the_count_alone(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    folder = lander._state_dir("o/app", tmp_path / "lander")
    now = datetime.now(timezone.utc)
    lander._update_state(folder, machine_failures={"count": 2, "at": lander._iso(now)})

    def gate(worktree):
        return _outcome("ok", 0)

    gate.validator_fingerprint = "passes"
    run_tick(world, forge, tmp_path, validate=gate, dry_run=True, now=now)
    assert _count(tmp_path) == 2


def test_a_run_the_tick_stopped_counts_for_nothing(world, tmp_path):
    from mergeset.base import ValidationOutcome

    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def gate(worktree):
        time.sleep(1)
        # killed with no test named: read alone, the machine's failure
        return ValidationOutcome(ok=False, stdout_tail="", returncode=-9)

    gate.validator_fingerprint = "stopped"
    out, _ = run_tick(
        world, forge, tmp_path, validate=gate, deadline_s=0.3, stop=lambda: [1],
        watch_every=0.05,
    )  # fmt: skip
    assert out["state"] == "waiting" and _count(tmp_path) == 0


def test_a_change_sent_back_for_a_believed_machine_failure_is_told_so(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def gate(worktree):
        full = (Path(worktree) / "a.txt").read_text() == "one\n"
        return _outcome(VITEST_FULL_DISK) if full else _outcome("ok", 0)

    gate.validator_fingerprint = "full-with-the-change"
    for _ in range(lander.MACHINE_TRIES + 1):
        run_tick(world, forge, tmp_path, validate=gate)
    assert "Sent back" in forge.said(1)
    assert "a new commit has it run again" in forge.said(1)
    assert "/tmp" not in forge.said(1)


def test_a_gate_runs_with_a_temporary_folder_on_disk_emptied_each_run(
    world, tmp_path, monkeypatch
):
    from crowsnest import gatehost

    on_disk = tmp_path / "disk"
    on_disk.mkdir()
    monkeypatch.setattr(gatehost, "ON_DISK", str(on_disk))
    monkeypatch.setattr(
        gatehost, "held_in_memory", lambda folder: str(folder) != str(on_disk)
    )
    monkeypatch.setattr(os, "getuid", lambda: 7, raising=False) if os.name == "nt" else 0
    before, seen = os.environ.get("TMPDIR"), []

    def check(worktree):
        folder = Path(os.environ["TMPDIR"])
        seen.append((folder, sorted(p.name for p in folder.iterdir())))
        (folder / "left").write_text("x")
        return True

    check.fingerprint = "tmpdir"
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path, validate=callable_validation(check))
    assert out["state"] == "landed" and len(seen) > 1
    assert {names == [] for _, names in seen} == {True}
    assert {f.parent.parent for f, _ in seen} == {on_disk}
    assert os.environ.get("TMPDIR") == before


def test_a_configured_temporary_folder_is_used_and_never_emptied(world, tmp_path):
    mine, seen = tmp_path / "mine", []
    mine.mkdir()
    (mine / "keep").write_text("x")

    def check(worktree):
        seen.append(os.environ["TMPDIR"])
        return True

    check.fingerprint = "configured-tmpdir"
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    run_tick(
        world, forge, tmp_path, validate=callable_validation(check),
        settings=settings(world, tmpdir=str(mine)),
    )  # fmt: skip
    assert set(seen) == {str(mine)} and (mine / "keep").exists()


def test_a_nearly_full_disk_holds_the_batch_before_any_gate_run(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    gate = _failing_gate("never run")
    out, _ = run_tick(
        world, forge, tmp_path, validate=gate, settings=settings(world, min_free_gb=1e9)
    )
    assert out["state"] == "waiting" and out["waiting_on"] == "room on the disk"
    assert gate.runs == 0 and "GB free" in out["note"]


# --------------------------------------------------------------------------- what passed lands first (#722)


def _counting(runs):
    """:func:`files_ok`, writing down the files each gate run saw changed."""
    inner = files_ok()

    def check(worktree):
        held = {p.name: p.read_text() for p in Path(worktree).glob("*.txt")}
        runs.append(sorted(n for n, text in held.items() if text.strip() != n))
        return inner(worktree).ok

    check.fingerprint = "counting"
    return callable_validation(check)


def _four_with_one_bad(world, forge):
    for n, (name, text) in enumerate(
        {"a": "fine", "b": "fine", "c": "bad", "d": "fine"}.items(), start=1
    ):
        forge.add_pr(
            n,
            f"f{n}",
            world.branch(f"f{n}", {f"{name}.txt": text}),
            handed=f"2026-12-03T10:0{n}:00+00:00",
        )


def test_with_a_slow_gate_what_passed_lands_before_the_search_ends(
    world, tmp_path, monkeypatch
):
    forge, runs = FakeForge(world), []
    _four_with_one_bad(world, forge)
    monkeypatch.setattr(lander, "EARLY_AFTER", 0)  # every gate run is a slow one
    whole = settings(world, decompose=False)  # the batch at once, then its parts
    given = {"validate": _counting(runs), "settings": whole}
    out, _ = run_tick(world, forge, tmp_path, **given)
    first = {x["id"] for x in out["landed"]}
    assert first and first < {"#1", "#2", "#4"} and out["sent_back"] == []
    assert {h["id"] for h in out["held"]} == {"#1", "#2", "#3", "#4"} - first
    assert all("the search for what fails goes on" in h["why"] for h in out["held"])
    lines = (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()
    row = json.loads(lines[-1])
    assert row["early"] is True
    assert row["evaluations"] == len(runs) - 1  # the base's own run is not one

    back = []
    for _ in range(6):
        out, _ = run_tick(world, forge, tmp_path, **given)
        back += [x["id"] for x in out["sent_back"]]
    assert back == ["#3"] and "fails validation alone" in forge.said(3)
    assert [forge.prs[n]["state"] for n in (1, 2, 3, 4)] == [
        "MERGED",
        "MERGED",
        "OPEN",
        "MERGED",
    ]


def test_with_a_quick_gate_the_search_ends_first(world, tmp_path):
    forge = FakeForge(world)
    _four_with_one_bad(world, forge)
    out, _ = run_tick(world, forge, tmp_path)
    assert sorted(x["id"] for x in out["landed"]) == ["#1", "#2", "#4"]
    assert [x["id"] for x in out["sent_back"]] == ["#3"]


def test_parts_run_one_by_one_first_are_not_landed_one_by_one(
    world, tmp_path, monkeypatch
):
    """mergeset runs changes that share no file apart, then together: landing one of
    them would have the others run again."""
    monkeypatch.setattr(lander, "EARLY_AFTER", 0)
    forge = FakeForge(world)
    _four_with_one_bad(world, forge)
    out, _ = run_tick(world, forge, tmp_path)
    assert sorted(x["id"] for x in out["landed"]) == ["#1", "#2", "#4"]
    assert [x["id"] for x in out["sent_back"]] == ["#3"]


def test_a_pass_the_log_does_not_hold_lands_nothing_early(world, tmp_path, monkeypatch):
    """A narrowed run, or a log that could not be written: the search just goes on."""
    forge, asked = FakeForge(world), []
    _four_with_one_bad(world, forge)
    from mergeset import analyze

    def forgetful(repo, changes, **kw):
        if "on_event" not in kw:  # the question put to the log alone
            asked.append(len(changes))
            from mergeset import EvaluationLog, MemoryLines

            kw["log"] = EvaluationLog(MemoryLines())
        return analyze(repo, changes, **kw)

    monkeypatch.setattr(lander, "EARLY_AFTER", 0)
    whole = settings(world, decompose=False)
    out, _ = run_tick(world, forge, tmp_path, analyze=forgetful, settings=whole)
    assert asked and sorted(x["id"] for x in out["landed"]) == ["#1", "#2", "#4"]
    assert [x["id"] for x in out["sent_back"]] == ["#3"]


def _named_gate(verdict, runs):
    """A gate over files ``id<N>.txt``: ``verdict(the numbers there, which run)``."""
    from mergeset.base import ValidationOutcome

    def gate(worktree):
        ids = {int(p.stem[2:]) for p in Path(worktree).glob("id*.txt")}
        runs.append(sorted(ids))
        got = verdict(ids, len(runs))
        ok, files = got if isinstance(got, tuple) else (got, ())
        return ValidationOutcome(ok=ok, failing_files=tuple(files))

    gate.fingerprint = "named"
    return gate


def _numbered(world, forge, count, *, on=None, files=None):
    for n in range(1, count + 1):
        base = f"f{(on or {})[n]}" if n in (on or {}) else "main"
        held = {f"id{n}.txt": str(n), **(files or {}).get(n, {})}
        forge.add_pr(
            n,
            f"f{n}",
            world.branch(f"f{n}", held, base=base),
            base=base,
            handed=f"2026-12-03T10:{n:02}:00+00:00",
        )


def _until_done(world, forge, tmp_path, ticks=12, **given):
    back = []
    for _ in range(ticks):
        out, _ = run_tick(world, forge, tmp_path, **given)
        back += [x["id"] for x in out["sent_back"]]
    return back


@pytest.mark.parametrize("flaked", [2, 3, 4])
def test_a_flake_before_an_early_landing_sends_no_good_change_back(
    world, tmp_path, monkeypatch, flaked
):
    """What failed on the last base is a hint for the next batch, never a verdict."""
    monkeypatch.setattr(lander, "EARLY_AFTER", 0)
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 3)
    given = {
        "settings": settings(world, decompose=False),
        "validate": _named_gate(lambda ids, k: k != flaked, runs),
    }
    assert _until_done(world, forge, tmp_path, ticks=5, **given) == []
    assert all(forge.prs[n]["state"] == "MERGED" for n in (1, 2, 3))


def test_a_change_that_needs_another_waits_for_it(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "EARLY_AFTER", 0)
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 4)

    def verdict(ids, _run):
        return 4 not in ids and not (2 in ids and 3 not in ids)

    given = {
        "settings": settings(world, decompose=False),
        "validate": _named_gate(verdict, runs),
    }
    back = _until_done(world, forge, tmp_path, ticks=8, **given)
    assert "#1" not in back and "#3" not in back and "#4" in back


def test_a_parent_does_not_land_early_without_its_child(world, tmp_path, monkeypatch):
    monkeypatch.setattr(lander, "EARLY_AFTER", 0)
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 4, on={3: 1})
    given = {
        "settings": settings(world, decompose=False),
        "validate": _named_gate(lambda ids, k: 2 not in ids, runs),
    }
    back = _until_done(world, forge, tmp_path, ticks=6, **given)
    assert back == ["#2"]
    assert all(forge.prs[n]["state"] == "MERGED" for n in (1, 3, 4))


def test_the_next_batch_leaves_out_half_of_what_failed_together():
    def change(n, base="main"):
        pr = {"number": n, "baseRefName": base, "headRefName": f"b{n}"}
        return lander.Queued({**pr, "headRefOid": f"h{n}"}, {"at": f"2026-01-0{n}"})

    batch = [change(1), change(2), change(3), change(4, "b3")]

    def left(*hints):
        kept = lander.without_known_failures(batch, hints, default="main")
        return [c.number for c in kept]

    assert left() == [1, 2, 3, 4]
    assert left({"#1": "h1", "#3": "h3"}) == [1, 2]  # 4 is stacked on 3
    assert left({"#2": "h2", "#4": "h4"}) == [1, 2]  # and 3 never goes without 4
    assert left({"#1": "h1", "#3": "moved"}) == [1, 2, 3, 4]
    assert left({"#1": "h1", "#9": "h9"}) == [1, 2, 3, 4]
    assert left({"#1": "h1"}) == [1, 2, 3, 4]


# ------------------------------------------------------------ the likely fix goes first (#720)


def _flaky(runs):
    """A gate whose test in ``b.txt`` fails until that file says ``mended``, and which
    names the file that failed; any ``bad`` file fails too."""
    from mergeset.base import ValidationOutcome

    def gate(worktree):
        held = {p.name: p.read_text().strip() for p in Path(worktree).glob("*.txt")}
        runs.append(sorted(n for n, text in held.items() if text != n))
        failing = [n for n, text in held.items() if text == "bad"]
        if held["b.txt"] != "mended" and len(runs) > 1:  # the base got lucky
            failing.append("b.txt")
        return ValidationOutcome(ok=not failing, failing_files=tuple(failing))

    gate.fingerprint = "flaky"
    return gate


def _two_and_a_fix(world, forge, *, fix="mended"):
    for n, (name, text) in enumerate(
        {"a": "one", "c": "three", "b": fix}.items(), start=1
    ):
        forge.add_pr(
            n,
            f"f{n}",
            world.branch(f"f{n}", {f"{name}.txt": text}),
            handed=f"2026-12-03T10:0{n}:00+00:00",
        )


def test_a_ready_change_that_edits_the_failing_test_goes_first(world, tmp_path):
    forge, runs = FakeForge(world), []
    _two_and_a_fix(world, forge)
    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _flaky(runs),
    }
    out, _ = run_tick(world, forge, tmp_path, **given)
    assert [x["id"] for x in out["landed"]] == ["#3"] and out["sent_back"] == []
    assert runs == [[], ["a.txt", "c.txt"], ["b.txt"]]  # no bisecting in between
    assert [h["id"] for h in out["held"]] == ["#1", "#2"]
    assert all("#3 edits" in h["why"] for h in out["held"])
    out, _ = run_tick(world, forge, tmp_path, **given)
    assert sorted(x["id"] for x in out["landed"]) == ["#1", "#2"]
    assert len(runs) == 4


def test_a_change_that_did_not_mend_it_has_one_turn(world, tmp_path):
    forge, runs = FakeForge(world), []
    _two_and_a_fix(world, forge, fix="still wrong")
    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _flaky(runs),
    }
    run_tick(world, forge, tmp_path, **given)
    alone = runs.count(["b.txt"])
    if "lander" not in forge.labels[3]:
        forge.labels[3].add("lander")  # handed off again as it was
    out, _ = run_tick(world, forge, tmp_path, **given)
    assert runs.count(["b.txt"]) == alone  # the search went on with the batch
    lines = (tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()
    assert ["fix_first" in json.loads(x) for x in lines] == [True, False]


def test_a_popular_test_file_does_not_starve_the_batch(world, tmp_path):
    """Five changes outside the batch edit the file that fails: one goes first."""
    forge, runs = FakeForge(world), []
    files = {n: {f"popular{n}.txt": "x"} for n in range(3, 8)}
    _numbered(world, forge, 7, files=files)

    def verdict(ids, _run):
        return 1 not in ids, [f"popular{n}.txt" for n in range(3, 8)]

    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _named_gate(verdict, runs),
    }
    # one goes first, the batch is searched, then the base is checked before the blame
    assert _until_done(world, forge, tmp_path, ticks=3, **given) == ["#1"]
    assert forge.prs[2]["state"] == "MERGED"


def test_a_tick_cut_short_does_not_use_up_the_fix_s_turn(world, tmp_path):
    forge, runs, loads = FakeForge(world), [], iter([0, 0, 0, 99])
    _two_and_a_fix(world, forge)
    given = {
        "settings": settings(world, batch=2, decompose=False, max_load=10),
        "validate": _flaky(runs),
    }
    out, _ = run_tick(world, forge, tmp_path, load=lambda: next(loads, 99), **given)
    assert out["state"] == "waiting" and not out["landed"]
    before = len(runs)
    out, _ = run_tick(world, forge, tmp_path, load=lambda: 0, **given)
    assert runs[before] == ["b.txt"] and [x["id"] for x in out["landed"]] == ["#3"]


def test_a_stack_s_parent_is_not_gated_alone_as_the_likely_fix(world, tmp_path):
    """3 edits the file that fails and needs 4, stacked on it: alone it would fail and
    be sent back, though the two pass together."""
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 4, on={4: 3}, files={3: {"flaky.txt": "x"}})

    def verdict(ids, _run):
        return (3 in ids) == (4 in ids) and (1 not in ids or 3 in ids), ["flaky.txt"]

    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _named_gate(verdict, runs),
    }
    run_tick(world, forge, tmp_path, **given)
    assert [3] not in runs and "Sent back" not in forge.said(3)


@pytest.mark.parametrize("tests", [7, True, None, "x", {"a": 1}])
def test_a_damaged_list_of_tests_never_stops_the_lander(world, tmp_path, tests):
    forge, runs = FakeForge(world), []
    _two_and_a_fix(world, forge)
    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _flaky(runs),
    }
    folder = tmp_path / "lander" / "o--app"
    folder.mkdir(parents=True)
    due = {"id": "#3", "head": forge.prs[3]["headRefOid"], "tests": tests}
    (folder / "state.json").write_text(json.dumps({"fix_first": {"next": due}}))
    out, _ = run_tick(world, forge, tmp_path, **given)
    assert [x["id"] for x in out["landed"]] == ["#3"]


def test_on_a_red_base_the_batch_that_stepped_aside_is_tried_too(world, tmp_path):
    """The likely fix is still due when the default branch turns red, and it is the
    oldest change that mends it."""
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 6)
    folder = tmp_path / "lander" / "o--app"
    folder.mkdir(parents=True)
    due = {"id": "#6", "head": forge.prs[6]["headRefOid"], "tests": []}
    (folder / "state.json").write_text(json.dumps({"fix_first": {"next": due}}))
    given = {
        "settings": settings(world, batch=2, decompose=False),
        "validate": _named_gate(lambda ids, k: 1 in ids, runs),
    }
    out, _ = run_tick(world, forge, tmp_path, **given)
    assert [x["id"] for x in out["landed"]] == ["#1", "#2"]


@pytest.mark.parametrize(
    "named, edited, found",
    [
        ("tests/test_a.py", "tests/test_a.py", True),
        ("/srv/w/tests/test_a.py", "tests/test_a.py", True),
        ("src/a.test.ts", "packages/x/src/a.test.ts", True),
        ("test_a.py", "tests/other_test_a.py", False),
        ("", "tests/test_a.py", False),
    ],
)
def test_the_file_that_failed_is_matched_by_whole_parts(named, edited, found):
    from types import SimpleNamespace

    outcome = SimpleNamespace(failing_files=(), failing_tests=(f"{named}::test_x",))
    change = SimpleNamespace(id="#1")
    got = lander.edits_failing_test(outcome, [change], files_of=lambda c: [edited])
    assert (got == (change, [edited])) if found else got is None


# --------------------------------------------------------------------------- found by an audit


def _push_to_main(world, name, text):
    """Somebody's own push to the default branch."""
    sh(world.work, "fetch", "-q", "origin")
    sh(world.work, "checkout", "-q", "-B", "someone", "origin/main")
    (world.work / name).write_text(text)
    sh(world.work, "add", "-A")
    sh(world.work, "commit", "-q", "-m", "someone")
    sh(world.work, "push", "-q", "origin", "someone:main")


@pytest.mark.parametrize("ends", ["during the tick", "after it"])
def test_a_merge_with_no_answer_is_settled_though_the_branch_moved_meanwhile(
    world, tmp_path, monkeypatch, ends
):
    """The batch is not rebased over a merge that may have landed: it was forgotten then,
    or sent back while it was still being merged."""
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge, asked = FakeForge(world), []
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real, ok = forge.squash, files_ok()

    def squash(number, **kw):
        asked.append(kw)
        if len(asked) > 1:
            raise lander.LanderError("gh: Merge already in progress (HTTP 405)")
        _push_to_main(world, "c.txt", "hotfix\n")
        raise lander.Unanswered("gh: The read operation timed out")

    def merge():
        if asked and forge.prs[1]["state"] == "OPEN":
            real(1, **asked[0])

    def gate(worktree):
        moved = (Path(worktree) / "c.txt").read_text() == "hotfix\n"
        if moved and ends == "during the tick":
            merge()
        return ok(worktree)

    gate.validator_fingerprint = "g"
    monkeypatch.setattr(forge, "squash", squash)
    run_tick(world, forge, tmp_path, validate=gate)
    merge()
    for _ in range(2):
        run_tick(world, forge, tmp_path, validate=gate)
    assert forge.said(1).count("**Landed**") == 1 and "Sent back" not in forge.said(1)
    assert forge.labels[1] == set()


def test_a_tick_in_which_the_branch_moved_is_no_failed_try_of_a_merge(
    world, tmp_path, monkeypatch
):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)
    forge, pushes = FakeForge(world), []
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def squash(number, **kw):
        pushes.append(1)
        _push_to_main(world, "c.txt", f"{len(pushes)}\n")
        raise lander.Unanswered("gh: The read operation timed out")

    monkeypatch.setattr(forge, "squash", squash)
    for _ in range(lander.MERGE_TICKS + 1):
        run_tick(world, forge, tmp_path)
    assert pushes and "Sent back" not in forge.said(1) and forge.labels[1] == {"lander"}


def test_a_child_waits_while_its_parents_unseen_merge_cannot_be_read(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)
    _stack(world, forge)
    back = lose_the_merge(forge, monkeypatch)
    run_tick(world, forge, tmp_path)
    assert forge.squashed == [1]
    out, _ = run_tick(
        world, forge, tmp_path
    )  # the queue can be listed, #1 cannot be read
    assert not out["sent_back"]
    assert [h["id"] for h in out["held"]] == ["#2"] and "#1" in out["held"][0]["why"]
    back()
    monkeypatch.undo()
    for _ in range(2):
        run_tick(world, forge, tmp_path)
    assert "Sent back" not in forge.said(2)
    assert "**Landed**" in forge.said(1) and "**Landed**" in forge.said(2)


def test_a_rider_pushed_to_since_the_unseen_squash_is_not_closed(
    world, tmp_path, monkeypatch
):
    """Its new commits are not in the squash: closing it would lose them."""
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"a.txt": "child\n"}, base="p")
    forge.add_pr(10, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(9, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    back = lose_the_merge(forge, monkeypatch, number=9)
    run_tick(world, forge, tmp_path)
    back()
    forge.prs[10]["headRefOid"] = world.branch("p", {"n.txt": "new\n"}, base="p")
    out, _ = run_tick(world, forge, tmp_path)
    assert "**Landed**" in forge.said(9) and 10 not in forge.closed
    assert "#10" not in [x["id"] for x in out["landed"]]


@pytest.mark.parametrize("own", [True, False])
def test_a_gate_that_fills_the_landers_own_disk_wedges_nothing(
    world, tmp_path, monkeypatch, own
):
    """The state cannot be written while what the gate left fills the disk: the lander's
    own temporary folder is emptied first, and in one it may not empty (``tmpdir``) the
    failure is still the machine's."""
    from crowsnest import gatehost

    disk = tmp_path / "disk"
    disk.mkdir()
    monkeypatch.setattr(gatehost, "ON_DISK", str(disk))
    monkeypatch.setattr(gatehost, "held_in_memory", lambda f: str(f) != str(disk))
    write = lander._update_state

    def full(folder, **fields):
        if any(disk.rglob("big")):
            raise OSError(28, "No space left on device")
        write(folder, **fields)

    monkeypatch.setattr(lander, "_update_state", full)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def gate(worktree):
        (Path(os.environ["TMPDIR"]) / "big").write_text("x")
        return _outcome("OSError: [Errno 28] No space left on device")

    gate.validator_fingerprint = "fills"
    given = settings(world) if own else settings(world, tmpdir=str(disk))
    out, _ = run_tick(world, forge, tmp_path, validate=gate, settings=given)
    assert out["state"] == "waiting", out
    assert "Sent back" not in forge.said(1)
    count = lander._machine_failures(
        tmp_path / "lander" / "o--app", now=datetime.now(timezone.utc)
    )
    assert count == (1 if own else 0)


def test_the_tries_on_a_red_base_tell_the_machine_from_the_code(world, tmp_path):
    """A candidate fix that failed for a full disk was not tried: the base stays open."""
    forge, tried = FakeForge(world), []
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))

    def gate(worktree):
        fixed = (Path(worktree) / "a.txt").read_text() == "one\n"
        tried.append("fix" if fixed else "base")
        return _outcome(VITEST_FULL_DISK if fixed else "assert 1 == 2")

    gate.validator_fingerprint = "red"
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert tried == ["base", "fix"]
    assert out["state"] == "waiting" and "disk" in out["waiting_on"], out
    assert not lander._read_state(tmp_path / "lander" / "o--app").get("red")


def test_room_on_the_disk_is_asked_for_before_each_gate_run(world, tmp_path, monkeypatch):
    from crowsnest import gatehost

    answers = iter(["", "the disk has 0.1 GB free (under 1)"])
    monkeypatch.setattr(gatehost, "room_problem", lambda *a, **kw: next(answers))
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    gate = _failing_gate("never run")
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert out["state"] == "waiting" and gate.runs == 0 and "0.1 GB" in out["note"]


@pytest.mark.parametrize("why", ["load", "disk"])
def test_a_batch_put_off_as_the_tick_starts_is_told_once(world, tmp_path, why):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    limit = {"max_load": 10} if why == "load" else {"min_free_gb": 1e9}
    for _ in range(3):
        out, _ = run_tick(
            world, forge, tmp_path, settings=settings(world, **limit), load=lambda: 99
        )
        assert out["state"] == "waiting"
    assert forge.said(1).count("**Still queued**") == 1


@pytest.mark.parametrize("why", ["load", "disk"])
def test_a_batch_put_off_while_the_state_cannot_be_written_says_nothing_twice(
    world, tmp_path, monkeypatch, why
):
    """The disk that holds the lander's state is full for the whole tick: the tick still
    ends, its status is written, and no comment goes out that could not be remembered."""

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(lander, "_update_state", full)
    monkeypatch.setattr(lander, "_append_run", full)
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    limit = {"max_load": 10} if why == "load" else {"min_free_gb": 1e9}
    for _ in range(3):
        out, _ = run_tick(
            world, forge, tmp_path, settings=settings(world, **limit), load=lambda: 99
        )
        assert out["state"] == "waiting", out
    assert "Still queued" not in forge.said(1)
    (status,) = read_all(queues_dir=tmp_path / "queues")
    assert status["state"] == "waiting"


@pytest.mark.parametrize("timeout", [120, 2])
def test_a_recheck_while_landing_does_not_read_as_a_stopped_lander(
    world, tmp_path, monkeypatch, timeout
):
    """Nor sooner than usual when the gate is quick."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    seen, ok = [], files_ok()

    def gate(worktree):
        (doc,) = read_all(queues_dir=tmp_path / "queues")
        seen.append((doc["state"], queues.STOPPED_AFTER * doc["interval_s"]))
        return ok(worktree)

    gate.validator_fingerprint = "g"
    moving = _moving_main(world, {"c.txt": "hotfix\n"})
    after, real = [], forge.squash

    def squash(number, **kwargs):  # the recheck is over: the usual time again
        late = datetime.now(timezone.utc) + timedelta(hours=1)
        (doc,) = read_all(queues_dir=tmp_path / "queues", now=late)
        after.append((doc["state"], doc["stopped"]))
        return real(number, **kwargs)

    monkeypatch.setattr(forge, "squash", squash)
    given = settings(world, timeout_minutes=timeout)
    run_tick(world, forge, tmp_path, validate=gate, analyze=moving, settings=given)
    late_s = {120: 3 * 3600, 2: 40 * 60}[timeout]
    assert seen[-1][0] == "landing" and seen[-1][1] > late_s
    assert after == [("landing", True)]


def test_a_disk_that_fills_while_landing_leaves_a_status_and_a_reply(
    world, tmp_path, monkeypatch
):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    real = forge.squash

    def full(*args, **kwargs):
        raise OSError(28, "No space left on device")

    def squash(number, **kwargs):
        monkeypatch.setattr(lander, "_update_state", full)
        monkeypatch.setattr(lander, "_append_run", full)
        return real(number, **kwargs)

    monkeypatch.setattr(forge, "squash", squash)
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"]
    assert "**Landed**" in forge.said(1)
    (status,) = read_all(queues_dir=tmp_path / "queues")
    assert status["state"] == out["state"] != "landing"


def test_what_a_gate_run_left_in_the_checkout_does_not_hold_the_queue_for_good(
    world, tmp_path, monkeypatch
):
    """Its tests passed and left big files beside the code: the next change still lands."""
    from crowsnest import gatehost

    ok, left = files_ok(), []

    def gate(worktree):
        if (Path(worktree) / "a.txt").read_text() == "one\n":
            left.append(Path(worktree) / "out" / "big.bin")
            left[-1].parent.mkdir(exist_ok=True)
            left[-1].write_text("x")
        return ok(worktree)

    gate.validator_fingerprint = "leaves"
    monkeypatch.setattr(
        gatehost,
        "room_problem",
        lambda *a, **kw: "the disk is full" if left and left[-1].exists() else "",
    )
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert [x["id"] for x in out["landed"]] == ["#1"] and left
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "two\n"}))
    out, _ = run_tick(world, forge, tmp_path, validate=gate)
    assert [x["id"] for x in out["landed"]] == ["#2"], out


def test_a_lander_that_dies_while_landing_reads_as_stopped_at_the_usual_time(
    world, tmp_path, monkeypatch
):
    """Only a recheck is given a gate run's time: a plain landing is not."""
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    seen, real = [], forge.squash

    def squash(number, **kwargs):
        late = datetime.now(timezone.utc) + timedelta(hours=1)
        (doc,) = read_all(queues_dir=tmp_path / "queues", now=late)
        seen.append((doc["state"], doc["stopped"]))
        return real(number, **kwargs)

    monkeypatch.setattr(forge, "squash", squash)
    run_tick(world, forge, tmp_path)
    assert seen == [("landing", True)]


def test_a_change_that_stepped_aside_and_landed_is_not_held(world, tmp_path):
    forge, runs = FakeForge(world), []
    _numbered(world, forge, 6)
    folder = tmp_path / "lander" / "o--app"
    folder.mkdir(parents=True)
    due = {"id": "#6", "head": forge.prs[6]["headRefOid"], "tests": ["t.py"]}
    (folder / "state.json").write_text(json.dumps({"fix_first": {"next": due}}))
    out, _ = run_tick(
        world,
        forge,
        tmp_path,
        settings=settings(world, batch=2, decompose=False),
        validate=_named_gate(lambda ids, k: 1 in ids, runs),
    )
    (doc,) = read_all(queues_dir=tmp_path / "queues")
    landed = {x["id"] for x in out["landed"]}
    assert landed == {"#1", "#2"}
    assert not landed & {h["id"] for h in [*out["held"], *doc["held"]]}


def test_a_part_that_leaves_out_another_that_passed_does_not_end_the_search():
    search = lander._Search(slow_s=0)

    def ran(verdict, *ids):
        search("evaluated", {"subset": ids, "verdict": verdict})

    ran("pass", "#1")
    ran("fail", "#1", "#2", "#3")
    ran("pass", "#2")  # landing it alone would have #1 run again
    with pytest.raises(lander._Proven):
        ran("pass", "#1", "#2")
