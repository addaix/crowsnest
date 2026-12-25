"""The forge fails around a merge or a reply (#848): whatever call is lost, a change that is
good lands once and is told so once, one that is bad is sent back once and told why, and no
reply is given twice."""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("mergeset")

from mergeset import callable_validation
from test_lander import (  # noqa: F401
    FakeForge,
    _mergeset_data,
    run_tick,
    settings,
    sh,
    world,
)

from crowsnest import lander
from crowsnest.__main__ import _lander_line

CALLS = [
    "variable",
    "set_variable",
    "default_branch",
    "queued",
    "pr",
    "comments",
    "remove_label",
    "comment",
    "retarget",
    "children",
    "close",
    "squash",
    "delete_branch",
]


class Killed(BaseException):
    """The lander's process ends."""


class Forge(FakeForge):
    """A forge that deletes a branch for good, and bases only an open change anew."""

    def delete_branch(self, branch):
        super().delete_branch(branch)
        sh(self.world.origin, "update-ref", "-d", f"refs/heads/{branch}")

    def retarget(self, number, base):
        if self.prs[number]["state"] != "OPEN":
            raise lander.LanderError("gh: Cannot change the base of it (HTTP 422)")
        super().retarget(number, base)


class Faulty:
    """``forge``, whose calls ``fault(n, name, args)`` may fail: ``"before"`` it is done,
    ``"after"`` (done, and the answer lost), or ``"killed"`` after it."""

    def __init__(self, forge, fault):
        self.forge, self.fault, self.calls = forge, fault, []

    def __getattr__(self, name):
        real = getattr(self.forge, name)
        if name not in CALLS:
            return real

        def call(*args, **kwargs):
            self.calls.append((name, args))
            how = self.fault(len(self.calls), name, args)
            if how == "before":
                raise lander.Unanswered("gh: error connecting to api.example.com")
            out = real(*args, **kwargs)
            if how == "after":
                raise lander.Unanswered("gh: The read operation timed out")
            if how == "killed":
                raise Killed
            return out

        return call


def once(what, *number, how="before"):
    """Fail the first call of ``what`` (about ``number``, when it is given)."""
    left = [1]

    def fault(n, name, args):
        if name == what and args[: len(number)] == number and left:
            left.pop()
            return how
        return ""

    return fault


def make_world(folder):
    """The ``world`` fixture as a function: a sweep needs a new one for each call."""
    fixture = world
    if hasattr(fixture, "__wrapped__"):
        return fixture.__wrapped__(folder)
    return fixture.__pytest_wrapped__.obj(folder)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    monkeypatch.setattr(lander, "SQUASH_RETRY_S", 0)


def stacked(world, *, one_squash=False):
    """#2 stacked on #1; with ``one_squash`` it rewrites its lines, so both land as one."""
    forge = Forge(world)
    parent = world.branch("p", {"a.txt": "parent\n"})
    child = world.branch("c", {("a.txt" if one_squash else "b.txt"): "child\n"}, base="p")
    forge.add_pr(1, "p", parent, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", child, base="p", handed="2026-12-03T10:02:00+00:00")
    return forge


def one(world, text="one\n"):
    forge = Forge(world)
    head = world.branch("f1", {"a.txt": text})
    forge.add_pr(1, "f1", head, handed="2026-12-03T10:01:00+00:00")
    return forge


def tick(world, forge, tmp_path, **kw):
    try:
        return run_tick(world, forge, tmp_path, **kw)
    except Killed:
        return {}, []


def settled(world, forge, tmp_path, ticks=4, **kw):
    """What the next ticks do, with a forge that answers."""
    return [run_tick(world, forge, tmp_path, **kw)[0] for _ in range(ticks)]


def landed_once(forge, *numbers):
    for n in numbers:
        said = forge.said(n)
        assert said.count("**Landed**") == 1 and "Sent back" not in said, (n, said)
        assert forge.labels[n] == set() and forge.prs[n]["state"] != "OPEN", n


# ------------------------------------------------------------- after an answered merge


@pytest.mark.parametrize("one_squash", [False, True])
@pytest.mark.parametrize("ends", ["unreachable", "killed"])
def test_a_run_that_ends_right_after_a_merge_blames_no_change(
    world,
    tmp_path,
    monkeypatch,
    ends,
    one_squash,
):
    forge = stacked(world, one_squash=one_squash)
    down, real_git = [], lander.git

    def fault(n, name, args):
        if down:
            return "before"
        if name == "squash":
            down.append(1)
            return "killed" if ends == "killed" else ""
        return ""

    def git(checkout, *args):
        if down and args[0] == "fetch":
            raise lander.LanderError("could not read from remote repository")
        return real_git(checkout, *args)

    monkeypatch.setattr(lander, "git", git)
    tick(world, Faulty(forge, fault), tmp_path)
    assert len(forge.squashed) == 1 and "Landed" not in forge.said(1) + forge.said(2)
    down.clear()
    monkeypatch.setattr(lander, "git", real_git)
    settled(world, forge, tmp_path)
    landed_once(forge, 1, 2)
    assert forge.squashed == ([2] if one_squash else [1, 2])
    assert world.file_on_main("a.txt" if one_squash else "b.txt") == "child"


# ------------------------------------------------------- a stack that lands as one squash


@pytest.mark.parametrize("how", ["before", "after"])
@pytest.mark.parametrize("what", ["squash", "retarget"])
def test_a_stack_whose_merge_failed_is_a_stack_at_the_next_tick(
    world,
    tmp_path,
    what,
    how,
):
    if (what, how) == ("squash", "after"):
        fault = once("squash", how="after")
    else:  # every try of this tick

        def fault(n, name, args):
            return how if name == what else ""

    forge = stacked(world, one_squash=True)
    out, _ = tick(world, Faulty(forge, fault), tmp_path)
    assert not out["sent_back"], out
    settled(world, forge, tmp_path)
    landed_once(forge, 1, 2)
    assert forge.squashed == [2] and world.file_on_main("a.txt") == "child"


def test_a_base_that_cannot_be_set_back_holds_the_stack(world, tmp_path):
    forge = stacked(world, one_squash=True)
    tick(
        world,
        Faulty(forge, lambda n, name, a: "before" if name == "squash" else ""),
        tmp_path,
    )
    assert forge.prs[2]["baseRefName"] == "main"
    out, _ = tick(world, Faulty(forge, once("retarget", 2)), tmp_path)
    assert {h["id"] for h in out["held"]} == {"#1", "#2"} and not out["sent_back"]
    settled(world, forge, tmp_path)
    landed_once(forge, 1, 2)


def test_a_stack_the_forge_refuses_is_sent_back_on_its_own_base(world, tmp_path):
    forge = stacked(world, one_squash=True)
    forge.refuse[2] = "gh api failed: gh: Not mergeable (HTTP 405)"
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["sent_back"]] == ["#2"]
    assert forge.prs[2]["baseRefName"] == "p" and "Its base" not in forge.said(2)


