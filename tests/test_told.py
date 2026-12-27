"""One session's record: what it told the person, and the asks among it.

Invented sessions only."""

from __future__ import annotations

import json
import os
import time
from datetime import datetime

import pytest
from fixtures import assistant, registry_record, user, write_registry, write_transcript

from crowsnest import __main__ as cli
from crowsnest import told as t
from crowsnest import tools
from crowsnest.lineage import spawn_event
from crowsnest.refstate import state_of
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


def test_an_ask_in_the_middle_of_a_turn_is_told():
    # a hook can make a session write again after its last message
    found = t.told([Turn("u1", "Go on.", MENU[1], "Nothing to write back.")])
    assert [m.id for m in found] == ["u1-0", "u1-1"]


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


def test_two_replies_about_one_issue_are_two_asks():
    found = asks(
        (1, f"The design of [acme/app#7]({ISSUE}): reply `yes to the menu`."),
        (5, f"The release of [acme/app#7]({ISSUE}): reply `yes to the release`."),
        said=[wrote(8, "yes to the menu")],
    )
    assert {a.replies[0]: a.state for a in found} == {
        "yes to the menu": t.ANSWERED,
        "yes to the release": t.UNSURE,
    }


def test_asks_about_one_issue_in_other_words_stay_apart():
    found = asks(
        (1, f"The design of [acme/app#7]({ISSUE}) needs your yes."),
        (2, f"The price in [acme/app#7]({ISSUE}) needs your answer."),
        (3, f"The design of [acme/app#7]({ISSUE}) still waits on you."),
    )
    assert sorted(len(a.said_in) for a in found) == [1, 2]


def test_a_reply_that_would_do_for_anything_joins_nothing():
    found = asks(
        (1, "The menu needs your yes: reply `yes`."),
        (2, "Deleting the old backups waits on you: reply `yes`."),
    )
    assert len(found) == 2


def test_two_asks_of_one_message_are_answered_one_by_one():
    text = (
        "Two things wait on you.\n- The menu: reply `yes to the menu`.\n"
        "- The release: reply `yes to the release`."
    )
    found = asks((1, text), said=[wrote(3, "yes to the menu")])
    assert {a.text.split(":")[0]: a.state for a in found} == {
        "The menu": t.ANSWERED,
        "The release": t.UNSURE,
    }


def test_an_ask_with_words_of_its_own_is_not_hidden_in_another():
    found = asks(
        (1, "Reply `yes to the menu colours` and I build it."),
        (2, "The menu test is still yours."),
        said=[wrote(3, "yes to the menu colours")],
    )
    assert {a.text: a.state for a in found}["The menu test is still yours."] == t.UNSURE


@pytest.mark.parametrize(
    ("asked", "also", "said"),
    [
        (
            "Reply `yes to the menu colours` and I build it.",
            "The menu needs your answer.",
            "yes to the menu colours",
        ),
        (
            "The release of the menu to the shop waits on you: reply `yes to the release`.",
            "Is the menu ready to go to the shop?",
            "yes to the release",
        ),
        (
            f"The key for [acme/app#7]({ISSUE}) needs you: reply `the key is in`.",
            f"[acme/app#7]({ISSUE}) needs your decision.",
            "the key is in",
        ),
    ],
)
def test_an_answer_leaves_open_what_did_not_give_its_reply(asked, also, said):
    found = asks((1, asked), (2, also), said=[wrote(3, said)])
    assert {a.text: a.state for a in found} == {asked: t.ANSWERED, also: t.UNSURE}


def test_an_entry_keeps_every_wording():
    texts = ["Please open the parser page.", "The parser page needs your approval."]
    (ask,) = asks(*enumerate(texts, 1))
    assert {ask.text, *ask.also} == set(texts)


