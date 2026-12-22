"""The one loop behind the texts a model makes (#383)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from crowsnest.actions import GenerationSkipped
from crowsnest.generated import Job, refresh

NOW = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)


def _jobs(*keys, rev="r2"):
    return [Job(k, rev, lambda k=k: {"key": k}) for k in keys]


def _run(jobs, synthesiser, store, **kw):
    kw = {"limit": 10, "kept": lambda job, answer: {"line": answer.get("line")}, **kw}
    return refresh(jobs, store=store, synthesiser=synthesiser, now=NOW, **kw)


def test_the_first_jobs_out_of_date_are_asked_about_in_order():
    store, asked = {"b": {"rev": "r2"}, "c": {"rev": "r1", "line": "old"}}, []

    def say(brief):
        asked.append(brief["key"])
        return {"line": brief["key"].upper(), "model": "m"}

    got = _run(_jobs("a", "b", "c", "d"), say, store, limit=2)
    assert got == {"made": 2, "failed": 0, "current": 1, "waiting": 1}
    assert asked == ["a", "c"] and "d" not in store
    assert store["c"] == {
        "line": "C", "rev": "r2", "model": "m", "made_at": "2026-01-05T10:00:00+00:00"
    }  # fmt: skip


@pytest.mark.parametrize("workers", [1, 4])
def test_one_that_fails_costs_only_itself(workers):
    store = {"a": {"rev": "r1", "line": "old"}}

    def say(brief):
        if brief["key"] == "a":
            raise RuntimeError("no model")
        return {"line": "x"}

    got = _run(_jobs("a", "b"), say, store, workers=workers)
    assert (got["made"], got["failed"], got["waiting"]) == (1, 1, 0)
    assert store["a"] == {"rev": "r1", "line": "old"} and store["b"]["line"] == "x"


def test_a_brief_that_cannot_be_made_is_a_failure_of_its_own():
    got = _run([Job("a", "r", lambda: 1 / 0), *_jobs("b")], lambda b: {"line": "x"}, {})
    assert (got["made"], got["failed"]) == (1, 1)


def test_one_skipped_for_the_budget_waits_and_stores_nothing():
    def skip(brief):
        raise GenerationSkipped("budget spent")

    store = {}
    got = _run(_jobs("a", "b"), skip, store, failed_doc=lambda doc, now: {"tries": 1})
    assert got == {"made": 0, "failed": 0, "current": 0, "waiting": 2} and store == {}


def test_a_recorded_failure_is_asked_about_again_only_when_due():
    def fail(brief):
        raise ValueError

    store = {}
    kw = {"failed_doc": lambda doc, now: {"tries": doc.get("tries", 0) + 1}}
    _run(_jobs("a"), fail, store, **kw)
    assert store["a"] == {"tries": 1, "rev": "r2"}
    assert _run(_jobs("a"), fail, store, **kw)["current"] == 1
    _run(_jobs("a"), fail, store, due=lambda doc, now: True, **kw)
    assert store["a"]["tries"] == 2


def test_a_run_stopped_half_way_keeps_what_was_answered():
    store = {}

    def ask(brief):
        if brief["n"] == 2:
            raise KeyboardInterrupt  # the scheduler's time is up
        return {"line": str(brief["n"])}

    with pytest.raises(KeyboardInterrupt):
        refresh(
            [Job(str(n), "r", lambda n=n: {"n": n}) for n in range(4)],
            store=store,
            synthesiser=ask,
            kept=lambda job, answer: {"line": answer["line"]},
            limit=4,
        )
    assert sorted(store) == ["0", "1"]


@pytest.mark.parametrize("answer", [None, ["a"], "text"])
def test_an_answer_that_is_no_mapping_is_a_failure(answer):
    store = {}
    done = refresh(
        [Job("k", "r", dict)],
        store=store,
        synthesiser=lambda brief: answer,
        kept=lambda job, answer: {},
        limit=1,
    )
    assert (done["made"], done["failed"], store) == (0, 1, {})
