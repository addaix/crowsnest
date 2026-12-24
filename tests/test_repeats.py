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

        def stop(self, said, *, session="s1", then=None, asks=1):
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
            assert done["ok"] and done["asks"] == asks

        def look(self, **more):
            got = []
            for item in _watch.events(
                home=home,
                is_alive=alive,
                ticks=1,
                sleep=lambda s: None,
                events_path=log,
                resume=self.cursor,
                tick_ends=True,
                **more,
            ):
                if isinstance(item, _watch.TickEnd):
                    # through JSON, as the cursor file keeps it
                    self.cursor = json.loads(json.dumps(item.state))
                elif item["kind"] == "ask":
                    got.append(item["detail"])
            return got

    made = Session()
    made.home, made.log = home, log
    made.look()  # the baseline
    made.say(_record("user", "2026-01-05T10:00:00.000Z", "do the filing"))
    return made


def test_an_ask_repeated_after_background_notices_is_told_once(session):
    session.stop(f"Filed two.\n\n{ASK}")
    session.stop(ASK)
    assert len(session.look()) == 1
    for minute in range(1, 4):
        session.say(_note(f"2026-01-05T10:0{minute}:00.000Z"))
        session.stop(ASK)
        assert session.look() == []
    session.stop(f"Filed four more, see acme/docs#9.\n\n{ASK}")
    assert session.look() == []  # whatever report stands above it, when it asks nothing


def test_repeats_within_one_tick_are_told_once(session):
    session.stop(ASK)
    session.stop(ASK.replace("is the", "is still the"))
    assert len(session.look()) == 1


OTHER = "I need you to run the command on Hetzner."
PAGE = "https://x.example/plans/abc"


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
        # asked above the same sentence, in words no list of words would catch
        *(
            (ASK, f"{report}\n\n{ASK}")
            for report in (
                "You approved acme/app#12, but the rebase dismissed the approval.",
                "Tell me which port to use for staging.",
                "Decision needed: squash or rebase.",
                "URGENT: the production key leaked, revoke it now.",
                "I will delete the bucket at 18:00 unless told otherwise.",
            )
        ),
        (f"Option A drops the table.\n\n{ASK}", f"Option A drops the base.\n\n{ASK}"),
        # any other wording is told each time
        (f"{OTHER}\n\n```\nls /srv\n```", f"{OTHER}\n\n```\nrm -r /srv\n```"),
        (OTHER, OTHER),
        ("1. Which port?\n\nI need you to answer it.",) * 2,
        ("The only thing waiting on you is the amount.",) * 2,
        # "#12" may be another repository's by now
        ("The only thing waiting on you is the yes for #12.",) * 2,
        # news of the thing itself
        (ASK, f"I rebased #12 and its diff is larger now.\n\n{ASK}"),
        (ASK, f"See https://github.com/acme/app/pull/12/files.\n\n{ASK}"),
        # asked, offered, timed or changed above the same sentence (the review's own)
        *(
            (ASK, f"{report}\n\n{ASK}")
            for report in (
                "Confirm the region before I deploy.",
                "Sign the DPA too.",
                "I also need the bank code.",
                "I recommend squash; rebase also works.",
                "The certificate lapses tomorrow morning.",
                "PR 12 now conflicts with main.",
                "It now also drops the users table.",
            )
        ),
        # the thing a link names was changed
        (
            f"The only thing waiting on you is your yes to {PAGE}.",
            (
                f"I rewrote {PAGE}: a new plan.\n\n"
                f"The only thing waiting on you is your yes to {PAGE}."
            ),
        ),
        # a request that does not say it is the only one
        ("Waiting on you: the yes for acme/app#12.",) * 2,
        # longer than the line shows
        (ASK[:-1] + ", " + "which is long overdue, " * 8 + "as said.",) * 2,
        (f"Should I delete the bucket or keep it?\n\n{ASK}", ASK),
        # the line shows the sentence, not what stands after it
        *(
            (f"{ASK}{more}",) * 2
            for more in (
                "\n\nShould I delete the bucket or keep it?",
                "\nI will delete the bucket at 18:00 unless told otherwise.",
                f" {'It has been open for a while. ' * 6}See https://x.example/a.",
            )
        ),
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


