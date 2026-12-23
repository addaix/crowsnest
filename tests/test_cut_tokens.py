"""A token that a line break cut, whatever each part opens with, and one cut by a clip:
no part of it is published (#788). Every value is made up, put together at run time."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from crowsnest import courier, intents, report, triage
from crowsnest.live import publishable_line, publishable_lines, withhold_blocks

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


@pytest.mark.parametrize("room", range(1, 17, 3))
def test_a_clip_inside_the_second_part_does_not_leave_the_first(room):
    def clipped_in_b(limit):
        words = "word " * 60
        return words[: limit - len(A) - 2 - room].rstrip() + f" {A} {B} and more" * 1

    reason = triage._one_line(clipped_in_b(triage.REASON_LIMIT))
    assert "withheld" in reason and not _parts_shown(reason)
    clause = report._first_clause(clipped_in_b(report.RAW_LIMIT))
    assert "withheld" in clause and not _parts_shown(clause)


def test_a_long_plain_reason_is_clipped_as_before():
    text = "word " * 60
    assert triage._one_line(text) == text[: triage.REASON_LIMIT - 1].rstrip() + "…"
