"""An ask a session repeats wakes the watcher once (#810)."""

import json

import pytest
from fixtures import alive, demo_home

from crowsnest import hook, repeats
from crowsnest import watch as _watch

ASK = "The only thing waiting on you is the yes for acme/app#12."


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
        clock = 0

        def say(self, record):
            with transcript.open("a") as out:
                out.write(json.dumps(record) + "\n")

        def stop(self, said, *, session="s1", then=None):
            """``then`` reaches the transcript before the hook reads it."""
            self.clock += 1
            self.say(_record("assistant", f"2026-01-05T12:{self.clock:02}:00.000Z", said))
            if then:
                self.say(then)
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
    session.stop(ASK.replace("is the", "is still the"))
    assert len(session.look()) == 1


OTHER = "I need you to run the command on Hetzner."


@pytest.mark.parametrize(
    "first, then",
    [
        (ASK, ASK.replace("#12", "#13")),
        (ASK, ASK.replace("the yes", "the yes or no")),
        (ASK, ASK[:-1] + ", again: the last one expired."),
        (ASK, f"{ASK}\n\nAlso blocked on the user: the bank code."),
        (ASK, f"{ASK}\n\n| what | who |\n|---|---|\n| pay the invoice | needs you |"),
        (ASK, f"Should I delete the bucket or keep it?\n\n{ASK}"),
        (ASK, f"Please rotate the Stripe key today.\n\n{ASK}"),
        (ASK, f"Your yes is needed to drop the old table.\n\n{ASK}"),
        (ASK, f"**For the user:** the name of the package.\n\n{ASK}"),
        # what the closing sentence does not name is told each time
        (f"{OTHER}\n\n```\nls /srv\n```", f"{OTHER}\n\n```\nrm -r /srv\n```"),
        (OTHER, OTHER),
        ("1. Which port?\n\nI need you to answer it.",) * 2,
        ("The only thing waiting on you is the amount.",) * 2,
    ],
)
def test_an_ask_that_changed_or_may_have_is_told(session, first, then):
    session.stop(first)
    assert len(session.look()) == 1
    session.stop(then)
    assert len(session.look()) == 1


def test_an_ask_that_comes_back_after_another_is_told(session):
    for said in (ASK, OTHER, ASK):
        session.stop(said)
        assert len(session.look()) == 1


def test_an_answer_that_came_while_the_hook_ran_counts(session):
    session.stop(ASK, then=_record("user", "2026-01-05T12:01:01.000Z", "done, look"))
    assert len(session.look()) == 1
    session.stop(ASK)
    assert len(session.look()) == 1
    session.stop(ASK)
    assert session.look() == []


def test_a_final_message_not_yet_in_the_transcript_is_told(tmp_path):
    path = tmp_path / "t.jsonl"
    rows = [
        _record("user", "2026-01-05T10:00:00.000Z", "go"),
        _record("assistant", "2026-01-05T10:01:00.000Z", ASK),
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert repeats.last_told_at(path, before=ASK) == "2026-01-05T10:00:00.000Z"
    assert repeats.last_told_at(path, before="Something else.") == ""
    answer = _record("user", "2026-01-05T10:02:00.000Z", "yes")
    path.write_text("".join(json.dumps(r) + "\n" for r in [*rows, answer]))
    assert repeats.last_told_at(path, before=ASK) == ""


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
        {
            "type": "user",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "is_error": True,
                        "content": "The user doesn't want to proceed: it was sent",
                    }
                ]
            },
        },
    ],
    ids=["prompt", "peer", "queued", "answer", "refused"],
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
@pytest.mark.parametrize("value", [None, "", [], {}])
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
        {"s1": {"key": "k"}},
        {"s1": {"told_at": "2026-01-05T11:00:00Z", "key": "k", "at": 5}},
        {"s1": {"told_at": "2026-01-05T11:00:00Z", "key": "k", "at": "soon"}},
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