def _stop_line(minute):
    return {
        "event": "stop",
        "session_id": "s1",
        "at": f"2026-01-05T12:{minute:02}:00+00:00",
    }


def test_an_ask_after_a_turn_that_ended_without_it_is_told():
    told = repeats.ToldAsks()

    def turn(minute, asks=True):
        """One turn, with the memory through JSON as between two --once runs."""
        nonlocal told
        told.turn_ended(_stop_line(minute))
        held = asks and told.is_repeat(_line(at=_stop_line(minute)["at"]))
        now = repeats._seconds("2026-01-05T12:30:00+00:00")
        told = repeats.ToldAsks(json.loads(json.dumps(told.as_dict(now=now))))
        return held

    assert [turn(0), turn(1), turn(2)] == [False, True, True]
    turn(3, asks=False)  # "acme/app#12 was approved. Nothing is pending."
    assert [turn(4), turn(5)] == [False, True]


def test_an_ask_whose_line_lands_after_a_later_turn_ended_stands_for_nothing():
    """The hook is asynchronous, so a turn's lines may land after the next turn's."""
    told = repeats.ToldAsks()
    first, settled, third = (_stop_line(n) for n in (1, 2, 3))
    told.turn_ended(first)
    told.turn_ended(settled)
    assert not told.is_repeat(_line(at=first["at"]))
    told.turn_ended(third)
    assert not told.is_repeat(_line(at=third["at"]))
    # and one whose own stop line has not landed yet is not taken for it
    told.turn_ended(_stop_line(4))
    assert not told.is_repeat(_line(at=_stop_line(5)["at"]))


def test_the_watch_hears_of_a_turn_that_ended_without_the_ask(session):
    session.stop(ASK)
    assert len(session.look()) == 1
    session.stop("acme/app#12 was approved and is merged.", asks=0)
    assert session.look() == []
    session.stop(ASK)
    assert len(session.look()) == 1


def test_an_answer_that_came_while_the_hook_ran_counts(session):
    session.stop(ASK, then=_record("user", "2026-01-05T12:01:01.000Z", "done, look"))
    assert len(session.look()) == 1
    session.stop(ASK)
    assert len(session.look()) == 1
    session.stop(ASK)
    assert session.look() == []


def _write(path, *rows):
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


GO = _record("user", "2026-01-05T10:00:00.000Z", "go")
ASKED = _record("assistant", "2026-01-05T10:01:00.000Z", ASK)


def test_a_final_message_not_yet_in_the_transcript_is_told(tmp_path):
    path = _write(tmp_path / "t.jsonl", GO, ASKED)
    assert repeats.last_told(path, before=ASK) == GO["timestamp"]
    assert repeats.last_told(path, before="Something else.") == ""
    _write(path, GO, ASKED, _record("user", "2026-01-05T10:02:00.000Z", "yes"))
    assert repeats.last_told(path, before=ASK) == ""


def test_what_was_said_last_is_known_by_its_place_not_its_clock(tmp_path):
    late = _record("user", "2026-01-05T09:00:00.000Z", "yes", uuid="u2")
    path = _write(tmp_path / "t.jsonl", {**GO, "uuid": "u1"}, late, ASKED)
    assert repeats.last_told(path, before=ASK) == "u2"


