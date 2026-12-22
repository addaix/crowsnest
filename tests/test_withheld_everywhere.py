"""A secret that only shows over several lines is withheld on every page, not only on the
relations page: the report, a question's card, the digest and the recap (#759 did one).
Every value here is made up, and put together at run time."""

from __future__ import annotations

import random
import string

import pytest
from test_digest import _found, _row
from test_halves import drawn

from crowsnest import actions, digest, gists, halves
from crowsnest.live import (
    publishable_line,
    publishable_lines,
    recap_lines,
    squeezed_note,
    withhold_lines,
)
from crowsnest.report import render_report

TOKEN = "gh" + "p_" + "a1B2c3D4e5F6" * 3
A, B = TOKEN[:20], TOKEN[20:]
PASSWORD = "hunter2" + "madeup" + "value9"
LABEL = "pass" + "word:"

#: A text, and what of it no page may show.
CUT = (f"Use this token:\n{A}\n{B}\nfor the upload.", (A, B))
FENCED = (f"The {LABEL}\n\n```\n{PASSWORD}\n```\nis it right?", (PASSWORD,))
BOTH = pytest.mark.parametrize("text, secret", [CUT, FENCED], ids=["cut", "fenced"])


def web_token(rng, *lengths):
    chars = string.ascii_letters + string.digits
    parts = ["".join(rng.choice(chars) for _ in range(n)) for n in lengths]
    return "ey" + "J" + ".".join(parts)


@BOTH
@pytest.mark.parametrize("part", ['<details class="half">', '<div class="a-full">', None])
def test_a_questions_card(tmp_path, text, secret, part):
    page = drawn(tmp_path, text + "\n\n" + "Filler words here. " * 20)
    if part:
        assert part in page
        page = page.split(part, 1)[1].split("</details>", 1)[0]
    assert "withheld" in page and not any(s in page for s in secret)


@BOTH
def test_the_report(text, secret):
    row = {
        "label": "w",
        "name": "w",
        "session_id": "s1",
        "status": "idle",
        "cwd": "/w/demo",
        "status_since": 1.0,
        "verdict": {
            "group": "needs_you",
            "why": "decision",
            "reason": " ".join(text.split()),
            "asks": [{"text": text}],
        },
        "activity": {"last_assistant_text": text, "last_user_prompt": "go"},
    }
    page = render_report(
        {"sessions": [row], "groups": {"needs_you": [row]}},
        made_at="2026-12-22T12:00:00+00:00",
    )
    assert "withheld" in page
    assert not any(s in page for s in secret)
    assert 'class="withheld"' in page  # and the footer counts it


@BOTH
def test_the_digest_and_the_recap(text, secret):
    page = digest.render(_found(_row("a", text)))
    assert "withheld" in page and not any(s in page for s in secret)
    said = recap_lines({"label": "f"}, {"last_assistant_text": text}, None)
    assert not any(s in " ".join(said) for s in secret)


@BOTH
def test_what_a_model_is_shown(text, secret):
    """It runs here, but what it writes is published."""
    shown = [
        halves.brief_of(text),
        gists.brief_of({"prompt": text, "reply": text}),
        gists.pair_brief("which?", [{"reply": text}]),
        actions.brief_of({"verdict": {"asks": [{"text": text}]}}),
    ]
    for brief in shown:
        assert not any(s in str(brief) for s in secret), brief


@pytest.mark.parametrize("width", [60, 76, 100])
@pytest.mark.parametrize("lead", ["", "Authorization: " + "Bearer ", "Here: "])
@pytest.mark.parametrize("open_", ["", "> ", "    ", "\u2502 "])
def test_a_long_token_wrapped_over_many_lines(width, lead, open_):
    whole = lead + web_token(random.Random(7), 34, 400, 342)
    rows = [open_ + whole[i : i + width] for i in range(0, len(whole), width)]
    text = "\n".join(["Here it is", *rows, "thanks a lot"])
    shown = publishable_lines(text, 10**6)
    assert shown.startswith("Here it is\n") and shown.endswith("\nthanks a lot")
    for row in rows:
        assert len(row) < 12 or row[-30:].strip() not in shown
    assert rows[1] not in publishable_line(text)  # squeezed onto one line
    for limit in range(20, 400, 40):  # the cut falls inside it
        assert rows[0][-30:] not in publishable_lines(text, limit)


def test_a_label_on_the_line_above_a_wrapped_token_is_shown():
    token = web_token(random.Random(7), 34, 400, 342)
    rows = [token[i : i + 76] for i in range(0, len(token), 76)]
    shown = withhold_lines("\n".join(["The token:", *rows])).splitlines()
    assert shown[0] == "The token:"
    assert all(line.startswith("[withheld") for line in shown[1:])


def test_long_words_in_a_row_that_are_no_secret_are_shown():
    rng = random.Random(3)
    shas = "\n".join(f"{rng.getrandbits(160):040x}" for _ in range(9))
    paths = "\n".join(f"tests/data/of_a_long_name/case_{n}.json" for n in range(9))
    links = "\n".join(f"https://github.com/o/r/pull/{n}00/files" for n in range(9))
    for text in (shas, paths, links):
        assert withhold_lines(text) == text
        assert squeezed_note(" ".join(text.split())) == ""


def test_marks_a_terminal_leaves_hide_no_cut_token():
    red, off = "\x1b[31m", "\x1b[0m"
    for one, two in [
        (f"\u2502 {A} \u2502", f"\u2502 {B} \u2502"),
        (red + A + off, red + B + off),
        (f"\u201c{A}", f"{B}\u201d"),
    ]:
        shown = withhold_lines(f"see\n{one}\n{two}")
        assert A not in shown and B not in shown


def test_a_boxed_token_squeezed_onto_one_line():
    for bar in ("\u2502 ", "\u2502"):  # a space inside it or none
        shown = publishable_line(f"see {bar}{A} \u2502 {bar}{B} \u2502 there")
        assert A not in shown and B not in shown
