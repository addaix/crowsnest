"""The second event source: what the hook log adds to the polled registry diff.

Kept apart from ``test_watch.py``, which owns the registry diff on its own.
"""

import json
import os
from pathlib import Path

import pytest
from fixtures import (
    alive,
    assistant,
    busy_session,
    demo_home,
    registry_record,
    stamp,
    write_registry,
    write_transcript,
)

from crowsnest.watch import (
    diff,
    events,
    hook_event,
    snapshot,
    tail_events,
    tail_position,
)


def write_events(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record) + "\n")
    return path


def stop_line(name="parser", session="s2", detail="Parser refactored."):
    return {
        "at": "2026-09-06T10:09:00+00:00",
        "event": "stop",
        "session_id": session,
        "name": name,
        "project": "demo",
        "detail": detail,
    }


def test_a_notification_becomes_a_needs_you_line_carrying_its_kind():
    event = hook_event(
        {
            "at": "2026-09-06T10:00:00+00:00",
            "event": "notification",
            "session_id": "s3",
            "name": "shipper",
            "project": "other_proj",
            "detail": "Claude needs your permission to use Bash",
            "notification_type": "permission_prompt",
        }
    )
    assert event["kind"] == "needs-you"
    assert event["waiting_for"] == "permission_prompt"
    assert event["detail"] == "Claude needs your permission to use Bash"
    assert set(event) == set(hook_event(stop_line()))  # one shape for both sources


def test_the_baseline_skips_what_is_already_in_the_log(tmp_path):
    home = demo_home(tmp_path)
    log = write_events(tmp_path / "events.jsonl", stop_line(detail="yesterday"))
    stream = events(
        home=home, is_alive=alive, ticks=1, sleep=lambda s: None, events_path=log
    )
    assert list(stream) == []


def test_a_hook_line_appended_during_a_tick_is_yielded(tmp_path):
    home = demo_home(tmp_path)
    log = tmp_path / "events.jsonl"

    def sleep(_):
        write_events(log, stop_line(detail="Parser refactored; 40 tests green."))

    [event] = list(
        events(home=home, is_alive=alive, ticks=1, sleep=sleep, events_path=log)
    )
    assert event["kind"] == "stopped" and event["name"] == "parser"
    assert event["detail"] == "Parser refactored; 40 tests green."


def test_a_hook_stop_suppresses_the_polled_idle_for_the_same_session(tmp_path):
    home = demo_home(tmp_path)
    log = tmp_path / "events.jsonl"

    def sleep(_):
        """The turn ends: the hook says so, and the registry catches up in the same tick."""
        write_events(log, stop_line())
        write_transcript(
            home,
            "/w/demo",
            "s2",
            [*busy_session("s2"), assistant("Done.", at=stamp(1, 10, 9), session="s2")],
        )
        write_registry(home, registry_record(102, "s2", name="parser", status="idle"))

    got = list(events(home=home, is_alive=alive, ticks=1, sleep=sleep, events_path=log))
    assert [event["kind"] for event in got] == ["stopped"]
    assert got[0]["detail"] == "Parser refactored."  # the hook's reason, not a guess


def test_an_idle_nobody_hooked_still_comes_from_the_registry(tmp_path):
    home = demo_home(tmp_path)
    log = tmp_path / "events.jsonl"

    def sleep(_):
        write_events(log, stop_line(name="shipper", session="s3"))
        write_transcript(
            home,
            "/w/demo",
            "s2",
            [*busy_session("s2"), assistant("Done.", at=stamp(1, 10, 9), session="s2")],
        )
        write_registry(home, registry_record(102, "s2", name="parser", status="idle"))

    got = {
        event["kind"]: event
        for event in events(
            home=home, is_alive=alive, ticks=1, sleep=sleep, events_path=log
        )
    }
    assert set(got) == {"stopped", "idle"}
    assert got["idle"]["name"] == "parser" and got["stopped"]["name"] == "shipper"


