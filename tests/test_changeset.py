"""Cross-repository change sets (#314): the set, who may be in it, and one run over it."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("mergeset")

from crowsnest import changeset, tools

OWNERS = ("o",)


def _pr(state="OPEN", head="h", body="", author="MEMBER", merge_commit=""):
    return {"state": state, "head": head, "title": "t", "body": body,
            "author_association": author, "merge_commit": merge_commit}  # fmt: skip


def _prs():
    return {
        "o/lib#1": _pr(head="aaa", body="adds f"),
        "o/app#7": _pr(head="bbb", body="Uses f.\n\nDepends-On: o/lib#1"),
        "o/cli#3": _pr(head="ccc", body="Depends-On: https://github.com/o/app/pull/7"),
    }


WHO_NEEDS = {"o/lib#1": ["o/app#7"], "o/app#7": ["o/cli#3"]}


def _collect(start, prs=None, who=None, **kw):
    prs = _prs() if prs is None else prs
    who = WHO_NEEDS if who is None else who

    def read(ref):
        if str(ref) not in prs:
            raise OSError("not found")
        return prs[str(ref)]

    kw.setdefault("dependents", lambda ref: who.get(str(ref), []))
    return changeset.collect(start, read=read, owners=kw.pop("owners", OWNERS), **kw)


def test_the_set_is_walked_both_ways_and_ordered_by_what_each_needs():
    for start in ("o/lib#1", "https://github.com/o/app/pull/7", "O/CLI#3"):
        found = _collect(start)
        assert found.order == ("o/lib#1", "o/app#7", "o/cli#3"), start
        assert not found.errors
    assert found.changes["o/app#7"].needs == ("o/lib#1",)


def test_one_way_walk_an_unreadable_change_a_cycle_and_the_cap():
    assert set(_collect("o/app#7", dependents=None).changes) == {"o/app#7", "o/lib#1"}
    prs = _prs()
    del prs["o/lib#1"]
    assert any("o/lib#1 cannot be read" in e for e in _collect("o/app#7", prs).errors)
    cycle = {
        "o/a#1": _pr(body="Depends-On: o/b#2"),
        "o/b#2": _pr(body="Depends-On: o/a#1"),
    }
    found = _collect("o/a#1", cycle, who={})
    assert found.order == () and any("cycle" in e for e in found.errors)
    chain = {f"o/r#{n}": _pr(body=f"Depends-On: o/r#{n + 1}") for n in range(1, 30)}
    assert any(
        "more than 5" in e for e in _collect("o/r#1", chain, who={}, max_changes=5).errors
    )


def test_a_search_hit_that_only_mentions_the_change_is_not_in_the_set():
    prs = {**_prs(), "o/chat#9": _pr(body="cool, like o/lib#1")}
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["o/app#7", "o/chat#9"]})
    assert "o/chat#9" not in found.changes and not found.errors


def test_a_search_hit_that_cannot_be_read_is_an_error_not_a_smaller_set():
    prs = _prs()
    del prs["o/app#7"]  # the only consumer: a gh 502 must not make the set "lib alone"
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["o/app#7"]})
    assert any(
        "o/app#7 (found mentioning o/lib#1) cannot be read" in e for e in found.errors
    )
    # nor may a line it cannot parse hide the one that declares the change
    body = "Depends-On: o/lib#1\nDepends-On: see the lib PR"
    prs = {**_prs(), "o/app#7": _pr(body=body)}
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["o/app#7"]})
    assert any(e.startswith("o/app#7 (found mentioning o/lib#1)") for e in found.errors)


def test_strangers_are_never_run():
    # a search hit under another owner is ignored, even one that declares the change
    prs = {**_prs(), "evil/x#1": _pr(body="Depends-On: o/lib#1")}
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["evil/x#1"]})
    assert "evil/x#1" not in found.changes and not found.errors
    # a declared dependency under another owner is an error of the set
    prs = {**_prs(), "o/app#7": _pr(body="Depends-On: evil/pkg#1")}
    found = _collect("o/app#7", prs, who={})
    assert any("outside the trusted owners" in e for e in found.errors)
    # an open change by an outside author that is asked about, or declared, is an error
    # of the set (found by a search for ours it is skipped instead, #407)
    prs = {**_prs(), "o/app#7": _pr(body="Depends-On: o/lib#1", author="NONE")}
    assert any("outside author" in e for e in _collect("o/app#7", prs, who={}).errors)


def test_trusted_owners_come_from_the_change_and_the_config(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[lander."team/app"]\ncheckout = "x"\n[changeset]\nowners = ["Lib"]\n')
    assert changeset.trusted_owners("me/r", path=cfg) == {"me", "team", "lib"}


def test_a_closed_dependency_or_a_missing_head_is_an_error_of_the_set():
    prs = {**_prs(), "o/lib#1": _pr(state="CLOSED")}
    assert any("closed without landing" in e for e in _collect("o/app#7", prs).errors)
    prs = {**_prs(), "o/app#7": _pr(head="", body="Depends-On: o/lib#1")}
    assert any("no head" in e for e in _collect("o/app#7", prs).errors)


def test_a_stack_in_one_repository_installs_its_tip_and_siblings_are_refused():
    prs = {**_prs(), "o/app#8": _pr(head="ddd", body="Depends-On: #7")}
    found = _collect("o/app#7", prs, who={"o/lib#1": ["o/app#7"], "o/app#7": ["o/app#8"]})
    assert found.carried == {"o/app#7": "o/app#8"} and not found.errors
    planned = changeset.plan(found, gate_of=lambda r: "gate")
    app = [i for i in planned["installs"] if i["repo"] == "o/app"]
    assert app == [{"repo": "o/app", "ref": "o/app#8", "commit": "ddd", "fetch": 8}]
    (consumer,) = planned["consumers"]
    assert consumer["ref"] == "o/app#8" and consumer["needs"] == ["o/lib#1"]
    siblings = {**_prs(), "o/lib#2": _pr(head="eee", body="adds g")}
    siblings["o/app#7"] = _pr(head="bbb", body="Depends-On: o/lib#1, o/lib#2")
    found = _collect("o/app#7", siblings, who={})
    assert any("do not stack" in e for e in found.errors)


def test_a_merged_dependency_is_installed_at_its_merge_commit():
    prs = {**_prs(), "o/lib#1": _pr(state="MERGED", merge_commit="m1")}
    planned = changeset.plan(_collect("o/app#7", prs, who={}), gate_of=lambda r: "gate")
    lib = next(i for i in planned["installs"] if i["repo"] == "o/lib")
    assert lib == {"repo": "o/lib", "ref": "o/lib#1", "commit": "m1", "fetch": 0}


def test_parse_reads_a_url_or_a_reference_and_refuses_the_rest():
    assert str(changeset.parse("https://github.com/O/App/pull/7")) == "o/app#7"
    with pytest.raises(ValueError, match="not a repository name"):
        changeset.parse("../x#1")


def test_parse_refuses_what_is_not_one_change():
    for bad in ("../x#1", "o/app", "#7", "o/.git#1"):
        with pytest.raises(ValueError):
            changeset.parse(bad)


class Runner:
    """Records each step; fails the ones whose text contains ``fail_on``."""

    def __init__(self, fail_on="", output="boom"):
        self.steps, self.fail_on, self.output = [], fail_on, output

    def __call__(self, argv, *, cwd, env, timeout):
        text = argv if isinstance(argv, str) else " ".join(map(str, argv))
        self.steps.append((text, Path(cwd).name, env))
        if self.fail_on and self.fail_on in text:
            return 1, self.output
        return 0, ""


def test_validate_installs_every_tree_with_test_extras_and_gates_consumers(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    run = Runner()
    got = changeset.validate(
        _collect("o/lib#1"), workspace=tmp_path, run=run, gate_of=lambda r: f"gate {r}"
    )
    assert got["verdict"] == "pass"
    assert set(got["consumers"]) == {"o/app#7", "o/cli#3"}  # the library needs nothing
    texts = [s[0] for s in run.steps]
    assert any("fetch --quiet origin pull/7/head" in t for t in texts)
    assert any("checkout --quiet --detach bbb" in t for t in texts)
    (install,) = [t for t in texts if t.startswith("uv pip install")]
    assert install.count("-e ") == 3 and install.count(" pytest") == 2  # each consumer's
    gate = next(s for s in run.steps if s[0] == "gate o/app")
    assert gate[1] == "o__app"
    assert all("ANTHROPIC_API_KEY" not in s[2] for s in run.steps)
    assert gate[2]["HOME"] == str(tmp_path / ".home") and gate[2]["UV_NO_SYNC"] == "1"


def test_requirements_of_read_the_consumers_extras_and_groups(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "x"\n[project.optional-dependencies]\ntest = ["hypothesis"]\n'
        'docs = ["sphinx"]\n[dependency-groups]\ndev = ["ruff", {include-group = "test"}]\n'
    )
    assert changeset.requirements_of(tmp_path) == [
        "-e", f"{tmp_path}[test]", "ruff", "pytest"
    ]  # fmt: skip


def test_a_failing_consumer_fails_the_set_and_says_which(tmp_path):
    got = changeset.validate(
        _collect("o/lib#1"),
        workspace=tmp_path,
        run=Runner(fail_on="gate o/cli"),
        gate_of=lambda r: f"gate {r}",
    )
    assert got["verdict"] == "fail"
    assert got["consumers"]["o/cli#3"]["verdict"] == "fail"
    assert got["consumers"]["o/app#7"]["verdict"] == "pass"


def test_a_clone_is_the_environment_but_trees_that_do_not_fit_are_a_failure(tmp_path):
    for step in ("git clone", "pull/7/head", "uv venv"):
        got = changeset.validate(
            _collect("o/lib#1"), workspace=tmp_path / step[:3], run=Runner(fail_on=step)
        )
        assert got["verdict"] == "environment" and got["consumers"] == {}, step
    no_fit = Runner(fail_on="uv pip install", output="× No solution found when resolving")
    got = changeset.validate(_collect("o/lib#1"), workspace=tmp_path / "x", run=no_fit)
    assert got["verdict"] == "fail" and "No solution" in got["install"]


def test_nothing_to_validate_when_no_open_change_needs_another(tmp_path):
    found = _collect("o/lib#1", dependents=None)
    assert (
        changeset.validate(found, workspace=tmp_path, run=Runner())["verdict"]
        == "nothing"
    )


def test_a_verdict_is_kept_per_plan_and_never_answers_a_set_with_errors(tmp_path):
    store, run = {}, Runner()
    kw = {"workspace": tmp_path, "run": run, "gate_of": lambda r: "gate"}
    first = changeset.validated(_collect("o/lib#1"), store=store, **kw)
    n = len(run.steps)
    assert changeset.validated(_collect("o/lib#1"), store=store, **kw)["cached"]
    assert len(run.steps) == n and not first["cached"]
    assert not changeset.validated(_collect("o/lib#1"), store=store, again=True, **kw)[
        "cached"
    ]
    moved = {**_prs(), "o/app#7": _pr(head="bbb2", body="Depends-On: o/lib#1")}
    assert not changeset.validated(_collect("o/lib#1", moved), store=store, **kw)[
        "cached"
    ]
    other_gate = {**kw, "gate_of": lambda r: "another gate"}
    assert not changeset.validated(_collect("o/lib#1"), store=store, **other_gate)[
        "cached"
    ]

    def search_down(ref):
        raise OSError("rate limited")

    errored = _collect("o/lib#1", dependents=search_down)
    got = changeset.validated(errored, store=store, **kw)
    assert got["verdict"] == "environment" and not got["cached"]
    kept = len(store)
    changeset.validated(_collect("o/lib#1"), store=store, again=True, workspace=tmp_path / "b",
                        run=Runner(fail_on="git clone"))  # fmt: skip
    assert len(store) == kept  # an environment verdict is not kept


@pytest.mark.skipif(not hasattr(os, "killpg"), reason="process groups are POSIX")
def test_a_step_past_its_time_ends_with_its_process_group(tmp_path):
    code, tail = changeset._dflt_run(
        f"{sys.executable} -c 'import time; time.sleep(30)' & wait",
        cwd=tmp_path, env=dict(os.environ), timeout=0.5,
    )  # fmt: skip
    assert code == 124 and "timed out" in tail


def test_the_tools_surface(tmp_path):
    prs = _prs()

    def read(ref):
        return prs[str(ref)]

    def who(ref):
        return WHO_NEEDS.get(str(ref), [])

    shown = tools.changeset_show("o/app#7", read=read, dependents=who, owners=OWNERS)
    assert shown["order"] == ["o/lib#1", "o/app#7", "o/cli#3"]
    got = tools.changeset_validate(
        "o/app#7", read=read, dependents=who, owners=OWNERS, store={}, run=Runner(),
        gate_of=lambda r: "g", workspace=tmp_path,
    )  # fmt: skip
    assert got["verdict"] == "pass" and got["set"]["order"] == shown["order"]
    with pytest.raises(ValueError):
        tools.changeset_show("not a change")


def test_an_outsiders_open_change_that_names_ours_is_skipped_not_an_error_of_the_set():
    """#407.5: anyone could block a validation by declaring a dependency on a change."""
    prs = {
        **_prs(),
        "o/app#9": _pr(head="zzz", body="Depends-On: o/lib#1", author="NONE"),
    }
    found = _collect(
        "o/lib#1", prs, who={"o/lib#1": ["o/app#7", "o/app#9"]}, owners=("o",)
    )
    assert not found.errors and "o/app#9" not in found.changes