@pytest.mark.parametrize("found", ["soon", "answered", "far"])
def test_a_long_transcript_is_not_read_whole(tmp_path, monkeypatch, found):
    from crowsnest import activity

    noise = [_record("assistant", "2026-01-05T10:00:30.000Z", "x" * 500)] * 1000
    rows = {
        "soon": [*noise, GO, ASKED],
        "answered": [*noise, ASKED, GO],
        "far": [GO, *noise, ASKED],
    }[found]
    path = _write(tmp_path / "t.jsonl", *rows)
    read = []
    parse = activity._parse_lines
    monkeypatch.setattr(
        activity, "_parse_lines", lambda d, **k: read.append(len(d)) or parse(d, **k)
    )
    monkeypatch.setattr(repeats, "_MAX_LOOKS", 1)
    told = repeats.last_told(path, before=ASK)
    assert len(read) == 1 and told == (GO["timestamp"] if found == "soon" else "")


def test_an_ask_is_written_although_its_marks_cannot_be_read(session, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(repeats, "last_told", broken)
    for _ in range(2):
        session.stop(ASK)
        assert len(session.look()) == 1


def test_an_ask_the_filters_dropped_was_not_told(session):
    session.stop(ASK)
    session.look(shows=lambda event: False)
    session.stop(ASK)
    assert len(session.look()) == 1
    session.stop(ASK)
    assert session.look() == []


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
        {
            "type": "user",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {"content": [{"type": "tool_result", "content": "Approved"}]},
            "toolUseResult": {"plan": "Send it"},
        },
        _record(
            "user",
            "2026-01-05T11:00:00.000Z",
            "it was sent",
            isMeta=True,
            origin={"kind": "channel"},
        ),
        {
            "type": "user",
            "timestamp": "2026-01-05T11:00:00.000Z",
            "message": {
                "content": [
                    {"type": "tool_result", "content": "ok"},
                    {"type": "text", "text": "yes, I sent it"},
                ]
            },
        },
    ],
    ids=["prompt", "peer", "queued", "answer", "refused", "plan", "channel", "beside"],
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
        "last_told": "u1",
        **more,
    }


def test_an_ask_still_standing_after_the_window_is_told_again():
    told = repeats.ToldAsks()
    assert not told.is_repeat(_line())
    assert told.is_repeat(_line(at="2026-01-05T17:59:00+00:00"))
    # the window runs from when it was told, not from its last repeat
    assert not told.is_repeat(_line(at="2026-01-05T18:01:00+00:00"))


@pytest.mark.parametrize("field", ["ask_key", "last_told", "session_id", "at"])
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
        {"s1": {"last_told": "u1", "key": "k", "at": "2026-01-05T12:00:00+00:00"}},
        {"told": 3, "ended": [], "held": "x"},
        {"told": {"s1": 3}, "ended": {"s1": 3}, "held": {"s1": 3}},
        {"told": {"s1": {"key": "k"}}, "held": {"s1": ["docs", "many", "x"]}},
        {"held": {"s1": ["docs", 2, "soon"], "s2": ["docs", 2]}},
        {"told": {"s1": {"last_told": "u1", "key": "k", "at": 5}}},
        {"told": {"s1": {"last_told": "u1", "key": "k", "at": "soon"}}},
    ],
)
def test_a_memory_that_does_not_read_as_one_is_none(state):
    told = repeats.ToldAsks(state)
    assert not told.is_repeat(_line())
    assert told.take_held() == ""


def test_the_memory_keeps_only_what_can_still_hold_an_ask_back():
    told = repeats.ToldAsks()
    told.is_repeat(_line())
    at = repeats._seconds("2026-01-05T13:00:00+00:00")
    assert repeats.ToldAsks(told.as_dict(now=at)).is_repeat(_line())
    told.turn_ended(_stop_line(5))
    assert told.as_dict(now=at)["ended"] == {}  # no line can still be that late
    later = told.as_dict(now=at + repeats.REPEAT_WINDOW_S)
    assert later == {"told": {}, "ended": {}, "held": {}}