def test_a_log_that_never_appears_leaves_the_stream_as_the_registry_diff(tmp_path):
    home = demo_home(tmp_path)
    stream = events(
        home=home,
        is_alive=alive,
        ticks=1,
        sleep=lambda s: None,
        events_path=tmp_path / "never" / "events.jsonl",
    )
    assert list(stream) == []


def test_tail_reads_only_what_is_new(tmp_path):
    log = write_events(tmp_path / "events.jsonl", {"n": 0})
    position = tail_position(log)
    assert tail_events(log, position) == ([], position)
    write_events(log, {"n": 1}, {"n": 2})
    records, position = tail_events(log, position)
    assert records == [{"n": 1}, {"n": 2}]
    assert tail_events(log, position)[0] == []


def test_a_rotated_log_is_read_from_the_start_of_the_new_one(tmp_path):
    log = write_events(tmp_path / "events.jsonl", {"n": 0}, {"n": 1})
    position = tail_position(log)
    log.rename(tmp_path / "events-old.jsonl")
    write_events(log, {"n": 2})
    records, _ = tail_events(log, position)
    assert records == [{"n": 2}]  # not skipped past, and yesterday not replayed


def test_lines_written_just_before_a_rotation_are_streamed_first(tmp_path):
    """#202: a tail mid-file, two lines, a rotation, one line: all three, in order."""
    from crowsnest import hook

    log = tmp_path / "events.jsonl"
    hook.append_event({"n": 0}, events_path=log)
    position = tail_position(log)
    hook.append_event({"n": 1}, events_path=log)
    hook.append_event({"n": 2}, events_path=log)
    assert hook.rotate(log, max_bytes=1) is not None  # renamed to events-<stamp>.jsonl
    hook.append_event({"n": 3}, events_path=log)
    records, position = tail_events(log, position)
    assert records == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert tail_events(log, position)[0] == []  # and nothing replayed


def test_a_rotation_whose_old_file_was_pruned_still_reads_the_new_one(tmp_path):
    from crowsnest import hook

    log = tmp_path / "events.jsonl"
    # Longer than the line that replaces it: a filesystem that reuses the freed inode
    # (ext4 does, at once) then still reads as a shorter file, i.e. a truncation.
    hook.append_event({"n": 0, "pad": "x" * 60}, events_path=log)
    position = tail_position(log)
    retired = hook.rotate(log, max_bytes=1)
    retired.unlink()  # pruned by hand
    hook.append_event({"n": 1}, events_path=log)
    assert tail_events(log, position)[0] == [{"n": 1}]


def test_a_truncated_log_is_read_from_the_start(tmp_path):
    log = write_events(tmp_path / "events.jsonl", {"n": 0}, {"n": 1})
    position = tail_position(log)
    log.write_text('{"n": 9}\n')
    assert tail_events(log, position)[0] == [{"n": 9}]


def test_a_half_written_line_is_left_for_the_next_read(tmp_path):
    log = tmp_path / "events.jsonl"
    position = tail_position(log)
    log.write_text('{"n": 0}\n{"n": 1')
    records, position = tail_events(log, position)
    assert records == [{"n": 0}]
    log.write_text('{"n": 0}\n{"n": 1}\n')
    assert tail_events(log, position)[0] == [{"n": 1}]


def test_a_line_that_is_not_json_is_stepped_over(tmp_path):
    log = tmp_path / "events.jsonl"
    position = tail_position(log)
    log.write_text('nonsense\n{"n": 1}\n[1, 2]\n')
    assert tail_events(log, position)[0] == [{"n": 1}]