def _stack_prs():
    return {
        "o/lib#2": _pr(head="l2", body="adds g"),
        "o/lib#3": _pr(head="l3", body="Depends-On: #2"),
        "o/app#7": _pr(head="a7", body="Depends-On: o/lib#3"),
    }


def test_a_carried_lower_changes_head_is_in_the_plan_key():
    """#407.2: moving lib#2's head must not leave a cached pass answering for old code."""
    one = _collect("o/app#7", _stack_prs(), who={})
    moved = {**_stack_prs(), "o/lib#2": _pr(head="l2-new", body="adds g")}
    two = _collect("o/app#7", moved, who={})
    gate = lambda r: "gate"
    a, b = changeset.plan(one, gate_of=gate), changeset.plan(two, gate_of=gate)
    assert a["carries"] == [
        {"tip": "o/lib#3", "ref": "o/lib#2", "head": "l2", "fetch": 2}
    ]
    assert a["key"] != b["key"]


def test_the_tip_is_checked_to_contain_the_lower_head(tmp_path):
    """#407.2: a Depends-On within one repository does not mean the branches stack."""
    found = _collect("o/app#7", _stack_prs(), who={})
    run = Runner()
    changeset.validate(found, workspace=tmp_path, run=run, gate_of=lambda r: "gate")
    texts = [s[0] for s in run.steps]
    assert any("fetch --quiet origin pull/2/head" in t for t in texts)
    assert any("merge-base --is-ancestor l2 HEAD" in t for t in texts)
    bad = Runner(fail_on="merge-base")
    got = changeset.validate(
        found, workspace=tmp_path / "b", run=bad, gate_of=lambda r: "gate"
    )
    assert got["verdict"] == "environment"
    assert "does not contain o/lib#2" in got["environment"]["step"]