def test_a_person_who_moves_the_base_later_is_not_contradicted(world, tmp_path):
    forge = stacked(world, one_squash=True)
    lost = Faulty(forge, lambda n, name, a: "before" if name == "squash" else "")
    tick(world, lost, tmp_path)
    waiting = replace(settings(world), min_batch=9, wait_minutes=1e9)
    run_tick(world, forge, tmp_path, settings=waiting)
    assert forge.prs[2]["baseRefName"] == "p"
    forge.prs[2]["baseRefName"] = "main"
    run_tick(world, forge, tmp_path, settings=waiting)
    assert forge.prs[2]["baseRefName"] == "main"


# ------------------------------------------------------------- what the forge says again


def test_a_refused_merge_that_is_done_is_told_as_landed(world, tmp_path):
    """The forge says no because it merged it before: it is asked what the change is."""
    forge = one(world)
    real = forge.squash

    def squash(number, **kwargs):
        real(number, **kwargs)
        raise lander.LanderError("gh: Pull Request already merged (HTTP 405)")

    forge.squash = squash
    settled(world, forge, tmp_path, ticks=2)
    landed_once(forge, 1)


def test_a_merge_that_cannot_be_read_is_never_given_up(world, tmp_path):
    """The last try before it is sent back: it may be merged, so it is held."""
    forge = one(world)

    def lost(n, name, args):
        return "before" if name == "squash" else ""

    for _ in range(lander.MERGE_TICKS - 1):
        tick(world, Faulty(forge, lost), tmp_path)
    tries = []

    def unread(n, name, args):
        tries.extend([1] if name == "squash" else [])
        reads = len(tries) > lander.SQUASH_RETRIES and name == "pr"
        return "before" if name == "squash" or reads else ""

    out, _ = tick(world, Faulty(forge, unread), tmp_path)
    assert not out["sent_back"] and [h["id"] for h in out["held"]] == ["#1"]
    settled(world, forge, tmp_path, ticks=1)
    landed_once(forge, 1)


def test_a_change_read_open_whose_squash_is_there_waits(world, tmp_path):
    """The forge has not caught up with its own merge."""
    forge = one(world)
    tick(world, Faulty(forge, once("squash", how="killed")), tmp_path)
    forge.prs[1]["state"] = "OPEN"
    out, _ = run_tick(world, forge, tmp_path)
    assert [h["id"] for h in out["held"]] == ["#1"] and not out["sent_back"]
    assert forge.squashed == [1]
    forge.prs[1]["state"] = "MERGED"
    settled(world, forge, tmp_path, ticks=2)
    landed_once(forge, 1)


# ------------------------------------------------------------------------ the replies