@pytest.mark.parametrize("reply", ["go ahead", "merge it", "option a", "looks good"])
def test_a_reply_that_names_nothing_answers_only_what_was_just_asked(reply):
    menu = (1, f"The menu waits on you: reply `{reply}`.")
    backups = (2, f"Deleting the old backups waits on you: reply `{reply}`.")
    found = asks(menu, backups, said=[wrote(3, reply)])
    assert {a.text: a.state for a in found} == {
        menu[1]: t.UNSURE,
        backups[1]: t.ANSWERED,
    }
    assert asks(menu, said_elsewhere=[wrote(3, reply)])[0].state == t.OPEN


def test_an_answer_that_did_not_go_through_leaves_it_unsure():
    failed = (8, "Your `yes to the menu` did not go through; send it again.")
    found = asks(MENU, failed, said=[wrote(3, "yes to the menu")])
    assert t.ANSWERED not in {a.state for a in found}


def test_many_asks_and_long_prompts_are_read_in_a_moment():
    messages = [message(k % 60, f"Reply `yes to thing {k}00`.") for k in range(300)]
    said = [wrote(k % 60, "some words about it, and more. " * 55) for k in range(500)]
    said += [wrote(59, " " * 20_000 + "x"), wrote(59, "yes, " * 4_000)]
    began = time.process_time()
    t.asks_of(messages, said=said)
    t.asks_of(
        [message(1, f"Your yes: {'[' * 100_000}"), message(2, "a." * 100_000 + "?")]
    )
    assert time.process_time() - began < 5


def test_an_ask_that_could_be_either_of_two_joins_neither():
    found = asks(
        (1, "Reply `yes to the menu colours`."),
        (2, "Reply `yes to the menu fonts`."),
        (3, "The menu still waits on you."),
    )
    assert len(found) == 3


def test_what_only_points_is_told_with_the_sentence_before_it():
    (ask,) = asks((1, "The release is ready. It needs your yes."))
    assert ask.text == "The release is ready. It needs your yes."


def test_an_ask_keeps_its_id_as_the_session_goes_on():
    first = [(1, "The phone test is still yours."), (2, "The invoice needs your answer.")]
    before = {a.text: a.id for a in asks(*first)}
    after = {a.text: a.id for a in asks(*first, (3, "The phone test is still yours."))}
    assert before == after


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


DRAWN = (1, "The menu is drawn. Reply `yes to the menu` and I build it.")


def test_an_answer_given_in_another_session_counts():
    (ask,) = asks(DRAWN, said_elsewhere=[wrote(3, "yes to the menu")])
    assert ask.state == t.ANSWERED


def test_an_answer_elsewhere_to_what_this_session_does_not_speak_of_does_not():
    plan = (1, "Deleting the old backups waits on you: reply `yes to the plan`.")
    (ask,) = asks(plan, said_elsewhere=[wrote(3, "yes to the plan")])
    assert ask.state != t.ANSWERED


def test_one_reply_for_two_things_answers_the_last_asked():
    menu = (1, "The menu change waits on you: reply `yes to the plan`.")
    backups = (2, "Deleting the backups waits on you: reply `yes to the plan`.")
    found = asks(menu, backups, said=[wrote(3, "yes to the plan")])
    assert {a.text: a.state for a in found} == {
        menu[1]: t.UNSURE,
        backups[1]: t.ANSWERED,
    }


def test_one_command_does_not_make_two_replies_one_ask():
    run = "\n```bash\ncd ~ && make pages\n```"
    found = asks(
        (1, "The menu page: reply `the menu works`." + run),
        (2, "The shop page: reply `the shop works`." + run),
        said=[wrote(3, "the shop works")],
    )
    assert sorted(a.state for a in found) == [t.ANSWERED, t.UNSURE]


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