def _two_merged():
    return {
        "o/lib#1": _pr(state="MERGED", merge_commit="m1"),
        "o/lib#4": _pr(state="MERGED", merge_commit="m4"),
        "o/app#7": _pr(head="bbb", body="Depends-On: o/lib#1, o/lib#4"),
    }


def test_two_merged_changes_pin_the_default_branch_commit_in_the_key(tmp_path):
    """#407.3: a cached pass must not outlive later commits to the default branch."""
    store, run = {}, Runner()
    kw = {"workspace": tmp_path, "run": run, "gate_of": lambda r: "gate"}
    found = lambda: _collect("o/app#7", _two_merged(), who={})
    at = {"sha": "s1"}
    head_of = lambda repo, url: at["sha"]
    first = changeset.validated(found(), store=store, head_of=head_of, **kw)
    assert first["verdict"] == "pass"
    assert any("checkout --quiet --detach s1" in s[0] for s in run.steps)
    assert changeset.validated(found(), store=store, head_of=head_of, **kw)["cached"]
    at["sha"] = "s2"
    assert not changeset.validated(found(), store=store, head_of=head_of, **kw)["cached"]
    at["sha"] = ""  # unreadable: run it, keep nothing
    before = len(store)
    assert not changeset.validated(found(), store=store, head_of=head_of, **kw)["cached"]
    assert len(store) == before


