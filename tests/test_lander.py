"""The standing lander (#304), against real git repositories and a forge that squash-merges
into a bare ``origin`` the way the forge does: what ends up on the default branch must be
the tree that was validated, one commit per change, and every change gets its reply."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

pytest.importorskip("mergeset")

from mergeset import callable_validation

from crowsnest import lander
from crowsnest.config import LanderSettings
from crowsnest.queues import read_all


def sh(cwd, *args) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _mergeset_data(tmp_path, monkeypatch):
    monkeypatch.setenv("MERGESET_DATA_DIR", str(tmp_path / "mergeset"))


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
        self.vars = {lander.SWITCH_VARIABLE: lander.ON if on else lander.OFF}
        self.prs: dict[int, dict] = {}
        self.labels: dict[int, set] = {}
        self.comments_: dict[int, list] = {}
        self.deleted: list[str] = []
        self.retargeted: list[tuple] = []
        self.squashed: list[int] = []
        self.before_squash = None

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
        return dict(self.prs[number])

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

    def squash(self, number, *, head_sha, subject, body=""):
        if self.before_squash:
            self.before_squash(number)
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


def test_main_moving_during_validation_lands_nothing(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    def analyze(*a, **kw):
        result = real(*a, **kw)
        world.branch("hotfix", {"c.txt": "hotfix\n"})
        sh(
            world.origin,
            "update-ref",
            "refs/heads/main",
            sh(world.origin, "rev-parse", "hotfix"),
        )
        return result

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "waiting" and "moved" in out["waiting_on"]
    assert forge.squashed == [] and forge.labels[1] == {"lander"}


def test_a_head_pushed_during_validation_lands_nothing(world, tmp_path):
    forge = FakeForge(world)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}))
    from mergeset import analyze as real

    def analyze(*a, **kw):
        result = real(*a, **kw)
        forge.prs[1]["headRefOid"] = world.branch("f1", {"a.txt": "one, then more\n"})
        return result

    out, _ = run_tick(world, forge, tmp_path, analyze=analyze)
    assert out["state"] == "waiting" and "#1 changed" in out["waiting_on"]
    assert forge.squashed == []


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


def test_a_stack_lands_parent_first_and_the_child_is_retargeted(world, tmp_path):
    forge = FakeForge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {"b.txt": "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "landed", out
    assert forge.squashed == [1, 2]
    assert (2, "main") in forge.retargeted
    assert (
        world.file_on_main("a.txt") == "parent" and world.file_on_main("b.txt") == "child"
    )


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


def test_a_dry_run_measures_a_repository_not_yet_enrolled_and_writes_nothing(world, tmp_path):
    forge = FakeForge(world, on=False)
    forge.add_pr(1, "f1", world.branch("f1", {"a.txt": "one\n"}), label=False)
    forge.add_pr(2, "f2", world.branch("f2", {"b.txt": "bad\n"}), label=False)
    before = world.main()
    out, told = run_tick(world, forge, tmp_path, dry_run=True, only=[1, 2])
    assert out["state"] == "dry-run" and out["would_land"] == ["#1"]
    assert out["would_send_back"][0]["id"] == "#2" and "fails validation alone" in out["would_send_back"][0]["why"]
    assert world.main() == before and forge.squashed == [] and told == []
    assert forge.comments_ == {1: [], 2: []} and forge.labels == {1: set(), 2: set()}
    assert read_all(queues_dir=tmp_path / "queues") == []
    row = json.loads((tmp_path / "lander" / "o--app" / "runs.jsonl").read_text().splitlines()[-1])
    assert row["dry_run"] is True and row["would_land"] == ["#1"]
