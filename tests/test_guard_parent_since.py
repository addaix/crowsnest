"""A session that became the parent of a live one after the plan was made stays open
(#796): a plan reads git, which can take minutes, and only then is anything closed."""

from __future__ import annotations

import pytest
from test_guard import (  # noqa: F401
    _closing,
    _done,
    _Edge,
    _live_ctx,
    _session,
    _worker,
    git_env,
    repo,
)

from crowsnest import guard


@pytest.fixture
def machine(monkeypatch):
    """The live sessions and the spawn records of a machine, to be changed as a run goes."""

    class Machine:
        live, edges, asked = [], [], 0

    def sessions(**kw):
        Machine.asked += 1
        if isinstance(Machine.live, Exception):
            raise Machine.live
        return list(Machine.live)

    Machine.live, Machine.edges, Machine.asked = [], [], 0
    monkeypatch.setattr(guard, "_local_sessions", sessions)
    monkeypatch.setattr("crowsnest.lineage.from_records", lambda: list(Machine.edges))
    return Machine


def _asked(machine, planned, *, ctx_edges=(), settled=(), tmp_path):
    """The question as a run asks it, from a plan made of ``planned``."""
    ctx = _live_ctx(tmp_path, ctx_edges, planned, settled=frozenset(settled))
    return guard.parent_since(ctx, planned)


@pytest.mark.parametrize("by", ["id", "name"])
def test_a_child_started_since_the_plan_keeps_its_parent(machine, tmp_path, by):
    mgr, kid = _session(1, name="mgr"), _session(2, name="kid", status="busy")
    still = _asked(machine, [mgr], tmp_path=tmp_path)
    machine.live = [mgr]
    assert still(mgr) == ""
    machine.live = [mgr, kid]
    ids = (kid.session_id, mgr.session_id) if by == "id" else ("", "")
    machine.edges = [_Edge("mgr" if by == "name" else "was", "kid", *ids)]
    assert "parent of a live session" in still(mgr)
    machine.live = [mgr]  # and it is gone again
    assert still(mgr) == ""


def test_a_session_no_record_names_asks_for_no_list_of_sessions(machine, tmp_path):
    mgr, kid = _session(1, name="mgr"), _session(2, name="kid")
    machine.live, machine.edges = [mgr, kid], [_Edge("other", "kid", kid.session_id, "x")]
    assert _asked(machine, [mgr], tmp_path=tmp_path)(mgr) == ""
    assert machine.asked == 0


def test_a_settled_child_keeps_its_parent_only_once_it_moves(machine, tmp_path):
    mgr, kid = _session(1, name="mgr"), _session(2, name="kid")
    machine.edges = [_Edge("mgr", "kid", kid.session_id, mgr.session_id)]
    settled = [("kid", kid.session_id)]
    still = _asked(machine, [mgr, kid], settled=settled, tmp_path=tmp_path)
    machine.live = [mgr, kid]
    assert still(mgr) == ""
    for woke in (
        _session(2, name="kid", status="busy"),
        _session(2, name="kid", status_since=kid.status_since + 60),
    ):
        machine.live = [mgr, woke]
        assert "parent of a live session" in still(mgr)


def test_homes_that_cannot_be_read_keep_a_session_that_has_children(machine, tmp_path):
    mgr = _session(1, name="mgr")
    machine.edges = [_Edge("mgr", "kid", "sid-2", mgr.session_id)]
    machine.live = OSError("no such home")
    assert "could not be read" in _asked(machine, [mgr], tmp_path=tmp_path)(mgr)


@pytest.mark.parametrize("verb", ["reap", "close", "close with children"])
def test_no_verb_closes_a_session_that_became_a_parent_while_it_planned(
    repo,  # noqa: F811
    tmp_path,
    machine,
    verb,
):
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    other = _worker(repo, tmp_path, 3, name="other")
    kid = _worker(repo, tmp_path, 2, name="kid", status="busy")
    closed = []
    given = {
        "sessions": [mgr, other],
        "ctx": _live_ctx(tmp_path, [], [mgr, other], verdicts=_done(mgr, other)),
        **_closing(tmp_path, closed),
    }
    # the child came while the plan was being made
    machine.live = [mgr, other, kid]
    machine.edges = [_Edge("mgr", "kid", kid.session_id, mgr.session_id)]
    if verb == "reap":
        got = guard.reap(apply=True, **given)
    else:
        got = guard.close(["mgr", "other"], with_children=verb != "close", **given)
    assert closed == ["other"]
    (kept,) = [c for c in got["closed"] if c["name"] == "mgr"]
    assert kept["result"].startswith("kept: it became the parent")


def test_a_run_that_makes_its_own_plan_closes_what_it_may(
    repo,  # noqa: F811
    tmp_path,
    machine,
    monkeypatch,
):
    """As every caller outside the tests asks: no ``ctx`` is given."""
    mgr = _worker(repo, tmp_path, 1, name="mgr")
    other = _worker(repo, tmp_path, 3, name="other")
    kid = _worker(repo, tmp_path, 2, name="kid", status="busy")
    made, closed = [], []

    def context(**given):
        made.append(given)
        return _live_ctx(tmp_path, [], [mgr, other], verdicts=_done(mgr, other))

    monkeypatch.setattr(guard, "_context", context)
    machine.live = [mgr, other, kid]
    machine.edges = [_Edge("mgr", "kid", kid.session_id, mgr.session_id)]
    got = guard.reap(apply=True, sessions=[mgr, other], **_closing(tmp_path, closed))
    assert closed == ["other"] and len(made) == 1
    assert {c["name"]: c["result"][:5] for c in got["closed"]} == {
        "other": "close",
        "mgr": "kept:",
    }


def test_a_child_in_a_home_given_only_as_a_path(tmp_path, monkeypatch):
    """A home that is in no ``[[homes]]`` is asked about by the run it was given to."""
    mgr, kid = _session(1, name="mgr"), _session(2, name="kid", status="busy")
    edges = lambda: [_Edge("mgr", "kid", kid.session_id, mgr.session_id)]  # noqa: E731
    given = tmp_path / "given"
    monkeypatch.setattr(
        guard,
        "_local_sessions",
        lambda *, home, **kw: [mgr, kid] if home == given else [],
    )
    ctx = _live_ctx(tmp_path, [], [mgr])
    assert guard.parent_since(ctx, [mgr], edges=edges)(mgr) == ""
    still = guard.parent_since(ctx, [mgr], home=given, edges=edges)
    assert "parent of a live session" in still(mgr)