@pytest.mark.parametrize("how", ["before", "after", "killed"])
@pytest.mark.parametrize("what", ["remove_label", "comment"])
@pytest.mark.parametrize("good", [True, False])
def test_a_lost_reply_is_given_once(world, tmp_path, what, how, good):
    forge = one(world, "one\n" if good else "bad\n")
    _, told = tick(world, Faulty(forge, once(what, how=how)), tmp_path)
    for _ in range(3):
        told = [*told, *run_tick(world, forge, tmp_path)[1]]
    word = "**Landed**" if good else "**Sent back**"
    assert forge.said(1).count(word) == 1 and forge.labels[1] == set()
    assert not lander._read_state(tmp_path / "lander" / "o--app")["owed"]
    if how != "killed":  # which may end between the two
        assert len(told) == 1
    assert world.file_on_main("a.txt") == ("one" if good else "a.txt")


def test_a_change_handed_off_again_is_judged_again_not_answered_late(
    world,
    tmp_path,
):
    forge = one(world, "bad\n")
    tick(world, Faulty(forge, once("comment")), tmp_path)
    assert "Sent back" not in forge.said(1)
    forge.prs[1]["headRefOid"] = world.branch("f1", {"a.txt": "mended\n"})
    forge.labels[1].add(lander.LABEL)
    settled(world, forge, tmp_path)
    landed_once(forge, 1)


def test_the_same_reason_after_another_hand_off_is_said_again(world, tmp_path):
    forge = one(world, "bad\n")
    run_tick(world, forge, tmp_path)
    forge.labels[1].add(lander.LABEL)
    forge.comments_[1].append(f"{lander.HANDOFF_MARK} session=s1 at=x -->")
    tick(world, Faulty(forge, once("comment")), tmp_path)
    settled(world, forge, tmp_path, ticks=2)
    assert forge.said(1).count("**Sent back**") == 2


def test_a_reply_that_can_never_be_given_is_forgotten_in_the_end(world, tmp_path):
    forge = one(world, "bad\n")
    folder = tmp_path / "lander" / "o--app"
    mute = Faulty(forge, lambda n, name, a: "before" if name == "comment" else "")
    tick(world, mute, tmp_path)
    out, _ = tick(world, mute, tmp_path)
    assert out["settle_errors"] and out["state"] == "idle"
    assert "still owed: #1: " in _lander_line(out)
    owed = lander._read_state(folder)["owed"]
    owed["#1"]["unread_since"] = "2026-01-01T00:00:00+00:00"
    lander._update_state(folder, owed=owed)
    tick(world, mute, tmp_path)
    assert not lander._read_state(folder)["owed"]


def test_a_branch_with_a_change_still_based_on_it_is_not_deleted(world, tmp_path):
    forge = one(world)
    tick(world, Faulty(forge, once("children")), tmp_path)
    assert forge.deleted == [] and "**Landed**" in forge.said(1)
    out, _ = settled(world, forge, tmp_path, ticks=2)
    assert "answered late #1" in _lander_line(out)
    assert forge.deleted == ["f1"]
    landed_once(forge, 1)


def test_what_was_pushed_to_since_it_landed_inside_another_stays_open(world, tmp_path):
    forge = stacked(world, one_squash=True)
    tick(world, Faulty(forge, once("comment", 2, how="killed")), tmp_path)
    assert forge.squashed == [2] and forge.prs[1]["state"] == "OPEN"
    forge.prs[1]["headRefOid"] = world.branch("p", {"c.txt": "more\n"}, base="p")
    run_tick(world, forge, tmp_path)
    assert forge.closed == [] and "Landed" not in forge.said(1)
    assert "p" not in forge.deleted


def test_a_dry_run_owes_nothing(world, tmp_path):
    forge = one(world)
    forge.prs[1]["isDraft"] = True
    run_tick(world, forge, tmp_path, dry_run=True)
    assert not lander._read_state(tmp_path / "lander" / "o--app").get("owed")


# ------------------------------------------------------------------- each call in turn


def _bad_beside_a_stack(world):
    forge = stacked(world)
    head = world.branch("f3", {"c.txt": "bad\n"})
    forge.add_pr(3, "f3", head, handed="2026-12-03T10:03:00+00:00")
    return forge


@pytest.mark.parametrize("how", ["before", "after", "killed"])
@pytest.mark.parametrize("part", range(4))
def test_whichever_call_fails_each_change_gets_its_own_answer(
    tmp_path_factory,
    request,
    monkeypatch,
    part,
    how,
):
    """The calls of one tick from its first merge on, one failing at a time."""
    make = (
        world.__wrapped__
        if hasattr(world, "__wrapped__")
        else world.__pytest_wrapped__.obj
    )
    tried = 0
    for n in range(part, 200, 4):
        folder = tmp_path_factory.mktemp(f"call{part}")
        monkeypatch.setenv("MERGESET_DATA_DIR", str(folder / "mergeset"))
        here = make(folder)
        forge, merges = _bad_beside_a_stack(here), []

        def fault(_, name, args, at=n, merges=merges):
            if name == "squash" or merges:
                merges.append(name)
            return how if len(merges) == at + 1 else ""

        tick(here, Faulty(forge, fault), folder)
        if len(merges) <= n:
            break
        tried += 1
        settled(here, forge, folder, ticks=4)
        landed_once(forge, 1, 2)
        said = forge.said(3)
        assert said.count("**Sent back**") == 1 and "Landed" not in said, (n, merges[n])
        assert forge.squashed == [1, 2] and forge.labels[3] == set(), (n, merges[n])
    assert tried


