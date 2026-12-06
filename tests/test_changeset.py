"""Cross-repository change sets (#314): the set, its order, and one run over its heads."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("mergeset")

from crowsnest import changeset, tools

PRS = {
    ("o/lib", 1): {
        "state": "OPEN",
        "head": "aaa",
        "title": "lib gains f",
        "body": "adds f",
    },
    ("o/app", 7): {
        "state": "OPEN",
        "head": "bbb",
        "title": "app uses f",
        "body": "Uses f.\n\nDepends-On: o/lib#1",
    },
    ("o/cli", 3): {
        "state": "OPEN",
        "head": "ccc",
        "title": "cli uses app",
        "body": "Depends-On: https://github.com/o/app/pull/7",
    },
}
WHO_NEEDS = {("o/lib", 1): ["o/app#7"], ("o/app", 7): ["o/cli#3"]}


def _read(repo, number):
    return PRS[(repo, number)]


def _dependents(repo, number):
    return WHO_NEEDS.get((repo, number), [])


def test_the_set_is_walked_both_ways_and_ordered_by_what_each_needs():
    for start in ("o/lib#1", "o/app#7", "O/CLI#3"):
        found = changeset.collect(start, read=_read, dependents=_dependents)
        assert found.order == ("o/lib#1", "o/app#7", "o/cli#3"), start
        assert not found.errors
    assert found.changes["o/app#7"].needs == ("o/lib#1",)


def test_one_way_walk_and_unreadable_changes_are_errors_of_the_set():
    found = changeset.collect("o/app#7", read=_read, dependents=None)
    assert set(found.changes) == {"o/app#7", "o/lib#1"}

    def read(repo, number):
        if repo == "o/lib":
            raise OSError("no access")
        return _read(repo, number)

    found = changeset.collect("o/app#7", read=read, dependents=None)
    assert any("o/lib#1 cannot be read" in e for e in found.errors)


def test_a_cycle_is_an_error_not_an_order():
    prs = {
        ("o/a", 1): {"state": "OPEN", "head": "x", "body": "Depends-On: o/b#2"},
        ("o/b", 2): {"state": "OPEN", "head": "y", "body": "Depends-On: o/a#1"},
    }
    found = changeset.collect("o/a#1", read=lambda r, n: prs[(r, n)], dependents=None)
    assert found.order == () and any("cycle" in e for e in found.errors)


def test_the_walk_stops_at_the_cap():
    def read(repo, number):
        return {"state": "OPEN", "head": "h", "body": f"Depends-On: o/r#{number + 1}"}

    found = changeset.collect("o/r#1", read=read, dependents=None, max_changes=5)
    assert any("more than 5" in e for e in found.errors)


class Runner:
    """Records each step; fails the ones whose text contains ``fail_on``."""

    def __init__(self, fail_on=""):
        self.steps, self.fail_on = [], fail_on

    def __call__(self, argv, *, cwd, env, timeout):
        text = argv if isinstance(argv, str) else " ".join(map(str, argv))
        self.steps.append((text, Path(cwd).name, env))
        if self.fail_on and self.fail_on in f"{text} @{Path(cwd).name}":
            return 1, f"boom in {text}"
        return 0, ""


def _found():
    return changeset.collect("o/lib#1", read=_read, dependents=_dependents)


def test_validate_checks_out_every_head_installs_them_together_and_gates_consumers(
    tmp_path,
):
    run = Runner()
    got = changeset.validate(
        _found(), workspace=tmp_path, run=run, gate_of=lambda r: f"gate {r}"
    )
    assert got["verdict"] == "pass"
    assert set(got["consumers"]) == {"o/app#7", "o/cli#3"}  # the library needs nothing
    texts = [s[0] for s in run.steps]
    assert any("fetch --quiet origin pull/7/head" in t for t in texts)
    assert any("checkout --quiet --detach bbb" in t for t in texts)
    (install,) = [t for t in texts if t.startswith("uv pip install")]
    assert install.count(" -e ") == 3  # one environment, every head editable
    gate = next(s for s in run.steps if s[0] == "gate o/app")
    assert gate[1] == "o__app" and "ANTHROPIC_API_KEY" not in gate[2]


def test_a_failing_consumer_fails_the_set_and_says_which(tmp_path):
    got = changeset.validate(
        _found(),
        workspace=tmp_path,
        run=Runner(fail_on="gate o/cli"),
        gate_of=lambda r: f"gate {r}",
    )
    assert got["verdict"] == "fail"
    assert got["consumers"]["o/cli#3"]["verdict"] == "fail"
    assert got["consumers"]["o/app#7"]["verdict"] == "pass"


def test_a_clone_or_install_failure_is_the_environment_never_a_change(tmp_path):
    for step in ("git clone", "uv pip install", "pull/7/head"):
        got = changeset.validate(
            _found(),
            workspace=tmp_path / step.replace("/", "_"),
            run=Runner(fail_on=step),
        )
        assert got["verdict"] == "environment" and got["consumers"] == {}, step


def test_nothing_to_validate_when_no_open_change_needs_another(tmp_path):
    found = changeset.collect("o/lib#1", read=_read, dependents=None)
    assert (
        changeset.validate(found, workspace=tmp_path, run=Runner())["verdict"]
        == "nothing"
    )


def test_a_verdict_is_kept_per_set_of_heads_and_an_environment_one_is_not(tmp_path):
    store, run = {}, Runner()
    kw = {"workspace": tmp_path, "run": run, "gate_of": lambda r: "gate"}
    first = changeset.validated(_found(), store=store, **kw)
    n = len(run.steps)
    again = changeset.validated(_found(), store=store, **kw)
    assert not first["cached"] and again["cached"] and len(run.steps) == n
    forced = changeset.validated(_found(), store=store, again=True, **kw)
    assert not forced["cached"]
    PRS[("o/app", 7)] = {**PRS[("o/app", 7)], "head": "bbb2"}  # a new head: a new set
    try:
        assert not changeset.validated(_found(), store=store, **kw)["cached"]
    finally:
        PRS[("o/app", 7)] = {**PRS[("o/app", 7)], "head": "bbb"}
    broken = {}
    changeset.validated(
        _found(), store=broken, run=Runner(fail_on="uv venv"), workspace=tmp_path / "b"
    )
    assert broken == {}


def test_a_set_with_errors_is_not_run():
    found = changeset.collect(
        "o/app#7", read=lambda r, n: (_ for _ in ()).throw(OSError("x")), dependents=None
    )
    run = Runner()
    assert (
        changeset.validate(found, run=run)["verdict"] == "environment" and not run.steps
    )


def test_the_tools_surface(tmp_path):
    shown = tools.changeset_show("o/app#7", read=_read, dependents=_dependents)
    assert shown["order"] == ["o/lib#1", "o/app#7", "o/cli#3"]
    got = tools.changeset_validate(
        "o/app#7", read=_read, dependents=_dependents, store={}, run=Runner()
    )
    assert got["verdict"] == "pass" and got["set"]["order"] == shown["order"]
