"""What a message to the person says, read by rules. Invented messages only."""

from __future__ import annotations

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
    "text", ["Merged and live.", "Your yes is recorded.", "The tests are running."]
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
