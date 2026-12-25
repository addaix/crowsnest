"""A session whose id is live in two homes (#855): each is watched as its own."""

import json

import pytest
from fixtures import (
    asking_session,
    busy_session,
    finished_session,
    registry_record,
    write_registry,
    write_transcript,
)

from crowsnest import eventlog, watch


@pytest.fixture
def homes(tmp_path, monkeypatch):
    """``(config, put)``: homes ``near`` and ``far``, and what writes a session there."""
    where = {name: tmp_path / name / "claude" for name in ("near", "far")}
    config = tmp_path / "config.toml"
    config.write_text(
        f"[[homes]]\nname = 'near'\npath = '{where['near']}'\n\n"
        f"[[homes]]\nname = 'far'\npath = '{where['far']}'\nremote = true\n"
    )
    monkeypatch.setattr("crowsnest.tools.liveness_rule", lambda home: lambda record: True)
    told = {"idle": finished_session, "busy": busy_session, "waiting": asking_session}
    clock = [1_000_000]

    def put(home, status, name="docs"):
        clock[0] += 1000
        write_transcript(where[home], "/w/demo", "s1", told[status]("s1"))
        record = registry_record(
            101, "s1", name=name, status=status, status_at_ms=clock[0]
        )
        write_registry(where[home], record)

    put("near", "busy")
    put("far", "idle")
    return config, put


def ticks(config, tmp_path, *steps, **kw):
    """The events of one tick per step, each step run before its tick."""
    todo = list(steps)
    stream = watch.events(
        all_homes=True,
        config=config,
        ticks=len(steps),
        sleep=lambda s: todo.pop(0)(),
        events_path=tmp_path / "events.jsonl",
        attention_store={},
        **kw,
    )
    return [(e["kind"], e.get("home", "")) for e in stream]