@pytest.mark.parametrize("how", ["before", "killed"])
@pytest.mark.parametrize("ends", ["killed", "unreachable"])
def test_whichever_call_fails_after_a_landing_that_was_cut_short(
    tmp_path_factory, monkeypatch, ends, how
):
    """Two faults: a stack landed as one squash and nothing more was done, then one call of
    the next tick. No change is judged against its own squash."""
    make, tried = world.__wrapped__ if hasattr(world, "__wrapped__") else world.__pytest_wrapped__.obj, 0  # fmt: skip
    for n in range(1, 200):
        folder = tmp_path_factory.mktemp("cut")
        monkeypatch.setenv("MERGESET_DATA_DIR", str(folder / "mergeset"))
        here, down = make(folder), []
        forge = stacked(here, one_squash=True)

        def first(_, name, args, down=down):
            if down:
                return "before"
            if name == ("children" if ends == "killed" else "squash"):
                down.append(1)
                return "killed" if ends == "killed" else ""
            return ""

        tick(here, Faulty(forge, first), folder)
        assert forge.squashed == [2]
        second = Faulty(forge, lambda k, name, args, n=n: how if k == n else "")
        tick(here, second, folder)
        settled(here, forge, folder, ticks=3)
        landed_once(forge, 1, 2)
        assert forge.squashed == [2]
        if len(second.calls) < n:
            break
        tried += 1
    assert tried > 5


# ------------------------------------------- what the forge will not do, and what people do


def _will_not_move(forge, *numbers):
    real = forge.retarget

    def retarget(number, base):
        if number in numbers:
            raise lander.LanderError("gh: one from that head exists already (HTTP 422)")
        real(number, base)

    forge.retarget = retarget


def test_a_change_the_forge_will_not_move_is_told_at_once(world, tmp_path):
    forge = stacked(world)
    forge.labels[2].clear()
    _will_not_move(forge, 2)
    run_tick(world, forge, tmp_path)
    forge.labels[2].add(lander.LABEL)
    out, _ = run_tick(world, forge, tmp_path)
    assert not out["held"] and "it is based on `p`" in forge.said(2)
    assert not lander._read_state(tmp_path / "lander" / "o--app")["owed"]


def test_a_change_that_cannot_be_moved_does_not_stop_the_one_beside_it(world, tmp_path):
    forge = stacked(world)
    head = world.branch("x", {"c.txt": "x\n"}, base="p")
    forge.add_pr(9, "x", head, base="p", label=False)
    forge.labels[2].clear()
    _will_not_move(forge, 9)
    real = forge.children
    forge.children = lambda branch: sorted(real(branch), reverse=True)
    run_tick(world, forge, tmp_path)
    forge.labels[2].add(lander.LABEL)
    settled(world, forge, tmp_path, ticks=2)
    landed_once(forge, 1, 2)
    assert "p" not in forge.deleted


def test_a_change_whose_move_was_lost_waits_for_it(world, tmp_path):
    forge = stacked(world)
    forge.labels[2].clear()
    lost = Faulty(forge, lambda n, name, a: "before" if name == "retarget" else "")
    tick(world, lost, tmp_path)
    forge.labels[2].add(lander.LABEL)
    out, _ = tick(world, lost, tmp_path)
    assert [h["id"] for h in out["held"]] == ["#2"] and "landed" in out["held"][0]["why"]
    settled(world, forge, tmp_path, ticks=2)
    landed_once(forge, 1, 2)


def test_a_branch_name_used_again_is_somebodys_new_work(world, tmp_path):
    """#1 landed and its reply was lost; the same branch then holds #5, and #6 is on it."""
    forge = one(world)
    tick(world, Faulty(forge, once("comment")), tmp_path)
    assert forge.deleted == ["f1"]
    sh(world.work, "fetch", "-q", "-p", "origin")
    head = world.branch("f1", {"b.txt": "not handed off\n"})
    forge.add_pr(5, "f1", head, label=False)
    above = world.branch("f6", {"c.txt": "six\n"}, base="f1")
    forge.add_pr(6, "f6", above, base="f1", handed="2026-12-03T11:01:00+00:00")
    settled(world, forge, tmp_path, ticks=2)
    landed_once(forge, 1)
    assert forge.prs[6]["baseRefName"] == "f1" and forge.squashed == [1]
    assert forge.deleted == ["f1"] and world.file_on_main("b.txt") != "not handed off"