def test_a_late_line_is_known_for_one_across_two_runs():
    told = repeats.ToldAsks()
    first, settled = _stop_line(1), _stop_line(2)
    told.turn_ended(first)
    told.turn_ended(settled)
    now = repeats._seconds("2026-01-05T12:02:30+00:00")
    told = repeats.ToldAsks(json.loads(json.dumps(told.as_dict(now=now))))
    assert not told.is_repeat(_line(at=first["at"]))
    assert not told.is_repeat(_line(at=_stop_line(3)["at"]))
    # and the line of an earlier turn's end does not count against a later ask
    told.turn_ended(settled)
    told.turn_ended(_stop_line(4))
    assert told.is_repeat(_line(at=_stop_line(4)["at"]))


@pytest.fixture
def lines(session):
    """``lines()``: what the next ``--once`` run shows, as ``(kind, detail)``."""

    def look(kinds=("ask", "stopped", _watch.HELD_KIND), **more):
        got = []
        for item in _watch.events(
            home=session.home,
            is_alive=alive,
            ticks=1,
            sleep=lambda s: None,
            events_path=session.log,
            resume=session.cursor,
            tick_ends=True,
            shows=lambda event: event["kind"] in kinds,
            **more,
        ):
            if isinstance(item, _watch.TickEnd):
                session.cursor = json.loads(json.dumps(item.state))
            elif item["kind"] in kinds:
                got.append((item["kind"], item["detail"]))
        return got

    return look


def test_the_next_line_says_which_repeats_were_held(session, lines):
    loud = ("ask", _watch.HELD_KIND)
    session.stop(ASK)
    assert lines(loud) == [("ask", ASK)]
    for _ in range(3):
        session.stop(ASK)
        assert lines(loud) == []  # held, and nothing else to wake for
    session.stop("I need you to run the import.", session="s2")
    shown = lines(loud)
    assert [kind for kind, _ in shown] == ["ask", _watch.HELD_KIND]
    name = json.loads(session.log.read_text().splitlines()[-1])["name"]
    assert shown[1][1].endswith(" 3") and name not in shown[1][1].split(":")[1]
    session.stop("I need you to run the import now.", session="s2")
    assert [kind for kind, _ in lines(loud)] == ["ask"]  # said once


def test_held_repeats_get_a_line_of_their_own_after_the_window(
    session, lines, monkeypatch
):
    loud = ("ask", _watch.HELD_KIND)
    session.stop(ASK)
    lines(loud)
    session.stop(ASK)
    assert lines(loud) == []
    later = _watch.time.time() + repeats.REPEAT_WINDOW_S + 5
    monkeypatch.setattr(_watch.time, "time", lambda: later)
    assert [kind for kind, _ in lines(loud)] == [_watch.HELD_KIND]
    assert lines(loud) == []


def test_repeats_wait_for_a_line_that_is_shown(session, lines):
    """A turn's end the watcher does not show is no line to stand beside."""
    loud = ("ask", _watch.HELD_KIND)
    session.stop(ASK)
    session.stop("I need you to run the import.", session="s2")
    assert len(lines(loud)) == 2
    session.stop(ASK)
    assert lines(loud) == []
    session.stop("CI is green.", session="s2", asks=0)
    assert lines(loud) == []


def test_the_held_line_names_the_most_repeated_and_counts_the_rest():
    told = repeats.ToldAsks()
    for n in range(20):
        for minute in range(n + 2):
            at = f"2026-01-05T12:{minute:02}:00+00:00"
            told.is_repeat(
                _line(session_id=f"s{n}", name=f"session-{n}-" + "x" * 40, at=at)
            )
    said = told.take_held()
    assert said.startswith("session-19-") and said.endswith(", 15 others 120")
    detail = _watch._held_event(said)["detail"]
    assert detail.endswith(said) and len(detail) < _watch.DETAIL_LIMIT


def _held(*sessions):
    """A memory that held two repeats of each ``(session, minute it was told)``."""
    told = repeats.ToldAsks()
    for sid, first in sessions:
        for minute in range(first, first + 3):
            at = _stop_line(minute)["at"]
            told.is_repeat(_line(session_id=sid, name=sid, at=at))
    return told


