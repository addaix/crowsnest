"""Recent sessions (#514): one record per closed session, written where every close
happens, so a finder reads a small window before any deep transcript search.

Off by default (``[guard] recent_days = 0``): nothing is written and no close changes.
"""

from __future__ import annotations

import json
import time

import pytest
from test_guard import _session

from crowsnest import guard, recent
from crowsnest.config import GuardSettings, guard_settings
from crowsnest.ledger import update_ledger

DAY = 86400.0


def _close(tmp_path, sessions, *, days, result="closed", store=None):
    return guard._close_each(
        sessions,
        settings=GuardSettings(recent_days=days),
        closer=lambda s: result,
        log_path=tmp_path / "reaped.jsonl",
        by="test",
        recent_store=store,
    )


# --- written where sessions close ----------------------------------------------------


def test_a_closed_session_is_recorded_with_how_to_find_it_and_get_back(tmp_path):
    update_ledger(
        "parser",
        state="done: the CSV parser handles quoted commas",
        open_questions="should empty rows be kept?",
    )
    store = {}
    s = _session(7, name="parser", cwd=str(tmp_path))
    _close(tmp_path, [s], days=30, store=store)
    doc = store[s.session_id]
    assert doc["name"] == "parser" and doc["cwd"] == str(tmp_path)
    assert doc["session_id"] == s.session_id
    assert "claude" in doc["resume"] and s.session_id in doc["resume"]
    assert "CSV parser" in doc["did"]
    assert "empty rows" in doc["open"]
    assert doc["by"] == "test" and doc["closed_at"]


def test_off_by_default_nothing_is_written(tmp_path):
    store = {}
    _close(tmp_path, [_session(7)], days=0, store=store)
    assert store == {}
    assert GuardSettings().recent_days == 0
    default = recent.dflt_store()
    _close(tmp_path, [_session(8)], days=0)
    assert list(default) == []


def test_a_session_that_was_not_closed_is_not_recorded(tmp_path):
    store = {}
    _close(tmp_path, [_session(7)], days=30, result="kept: busy", store=store)
    assert store == {}


def test_a_failing_record_never_stops_the_closes(tmp_path):
    class Broken(dict):
        def __setitem__(self, key, value):
            raise OSError("disk full")

    out = _close(tmp_path, [_session(1), _session(2)], days=30, store=Broken())
    assert [o["result"] for o in out] == ["closed", "closed"]
    assert all("disk full" in o.get("recent", "") for o in out)


def test_the_default_store_is_one_json_file_per_session(tmp_path):
    _close(tmp_path, [_session(7, name="parser")], days=30)
    store = recent.dflt_store()
    (key,) = list(store)
    assert store[key]["name"] == "parser"
    files = list(recent.recent_dir().glob("*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["name"] == "parser"


def test_a_key_that_is_not_a_session_id_never_becomes_a_file(tmp_path):
    store = recent.dflt_store()
    for bad in ("../escape", "a/b", "", "x" * 200):
        with pytest.raises(KeyError):
            store[bad] = {"name": "x"}
    assert list(recent.recent_dir().glob("*")) == []


# --- the window ---------------------------------------------------------------------


def test_records_older_than_the_window_are_dropped_at_the_next_write():
    now = time.time()
    store = {
        "old": {"session_id": "old", "closed_at": recent.stamp(now - 40 * DAY)},
        "new": {"session_id": "new", "closed_at": recent.stamp(now - 2 * DAY)},
        "odd": {"session_id": "odd", "closed_at": "not a time"},
    }
    recent.prune(store, days=30, now=now)
    assert set(store) == {"new", "odd"}  # a record it cannot date is kept, never guessed


# --- the finder reads it ------------------------------------------------------------


def _store_with(now):
    return {
        "a": {
            "session_id": "a",
            "name": "parser",
            "cwd": "/w/csvkit",
            "did": "fixed quoted commas",
            "open": "",
            "closed_at": recent.stamp(now - DAY),
        },
        "b": {
            "session_id": "b",
            "name": "deploy",
            "cwd": "/w/site",
            "did": "deployed the blog",
            "open": "",
            "closed_at": recent.stamp(now - 3600),
        },
        "c": {
            "session_id": "c",
            "name": "old",
            "cwd": "/w/x",
            "did": "quoted commas long ago",
            "open": "",
            "closed_at": recent.stamp(now - 50 * DAY),
        },
    }


def test_find_lists_the_window_newest_first():
    now = time.time()
    got = recent.find(store=_store_with(now), days=30, now=now)
    assert [d["session_id"] for d in got] == ["b", "a"]


def test_find_ranks_by_how_many_query_words_a_record_holds():
    now = time.time()
    got = recent.find("csvkit quoted commas", store=_store_with(now), days=30, now=now)
    assert [d["session_id"] for d in got] == ["a"]  # b holds none; c is out of the window
    assert got[0]["match"] == 3


def test_the_cli_answers_from_the_store(tmp_path, capsys):
    from crowsnest import __main__ as cli

    _close(tmp_path, [_session(7, name="parser", cwd="/w/csvkit")], days=30)
    cli.main(["recent", "csvkit"])
    out = capsys.readouterr().out
    assert "parser" in out and "claude" in out
    cli.main(["recent", "--json"])
    assert json.loads(capsys.readouterr().out)["sessions"][0]["name"] == "parser"


# --- the switch ----------------------------------------------------------------------


def test_the_config_reads_and_checks_recent_days(tmp_path):
    config = tmp_path / "c.toml"
    config.write_text("[guard]\nrecent_days = 30\n")
    assert guard_settings(path=config).recent_days == 30
    for bad in ("-1", "400", "true", '"30"', "1.5"):
        config.write_text(f"[guard]\nrecent_days = {bad}\n")
        with pytest.raises(ValueError, match="recent_days"):
            guard_settings(path=config)