def test_a_branch_that_cannot_be_deleted_is_let_be(world, tmp_path):
    forge = one(world)

    def no(branch):
        raise lander.LanderError("gh: Cannot delete this protected branch (HTTP 422)")

    forge.delete_branch = no
    out, _ = run_tick(world, forge, tmp_path)
    assert out["landed"][0]["cleanup_errors"]
    head = world.branch("n7", {"c.txt": "7\n"}, base="f1")
    forge.add_pr(7, "n7", head, base="f1", label=False)
    out, _ = run_tick(world, forge, tmp_path)
    assert forge.retargeted == [] and "settle_errors" not in out


def _merge_lost(world, tmp_path):
    """#2 on #1, one squash that never went through: #2 is based on main meanwhile."""
    forge = stacked(world, one_squash=True)
    lost = Faulty(forge, lambda n, name, a: "before" if name == "squash" else "")
    tick(world, lost, tmp_path)
    assert forge.prs[2]["baseRefName"] == "main" and forge.squashed == []
    return forge


def test_what_a_person_closed_does_not_land_with_the_change_above_it(world, tmp_path):
    forge = _merge_lost(world, tmp_path)
    forge.close(1)
    forge.labels[1].clear()
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and "it is based on `p`" in forge.said(2)


def test_nor_when_its_branch_is_gone(world, tmp_path):
    forge = _merge_lost(world, tmp_path)
    forge.close(1)
    forge.labels[1].clear()
    _will_not_move(forge, 2)
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and forge.said(2).count("Sent back") == 1
    assert "it holds the commits of #1" in forge.said(2)


def test_a_change_taken_out_gets_its_base_back(world, tmp_path):
    forge = _merge_lost(world, tmp_path)
    forge.labels[2].clear()
    waiting = replace(settings(world), min_batch=9, wait_minutes=1e9)
    run_tick(world, forge, tmp_path, settings=waiting)
    assert forge.prs[2]["baseRefName"] == "p" and "Sent back" not in forge.said(2)
    forge.labels[2].add(lander.LABEL)
    settled(world, forge, tmp_path)
    landed_once(forge, 1, 2)


def test_a_change_its_author_took_off_the_stack_stays_off_it(world, tmp_path):
    forge = _merge_lost(world, tmp_path)
    forge.labels[1].clear()
    forge.prs[2]["headRefOid"] = world.branch("c", {"b.txt": "alone\n"})
    forge.comments_[2].append(f"{lander.HANDOFF_MARK} session=s2 at=2026-12-03T11:00:00+00:00 -->")  # fmt: skip
    settled(world, forge, tmp_path)
    landed_once(forge, 2)
    assert forge.prs[1]["state"] == "OPEN"


def test_one_pushed_to_and_still_on_the_stack_goes_back_on_it(world, tmp_path):
    forge = _merge_lost(world, tmp_path)
    forge.labels[1].clear()
    forge.prs[2]["headRefOid"] = world.branch("c", {"b.txt": "more\n"}, base="p")
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and "it is based on `p`" in forge.said(2)


def test_a_note_a_full_disk_refused_is_written_when_the_merge_is_lost(
    world, tmp_path, monkeypatch
):
    real, hit = lander._update_state, []

    def full(folder, **changes):
        if "unmerged" in changes and not hit:
            hit.append(1)
            raise OSError(28, "No space left on device")
        return real(folder, **changes)

    monkeypatch.setattr(lander, "_update_state", full)
    forge = _merge_lost(world, tmp_path)
    assert hit
    settled(world, forge, tmp_path)
    landed_once(forge, 1, 2)


def test_a_late_reason_says_which_hand_off_it_is_of(world, tmp_path):
    forge = one(world, "bad\n")
    tick(world, Faulty(forge, once("comment")), tmp_path)
    # handed off again, before the next tick, and out of the queue all the same
    _handed_again(forge, 1)
    settled(world, Faulty(forge, once("comment", how="after")), tmp_path, ticks=2)
    assert forge.said(1).count("Said of an earlier hand-off than the last one") == 1


def test_the_same_reason_after_a_label_put_on_by_hand_is_said_again(world, tmp_path):
    forge = one(world, "bad\n")
    run_tick(world, forge, tmp_path)
    forge.labels[1].add(lander.LABEL)
    tick(world, Faulty(forge, once("comment")), tmp_path)
    settled(world, forge, tmp_path, ticks=2)
    assert forge.said(1).count("**Sent back**") == 2


@pytest.mark.parametrize("answered", [True, False])
def test_a_base_that_stays_moved_is_said(world, tmp_path, answered):
    """The merge was refused, or never answered, and the base is not set back."""
    forge = stacked(world, one_squash=True)
    if answered:
        forge.refuse[2] = "gh: Not mergeable (HTTP 405)"
        real = forge.retarget

        def retarget(number, base):
            if base == "p":
                raise lander.LanderError("gh: no such branch (HTTP 422)")
            real(number, base)

        forge.retarget = retarget
    lost = Faulty(forge, lambda n, name, a: "before" if name == "squash" else "")
    for _ in range(lander.MERGE_TICKS):
        tick(world, forge if answered else lost, tmp_path)
    assert "Its base was `p`: set it back first." in forge.said(2)