def test_a_session_flipping_between_busy_and_shell_is_not_news(tmp_path):
    home = demo_home(tmp_path)
    before = snapshot(home=home, is_alive=alive)
    write_registry(home, registry_record(102, "s2", name="parser", status="shell"))
    assert diff(before, snapshot(home=home, is_alive=alive)) == []
    write_registry(home, registry_record(102, "s2", name="parser", status="idle"))
    [event] = diff(before, snapshot(home=home, is_alive=alive))
    assert event["kind"] == "idle"


def test_an_ask_line_is_a_loud_ask_event():
    from crowsnest.watch import LOUD_KINDS

    event = hook_event({**stop_line(detail="For the user: pick a name."), "event": "ask"})
    assert event["kind"] == "ask" and "ask" in LOUD_KINDS
    assert event["detail"] == "For the user: pick a name."


def test_a_waiting_episode_is_announced_once(tmp_path):
    # #141: every needs-you duplicated a registry `waiting` seconds earlier.
    home = demo_home(tmp_path)
    log = tmp_path / "events.jsonl"
    needs = {
        **stop_line(name="parser", session="s2", detail="permission for Bash"),
        "event": "notification",
        "notification_type": "permission_prompt",
    }
    steps = iter(
        [
            lambda: write_registry(
                home,
                registry_record(
                    102, "s2", name="parser", status="waiting", waiting_for="permission"
                ),
            ),
            lambda: write_events(log, needs),  # the hook, a tick later: already said
            lambda: write_registry(
                home, registry_record(102, "s2", name="parser", status="busy")
            ),
            lambda: write_events(log, needs),  # a new episode: said again
        ]
    )
    got = list(
        events(
            home=home,
            is_alive=alive,
            ticks=4,
            sleep=lambda _: next(steps)(),
            events_path=log,
        )
    )
    assert [e["kind"] for e in got] == ["waiting", "busy", "needs-you"]


def test_a_needs_you_first_suppresses_the_registry_waiting_of_the_same_episode(tmp_path):
    home = demo_home(tmp_path)
    log = tmp_path / "events.jsonl"
    needs = {
        **stop_line(name="parser", session="s2", detail="permission for Bash"),
        "event": "notification",
        "notification_type": "permission_prompt",
    }

    def sleep(_):
        write_events(log, needs)
        write_registry(
            home,
            registry_record(
                102, "s2", name="parser", status="waiting", waiting_for="permission"
            ),
        )

    got = list(events(home=home, is_alive=alive, ticks=1, sleep=sleep, events_path=log))
    assert [e["kind"] for e in got] == ["needs-you"]


def test_two_rotations_between_reads_lose_no_middle_file(tmp_path):
    """#399: remember a position, one line, rotate, one line, rotate, one line: all three."""
    from crowsnest import hook

    log = tmp_path / "events.jsonl"
    hook.append_event({"n": 0}, events_path=log)
    position = tail_position(log)
    hook.append_event({"n": 1}, events_path=log)
    assert hook.rotate(log, max_bytes=1) is not None
    hook.append_event({"n": 2}, events_path=log)
    assert hook.rotate(log, max_bytes=1) is not None
    hook.append_event({"n": 3}, events_path=log)
    records, position = tail_events(log, position)
    assert records == [{"n": 1}, {"n": 2}, {"n": 3}]
    assert tail_events(log, position)[0] == []


def _rotated(log, record):
    """``log`` retired and a new one begun with ``record``, as a hook does it."""
    from crowsnest import hook

    retired = hook.rotate(log, max_bytes=1)
    assert retired is not None
    # retired files are read by their time: one apart, however coarse the file system's is
    nth = len(list(log.parent.iterdir()))
    os.utime(retired, (1_800_000_000 + nth, 1_800_000_000 + nth))
    write_events(log, record)