def test_held_repeats_are_overdue_whatever_became_of_the_ask():
    told = _held(("s1", 0), ("s2", 30))
    for minute in (3, 4):  # s1's turns end without it: answered, or dropped
        told.turn_ended(_stop_line(minute))
    past_the_first = repeats._seconds("2026-01-05T18:10:00+00:00")
    assert not told.is_overdue(now=past_the_first - 3600)
    state = told.as_dict(now=past_the_first)
    assert "s1" not in state["told"]
    for kept in (state, json.loads(json.dumps(state))):
        again = repeats.ToldAsks(kept)
        assert again.is_overdue(now=past_the_first)
        assert again.take_held() == "s1 2, s2 2"
        assert not again.is_overdue(now=past_the_first)


def test_a_repeat_said_late_does_not_put_off_the_held_line():
    """The window runs from when the ask was told, not from its last repeat."""
    told = repeats.ToldAsks()
    for at in ("12:00", "12:30", "17:50"):
        told.is_repeat(_line(at=f"2026-01-05T{at}:00+00:00"))
    assert told.is_overdue(now=repeats._seconds("2026-01-05T18:01:00+00:00"))


def test_a_run_long_after_the_last_one_still_says_what_was_held(
    session, lines, tmp_path, monkeypatch
):
    loud = ("ask", _watch.HELD_KIND)
    session.stop(ASK)
    lines(loud)
    session.stop(ASK)
    assert lines(loud) == []
    kept = tmp_path / "cursor.json"
    _watch.write_cursor(kept, session.cursor)
    later = _watch.time.time() + _watch.CURSOR_MAX_AGE_S + 60
    monkeypatch.setattr(_watch.time, "time", lambda: later)
    scope = session.cursor["scope"]
    assert _watch.read_cursor(kept, scope=scope) is None
    over = _watch.held_over(kept, scope=scope)
    assert "position" not in over  # it starts fresh, and is told nothing old
    got = list(
        _watch.events(
            home=session.home,
            is_alive=alive,
            ticks=1,
            sleep=lambda s: None,
            events_path=session.log,
            resume=over,
        )
    )
    assert [event["kind"] for event in got] == [_watch.HELD_KIND]
    assert got[0]["detail"].endswith(" 1")
    assert _watch.held_over(kept, scope="another") is None
    assert _watch.held_over(tmp_path / "none.json") is None


def test_one_session_too_many_is_named_as_one():
    told = _held(*((f"s{n}", 0) for n in range(repeats._SESSIONS_SHOWN + 1)))
    assert told.take_held().endswith(", 1 other 2")


def test_in_one_stream_a_line_not_shown_brings_no_held_line(session):
    """What a tick showed does not count for the next tick."""
    ticks = iter(
        [
            lambda: session.stop(ASK),
            lambda: session.stop(ASK),
            lambda: session.stop("CI is green.", session="s2", asks=0),
        ]
    )
    kinds = [
        event["kind"]
        for event in _watch.events(
            home=session.home,
            is_alive=alive,
            ticks=3,
            sleep=lambda s: next(ticks)(),
            events_path=session.log,
            shows=lambda event: event["kind"] == "ask",
        )
    ]
    assert kinds.count("ask") == 1 and _watch.HELD_KIND not in kinds


@pytest.mark.parametrize(
    "named, around",
    [
        ("https://x.example/plans/abc#step-2", "https://x.example/plans/abc"),
        ("https://x.example/plans/abc?v=2", "http://x.example/plans/abc"),
        ("https://x.example/plans/abc!", "https://x.example/plans/abc"),
        ("https://x.example/plans/abc\u2026", "https://x.example/plans/abc"),
        ("https://x.example/plans/abc|", "https://x.example/plans/abc"),
        ("https://x.example/plans/abc", "https://X.Example/plans/abc"),
        ("https://X.Example/plans/abc", "https://x.example/plans/abc"),
        ("https://x.example/plans/abc/", "https://x.example/plans/abc"),
        ('"https://x.example/plans/abc"', "“https://x.example/plans/abc”"),
    ],
)
def test_a_page_is_known_by_its_address(named, around):
    ask = f"The only thing waiting on you is your yes to {named}."
    assert repeats.ask_key(f"I wrote the docs.\n\n{ask}")
    assert not repeats.ask_key(f"I rewrote {around}: a new plan.\n\n{ask}")