def test_the_queue_is_what_the_changes_say_of_themselves():
    """The forge's index still lists one that was closed, and one whose label is off."""

    def pr(n, state="OPEN", label=lander.LABEL):
        return {"number": n, "state": state, "labels": [{"name": label}]}

    listed = [pr(1), pr(2, state="CLOSED"), pr(3, label="other"), {**pr(4), "labels": []}]
    forge = lander.GhForge("o/app", run=lambda argv, **kw: json.dumps(listed))
    assert [p["number"] for p in forge.queued(lander.LABEL)] == [1]


# ---------------------------------------------------------------- the gate's checkout


def _gate_checkout(world, where: Path) -> Path:
    """Its ``index.lock``, where a killed git leaves it."""
    lock = Path(sh(where, "rev-parse", "--git-path", "index.lock"))
    return lock if lock.is_absolute() else where / lock


def test_a_checkout_git_cannot_make_is_no_red_branch(world, tmp_path):
    forge = one(world)
    where = tmp_path / "lander" / "o--app" / "worktree"
    where.parent.mkdir(parents=True)
    sh(world.checkout, "worktree", "add", "-q", "--detach", str(where), "origin/main")
    lock = _gate_checkout(world, where)
    lock.write_text("")
    out, _ = run_tick(world, forge, tmp_path)
    assert out["state"] == "waiting" and "could not be made" in out["note"], out
    assert str(tmp_path) in out["checkout_error"]
    assert str(tmp_path) not in forge.said(1) and "Still queued" in forge.said(1)
    assert not lander._read_state(tmp_path / "lander" / "o--app").get("red")
    lock.unlink()  # there is room again: nothing to wait for
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"]


def test_a_lock_a_dead_git_left_is_cleared(world, tmp_path):
    forge = one(world)
    where = tmp_path / "lander" / "o--app" / "worktree"
    where.parent.mkdir(parents=True)
    sh(world.checkout, "worktree", "add", "-q", "--detach", str(where), "origin/main")
    lock = _gate_checkout(world, where)
    lock.write_text("")
    before = time.time() - lander.STALE_LOCK_S - 60
    os.utime(lock, (before, before))
    out, _ = run_tick(world, forge, tmp_path)
    assert [x["id"] for x in out["landed"]] == ["#1"], out


def test_a_fix_whose_checkout_failed_is_tried_again_on_a_red_branch(
    world,
    tmp_path,
):
    """The base fails its gate, then the checkout of the change that mends it fails."""
    forge = one(world, "mended\n")
    where = tmp_path / "lander" / "o--app" / "worktree"
    locks = []

    def gate(tree):
        if (Path(tree) / "a.txt").read_text() == "mended\n":
            return True
        if not locks:
            locks.append(_gate_checkout(world, Path(tree)))
            locks[0].write_text("")
        return False

    gate.fingerprint = "red-until-mended"
    from mergeset import callable_validation

    validate = callable_validation(gate)
    out, _ = run_tick(world, forge, tmp_path, validate=validate)
    assert out["state"] == "waiting" and where.exists(), out
    locks[0].unlink()
    out, _ = run_tick(world, forge, tmp_path, validate=validate)
    assert [x["id"] for x in out["landed"]] == ["#1"], out


def test_an_error_of_another_gate_says_nothing_of_this_one(world, tmp_path):
    """The log of the gate's runs is kept by checkout, whichever gate asked."""
    from mergeset import Change, analyze
    from mergeset.validation import FINGERPRINT_ATTR
    from test_lander import files_ok

    sh(world.work, "checkout", "-q", "main")
    (world.work / "c.txt").write_text("bad\n")
    sh(world.work, "commit", "-qam", "red")
    sh(world.work, "push", "-q", "origin", "main")
    forge = one(world)
    assert run_tick(world, forge, tmp_path)[0]["state"] == "base-red"
    other = files_ok(forbidden=("zzz",))
    setattr(other, FINGERPRINT_ATTR, "another command")
    (tmp_path / "no-checkout").mkdir()
    analyze(
        str(world.checkout),
        [Change(id="#1", head=forge.prs[1]["headRefOid"], base="origin/main")],
        base="origin/main",
        check_base=True,
        base_failure="report",
        validate=other,
        reuse_worktree=str(tmp_path / "no-checkout"),
        use_ci_status=False,
    )
    head = world.branch("f2", {"c.txt": "mended\n"})
    forge.add_pr(2, "f2", head, handed="2026-12-03T10:02:00+00:00")
    settled(world, forge, tmp_path, ticks=3)
    assert 2 in forge.squashed


