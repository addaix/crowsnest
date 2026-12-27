"""What a message to the person says, read by rules. Invented messages only."""

from __future__ import annotations

import time

import pytest

from crowsnest.tellings import (
    ASKS,
    BODY,
    CLEAR,
    RECAP,
    SILENT,
    TELLING,
    WRITEBACK,
    ask_sentences,
    asked_in,
    parts,
    reading,
    replies_in,
)

LINK = "https://claude.ai/code/session_01"

FOOTED = f"""\
**09:15** **[parser]({LINK})** (main): **the parser is merged.** It isn't live yet.

**09:20** The build is green again.

---

> **Write-back:** the retry rule is in the build skill.
>
> **Recap:** The parser is merged.
> Nothing needs you."""


def test_a_message_splits_into_its_tellings_and_its_footer():
    found = parts(FOOTED)
    assert [p.part for p in found] == [TELLING, TELLING, WRITEBACK, RECAP]
    assert (found[0].about, found[0].about_url) == ("parser", LINK)
    assert found[1].about == ""
    assert found[2].text == "the retry rule is in the build skill."
    assert found[3].text == "The parser is merged.\nNothing needs you."


def test_the_rule_above_the_footer_belongs_to_no_part():
    assert all("---" not in p.text for p in parts(FOOTED))


def test_a_marker_inside_a_code_block_is_text():
    text = "The footer looks like this:\n\n```\n> **Recap:** one line\n```"
    assert [p.part for p in parts(text)] == [BODY]


def test_a_message_without_markers_is_one_body():
    (only,) = parts("Merged.\n\nTwo tests were added.")
    assert (only.part, only.text) == (BODY, "Merged.\n\nTwo tests were added.")


@pytest.mark.parametrize("text", ["", "   \n", None])
def test_no_words_no_parts(text):
    assert parts(text) == ()
    assert reading(parts(text)).asks == SILENT


@pytest.mark.parametrize(
    "text",
    [
        "Reply `yes to both` and I start.",
        "The release still waits on you.",
        "Two answers from you settle the rest.",
        "Your yes is needed on the menu.",
        "Your answer is still missing in the form.",
        "Shall I merge it now?",
        "It's ready to try on your phone.",
        "Nothing changes until your `go on with the parser`.",
        "Run this when you have time:\n```bash\ncd ~ && make it\n```",
        "Nothing new needs you; the sign-in is still the main thing waiting.",
        "Nothing needs you except the release, which waits for your yes.",
        "Nothing needs you apart from the release.",
        "No reply needed on the menu, the release needs your yes though.",
        "Nothing is needed until you approve the release.",
        "The release needs your yes, as you asked.",
        "Your yes to the menu is in, but the release still waits on you.",
        "Which colour do you prefer?",
        "**Want me to merge it?**",
        "Let me know which one you prefer.",
        "Pick one: A or B.",
        "The release is waiting for approval.",
        "Tell me which one to build.",
        "I need a token from the console before I can go on.",
        "The menu is drawn in two versions, which do you want:\n- left\n- right",
        "It follows once you\u2019ve said yes.",
    ],
)
def test_a_message_that_asks(text):
    assert reading(parts(text)).asks == ASKS


@pytest.mark.parametrize(
    "text",
    ["Nothing needs you.", "Merged. No reply needed.", "It needs nothing from you."],
)
def test_a_message_that_says_nothing_is_needed(text):
    assert reading(parts(text)).asks == CLEAR


@pytest.mark.parametrize(
    "text",
    [
        "Merged and live.",
        "Your yes is recorded.",
        "The tests are running.",
        "Nothing needs you until the design arrives.",
        "Nothing needs you for now.",
        "The menu colour is undecided. Nothing else needs you.",
        "Nothing needs you now, just the menu colour.",
        "Nothing else needs you, only the menu.",
        "Nothing about it waits on you. The accountant is still the urgent item.",
        "Nothing needs you today. I am blocked: the key has expired.",
        "Nothing needs you. The upload is still open.",
    ],
)
def test_silence_is_its_own_answer_and_never_clear(text):
    assert reading(parts(text)).asks == SILENT


def test_one_part_that_asks_wins_over_one_that_says_nothing_is_needed():
    text = "The menu needs your yes.\n\n> **Recap:** Nothing else needs you."
    assert reading(parts(text)).asks == ASKS


def test_names_paths_and_flags_in_code_are_not_replies():
    text = "Say which: the fix in `src/parser.py`, `main`, `--force` or `parse()`."
    assert replies_in(text) == ((), ())


def test_a_reply_alone_on_its_line_is_one():
    assert replies_in("Send me this:\n\n`yes to the blue one`\n")[0] == (
        "yes to the blue one",
    )


def test_a_reply_and_a_code_span_of_another_sentence_are_told_apart():
    text = "The `retry loop` is gone. Reply `yes to both`."
    assert replies_in(text)[0] == ("yes to both",)


def test_the_sentence_that_asks_is_found_without_its_link():
    text = f"Merged. The [menu]({LINK}?your=yes) needs your answer. Then I go on."
    assert ask_sentences(text) == ("The [menu] needs your answer.",)