def test_another_issue_s_number_is_not_the_one_named():
    assert repeats.ask_key(f"Merged acme/app#123.\n\n{ASK}") == repeats.ask_key(ASK)
    assert not repeats.ask_key(f"CI is green.\n> run the import\n\n{ASK}")
    assert not repeats.ask_key(f"CI is green.\n- run the import\n\n{ASK}")


def test_an_ask_dated_before_the_one_told_is_no_repeat():
    told = repeats.ToldAsks()
    assert not told.is_repeat(_line())
    assert not told.is_repeat(_line(at="2026-01-05T11:59:00+00:00"))


@pytest.mark.parametrize("unit", ["> * _ - ", "\n> a", "run-", "before ", "recap "])
def test_a_long_message_is_read_quickly(unit):
    """The hook runs at the end of every turn."""
    started = _watch.time.perf_counter()
    repeats.ask_key(unit * (100_000 // len(unit)) + f"\n\n{ASK}", [ASK])
    assert _watch.time.perf_counter() - started < 5


def test_two_asks_have_no_key():
    assert repeats.ask_key(ASK)
    assert not repeats.ask_key(ASK, [ASK, "pick a name"])
    assert not repeats.ask_key(f"Blocked on Thor.\n\n{ASK}", [ASK])


def test_a_held_line_passes_every_filter():
    note = {"kind": _watch.HELD_KIND, "name": "crowsnest", "session_id": "", "home": ""}
    kept = _watch.selected(
        [note], kinds=frozenset({"ask"}), mute=["crowsnest"], skip_ids=[""]
    )
    assert list(kept) == [note]
    said = _watch.line(_watch._held_event("docs 3, parser 1"), plain=True)
    assert said.endswith("said again, told once already: docs 3, parser 1")


def test_the_command_says_which_asks_its_own_filters_show(monkeypatch, tmp_path):
    from crowsnest import __main__ as cli

    seen = {}

    def events(**kw):
        seen.update(kw)
        yield {"kind": "waiting", "name": "b"}
        yield _watch.TickEnd({"v": _watch.CURSOR_VERSION, "at": 0})

    drop = tmp_path / "drop.txt"
    drop.write_text("quiet\nheld\n")
    monkeypatch.setattr(_watch, "events", events)
    monkeypatch.setattr(
        _watch, "line", lambda event, plain=False: f"{event['kind']} {event['name']}"
    )
    cli.watch(
        once=True, include_self=True, cursor="t", drop=str(drop), kinds="waiting,ask"
    )
    shows = seen["shows"]
    assert shows({"kind": "ask", "name": "loud"})
    assert not shows({"kind": "ask", "name": "quiet"})  # a dropped line
    assert not shows({"kind": "idle", "name": "loud"})  # a kind not picked
    assert shows({"kind": _watch.HELD_KIND, "name": "x"})  # its count is given once


@pytest.mark.parametrize("spoilt", [{"position": None}, {"before": {"s1": {"no": 1}}}])
def test_a_run_that_starts_fresh_holds_no_ask_back(session, spoilt):
    """It read nothing of what was said since, another ask among it."""
    session.stop(ASK)
    assert session.look()
    session.cursor |= spoilt
    ticks = iter([lambda: session.stop(ASK)])
    kinds = [
        event["kind"]
        for event in _watch.events(
            home=session.home,
            is_alive=alive,
            ticks=1,
            sleep=lambda s: next(ticks)(),
            events_path=session.log,
            resume=session.cursor,
        )
    ]
    assert "ask" in kinds
