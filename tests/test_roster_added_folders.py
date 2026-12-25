"""A roster row says which folders its session was started with, or that nobody knows (#856)."""

import json

import pytest
from fixtures import registry_record, write_registry

from crowsnest import lineage, registry, tools


@pytest.fixture
def homes(tmp_path, monkeypatch):
    """``(config, {name: path})``: this machine's home and a copy of another machine's."""
    where = {name: tmp_path / name / "claude" for name in ("near", "far")}
    config = tmp_path / "config.toml"
    config.write_text(
        f"[[homes]]\nname = 'near'\npath = '{where['near'].as_posix()}'\n\n"
        f"[[homes]]\nname = 'far'\npath = '{where['far'].as_posix()}'\nremote = true\n"
    )
    monkeypatch.setattr("crowsnest.tools.liveness_rule", lambda home: lambda record: True)
    for n, name in enumerate(where):
        for m, sid in enumerate(("with", "without", "unknown")):
            record = registry_record(4_000_000 + 10 * n + m, sid, name=f"{name}-{sid}")
            write_registry(where[name], record)
    return config, where


def _started(sid, dirs, *, path=None, **work):
    line = lineage.spawn_event(
        sid, child_session_id=sid, work={"cwd": "/w/demo", "add_dirs": dirs, **work}
    )
    lineage._append(line, lineage_path=path)


def _rows(config):
    found = tools.roster(all_homes=True, config=config, activity=False)["sessions"]
    return {r["name"]: r["add_dirs"] for r in found}


def test_a_row_says_the_folders_none_or_unknown_here_and_in_a_copied_home(homes):
    config, where = homes
    assert set(_rows(config).values()) == {None}
    far = lineage.brought_path(where["far"])
    for path, folder in ((None, "/w/lib"), (far, "/far/lib")):
        _started("with", [folder], path=path)
        _started("without", [], path=path)
    assert _rows(config) == {
        "near-with": ["/w/lib"],
        "near-without": [],
        "near-unknown": None,
        "far-with": ["/far/lib"],
        "far-without": [],
        "far-unknown": None,
    }


def test_the_newest_start_counts_and_a_line_that_says_nothing_hides_none(homes):
    config, _ = homes
    _started("with", ["/w/old"])
    _started("with", ["/w/new", "/w/doc"])
    lineage._append(lineage.spawn_event("with", child_session_id="with"))
    lineage._append(lineage.spawn_event("with", child_session_id="with", reports_to="x"))
    assert _rows(config)["near-with"] == ["/w/new", "/w/doc"]


@pytest.mark.parametrize("work", [None, "x", [], {}, {"add_dirs": ["/w"]}])
def test_a_line_of_another_shape_is_unknown(homes, work):
    config, _ = homes
    line = {"event": "spawn", "session_id": "with", "work": work, "reports_to": "x"}
    lineage._append(line)
    lineage._append({**line, "work": {"cwd": "/w", "add_dirs": "/w/lib"}})
    assert _rows(config)["near-with"] is None


def test_one_home_alone_says_it_too_and_json_keeps_none_apart(homes, monkeypatch):
    _, where = homes
    monkeypatch.setattr(
        "crowsnest.tools.live_sessions",
        lambda **kw: registry.live_sessions(is_alive=lambda pid: True, **kw),
    )
    _started("with", ["/w/lib"])
    found = tools.roster(home=where["near"], activity=False)["sessions"]
    kept = {r["name"]: r["add_dirs"] for r in json.loads(json.dumps(found))}
    assert kept == {"near-with": ["/w/lib"], "near-without": None, "near-unknown": None}


def test_this_machines_own_record_stands_over_a_copy_its_home_carries(homes):
    config, where = homes
    _started("with", ["/w/old"], path=lineage.brought_path(where["near"]))
    _started("with", ["/w/new"])
    assert _rows(config)["near-with"] == ["/w/new"]
    _started("with", ["/far/lib"], path=lineage.brought_path(where["far"]))
    assert _rows(config)["far-with"] == ["/far/lib"]


def test_a_line_nobody_can_read_and_a_start_that_says_unknown(homes):
    config, where = homes
    far = lineage.brought_path(where["far"])
    _started("with", ["/far/lib"], path=far)
    with far.open("a", encoding="utf-8") as file:
        file.write('{"work": ' + "[" * 200_000 + "\n")
    assert _rows(config)["far-with"] == ["/far/lib"]
    work = {"cwd": "/w/demo", "add_dirs": None}
    line = {"event": "spawn", "session_id": "with", "work": work}
    lineage._append(line, lineage_path=far)
    assert _rows(config)["far-with"] is None