def test_install_steps_run_with_a_home_of_their_own(tmp_path, monkeypatch):
    """#407.4: setup.py and build hooks of the changes must not see the person's HOME."""
    monkeypatch.setenv("HOME", "/the/real/home")
    run = Runner()
    changeset.validate(
        _collect("o/lib#1"), workspace=tmp_path, run=run, gate_of=lambda r: "g"
    )
    for text, _where, env in run.steps:
        if text.startswith(("uv venv", "uv pip install")):
            assert env["HOME"] == str(tmp_path / ".home"), text
        if text.startswith("git clone"):
            assert (
                env["HOME"] == "/the/real/home"
            )  # a private clone needs its credentials


def test_a_skipped_outsider_does_not_hide_a_trusted_changes_declaration_of_it():
    """Review of #407.5: the trusted change that needs the outsider's PR is still refused."""
    prs = {
        **_prs(),
        "o/app#9": _pr(head="zzz", body="Depends-On: o/lib#1", author="NONE"),
        "o/app#8": _pr(head="yyy", body="Depends-On: o/lib#1, o/app#9"),
    }
    who = {"o/lib#1": ["o/app#9", "o/app#8"]}
    found = _collect("o/lib#1", prs, who=who)
    assert any("o/app#9 is by an outside author" in e for e in found.errors)


