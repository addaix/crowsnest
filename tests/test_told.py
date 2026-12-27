"""One session's record: what it told the person, and the asks among it.

Invented sessions only."""

from __future__ import annotations

import json
import os
from datetime import datetime

import pytest
from fixtures import assistant, registry_record, user, write_registry, write_transcript

from crowsnest import __main__ as cli
from crowsnest import told as t
from crowsnest import tools
from crowsnest.tellings import ASKS, CLEAR, SILENT, parts

ISSUE = "https://github.com/acme/app/issues/7"


def at(minute):
    return f"2026-01-01T10:{minute:02d}:00Z"


def message(minute, text, *, answers=False):
    return t.Message(f"m{minute}", at(minute), f"p{minute}", answers, parts(text))


def wrote(minute, text):
    return t.Typed(f"t{minute}", at(minute), text)


def asks(*messages, **kw):
    return t.asks_of([message(m, text) for m, text in messages], **kw)


def closed(minute, state="closed"):
    return lambda url: {"state": state, "closed_at": at(minute)}


class Turn:
    """What is read of an ``openloops`` exchange."""

    def __init__(self, uuid, prompt, *texts, origin="human", minute=0):
        self.uuid, self.prompt, self.origin = uuid, prompt, origin
        self.asked_at = at(minute)
        self.texts = texts
        self.text_uuids = tuple(f"{uuid}-{k}" for k in range(len(texts)))
        self.text_times = tuple(at(minute + k + 1) for k in range(len(texts)))


# -- what was told ---------------------------------------------------------------------


def test_the_last_text_of_a_turn_is_told_and_its_working_notes_are_not():
    found = t.told([Turn("u1", "Fix it.", "Looking.", "Fixed.")])
    assert [(m.id, m.turn, m.answers) for m in found] == [("u1-1", "u1", True)]


def test_a_report_in_the_middle_of_a_turn_is_told_and_answers_nobody():
    mid = "**09:15** The parser is merged."
    found = t.told([Turn("u1", "Watch them.", mid, "Still watching.")])
    assert [(m.id, m.answers) for m in found] == [("u1-0", False), ("u1-1", True)]


def test_a_reply_to_another_session_or_to_a_brief_answers_nobody():
    turns = [
        Turn("u1", "You are parser.", "Started."),
        Turn("u2", "Status?", "Half done.", origin="peer", minute=5),
        Turn("u3", "Is it live?", "Yes.", minute=9),
    ]
    assert [m.answers for m in t.told(turns, briefed=True)] == [False, False, True]
    assert [x.id for x in t.typed(turns, briefed=True)] == ["u3"]


def test_a_record_that_appears_twice_is_told_once():
    turn = Turn("u1", "Fix it.", "Fixed.")
    assert len(t.told([turn, turn])) == 1


# -- one ask, however often ------------------------------------------------------------


def test_an_ask_said_four_times_is_one_with_its_first_and_last_time():
    (ask,) = asks(
        (1, "The menu is drawn. Reply `yes to the menu` and I build it."),
        (4, "Merged. Still waiting for `yes to the menu`."),
        (9, "Nothing new: reply `yes to the menu` when you can."),
        (12, "The menu still waits on you."),
    )
    assert (ask.since, ask.last, len(ask.said_in)) == (at(1), at(12), 4)
    assert ask.replies == ("yes to the menu",)
    assert ask.state == t.OPEN


def test_the_newest_reply_is_the_one_to_copy():
    (ask,) = asks(
        (1, f"[acme/app#7]({ISSUE}) needs your yes: reply `yes to 7`."),
        (5, f"[acme/app#7]({ISSUE}) needs your yes: reply `yes to 7 and 8`."),
    )
    assert ask.replies == ("yes to 7 and 8",)


def test_every_reply_of_a_choice_is_kept():
    (ask,) = asks((1, "Which menu? Reply `menu: left` or `menu: right`."))
    assert ask.replies == ("menu: left", "menu: right")


