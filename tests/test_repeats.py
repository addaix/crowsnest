"""An ask a session repeats wakes the watcher once (#810)."""

import json

import pytest
from fixtures import alive, demo_home

from crowsnest import hook, repeats
from crowsnest import watch as _watch

ASK = "I still need you to send the signed form to Marta."


def _record(kind, at, text="", **more):
    return {
        "type": kind,
        "timestamp": at,
        "message": {"content": [{"type": "text", "text": text}]},
        **more,
    }


def _note(at):
    return _record(
        "user",
        at,
        "<task-notification>done</task-notification>",
        origin={"kind": "task-notification"},
    )


@pytest.fixture
def session(tmp_path):
    """One session of the demo home: ``say(record)`` appends to its transcript, ``stop``
    ends a turn, ``look`` is the next ``--once`` run and gives the asks it told."""
    home, log = demo_home(tmp_path), tmp_path / "events.jsonl"
    log.write_text("")
    transcript = tmp_path / "s1.jsonl"
    transcript.write_text("")

    class Session:
        cursor = None

        def say(self, record):
            with transcript.open("a") as out:
                out.write(json.dumps(record) + "\n")

        def stop(self, said, *, session="s1"):
            payload = {
                "session_id": session,
                "cwd": "/w/demo",
                "transcript_path": str(transcript),
                "last_assistant_message": said,
            }
            done = hook.handle(
                "stop",
                payload,
                home=home,
                events_path=log,
                ledger_dir=tmp_path / "ledgers",
            )
            assert done["ok"] and done["asks"] == 1

        def look(self):
            got = []
            for item in _watch.events(
                home=home,
                is_alive=alive,
                ticks=1,
                sleep=lambda s: None,
                events_path=log,
                resume=self.cursor,
                tick_ends=True,
            ):
                if isinstance(item, _watch.TickEnd):
                    # through JSON, as the cursor file keeps it
                    self.cursor = json.loads(json.dumps(item.state))
                elif item["kind"] == "ask":
                    got.append(item["detail"])
            return got

    made = Session()
    made.look()  # the baseline
    made.say(_record("user", "2026-01-05T10:00:00.000Z", "do the filing"))
    return made


def test_an_ask_repeated_after_background_notices_is_told_once(session):
    session.stop(f"Filed two.\n\n{ASK}")
    assert len(session.look()) == 1
    for minute in range(1, 4):
        session.say(_note(f"2026-01-05T10:0{minute}:00.000Z"))
        session.stop(f"Filed {minute} more.\n\n{ASK}")
        assert session.look() == []


def test_repeats_within_one_tick_are_told_once(session):
    session.stop(ASK)
    session.stop(ASK.replace("still ", ""))
    assert len(session.look()) == 1


@pytest.mark.parametrize(
    "changed",
    [
        "I still need you to send the signed form to Marta and Ivo.",
        "I still need you to send the unsigned form to Marta.",
        "I need you not to send the signed form to Marta.",
        f"{ASK}\n\nAlso blocked on the user: the bank code.",
    ],
)
def test_a_changed_ask_is_told(session, changed):
    session.stop(ASK)
    assert len(session.look()) == 1
    session.stop(changed)
    assert len(session.look()) == 1


def test_the_same_words_about_another_thing_are_told(session):
    ask = "**For the user:** please confirm it."
    session.stop(f"The March invoice is ready.\n\n{ask}")
    assert len(session.look()) == 1
    session.stop(f"The April invoice is ready.\n\n{ask}")
    assert len(session.look()) == 1


@pytest.mark.parametrize(
    "told",
    [
        _record("user", "2026-01-05T11:00:00.000Z", "yes, I sent it"),
        _record(
            "user",
            "2026-01-05T11:00:00.000Z",
            '<cross-session-message from="x">it was sent</cross-session-message>',
            isMeta=True,
            origin={"kind": "peer"},
        ),
        {
            "type": "attachment",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "attachment": {"type": "queued_command", "prompt": "yes, I sent it"},
        },
        {
            "type": "user",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {"content": [{"type": "tool_result", "content": "Sent"}]},
            "toolUseResult": {"answers": {"Sent?": "yes"}},
        },
    ],
    ids=["prompt", "peer", "queued", "answer"],
)
def test_the_same_ask_after_the_session_was_told_something_is_told(session, told):
    session.stop(ASK)
    assert len(session.look()) == 1
    session.say(told)
    session.stop(ASK)
    assert len(session.look()) == 1


@pytest.mark.parametrize(
    "record",
    [
        _record("user", "2026-01-05T11:00:00.000Z", "a summary", isCompactSummary=True),
        _record("user", "2026-01-05T11:00:00.000Z", "Stop hook feedback", isMeta=True),
        _record("user", "2026-01-05T11:00:00.000Z", "look at x", isSidechain=True),
        {
            "type": "attachment",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "attachment": {"type": "queued_command", "commandMode": "task-notification"},
        },
        {
            "type": "user",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {"content": [{"type": "tool_result", "content": "ok"}]},
        },
    ],
    ids=["compaction", "hook", "sidechain", "queued-notice", "tool-result"],
)
def test_what_nobody_told_the_session_does_not_make_an_ask_new(session, record):
    session.stop(ASK)
    assert len(session.look()) == 1
    session.say(record)
    session.stop(ASK)
    assert session.look() == []


def test_two_sessions_with_one_ask_are_both_told(session):
    session.stop(ASK)
    session.stop(ASK, session="s2")
    assert len(session.look()) == 2


def _line(**more):
    return {
        "session_id": "s1",
        "at": "2026-01-05T12:00:00+00:00",
        "ask_key": "k",
        "told_at": "2026-01-05T11:00:00Z",
        **more,
    }


def test_an_ask_still_standing_after_the_window_is_told_again():
    told = repeats.ToldAsks()
    assert not told.is_repeat(_line())
    assert told.is_repeat(_line(at="2026-01-05T23:59:00+00:00"))
    # the window runs from when it was told, not from its last repeat
    assert not told.is_repeat(_line(at="2026-01-06T00:01:00+00:00"))


@pytest.mark.parametrize("field", ["ask_key", "told_at", "session_id", "at"])
@pytest.mark.parametrize("value", [None, ""])
def test_a_line_that_does_not_say_enough_is_always_told(field, value):
    told = repeats.ToldAsks()
    assert not told.is_repeat(_line(**{field: value}))
    assert not told.is_repeat(_line(**{field: value}))


@pytest.mark.parametrize(
    "state",
    [
        None,
        [],
        "x",
        {"s1": 3},
        {"s1": {"keys": []}},
        {"s1": {"told_at": "2026-01-05T11:00:00Z", "keys": {"k": 5}}},
    ],
)
def test_a_memory_that_does_not_read_as_one_is_none(state):
    assert not repeats.ToldAsks(state).is_repeat(_line())


def test_the_memory_keeps_only_what_can_still_hold_an_ask_back():
    told = repeats.ToldAsks()
    told.is_repeat(_line())
    at = repeats._seconds("2026-01-05T13:00:00+00:00")
    assert repeats.ToldAsks(told.as_dict(now=at)).is_repeat(_line())
    assert told.as_dict(now=at + repeats.REPEAT_WINDOW_S) == {}
