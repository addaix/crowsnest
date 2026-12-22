"""Event lines as CloudEvents (#180): written only when asked, read either way."""

from __future__ import annotations

import json

import pytest

from crowsnest import eventlog, hook, lineage, watch
from crowsnest.cloudevent import unwrap, wrap

FLAT = {
    "event": "stop",
    "at": "2026-02-01T10:00:00+00:00",
    "session_id": "sid-1",
    "name": "fixer",
    "source": "registry",
    "detail": "Merged.",
}


@pytest.fixture
def log(tmp_path):
    return tmp_path / "events.jsonl"


@pytest.fixture
def config(tmp_path, monkeypatch):
    file = tmp_path / "config.toml"
    monkeypatch.setenv("CROWSNEST_CONFIG", str(file))
    return file


def lines(log):
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]


def test_a_line_stays_flat_unless_the_config_says_otherwise(log, config):
    hook.append_event(FLAT, events_path=log)
    config.write_text("[event_log]\ncloudevents = false\n")
    hook.append_event(FLAT, events_path=log)
    config.write_text(
        "[event_log]\ncloudevents = 'yes'\n"
    )  # unreadable: never costs the line
    hook.append_event(FLAT, events_path=log)
    assert lines(log) == [FLAT] * 3
    config.write_text("[event_log]\ncloudevents = true\n")
    hook.append_event(FLAT, events_path=log)
    event = lines(log)[-1]
    assert set(event) == {
        "specversion", "id", "source", "type", "subject", "time", "datacontenttype", "data",
    }  # fmt: skip
    assert (event["specversion"], event["type"], event["subject"], event["time"]) == (
        "1.0", "crowsnest.stop", "sid-1", FLAT["at"],
    )  # fmt: skip


def test_every_reader_reads_both_forms_alike(log):
    """The log read across, the watch's tail, and the names lineage takes from it."""
    second = {**FLAT, "session_id": "sid-2", "name": "parser"}
    hook.append_event(FLAT, events_path=log)
    hook.append_event(second, events_path=log, cloudevents=True)
    flat, opened = eventlog.read(
        events_path=log, since="2026-01-01T00:00:00Z", events=["stop"]
    )
    assert set(opened) - set(flat) == {"origin"} and opened["origin"].startswith(
        "/crowsnest/"
    )
    assert {k: opened[k] for k in second} == second
    assert eventlog.line(opened) == eventlog.line(flat).replace("fixer", "parser")
    assert [r["name"] for r in eventlog.read(events_path=log, sessions=["parser"])] == [
        "parser"
    ]

    tailed, _ = watch.tail_events(log, (0, 0))
    assert [watch.hook_event(r)["name"] for r in tailed] == ["fixer", "parser"]

    names = lineage.names_by_session_id(
        events_path=log, lineage_path=log.with_name("none")
    )
    assert names == {"sid-1": "fixer", "sid-2": "parser"}


def test_each_line_has_an_id_of_its_own_and_names_its_machine(log, monkeypatch):
    monkeypatch.setenv("CROWSNEST_MACHINE", "m1")
    for _ in range(2):
        hook.append_event(FLAT, events_path=log, cloudevents=True)
    one, two = eventlog.read(events_path=log)
    assert one["id"] != two["id"] and one["origin"] == two["origin"] == "/crowsnest/m1"


@pytest.mark.parametrize(
    "line",
    [
        {"specversion": "1.0", "data": "text"},
        {"event": "stop", "data": {"a": 1}},
        {"specversion": "1.0", "data": {}},
        {},
    ],
)
def test_a_line_that_is_no_envelope_or_an_odd_one_is_read_without_failing(log, line):
    log.write_text(json.dumps(line) + "\n")
    (record,) = eventlog.read(events_path=log)
    assert eventlog.line(record) and record["id"]


def test_a_flat_line_with_data_of_its_own_is_no_envelope():
    line = {"event": "stop", "at": "x", "data": {"a": 1}}
    assert unwrap(line) == line


def test_the_envelopes_own_fields():
    """A name with characters a URI may not hold is escaped: ``source`` is half of the key
    logs are deduplicated on."""
    from urllib.parse import urlsplit

    event = wrap(
        {"event": "stop", "at": "x", "name": "fixer"}, machine="Zo\u00e9's box #1"
    )
    assert event["source"] == "/crowsnest/Zo%C3%A9%27s%20box%20%231"
    assert urlsplit(event["source"]).fragment == ""
    assert event["subject"] == "fixer"
    assert event["datacontenttype"] == "application/json"


def test_the_table_can_be_asked_for(config):
    from crowsnest.configget import SECTIONS

    assert "event_log" in SECTIONS


def test_a_record_with_no_session_has_no_subject():
    event = wrap({"event": "page_stale", "at": "x"})
    assert "subject" not in event and unwrap(event)["event"] == "page_stale"