def test_two_asks_that_name_different_things_stay_two():
    found = asks(
        (1, "The menu needs your yes: reply `yes to the menu`."),
        (2, "The menu colours need your yes: reply `yes to the colours`."),
    )
    assert len(found) == 2


def test_two_asks_with_no_word_in_common_stay_two():
    found = asks(
        (1, "The phone test is still yours."), (2, "The invoice needs your answer.")
    )
    assert len(found) == 2


def test_the_ask_said_last_comes_first():
    found = asks(
        (1, "The phone test is still yours."), (2, "The invoice needs your answer.")
    )
    assert "invoice" in found[0].text


# -- what became of it -----------------------------------------------------------------

MENU = (1, "Reply `yes to the menu` and I build it.")


def test_the_person_typing_the_reply_answers_it():
    (ask,) = asks(MENU, said=[wrote(3, "OK. Yes to the menu, and thanks")])
    assert (ask.state, ask.settled_at, ask.settled_by) == (t.ANSWERED, at(3), "t3")


def test_an_answer_given_in_another_session_counts():
    (ask,) = asks(MENU, said_elsewhere=[wrote(3, "yes to the menu")])
    assert ask.state == t.ANSWERED


@pytest.mark.parametrize(
    "text",
    [
        "> Reply `yes to the menu` and I build it.\nWhat menu?",
        '"""yes to the menu""" what is this?',
        "```\nyes to the menu\n```\nwhat is this?",
    ],
)
def test_quoting_the_reply_does_not_answer_it(text):
    (ask,) = asks(MENU, said=[wrote(3, text)])
    assert ask.state == t.UNSURE


def test_asked_again_after_the_answer_it_is_not_answered():
    (ask,) = asks(MENU, (8, MENU[1]), said=[wrote(3, "yes to the menu")])
    assert ask.state == t.OPEN


def test_typing_something_else_leaves_it_unsure_and_says_when():
    (ask,) = asks(MENU, said=[wrote(3, "make the header blue")])
    assert (ask.state, ask.typed_after) == (t.UNSURE, at(3))


def test_a_later_nothing_needs_you_settles_nothing():
    (ask,) = asks(MENU, (8, "The tests pass. Nothing needs you."))
    assert ask.state == t.OPEN


def test_an_ask_that_names_nothing_to_check_is_unsure():
    (ask,) = asks((1, "The phone test is still yours."))
    assert ask.state == t.UNSURE


NAMED = (4, f"Your yes is needed on [acme/app#7]({ISSUE}).")


@pytest.mark.parametrize("state", ["closed", "merged"])
def test_an_issue_closed_since_settles_it(state):
    (ask,) = asks(NAMED, ref_state=closed(9, state))
    assert (ask.state, ask.settled_at) == (t.SETTLED, at(9))


def test_an_issue_closed_before_it_was_last_asked_settles_nothing():
    (ask,) = asks(NAMED, ref_state=closed(2))
    assert ask.state == t.OPEN


@pytest.mark.parametrize("known", [None, {}, {"state": "open"}, {"state": "closed"}])
def test_an_issue_not_known_to_be_closed_settles_nothing(known):
    (ask,) = asks(NAMED, ref_state=lambda url: known)
    assert ask.state == t.OPEN


# -- the document ----------------------------------------------------------------------


def test_the_log_is_newest_first_and_says_which_filters_a_message_is_in():
    messages = [
        message(
            1, "Built.\n\n> **Write-back:** none: no correction.\n>\n> **Recap:** Done."
        ),
        message(2, "Yes, it is live. Nothing needs you.", answers=True),
        message(3, "Moved.\n\n> **Write-back:** the rule is in the build skill."),
        message(4, MENU[1]),
    ]
    found = t.asks_of(messages)
    log = t.session_log(messages, found, read_to=at(20))
    assert [m["id"] for m in log["messages"]] == ["m4", "m3", "m2", "m1"]
    by_id = {m["id"]: m for m in log["messages"]}
    assert [by_id[f"m{k}"]["says"] for k in (1, 2, 4)] == [SILENT, CLEAR, ASKS]
    assert [by_id[f"m{k}"]["recap"] for k in (1, 3)] == [True, False]
    # a write-back that says there is none is not one to show
    assert [by_id[f"m{k}"]["writeback"] for k in (1, 3)] == [False, True]
    assert by_id["m2"]["answers"] and not by_id["m1"]["answers"]
    assert by_id["m4"]["asks"] == [found[0].id]
    assert log["read_to"] == at(20)