# --- what the second round of review found


def _handed_again(forge, number, at="2026-12-04T10:00:00+00:00"):
    forge.comments_[number].append(f"{lander.HANDOFF_MARK} session=s1 at={at} -->")


@pytest.mark.parametrize("closed", [False, True])
def test_a_change_does_not_land_with_the_old_commits_of_the_one_below(
    world, tmp_path, closed
):
    """#1 was taken out and written anew: #2 still holds what it was."""
    forge = _merge_lost(world, tmp_path)
    forge.labels[1].clear()
    if closed:
        forge.close(1)
    forge.prs[1]["headRefOid"] = world.branch("p", {"c.txt": "reworked\n"})
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and forge.said(2).count("Sent back") == 1


@pytest.mark.parametrize("what", ["remove_label", "comments", "retarget"])
@pytest.mark.parametrize("how", ["before", "killed"])
def test_one_that_cannot_go_back_does_not_land_when_a_call_is_lost(
    world, tmp_path, what, how
):
    forge = _merge_lost(world, tmp_path)
    forge.close(1)
    forge.labels[1].clear()
    _will_not_move(forge, 2)
    tick(world, Faulty(forge, once(what, how=how)), tmp_path)
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and forge.said(2).count("Sent back") == 1


@pytest.mark.parametrize("queued", [False, True])
def test_one_that_cannot_go_back_is_refused_at_every_hand_off(world, tmp_path, queued):
    forge = _merge_lost(world, tmp_path)
    forge.close(1)
    forge.labels[1].clear()
    if not queued:
        forge.labels[2].clear()
    _will_not_move(forge, 2)
    settled(world, forge, tmp_path, ticks=2)
    assert forge.said(2).count("Sent back") == queued
    out, _ = run_tick(world, forge, tmp_path)
    assert "settle_errors" not in out  # said once, then nothing until it is handed off
    forge.labels[2].add(lander.LABEL)
    _handed_again(forge, 2)
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and forge.said(2).count("Sent back") == 1 + queued
    # its author takes them out: it is a change like another
    forge.prs[2]["headRefOid"] = world.branch("c", {"b.txt": "alone\n"})
    forge.labels[2].add(lander.LABEL)
    _handed_again(forge, 2, at="2026-12-05T10:00:00+00:00")
    settled(world, forge, tmp_path)
    assert forge.squashed == [2] and forge.said(2).count("**Landed**") == 1
    assert not lander._read_state(tmp_path / "lander" / "o--app").get("unmerged")


def test_one_refused_whose_base_stays_moved_does_not_land_later(world, tmp_path):
    forge = stacked(world, one_squash=True)
    forge.refuse[2] = "gh: Not mergeable (HTTP 405)"
    real = forge.retarget

    def retarget(number, base):
        if base == "p":
            raise lander.LanderError("gh: no such branch (HTTP 422)")
        real(number, base)

    forge.retarget = retarget
    run_tick(world, forge, tmp_path)
    assert "set it back first" in forge.said(2)
    forge.refuse.clear()
    forge.close(1)
    forge.labels[1].clear()
    forge.labels[2].add(lander.LABEL)
    _handed_again(forge, 2)
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and "it holds the commits of #1" in forge.said(2)


def test_nor_when_the_commits_of_the_one_below_are_nowhere(world, tmp_path, monkeypatch):
    """#1 was pushed to, closed and its branch deleted, all between two ticks."""
    forge = _merge_lost(world, tmp_path)
    forge.prs[1]["headRefOid"] = world.branch("p", {"c.txt": "more\n"}, base="p")
    sh(world.origin, "update-ref", "-d", "refs/heads/p")
    forge.close(1)
    forge.labels[1].clear()
    settled(world, forge, tmp_path, ticks=2)
    real = lander._now
    monkeypatch.setattr(lander, "_now", lambda: real() + timedelta(days=8))
    settled(world, forge, tmp_path)
    assert forge.squashed == [] and forge.said(2).count("Sent back") == 1


@pytest.mark.parametrize("fault", ["none", "comment lost", "killed"])
def test_a_mend_handed_off_while_the_old_one_is_judged_stays_queued(
    world, tmp_path, fault
):
    forge = one(world, "bad\n")

    def gate(tree):
        bad = (Path(tree) / "a.txt").read_text() == "bad\n"
        if bad and len(forge.comments_[1]) == 1:
            forge.prs[1]["headRefOid"] = world.branch("f1", {"a.txt": "mended\n"})
            _handed_again(forge, 1)
        return not bad

    gate.fingerprint = "not-bad"
    validate = callable_validation(gate)
    how = {
        "none": lambda *a: "",
        "comment lost": once("comment"),
        "killed": once("remove_label", how="killed"),
    }[fault]
    tick(world, Faulty(forge, how), tmp_path, validate=validate)
    for _ in range(3):
        run_tick(world, forge, tmp_path, validate=validate)
    landed_once(forge, 1)