@pytest.mark.parametrize(
    "text",
    [
        "not yes to the menu",
        "I will not say yes to the menu until I see it",
        "yes to the menu? no",
        "what does `yes to the menu` do?",
        'what does "yes to the menu" do?',
        "yes to the menu, except the colours",
        "Yes to the menu. No wait, let me look first",
        "yes to the menu bar",
        "yes to the menu... no",
        "Yes to the menu. No, leave it for now.",
        "Yes to the menu. Don't build it.",
        "I am not going to say\nyes to the menu",
        "What are these about:\nyes to the menu\nyes to the release",
        "yes to the menu\n^ what is this",
        "Someone else wrote, yes to the menu, and I disagree",
        "yes to the menu, later",
        "yes to the menu \U0001f44e",
        "~~yes to the menu~~",
        # these may well be answers, and are left to the person
        "yes to the menu and go on the server keys",
        "The header is fine.\nYes to the menu!",
    ],
)
def test_the_reply_in_passing_does_not_answer_it(text):
    (ask,) = asks(MENU, said=[wrote(3, text)])
    assert ask.state == t.UNSURE


@pytest.mark.parametrize(
    "text",
    [
        "yes to the menu",
        "`yes to the menu`",
        "ok, Yes to the menu please.",
        "OK.\nYes to the menu!",
    ],
)
def test_the_reply_and_nothing_else_answers_it(text):
    (ask,) = asks(MENU, said=[wrote(3, text)])
    assert ask.state == t.ANSWERED


def test_a_shorter_reply_does_not_answer_a_longer_one():
    (ask,) = asks((1, "Reply `yes to 7 and 8`."), said=[wrote(3, "yes to 7")])
    assert ask.state == t.UNSURE


YES = (1, "The menu needs your yes: reply `yes`.")


def test_a_bare_yes_answers_as_the_whole_of_the_next_thing_typed():
    (ask,) = asks(YES, said=[wrote(3, "Yes, thanks")])
    assert ask.state == t.ANSWERED


@pytest.mark.parametrize(
    "said",
    [
        {"said_elsewhere": [wrote(3, "yes")]},
        {"said": [wrote(3, "Hmm yes the header is fine")]},
        {"said": [wrote(3, "what time is it?"), wrote(4, "yes")]},
    ],
)
def test_a_bare_yes_to_something_else_answers_nothing(said):
    (ask,) = asks(YES, **said)
    assert ask.state != t.ANSWERED


def test_a_bare_yes_to_two_asks_answers_neither():
    text = "The menu needs your yes: reply `yes`.\n\nThe backups wait for `yes` too."
    found = asks((1, text), said=[wrote(3, "yes")])
    assert [a.state for a in found] == [t.UNSURE, t.UNSURE]


def test_answered_asked_again_and_answered_again_is_answered():
    said = [wrote(3, "yes to the menu"), wrote(9, "yes to the menu")]
    (ask,) = asks(MENU, (8, MENU[1]), said=said)
    assert (ask.state, ask.settled_at) == (t.ANSWERED, at(9))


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


def test_the_store_is_asked_by_address():
    store = {
        "acme/app": {
            "fetched_at": at(10),
            "items": {"7": {"state": "closed", "closed_at": at(9)}},
        }
    }
    now = datetime.fromisoformat(at(11).replace("Z", "+00:00"))
    (ask,) = asks(NAMED, ref_state=lambda u: state_of(u, store=store, now=now))
    assert (ask.state, ask.settled_by) == (t.SETTLED, ISSUE)


@pytest.mark.parametrize("other", ["acme/app#8", "#8"])
def test_every_issue_it_names_must_be_closed(other):
    text = f"Your yes is needed on [acme/app#7]({ISSUE}) and on {other}."
    known = closed(9)
    (ask,) = asks((4, text), ref_state=lambda url: known(url) if url == ISSUE else None)
    assert ask.state != t.SETTLED


def test_an_issue_closing_does_not_answer_an_ask_that_gives_a_reply():
    text = f"[acme/app#7]({ISSUE}) waits for `yes to the menu`."
    (ask,) = asks((4, text), ref_state=closed(9))
    assert ask.state == t.UNSURE