def test_a_session_that_told_nothing_has_an_empty_log():
    log = t.session_log([], [])
    assert (log["messages"], log["asks"], log["read_to"]) == ([], [], "")


# -- the command -----------------------------------------------------------------------

NOW = datetime.fromisoformat("2026-01-01T12:00:00+00:00").timestamp()


@pytest.fixture
def home(tmp_path):
    """Two sessions of one home: a worker that asks, and a lookout the person talks to."""
    base = tmp_path / "home"
    alive = ((os.getpid(), "aaaa1111", "parser"), (os.getppid(), "bbbb2222", "lookout"))
    for pid, sid, name in alive:
        write_registry(base, registry_record(pid, sid, name=name, cwd="/w/app"))
    write_transcript(
        base,
        "/w/app",
        "aaaa1111",
        [
            user("Draw the menu.", at=at(0), session="aaaa1111", uuid="p1"),
            assistant(MENU[1], at=at(1), session="aaaa1111", uuid="a1"),
        ],
    )
    write_transcript(
        base,
        "/w/app",
        "bbbb2222",
        [
            user("Yes to the menu.", at=at(5), session="bbbb2222", uuid="p2"),
            assistant("Passed on.", at=at(6), session="bbbb2222", uuid="a2"),
        ],
    )
    return base


@pytest.fixture
def config(tmp_path, home):
    path = tmp_path / "config.toml"
    path.write_text(f'[[homes]]\nname = "main"\npath = "{home.as_posix()}"\n')
    return path


def read(home, config, **kw):
    return tools.told(
        "parser", home=home, config=config, now=NOW, ref_state=lambda url: None, **kw
    )["log"]


def test_an_answer_typed_to_the_lookout_answers_the_worker(home, config, tmp_path):
    (ask,) = read(home, config, cache_dir=tmp_path / "cache")["asks"]
    assert (ask["state"], ask["settled_by"]) == (t.ANSWERED, "p2")


def test_without_the_other_sessions_it_still_waits(home, config):
    (ask,) = read(home, config, elsewhere=False)["asks"]
    assert ask["state"] == t.OPEN


def test_messages_before_the_window_are_left_out(home, config):
    assert read(home, config, hours=1)["messages"] == []


def shown(monkeypatch, capsys, home, *argv, asks=True):
    texts = [MENU] if asks else [(1, "Merged. Nothing needs you.")]
    messages = [message(m, text) for m, text in texts]
    log = t.session_log(messages, t.asks_of(messages))
    monkeypatch.setattr(
        tools, "told", lambda *a, **k: {"session": {"label": "parser"}, "log": log}
    )
    cli.main(["told", "parser", *argv])
    return capsys.readouterr().out


def test_the_command_lists_the_ask_with_its_reply(monkeypatch, capsys, home):
    out = shown(monkeypatch, capsys, home)
    assert "Waits on you since 2026-01-01" in out
    assert "\n    yes to the menu\n" in out


def test_the_command_never_says_that_nothing_waits(monkeypatch, capsys, home):
    out = shown(monkeypatch, capsys, home, asks=False)
    assert "No open ask found, read up to" in out
    assert "can miss one" in out


def test_the_command_keeps_one_kind(monkeypatch, capsys, home):
    out = shown(monkeypatch, capsys, home, "--only", "recaps", "--json")
    assert json.loads(out)["log"]["messages"] == []


def test_the_command_refuses_a_kind_it_does_not_know(home):
    with pytest.raises(ValueError, match="--only is one of"):
        cli.told("parser", only="everything")