def test_what_is_stacked_on_a_landed_branch_is_moved_though_it_was_pushed_to(
    world, tmp_path
):
    forge = stacked(world)
    tick(world, Faulty(forge, once("squash", 1, how="killed")), tmp_path)
    world.branch("p", {"c.txt": "more\n"}, base="p")  # its author was never told
    settled(world, forge, tmp_path)
    assert "p" not in forge.deleted
    landed_once(forge, 2)


@pytest.mark.parametrize(
    "what", ["lost", "killed at its move", "lost, killed at a reply"]
)
def test_what_is_stacked_on_one_that_landed_inside_another_is_let_be(
    world, tmp_path, what
):
    """#1 lands inside #2 and reads closed, not merged: #3, on it too, is no less good."""
    forge = Forge(world)
    p = world.branch("p", {"a.txt": "parent\n"})
    c = world.branch("c", {"a.txt": "child\n"}, base="p")
    d = world.branch("d", {"a.txt": "child\n", "b.txt": "d\n"}, base="p")
    forge.add_pr(1, "p", p, handed="2026-12-03T10:01:00+00:00")
    forge.add_pr(2, "c", c, base="p", handed="2026-12-03T10:02:00+00:00")
    forge.add_pr(3, "d", d, base="p", handed="2026-12-03T10:03:00+00:00")
    real = forge.retarget

    def retarget(number, base):
        if base == "p" and "p" in forge.deleted:
            raise lander.LanderError("gh: no such branch (HTTP 422)")
        real(number, base)

    forge.retarget = retarget
    lost = once("squash", 3)

    def lost_and_killed(n, name, args):
        return lost(n, name, args) or ("killed" if name == "close" else "")

    fault = {
        "lost": lost,
        "killed at its move": once("retarget", 3, how="killed"),
        "lost, killed at a reply": lost_and_killed,
    }[what]
    tick(world, Faulty(forge, fault), tmp_path)
    settled(world, forge, tmp_path)
    assert forge.squashed == [2, 3]
    landed_once(forge, 1, 2, 3)


def test_a_hand_off_that_cannot_wait_leaves_the_queue_though_a_read_was_lost(
    world, tmp_path
):
    forge = one(world)
    forge.prs[1]["body"] = "Depends-On: nonsense nonsense"
    session = {"session_id": "s", "name": "n"}
    faulty = Faulty(forge, once("comments"))
    lander.hand_off(1, "o/app", forge=faulty, session=session, tell=lambda *a, **kw: True)
    assert not forge.labels[1]


def test_a_reply_is_not_given_twice_when_an_older_comment_goes(world, tmp_path):
    forge = one(world, "bad\n")
    forge.comments_[1].insert(0, "a bot says hello")
    tick(world, Faulty(forge, once("comment", how="after")), tmp_path)
    del forge.comments_[1][0]
    settled(world, forge, tmp_path)
    assert forge.said(1).count("Sent back") == 1


def test_a_full_disk_and_a_move_whose_answer_was_lost(world, tmp_path, monkeypatch):
    real, hit = lander._update_state, []

    def full(folder, **changes):
        if "unmerged" in changes and not hit:
            hit.append(1)
            raise OSError(28, "No space left on device")
        return real(folder, **changes)

    monkeypatch.setattr(lander, "_update_state", full)
    forge = stacked(world, one_squash=True)
    tick(world, Faulty(forge, once("retarget", 2, how="after")), tmp_path)
    assert hit and forge.prs[2]["baseRefName"] == "main"
    forge.close(1)
    forge.labels[1].clear()
    settled(world, forge, tmp_path)
    assert forge.squashed == []


@pytest.mark.parametrize("how", ["before", "after", "killed"])
@pytest.mark.parametrize("people", ["nobody", "withdrawn", "closed", "closed-gone"])
def test_whichever_call_fails_after_a_merge_that_was_lost(
    tmp_path_factory, monkeypatch, how, people
):
    wrong = []
    for n in range(1, 60):
        folder = tmp_path_factory.mktemp("sweep")
        monkeypatch.setenv("MERGESET_DATA_DIR", str(folder / "mergeset"))
        here = make_world(folder)
        forge = _merge_lost(here, folder)
        if people != "nobody":
            forge.labels[1].clear()
        if people.startswith("closed"):
            forge.close(1)
        if people == "closed-gone":
            _will_not_move(forge, 2)
        second = Faulty(forge, lambda k, name, a, n=n: how if k == n else "")
        tick(here, second, folder)
        settled(here, forge, folder, ticks=3)
        said, back = forge.said(2), 0 if people == "nobody" else 1
        ok = forge.squashed == ([] if back else [2]) and "Sent back" not in forge.said(1)
        if not ok or said.count("Sent back") != back:
            wrong.append((n, second.calls[n - 1 : n], forge.squashed, said))
        if len(second.calls) < n:
            break
    assert not wrong