def hook(tmp_path, event, **more):
    line = {"event": event, "session_id": "s1", "name": "docs", **more}
    with (tmp_path / "events.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(line) + "\n")


def test_each_homes_wait_is_told_with_its_home(homes, tmp_path):
    config, put = homes
    got = ticks(
        config, tmp_path, lambda: put("near", "waiting"), lambda: put("far", "waiting")
    )
    assert got == [("waiting", "near"), ("waiting", "far")]


def test_a_hooks_line_stands_for_this_machines_session_alone(homes, tmp_path):
    config, put = homes

    def asks():
        hook(tmp_path, "notification", notification_type="permission_prompt")

    def both_wait():
        put("near", "waiting")
        put("far", "waiting")

    assert ticks(config, tmp_path, asks, both_wait) == [
        ("needs-you", ""),
        ("waiting", "far"),
    ]


def test_a_turn_a_hook_said_ended_is_told_once_and_the_copys_still(homes, tmp_path):
    config, put = homes
    put("far", "busy")

    def both_end():
        hook(tmp_path, "stop", detail="done")
        put("near", "idle")
        put("far", "idle")

    assert ticks(config, tmp_path, both_end) == [("stopped", ""), ("idle", "far")]


def test_a_cursor_keeps_both(homes, tmp_path):
    config, put = homes
    kw = {"all_homes": True, "config": config, "attention_store": {}}
    kw["events_path"] = tmp_path / "events.jsonl"
    (end,) = watch.events(ticks=1, sleep=lambda s: None, tick_ends=True, **kw)
    state = json.loads(json.dumps(end.state))
    assert len(state["before"]) == 2
    put("near", "waiting")
    got = watch.events(ticks=1, sleep=lambda s: None, resume=state, **kw)
    assert [(e["kind"], e["home"]) for e in got] == [("waiting", "near")]


def test_a_cursor_that_knew_ids_alone_goes_on_and_learns_the_one_it_hid(homes, tmp_path):
    config, put = homes
    kw = {"all_homes": True, "config": config, "attention_store": {}}
    kw["events_path"] = tmp_path / "events.jsonl"
    (end,) = watch.events(ticks=1, sleep=lambda s: None, tick_ends=True, **kw)
    path = tmp_path / "cursor.json"
    before = {"s1": end.state["before"]["far/s1"]}
    watch.write_cursor(path, {**end.state, "v": 1, "before": before})
    put("far", "busy")
    got = watch.events(
        ticks=1, sleep=lambda s: None, resume=watch.read_cursor(path), **kw
    )
    assert sorted((e["kind"], e["home"]) for e in got) == [
        ("busy", "far"),
        ("started", "near"),
    ]
    watch.write_cursor(path, {**end.state, "v": watch.CURSOR_VERSION + 1})
    assert watch.read_cursor(path) is None


def test_the_event_log_keeps_both_and_reads_a_state_that_named_no_home(homes, tmp_path):
    config, put = homes
    state, log = tmp_path / "state.json", tmp_path / "log.jsonl"

    def run():
        return eventlog.record_changes(
            all_homes=True, config=config, state_path=state, events_path=log
        )

    assert run() == 0
    doc = json.loads(state.read_text())
    assert len(doc["sessions"]) == 2
    put("near", "waiting")
    assert run() == 1
    (line,) = [json.loads(x) for x in log.read_text().splitlines()]
    assert (line["event"], line["home"]) == ("waiting", "near") and line["status_at"]
    # as an older crowsnest kept it: by id alone, one of the two
    doc = json.loads(state.read_text())
    doc["sessions"] = {"s1": doc["sessions"]["near/s1"]}
    state.write_text(json.dumps(doc))
    assert run() == 1  # the copy it had hidden: started, and nothing exited
    assert json.loads(log.read_text().splitlines()[-1])["event"] == "started"


def _named(config, near, far="far"):
    text = config.read_text()
    config.write_text(text.replace("name = 'near'", near).replace("name = 'far'", f"name = '{far}'"))  # fmt: skip


def test_a_home_that_gets_another_name_starts_and_ends_nothing(homes, tmp_path):
    config, put = homes
    kw = {"all_homes": True, "config": config, "attention_store": {}}
    kw["events_path"] = tmp_path / "events.jsonl"
    state, log = tmp_path / "state.json", tmp_path / "log.jsonl"
    record = {"all_homes": True, "config": config}
    record |= {"state_path": state, "events_path": log}
    put("near", "waiting")
    eventlog.record_changes(**record)
    (end,) = watch.events(ticks=1, sleep=lambda s: None, tick_ends=True, **kw)
    resume = json.loads(json.dumps(end.state)) | {"announced": ["near/s1"]}
    _named(config, "name = 'laptop'")
    assert eventlog.record_changes(**record) == 0
    # its wait was told under the old name: not again when its hook's line comes
    got = watch.events(
        ticks=1,
        sleep=lambda s: hook(
            tmp_path, "notification", notification_type="permission_prompt"
        ),
        resume=resume,
        **kw,
    )
    assert list(got) == []


def test_a_wait_told_by_the_bare_id_is_not_told_again(homes, tmp_path):
    """By a cursor from before #855, or by a hook before the session was listed."""
    config, put = homes
    kw = {"all_homes": True, "config": config, "attention_store": {}}
    kw["events_path"] = tmp_path / "events.jsonl"
    put("near", "waiting")
    (end,) = watch.events(ticks=1, sleep=lambda s: None, tick_ends=True, **kw)
    state = json.loads(json.dumps(end.state)) | {"announced": ["s1"]}
    steps = [lambda: None, lambda: hook(tmp_path, "notification", notification_type="permission_prompt")]  # fmt: skip
    got = watch.events(ticks=2, sleep=lambda s: steps.pop(0)(), resume=state, **kw)
    assert list(got) == []


def test_a_hook_marks_the_home_that_waits_and_not_the_other(homes, tmp_path):
    config, put = homes
    config.write_text(config.read_text().replace("remote = true\n", ""))
    put("far", "busy")

    def near_waits():
        put("near", "waiting")
        hook(tmp_path, "notification", notification_type="permission_prompt")

    got = ticks(config, tmp_path, near_waits, lambda: put("far", "waiting"))
    assert got == [("needs-you", ""), ("waiting", "far")]


def test_the_state_file_reads_as_before_where_no_id_is_there_twice(homes, tmp_path):
    config, _put = homes
    state = tmp_path / "state.json"
    given = {"all_homes": True, "config": config, "state_path": state}
    given["events_path"] = tmp_path / "log.jsonl"
    eventlog.record_changes(**given)
    assert set(json.loads(state.read_text())["sessions"]) == {"near/s1", "far/s1"}
    config.write_text(config.read_text().split("\n\n")[0] + "\n")
    eventlog.record_changes(**given)
    assert set(json.loads(state.read_text())["sessions"]) == {"s1"}


def test_a_stop_is_told_once_though_the_other_home_of_this_machine_waits(homes, tmp_path):
    config, put = homes
    config.write_text(config.read_text().replace("remote = true\n", ""))
    put("far", "waiting")
    put("near", "busy")

    def near_stops():
        hook(tmp_path, "stop", detail="done")
        put("near", "idle")

    assert ticks(config, tmp_path, near_stops) == [("stopped", "")]