def test_each_reply_of_a_sentence_that_needs_them_all_is_its_own_ask():
    found = asked_in("Reply `yes to the menu` and `yes to the release`.")
    assert [a.replies for a in found] == [("yes to the menu",), ("yes to the release",)]


def test_the_options_of_a_question_are_one_ask():
    (ask,) = asked_in("Which menu?\n- `menu: left`: near the text\n- `menu: right`: far")
    assert ask.replies == ("menu: left", "menu: right")


def test_a_list_that_a_line_announces_is_asked_item_by_item():
    found = asked_in("Waiting on you:\n\n- the menu\n- the phone\n\nThe rest is merged.")
    assert [a.text for a in found] == ["the menu", "the phone"]


def test_a_list_under_a_line_that_asks_for_one_thing_is_not_asked():
    found = asked_in("The menu needs your yes.\n- It is blue.\n- It opens on a tap.")
    assert [a.text for a in found] == ["The menu needs your yes."]


@pytest.mark.parametrize(
    "text",
    [
        "Say `yes to it`, " * 12_000,
        "\n" * 200_000,
        "-" * 200_000 + "x",
        "](" * 100_000,
        " " * 200_000 + "x",
        "`" * 200_000,
        "your " * 40_000,
        "nothing for " * 17_000,
        "```\n" * 50_000,
        "> **Recap:** a\n```\nb\n```\n" * 7_000,
        "?" * 200_000,
        "a?" * 100_000,
        "- [ ] a: b?\n" * 16_000,
        "Which waits on you?\n" + "`a b`\n" * 33_000,
        "Pick one:\n" + "`a b`\n" * 33_000,
    ],
)
def test_a_very_long_message_is_read_in_a_moment(text):
    began = time.process_time()
    reading(parts(text))
    assert time.process_time() - began < 5


def test_a_line_that_asks_is_kept_beside_its_list():
    text = (
        "The 2 old backups need your yes before I delete them.\n- parser merged\n- green"
    )
    assert [a.text for a in asked_in(text)] == [text.splitlines()[0]]


def test_the_items_under_a_heading_that_asks_are_asked():
    text = (
        "**Waiting on you**\n- the menu colour\n- the release: reply `yes to the release`"
    )
    assert [(a.text, a.replies) for a in asked_in(text)] == [
        ("the menu colour", ()),
        ("the release: reply `yes to the release`", ("yes to the release",)),
    ]


def test_the_rows_of_a_table_that_asks_are_asked():
    text = (
        "Two things wait on you:\n\n| Reply | What it does |\n|---|---|\n"
        "| `yes to the menu` | builds it |\n| `yes to the release` | sends it |"
    )
    assert [a.replies for a in asked_in(text)] == [
        ("yes to the menu",),
        ("yes to the release",),
    ]


def test_the_rows_of_a_table_that_reports_are_not():
    text = "What changed:\n\n| Part | State |\n|---|---|\n| `the menu` | merged |"
    assert asked_in(text) == ()


def test_words_in_code_that_nobody_asks_to_say_are_no_reply():
    text = "The keeper reads `state: done` when a session's notes say it's finished."
    assert replies_in(text)[0] == ()


def test_a_reply_for_something_else_is_no_alternative():
    text = "Reply `yes to the menu` or, for the release, `yes to the release`."
    assert len(asked_in(text)) == 2


@pytest.mark.parametrize(
    "text",
    [
        "Can you answer these two?\n- `yes to the menu`\n- `yes to the release`",
        "Could you reply to both?\n\n`yes to the menu`\n\n`yes to the release`",
        (
            "Two things wait on you, which I can't do myself:\n"
            "- `yes to the menu`: I build it\n- `yes to the release`: I publish it"
        ),
    ],
)
def test_replies_that_are_all_wanted_are_not_alternatives(text):
    assert [a.replies for a in asked_in(text) if a.replies] == [
        ("yes to the menu",),
        ("yes to the release",),
    ]


@pytest.mark.parametrize("short", ["OK to go on?", "What do you want next?\n"])
def test_a_short_question_before_another_ask_is_kept(short):
    found = [a.text for a in asked_in(f"{short}\nThe menu needs your yes.")]
    assert found == [short.strip(), "The menu needs your yes."]


def test_one_line_that_leads_into_the_next_is_told_by_it():
    found = asked_in("One thing waits on you.\n\nThe menu needs your yes.")
    assert [a.text for a in found] == ["The menu needs your yes."]


def test_a_table_whose_header_asks_is_asked_row_by_row():
    text = "| What needs your yes | By |\n|---|---|\n| the menu | Monday |\n| the shop | Friday |"
    assert len(asked_in(text)) == 2


def test_an_option_that_asks_for_something_else_is_kept():
    text = "Which colour?\n- `blue it is`\n- `red it is`, and the shop needs your sign-in"
    assert [a.replies for a in asked_in(text)] == [("blue it is", "red it is"), ()]


def test_a_fence_opens_only_at_the_start_of_a_line():
    text = "Wrap it in ``` marks.\nThe menu needs your yes."
    assert [a.text for a in asked_in(text)] == ["The menu needs your yes."]