@pytest.mark.parametrize(
    "text",
    [
        "Once {} is merged, the release needs your yes.",
        "After {} lands, please check the page on your phone.",
        "Please try {} on your phone.",
        "The colour in {} needs your answer.",
        "The next step for {} is yours.",
        "Please tell them about {}.",
        f"[Phone test of the menu]({ISSUE}) waits on you.",
    ],
)
def test_what_an_issue_closing_starts_is_not_settled_by_it(text):
    text = text.format(f"[acme/app#7]({ISSUE})")
    (ask,) = asks((4, text), ref_state=closed(9))
    assert ask.state == t.UNSURE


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
            assistant(DRAWN[1], at=at(1), session="aaaa1111", uuid="a1"),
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
    (ask,) = read(home, config, said_elsewhere={})["asks"]
    assert ask["state"] == t.OPEN


def test_a_brief_typed_by_another_session_answers_nobody(home, config, tmp_path):
    # started from a schedule: no parent is named, and its first prompt has no question
    lines = tmp_path / "lineage.jsonl"
    spawned = spawn_event("lookout", child_session_id="bbbb2222", parent={})
    lines.write_text(json.dumps(spawned) + "\n")
    (ask,) = read(home, config, cache_dir=tmp_path / "c", lineage_path=lines)["asks"]
    assert ask["state"] == t.OPEN


def test_the_first_prompt_of_another_machines_session_answers_nobody(home, tmp_path):
    # whether it was a brief is in that machine's log, not in this one's
    here, far = tmp_path / "here", home
    write_registry(here, registry_record(os.getpid(), "aaaa1111", name="parser"))
    config = tmp_path / "two.toml"
    config.write_text(
        f'[[homes]]\nname = "main"\npath = "{here.as_posix()}"\n'
        f'[[homes]]\nname = "far"\npath = "{far.as_posix()}"\nremote = true\n'
    )
    typed = tools.typed_by_session(config=config, now=NOW, cache_dir=tmp_path / "c")
    assert typed == {}


def test_an_open_ask_outlives_the_window(home, config):
    log = read(home, config, hours=1, said_elsewhere={})
    assert [a["state"] for a in log["asks"]] == [t.OPEN]


def test_a_session_with_no_transcript_yet_told_nothing(home, config):
    write_registry(home, registry_record(os.getpid(), "cccc3333", name="parser"))
    assert read(home, config)["messages"] == []


@pytest.mark.parametrize("hours", [0, -1, float("inf"), float("nan")])
def test_hours_that_cannot_be_read_are_refused(home, config, hours):
    with pytest.raises(ValueError, match="hours is above 0"):
        read(home, config, hours=hours)


def test_messages_before_the_window_are_left_out(home, config):
    assert read(home, config, hours=1)["messages"] == []


def shown(monkeypatch, capsys, home, *argv, asks=True):
    texts = [MENU] if asks else [(1, "Merged. Nothing needs you.")]
    messages = [message(m, text) for m, text in texts]
    log = t.session_log(messages, t.asks_of(messages))
    monkeypatch.setattr(
        tools,
        "told",
        lambda *a, **k: {"session": {"label": "parser"}, "log": log, "older": 0},
    )
    cli.main(["told", "parser", *argv])
    return capsys.readouterr().out


def test_the_command_lists_the_ask_with_its_reply(monkeypatch, capsys, home):
    out = shown(monkeypatch, capsys, home)
    assert "Waits on you since 2026-01-01" in out
    assert "\n    yes to the menu\n" in out


def test_the_command_shows_an_ask_that_was_followed_by_something_else(
    monkeypatch, capsys
):
    messages = [message(*MENU)]
    log = t.session_log(
        messages, t.asks_of(messages, said=[wrote(3, "what time is it?")])
    )
    monkeypatch.setattr(
        tools,
        "told",
        lambda *a, **k: {"session": {"label": "parser"}, "log": log, "older": 2},
    )
    cli.main(["told", "parser", "--only", "recaps"])
    out = capsys.readouterr().out
    assert "May still wait on you" in out and "yes to the menu" in out
    assert "2 older may still wait" in out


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
