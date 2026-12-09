"""The tail cache (``read_activity(cache=)``): an unchanged transcript is read once."""

from __future__ import annotations

import json
import os

import pytest
from fixtures import assistant, stamp, user

from crowsnest import activity
from crowsnest.activity import dflt_cache, read_activity


def _write(path, records):
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


@pytest.fixture
def transcript(tmp_path):
    path = tmp_path / "s1.jsonl"
    _write(
        path,
        [user("first ask", at=stamp(1, 9)), assistant("first answer", at=stamp(1, 9, 1))],
    )
    return path


@pytest.fixture
def counted(monkeypatch):
    """How many times the tail was really read."""
    calls = []
    real = activity._read_activity

    def spy(*args, **kwargs):
        calls.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(activity, "_read_activity", spy)
    return calls


def test_an_unchanged_transcript_is_read_once(transcript, counted):
    cache = {}
    one = read_activity(transcript, session_id="s1", cache=cache)
    two = read_activity(transcript, session_id="s1", cache=cache)
    assert one == two
    assert one.last_user_prompt == "first ask"
    assert len(counted) == 1


def test_a_cached_reading_equals_a_fresh_one(transcript):
    tools_call = assistant(
        at=stamp(1, 9, 2),
        blocks=[
            {
                "type": "tool_use",
                "id": "t1",
                "name": "Bash",
                "input": {"description": "List"},
            }
        ],
    )
    with transcript.open("a") as f:
        f.write(json.dumps(tools_call) + "\n")
    cache = {}
    read_activity(transcript, session_id="s1", cache=cache)
    cached = read_activity(transcript, session_id="s1", cache=cache)
    assert cached == read_activity(transcript, session_id="s1")
    assert isinstance(cached.recent_tools, tuple) and isinstance(cached.in_flight, tuple)


def test_an_appended_record_is_read(transcript, counted):
    cache = {}
    read_activity(transcript, session_id="s1", cache=cache)
    with transcript.open("a") as f:
        f.write(json.dumps(user("second ask", at=stamp(1, 10))) + "\n")
    assert read_activity(transcript, session_id="s1", cache=cache).last_user_prompt == (
        "second ask"
    )
    assert len(counted) == 2


def test_a_rewrite_of_the_same_size_and_time_is_read(transcript, counted):
    cache = {}
    read_activity(transcript, session_id="s1", cache=cache)
    before = transcript.stat()
    text = transcript.read_text().replace("first ask", "other ask")
    transcript.write_text(text)
    os.utime(transcript, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert transcript.stat().st_size == before.st_size
    assert read_activity(transcript, session_id="s1", cache=cache).last_user_prompt == (
        "other ask"
    )
    assert len(counted) == 2


def test_each_reading_shape_has_its_own_entry(transcript, counted):
    cache = {}
    read_activity(transcript, session_id="s1", recent=1, cache=cache)
    read_activity(transcript, session_id="s1", recent=3, cache=cache)
    read_activity(transcript, session_id="s1", recent=3, cache=cache)
    assert len(counted) == 2
    assert len(cache) == 2


def test_no_cache_reads_every_time(transcript, counted):
    read_activity(transcript, session_id="s1")
    read_activity(transcript, session_id="s1")
    assert len(counted) == 2


def test_a_missing_transcript_is_never_cached(tmp_path):
    cache = {}
    got = read_activity(tmp_path / "gone.jsonl", cache=cache)
    assert got.last_user_prompt == ""
    assert cache == {}


def test_the_disk_cache_survives_a_new_process_and_a_broken_file(transcript, counted):
    store = dflt_cache()
    read_activity(transcript, session_id="s1", cache=store)
    assert len(store) == 1
    read_activity(transcript, session_id="s1", cache=dflt_cache())
    assert len(counted) == 1
    (key,) = list(store)
    store._path(key).write_text("{not json")
    assert read_activity(transcript, session_id="s1", cache=store).last_user_prompt == (
        "first ask"
    )
    assert len(counted) == 2


def test_a_cache_that_cannot_keep_never_fails_the_reader(transcript):
    class Full(dict):
        def __setitem__(self, key, value):
            raise OSError("disk full")

    assert read_activity(transcript, cache=Full()).last_user_prompt == "first ask"


def test_the_roster_reads_through_the_cache(tmp_path, monkeypatch, counted):
    from fixtures import alive, demo_home

    from crowsnest import registry, tools

    monkeypatch.setattr(registry, "pid_alive", alive)
    monkeypatch.setattr(
        tools,
        "live_sessions",
        lambda **kw: registry.live_sessions(**{"is_alive": alive, **kw}),
    )
    home = demo_home(tmp_path)
    tools.roster(home=home)
    reads = len(counted)
    assert reads
    tools.roster(home=home)
    assert len(counted) == reads
