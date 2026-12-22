"""The hook: one event line always, two ledger fields on a stop, and never a failure.

Everything here runs inside somebody else's session, so the tests that matter most are
the ones about what happens when things are wrong: a payload with no session, an
unreadable transcript, a directory that cannot be written. None of them may raise.
"""

import json
import time

import pytest
from fixtures import (
    alive,
    big_transcript,
    demo_home,
    hook_payload,
)

from crowsnest import hook, registry
from crowsnest.ledger import read_ledger, split_stamp


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A crowsnest data directory of its own, so nothing here touches the real one."""
    where = tmp_path / "data"
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(where))
    return where


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A synthetic ~/.claude, with the fixture's notion of which pids are running."""
    monkeypatch.setattr(
        hook,
        "live_sessions",
        lambda **kw: registry.live_sessions(is_alive=alive, **kw),
    )
    return demo_home(tmp_path)


def events_written(data):
    return read_lines(data / "events.jsonl")


def read_lines(path):
    """utf-8 explicitly: crowsnest writes it, and a platform default may not read it."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_stop_writes_an_event_and_the_two_mechanical_ledger_fields(data, home):
    transcript = str(home / "projects" / "-w-demo" / "s1.jsonl")
    done = hook.handle(
        "stop", hook_payload("Stop", session="s1", transcript=transcript), home=home
    )
    assert done["ok"] is True
    [event] = events_written(data)
    assert event["event"] == "stop"
    assert (event["name"], event["project"]) == ("fixer", "demo")
    assert event["detail"] == "Fixed and merged. Nothing is pending."

    fields = read_ledger("fixer")["fields"]
    assert split_stamp(fields["last_asked"]) == (
        "2026-01-01T09:00:00.000Z",
        "fix the widget",
    )
    assert split_stamp(fields["last_said"])[1] == "Fixed and merged. Nothing is pending."


def test_a_stop_never_writes_the_fields_that_are_the_session_s_own_judgement(data, home):
    from crowsnest.ledger import update_ledger

    update_ledger(
        "fixer", state="working", open_questions=["ship?"], decisions=["squash"]
    )
    transcript = str(home / "projects" / "-w-demo" / "s1.jsonl")
    hook.handle("stop", hook_payload(session="s1", transcript=transcript), home=home)
    fields = read_ledger("fixer")["fields"]
    assert fields["state"] == "working"
    assert fields["open_questions"] == "- ship?"
    assert fields["decisions"] == "- squash"


def test_last_assistant_message_is_used_verbatim_when_the_hook_hands_it_over(data, home):
    transcript = str(home / "projects" / "-w-demo" / "s1.jsonl")
    done = hook.handle(
        "stop",
        hook_payload(
            session="s1",
            transcript=transcript,
            last_assistant_message="Straight\nfrom\nthe hook",
        ),
        home=home,
    )
    assert done["record"]["detail"] == "Straight from the hook"


def test_a_notification_carries_the_message_and_the_kind_of_wanting(data, home):
    done = hook.handle(
        "notification",
        hook_payload(
            "Notification",
            session="s3",
            cwd="/w/other_proj",
            message="Claude needs your permission to use Bash",
            notification_type="permission_prompt",
        ),
        home=home,
    )
    assert done["ledger"] == ""  # a notification says nothing durable about the session
    [event] = events_written(data)
    assert event["name"] == "shipper" and event["project"] == "other_proj"
    assert event["detail"] == "Claude needs your permission to use Bash"
    assert event["notification_type"] == "permission_prompt"


def test_a_session_the_registry_does_not_know_still_gets_an_event(data, home):
    hook.handle(
        "stop", hook_payload(session="unregistered-id", cwd="/w/elsewhere"), home=home
    )
    [event] = events_written(data)
    assert event["name"] == "unregist"  # the head of the id, which is all we have
    assert event["project"] == "elsewhere"


def test_an_unreadable_transcript_leaves_the_ledger_fields_alone(data, home):
    from crowsnest.ledger import update_ledger

    update_ledger("fixer", last_asked="09:00 · the old prompt")
    hook.handle("stop", hook_payload(session="s1", transcript="/nope"), home=home)
    assert read_ledger("fixer")["fields"]["last_asked"] == "09:00 · the old prompt"


def test_a_payload_with_no_session_never_raises_and_leaves_one_log_line(data):
    done = hook.handle("stop", {})
    assert done["ok"] is False and "session_id" in done["error"]
    assert not (data / "events.jsonl").exists()
    assert (data / "hook.log").read_text(encoding="utf-8").count("\n") == 1


def test_a_payload_that_is_not_even_a_dict_never_raises(data):
    assert hook.handle("stop", None)["ok"] is False
    assert hook.handle(None, {"session_id": "s1"})["ok"] is True


def test_an_event_crowsnest_does_not_stream_is_still_recorded(data, home):
    done = hook.handle("session-start", hook_payload(session="s1"), home=home)
    assert done["ok"] is True and done["ledger"] == ""
    [event] = events_written(data)
    assert event["event"] == "session-start" and event["detail"] == ""


def test_the_event_log_is_rotated_when_it_outgrows_its_size(data, home):
    for index in range(6):
        hook.append_event({"n": index}, max_bytes=20)
    retired = sorted(data.glob("events-*.jsonl"))
    assert retired, "an oversized log should have been renamed out of the way"
    kept = [
        record
        for path in [*retired, data / "events.jsonl"]
        for record in read_lines(path)
    ]
    assert kept == [{"n": index} for index in range(6)]  # rotation loses nothing
    assert len(events_written(data)) < 6  # and the live file really did start over


def test_rotation_leaves_a_small_log_alone(data):
    hook.append_event({"n": 0})
    assert hook.rotate(data / "events.jsonl") is None
    # no retired file; the lock's sidecar (#341) is not a log
    assert sorted(p.name for p in data.iterdir() if p.suffix != ".lock") == [
        "events.jsonl"
    ]


def test_a_stop_on_a_real_sized_transcript_is_well_under_a_tenth_of_a_second(data, home):
    # Best-of-5, not one sample: a shared CI runner adds latency (a noisy neighbour,
    # a scheduling hiccup) but never subtracts it, so the fastest of several back-to-back
    # calls is the true cost of the work and a real regression still fails every one of
    # them. A single sample was flaky enough on hosted CI to withhold a release (#91).
    transcript = big_transcript(home / "projects" / "-w-demo" / "big.jsonl", session="s1")
    assert transcript.stat().st_size > 1_000_000, "not a real-sized transcript"
    payload = hook_payload(session="s1", transcript=str(transcript))
    hook.handle("stop", payload, home=home)  # warm the import and the page cache
    # Its own CPU time, which a neighbour on the runner does not add to (#743); the wall
    # time is held too, loosely, so that a hook that waits on something still fails.
    taken = [_timed_stop(payload, home=home) for _ in range(5)]
    best, wall = min(cpu for cpu, _ in taken), min(wall for _, wall in taken)
    assert best < 0.1, f"the hook took {best * 1000:.0f} ms of CPU (best of 5)"
    assert wall < 1, f"the hook took {wall:.1f} s (best of 5)"


def _timed_stop(payload, **kwargs):
    cpu, wall = time.process_time(), time.perf_counter()
    hook.handle("stop", payload, **kwargs)
    return time.process_time() - cpu, time.perf_counter() - wall


def test_the_explicit_keywords_win_over_the_data_directory(tmp_path, home):
    log = tmp_path / "elsewhere" / "events.jsonl"
    ledgers = tmp_path / "ledgers"
    done = hook.handle(
        "stop",
        hook_payload(
            session="s1", transcript=str(home / "projects" / "-w-demo" / "s1.jsonl")
        ),
        home=home,
        events_path=log,
        ledger_dir=ledgers,
    )
    assert done["events"] == str(log) and log.is_file()
    assert done["ledger"] == str(ledgers / "fixer.md")


def test_a_stop_whose_last_words_ask_the_person_adds_an_ask_event(data, home):
    # #141: a fifth of the stop lines a watcher relayed carried an ask; with the stream
    # filtered to loud kinds they would be lost, so the ask is promoted to its own event.
    transcript = str(home / "projects" / "-w-demo" / "s1.jsonl")
    said = (
        "Merged the fix.\n\n**For the user:** pick a name for the package, "
        "`crowsnest` or `lookout`.\n\nAlso blocked on the user: the PyPI token."
    )
    done = hook.handle(
        "stop",
        hook_payload(session="s1", transcript=transcript, last_assistant_message=said),
        home=home,
    )
    stop, ask = events_written(data)
    assert stop["event"] == "stop" and ask["event"] == "ask"
    assert ask["session_id"] == stop["session_id"] and ask["name"] == "fixer"
    # the section after the lead-in, bounded as a ledger's "for <person>" section is
    assert ask["detail"].startswith("pick a name for the package, `crowsnest` or")
    assert ask["asks"] == 1  # the statement restates; only the request is an ask
    assert done["asks"] == 1


def test_a_stop_that_asks_nothing_adds_no_ask_event(data, home):
    transcript = str(home / "projects" / "-w-demo" / "s1.jsonl")
    hook.handle(
        "stop",
        hook_payload(
            session="s1",
            transcript=transcript,
            last_assistant_message="Done. No manual-task needed; nothing for the user.",
        ),
        home=home,
    )
    assert [e["event"] for e in events_written(data)] == ["stop"]


def test_append_event_completes_a_torn_last_line_and_rotates_under_the_lock(tmp_path):
    """#341: a torn line must not swallow the next event; rotation is followed by the appender."""
    import json

    from crowsnest.hook import append_event

    path = tmp_path / "events.jsonl"
    append_event({"event": "a"}, events_path=path)
    with open(path, "ab") as f:
        f.write(b'{"event": "tor')  # a crash mid-line
    append_event({"event": "b"}, events_path=path)
    good = []
    for line in path.read_text().splitlines():
        try:
            good.append(json.loads(line)["event"])
        except ValueError:
            pass
    assert good == ["a", "b"]
    append_event({"event": "c" * 200}, events_path=path, max_bytes=40)
    assert [p.name for p in tmp_path.glob("events-*.jsonl")] and path.is_file()
    assert json.loads(path.read_text().splitlines()[-1])["event"] == "c" * 200