@pytest.mark.skipif(os.name == "nt", reason="an open file cannot be renamed there")
@pytest.mark.parametrize("when", ["before the open", "after the open"])
@pytest.mark.parametrize("behind", [False, True])
def test_a_rotation_in_the_middle_of_a_read_loses_and_repeats_nothing(
    tmp_path, monkeypatch, when, behind
):
    """``behind``: the file the reader remembers was already rotated away once."""
    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0})
    position = tail_position(log)
    write_events(log, {"n": 1})
    if behind:
        _rotated(log, {"n": 2})
    real, due = Path.open, [True]

    def opened(self, *args, **kwargs):
        if self != log or args != ("rb",) or not due:
            return real(self, *args, **kwargs)
        due.clear()
        if when == "before the open":
            _rotated(log, {"n": 3, "pad": "x" * 50})
            return real(self, *args, **kwargs)
        stream = real(self, *args, **kwargs)
        _rotated(log, {"n": 3, "pad": "x" * 50})
        return stream

    monkeypatch.setattr(Path, "open", opened)
    first, position = tail_events(log, position)
    assert not due
    write_events(log, {"n": 4})
    second, _ = tail_events(log, position)
    assert [r["n"] for r in first + second] == [1, *([2] if behind else []), 3, 4]


@pytest.mark.skipif(os.name == "nt", reason="an open file cannot be renamed there")
def test_a_rotation_while_the_retired_files_are_read_repeats_nothing(
    tmp_path, monkeypatch
):
    """The live file, listed and then retired before it is opened, is not what its name
    opens any more: the newer one read there would be read again."""
    from crowsnest import eventlog

    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0})
    position = tail_position(log)
    write_events(log, {"n": 1})
    _rotated(log, {"n": 2, "pad": "x" * 50})
    real, listings = eventlog.files, []

    def files(path=None):
        found = real(path)
        listings.append(1)
        if len(listings) == 2:  # the first one looked for the remembered file
            _rotated(log, {"n": 3, "pad": "x" * 90})
        return found

    monkeypatch.setattr(eventlog, "files", files)
    first, position = tail_events(log, position)
    assert len(listings) == 2
    second, position = tail_events(log, position)
    write_events(log, {"n": 4})
    third, _ = tail_events(log, position)
    assert [r["n"] for r in first + second + third] == [1, 2, 3, 4]


def test_what_was_retired_after_the_file_being_read_is_left_for_the_next_read(tmp_path):
    from crowsnest.watch import _retired_since

    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0})
    remembered = log.stat().st_ino
    _rotated(log, {"n": 1})
    being_read = log.stat().st_ino
    _rotated(log, {"n": 2, "pad": "x" * 50})
    _rotated(log, {"n": 3, "pad": "x" * 90})
    got = _retired_since(log, remembered, 0, until=being_read)
    assert [r["n"] for r in got] == [0]


def test_a_log_that_cannot_be_opened_this_once_keeps_its_place(tmp_path, monkeypatch):
    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0})
    position = tail_position(log)
    write_events(log, {"n": 1})
    with monkeypatch.context() as patched:

        def refused(self, *args, **kwargs):
            raise PermissionError(13, "in use")

        patched.setattr(Path, "open", refused)
        patched.setattr(Path, "iterdir", refused)
        assert tail_events(log, position) == ([], position)
    assert [r["n"] for r in tail_events(log, position)[0]] == [1]


def test_a_read_between_the_rename_and_the_next_line_keeps_its_place(tmp_path):
    from crowsnest import hook

    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0})
    position = tail_position(log)
    write_events(log, {"n": 1})
    assert hook.rotate(log, max_bytes=1) is not None and not log.exists()
    first, position = tail_events(log, position)
    write_events(log, {"n": 2})
    second, _ = tail_events(log, position)
    assert [r["n"] for r in first + second] == [1, 2]


def test_a_log_that_is_gone_for_good_is_read_from_the_start_when_it_returns(tmp_path):
    log = tmp_path / "events.jsonl"
    write_events(log, {"n": 0}, {"n": 1})
    position = tail_position(log)
    log.rename(tmp_path / "elsewhere.txt")
    assert tail_events(log, position) == ([], (-1, 0))