def test_an_outsiders_hits_neither_error_on_their_body_nor_count_toward_the_cap():
    prs = {**_prs(), "o/app#9": _pr(body="Depends-On: o/lib#1, junk", author="NONE")}
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["o/app#9"]})
    assert not found.errors
    many = {f"o/x#{n}": _pr(body="Depends-On: o/lib#1", author="NONE") for n in range(30)}
    found = _collect(
        "o/lib#1", {**_prs(), **many}, who={"o/lib#1": list(many)}, max_changes=5
    )
    assert not found.errors


def test_a_head_that_is_not_a_commit_id_is_not_pinned(monkeypatch):
    import subprocess as sp

    def ran(out):
        return lambda *a, **k: sp.CompletedProcess(a, 0, out, "")

    monkeypatch.setattr(sp, "run", ran("not-a-sha\tHEAD\n"))
    assert changeset._dflt_head_of("o/lib", lambda r: "u") == ""
    monkeypatch.setattr(sp, "run", ran("a" * 40 + "\tHEAD\n"))
    assert changeset._dflt_head_of("o/lib", lambda r: "u") == "a" * 40


def test_a_full_search_page_is_an_error_of_the_set(monkeypatch):
    """#423: 50 hits may have crowded the real consumer out; say so."""
    import json
    import subprocess

    hits = [
        {"repository": {"nameWithOwner": f"x/y{i}"}, "number": i} for i in range(1, 51)
    ]

    def fake(cmd, **kw):
        n = cmd[cmd.index("--limit") + 1]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(hits[: int(n)]), "")

    monkeypatch.setattr(changeset.subprocess, "run", fake)
    ref = changeset.parse("o/lib#1")
    with pytest.raises(OSError, match="cannot all be found"):
        changeset.gh_dependents(ref)
    monkeypatch.setattr(changeset, "SEARCH_LIMIT", 51)
    assert len(changeset.gh_dependents(ref)) == 50


def test_the_set_names_the_outsider_changes_it_ignored():
    """#407: a set may not read as complete while an outsider's change that needs it was skipped."""
    prs = {
        **_prs(),
        "o/app#9": _pr(head="zzz", body="Depends-On: o/lib#1", author="NONE"),
    }
    found = _collect("o/lib#1", prs, who={"o/lib#1": ["o/app#7", "o/app#9", "x/other#4"]},
                     owners=("o",))  # fmt: skip
    assert not found.errors
    assert any(s.startswith("o/app#9") and "outside author" in s for s in found.skipped)
    assert any(s.startswith("x/other#4") and "trusted owners" in s for s in found.skipped)
    assert found.to_jdict()["skipped"] == found.skipped
    assert not _collect("o/lib#1").skipped  # nothing ignored: an empty list


def test_a_crowd_of_ignored_hits_is_counted_not_listed_in_full():
    many = {f"o/x#{n}": _pr(body="Depends-On: o/lib#1", author="NONE") for n in range(40)}
    found = _collect("o/lib#1", {**_prs(), **many}, who={"o/lib#1": list(many)})
    assert len(found.skipped) == changeset.MAX_SKIPPED + 1
    assert found.skipped[-1] == f"... and {40 - changeset.MAX_SKIPPED} more"


def test_the_cli_shows_what_was_ignored(monkeypatch):
    from crowsnest import __main__ as cli

    got = _collect("o/lib#1").to_jdict()
    got["skipped"] = [
        "x/other#4: repository outside the trusted owners (mentions o/lib#1)"
    ]
    monkeypatch.setattr(cli.tools, "changeset_show", lambda ref: got)
    assert "  - ignored: x/other#4: repository outside" in cli.changeset_show("o/lib#1")