# --------------------------------------------------------------------------------------
# #373: `crowsnest hook compacted`


def test_compacted_tells_the_named_session_its_note(monkeypatch):
    from crowsnest import hook as _hook
    from crowsnest import standing

    monkeypatch.setattr(_hook, "_identify", lambda sid, cwd, home=None: ("cn-mac", "p"))
    asked = []
    monkeypatch.setattr(
        standing,
        "compact_note",
        lambda name, scheduler=None: asked.append(name) or "NOTE",
    )
    assert _hook.compacted({"session_id": "abc", "cwd": "/w"}) == "NOTE"
    assert asked == ["cn-mac"]
    assert _hook.compacted({}) == ""


def test_compacted_never_raises(monkeypatch):
    from crowsnest import hook as _hook

    def boom(*a, **k):
        raise OSError("registry unreadable")

    monkeypatch.setattr(_hook, "_identify", boom)
    assert _hook.compacted({"session_id": "abc"}) == ""


def test_the_cli_prints_the_note(monkeypatch, capsys):
    import io

    from crowsnest import hook as _hook
    from crowsnest.__main__ import main

    monkeypatch.setattr(_hook, "compacted", lambda payload, home=None: "your watches")
    monkeypatch.setattr("sys.stdin", io.StringIO('{"session_id": "abc"}'))
    main(["hook", "compacted"])
    assert capsys.readouterr().out.strip() == "your watches"
