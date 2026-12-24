"""A token that a line break cut, whatever each part opens with, and one cut by a clip:
no part of it is published (#788). Every value is made up, put together at run time."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from crowsnest import courier, intents, report, triage
from crowsnest.live import (
    publishable,
    publishable_line,
    publishable_lines,
    squeezed_note,
    withhold_blocks,
    withhold_lines,
)

TOKEN = "gh" + "p_" + "a1B2c3D4e5F6" * 3
A, B = TOKEN[:20], TOKEN[20:]
PASSWORD = "hunter2" + "madeup" + "value9"

#: What each part may stand behind: (before it, after it).
AROUND = {
    "line numbers": (("12: ", ""), ("13: ", "")),
    "line numbers, tight": (("12:", ""), ("13:", "")),
    "a listing": (("    12\t", ""), ("    13\t", "")),
    "a numbered bar": (("12| ", ""), ("13| ", "")),
    "a percent mark": (("% ", ""), ("% ", "")),
    "a semicolon": (("; ", ""), (";; ", "")),
    "an f-string": (('x = f"', '"'), ('    f"', '"')),
    "a raw bytes string": (("rb'", "'"), ("rb'", "'")),
}


def _parts_shown(text):
    seen = "".join(c for c in text if c.isprintable())
    return [part for part in (A, B, A[10:], B[5:]) if part in seen]


@pytest.mark.parametrize("name", AROUND)
def test_what_a_part_opens_with_does_not_show_it(name):
    (a0, a1), (b0, b1) = AROUND[name]
    lines = ["Use this one:", a0 + A + a1, b0 + B + b1, "for the upload."]
    page = publishable_lines("\n".join(lines), 900)
    assert "withheld" in page and not _parts_shown(page)
    assert page.startswith("Use this one:") and page.endswith("for the upload.")


@pytest.mark.parametrize("name", [n for n in AROUND if n != "a listing"])
def test_nor_when_the_lines_were_squeezed_into_one(name):
    (a0, a1), (b0, b1) = AROUND[name]
    text = " ".join(f"Use this: {a0}{A}{a1} {b0}{B}{b1} then go".split())
    assert "withheld" in publishable_line(text)


@pytest.mark.parametrize("inside", ["\x07", "\x00", "\x1b[1m", "\x7f", "\x1f"])
def test_a_control_character_inside_a_part(inside):
    cut = f"{A[:10]}{inside}{A[10:]}\n{B[:5]}{inside}{B[5:]}"
    whole = TOKEN[:9] + inside + TOKEN[9:]
    for page in (publishable_lines(cut, 900), publishable_line(whole)):
        assert "withheld" in page and not _parts_shown(page)
    block = f"-----BEGIN PRI{inside[0]}VATE KEY-----\nMIIE\n-----END PRIVATE KEY-----"
    assert withhold_blocks(block) == "[withheld: private key]"


def test_a_label_and_its_value_on_numbered_lines():
    page = publishable_lines("12: the pass" + f"word:\n13: {PASSWORD}", 900)
    assert "withheld" in page and PASSWORD not in page


@pytest.mark.parametrize(
    "text",
    [
        "12: merge the branch\n13: then ship 0.0.451",
        "% of the tests that pass\n; and a comment",
        'print(f"hello {name}")\nf"and more"',
        "8: 1a2b3c4d5e\n9: 6f7a8b9c0d1e",
        "\x1b[32mpassed\x1b[0m in 12.5s",
    ],
)
def test_ordinary_lines_are_shown_as_they_are(text):
    assert publishable_lines(text, 900) == text


def test_an_answer_with_a_token_over_two_lines(tmp_path):
    folder = tmp_path / "intents"
    folder.mkdir(parents=True)
    path = folder / "n1.json"
    path.write_text(json.dumps({"kind": "ask", "session": "f", "status": "handed"}))
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    courier.answer("n1", f"It is:\n{A}\n{B}", mirror=tmp_path, now=now)
    said = json.loads(path.read_text())["answer"]
    assert "withheld" in said and not _parts_shown(said)
    # one an older courier wrote, read back
    path.write_text(json.dumps({"status": "done", "answer": f"It is: {A} {B}"}))
    assert not _parts_shown(intents.status("n1", store=tmp_path)["answer"])


def test_what_a_command_printed_and_a_push():
    assert not _parts_shown(courier.said_by_command(f"made {A}\n{B}", "k-12345678"))
    assert not _parts_shown(courier.push_body({"session": "f", "text": f"use {A}\n{B}"}))


def _one_line(text):
    return triage._one_line(text), triage.REASON_LIMIT


def _clause(text):
    return report._first_clause(text), report.RAW_LIMIT


@pytest.mark.parametrize("clip", [_one_line, _clause])
@pytest.mark.parametrize("room", range(-20, 21, 3))
def test_a_clip_beside_a_cut_token_shows_no_part_of_it(clip, room):
    limit = clip("")[1]
    before = ("word " * 60)[: limit - len(A) - room].rstrip()
    shown, _ = clip(f"{before} {A} {B} and more " + "word " * 10)
    page = publishable_line(shown)
    assert not _parts_shown(page) and not any(A[:n] in page for n in (5, 8, 12))
    if "withheld" not in page:  # the words before it stay
        assert shown.startswith("word word") and shown.endswith("\u2026")


@pytest.mark.parametrize("clip", [_one_line, _clause])
def test_a_secret_after_the_clip_costs_the_reason_one_word(clip):
    _, limit = clip("")
    text = "word " * 60
    plain, _ = clip(text)
    assert plain == text[: limit - 1].rstrip() + "\u2026"  # as before
    shown, _ = clip(text[: limit + 40] + f" {TOKEN} and more")
    assert shown == plain.rsplit(" ", 1)[0] + "\u2026"


@pytest.mark.parametrize("mark", ["\x1b[0m", "\x1b[32m", "\x1b[1C", "\x00", "\x1f"])
def test_a_code_between_a_word_and_a_token_hides_neither_part(mark):
    page = publishable_lines(f"use{mark}{A}\n{B}", 900)
    assert not _parts_shown(page)
    assert not _parts_shown(publishable_line(f"use{mark}{A} {B}"))
    assert not _parts_shown(withhold_lines(f"use{mark}{TOKEN}"))
    assert squeezed_note(f"use{mark}{TOKEN}")


@pytest.mark.parametrize("code", ["\x00", "\x08", "\x1b[0m"])
@pytest.mark.parametrize("unseen", ["\u200b", "\xad"])
def test_a_code_beside_a_character_nobody_sees(code, unseen):
    hidden = f"use{code}{TOKEN[:20]}{unseen}{TOKEN[20:]}"
    for page in (
        publishable(hidden),
        publishable_line(hidden),
        publishable_lines(hidden, 900),
        withhold_lines(hidden),
    ):
        assert "withheld" in page and TOKEN[20:] not in page and TOKEN[:20] not in page


def test_a_code_after_a_label_hides_no_line_of_its_value():
    parts = [A[:12], "4llv", B]
    page = publishable_lines("to" + f"ken=\x08{parts[0]}\n{parts[1]}\n{parts[2]}", 900)
    assert not any(part in page for part in parts)


def test_a_last_part_made_of_the_letters_of_a_strings_kind():
    page = publishable_line(f'- x={TOKEN[:12]}" + - {TOKEN[12:]}" + - U" +')
    assert "withheld" in page and TOKEN[12:] not in page


@pytest.mark.parametrize("clip", [_one_line, _clause])
@pytest.mark.parametrize("room", range(0, 60, 4))
def test_a_clip_in_a_token_with_a_part_of_letters_alone(clip, room):
    parts = [TOKEN[:7], "HrpsgUUXorVklefUBaRbqr", "NlXOqWeR" + TOKEN[-6:]]
    limit = clip("")[1]
    before = ("word " * 60)[: limit - room].rstrip()
    shown, _ = clip(f"{before} {' '.join(parts)} and more " + "word " * 10)
    page = publishable_line(shown)
    assert not any(part[:7] in page for part in parts)


@pytest.mark.parametrize("clip", [_one_line, _clause])
def test_a_clip_near_a_token_keeps_the_words_that_are_none_of_it(clip):
    limit = clip("")[1]
    for word in ("#712", "\u5408\u5e76"):
        before = " ".join([word] * 100)[: limit - 30].rsplit(" ", 1)[0]
        shown, _ = clip(f"{before} {A} {B} and more " + "word " * 10)
        assert shown == before + "\u2026"


@pytest.mark.parametrize("clip", [_one_line, _clause])
def test_a_token_well_before_the_clip_changes_no_clip(clip):
    limit = clip("")[1]
    text = f"use {TOKEN} for it, " + "word " * 80
    assert clip(text)[0] == text[: limit - 1].rstrip() + "\u2026"


#: Letters alone: what makes one of these a password is the digit of a mark beside it.
WORD = "jQwLmXrTbVnKsPdFgHyZcA"


@pytest.mark.parametrize("mark", ["12: ", "12:", "12| ", "104: + ", "- 12: ", "12\t"])
@pytest.mark.parametrize("cut", [14, 16, 19])
def test_a_value_of_letters_alone_whose_last_part_stands_behind_a_number(mark, cut):
    lines = ["to" + f"ken: {WORD[:cut]}", f"{mark}{WORD[cut:]}", "then go on."]
    page = publishable_lines("\n".join(lines), 900)
    assert "withheld" in page and WORD[cut:] not in page
    assert page.endswith("then go on.")


@pytest.mark.parametrize("clip", [_one_line, _clause])
@pytest.mark.parametrize("room", range(4, 40, 4))
@pytest.mark.parametrize("gap", [1, 20, 120])
def test_a_second_token_past_the_clip_hides_no_part_of_the_first(clip, room, gap):
    limit = clip("")[1]
    parts = [TOKEN[:11], TOKEN[11:20], TOKEN[20:]]
    before = ("word " * 60)[: limit - room].rstrip()
    after = ("word " * 60)[:gap].strip()
    other = "gh" + "p_" + "Z9y8X7w6V5u4" * 3
    shown, _ = clip(f"{before} {' '.join(parts)} {after} {other} and more")
    page = publishable_line(shown)
    assert not any(part[:6] in page for part in parts)


def test_a_text_on_one_line_is_read_with_its_words_openings_left_in():
    assert squeezed_note("to" + "ken: 'wLiLiiqrzKzlNfo' 12: Fa 12: lHuGP")
