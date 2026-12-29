"""A secret that only shows over several lines is withheld on every page, not only on the
relations page: the report, a question's card, the digest and the recap (#759 did one).
Every value here is made up, and put together at run time."""

from __future__ import annotations

import random
import string

import pytest
from test_digest import _found, _row, _triage
from test_halves import drawn

from crowsnest import actions, digest, gists, halves
from crowsnest.live import (
    publishable,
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
CUT = (f"Use this one:\n{A}\n{B}\nfor the upload.", (A, B))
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
        (f"\u201c{A}\u201d", f"\u201c{B}\u201d"),
    ]:
        shown = withhold_lines(f"see\n{one}\n{two}")
        assert A not in shown and B not in shown


def test_a_boxed_token_squeezed_onto_one_line():
    for bar in ("\u2502 ", "\u2502"):  # a space inside it or none
        shown = publishable_line(f"see {bar}{A} \u2502 {bar}{B} \u2502 there")
        assert A not in shown and B not in shown


@pytest.mark.parametrize(
    "text",
    [
        "Rotate the npm token: expires 2026-12-30 at noon. Shall I do it, or do you?",
        "Which token: fix/issue-1234 or fix/issue-1235?",
        "Decide on token: keep 30-day expiry or 90-day expiry",
        "api_key: see docs/ops/runbook-2026.md section 4",
    ],
)
def test_an_ask_about_a_token_is_shown(text):
    assert squeezed_note(text) == "" and withhold_lines(text) == text


def test_a_secret_further_down_withholds_no_list_above_it():
    shas = "\n".join(f"{n:040x}" for n in range(10**40, 10**40 + 5))
    text = f"These changed:\n{shas}\nAll good.\n{LABEL} {PASSWORD}"
    assert withhold_lines(text).splitlines()[:-1] == text.splitlines()[:-1]
    assert PASSWORD not in withhold_lines(text)


@pytest.mark.parametrize(
    "form", ["\x1b[31m{}\x1b[0m \x1b[31m{}\x1b[0m", "**{}** **{}**", "{}<br>{}"]
)
def test_a_cut_token_squeezed_with_its_marks(form):
    shown = publishable_line(f"see {form.format(A, B)} there")
    assert A not in shown and B not in shown


def test_long_lines_are_not_read_again_from_each_line_on(monkeypatch):
    """80 lines of 5,000 characters took 21 s: each start read all that follows it."""
    from crowsnest import live

    read, real = [], live._judged
    monkeypatch.setattr(live, "_judged", lambda t, *a: read.append(len(t)) or real(t, *a))
    text = "\n".join(["ab1" * 1700] * 80)
    live._wrapped_runs(text.splitlines())
    assert 0 < sum(read) < 4 * len(text)  # it was 40 times


@pytest.mark.parametrize(
    "end", ["the pass" + "word:\n  " + PASSWORD, f"{A}\n  {B} for it?"]
)
def test_an_asks_lines_are_judged_before_they_part(end):
    row = _row("a", f"o/r#3 needs {end}")
    page = digest.render(_found(row))
    assert "withheld" in page and not any(s in page for s in (PASSWORD, A, B))


def test_a_blocked_sessions_question_in_the_digest():
    assert "withheld" in digest._quote(f"use {A} {B}?")[0]


@BOTH
def test_a_cards_issue_and_the_days_page(text, secret):
    from crowsnest import cards, day

    line = " ".join(text.replace("```", "").split())
    for shown in (cards._lines_clipped(text, 900), day._line(line)):
        assert "withheld" in shown and not any(s in shown for s in secret)


def test_the_short_last_line_of_a_wrapped_token():
    token = web_token(random.Random(5), 30, 400, 43)
    lines = [token[n : n + 67] for n in range(0, len(token), 67)]
    assert len(lines[-1]) < 20
    shown = withhold_lines("Here:\n" + "\n".join(lines) + "\nthen this")
    assert lines[-1] not in shown and shown.endswith("then this")


def test_a_reason_and_a_title_shown_to_the_model():
    row = {
        "verdict": {"reason": f"use {A} {B}"},
        "links": [{"url": "https://github.com/o/r/issues/3"}],
    }
    brief = actions.brief_of(row, ref_state=lambda u: {"title": f"use {A} {B}"})
    assert A not in str(brief) and B not in str(brief)


HEX = "1cd173182939e881" + "322eabdafea4a6b"


@pytest.mark.parametrize(
    "text, parts",
    [
        (f"The {LABEL} corrects taple872", ["taple872"]),
        (f"The {LABEL} corrects sept/oct maple8", ["maple8"]),
        (f"The {LABEL} zzqqwert corrects k9!x", ["k9!x"]),
        ("tok" + "en=PAS2ZHLX4QL7V UQY", ["UQY", "PAS2"]),
        ("tok" + f"en: `a` `{HEX}`", [HEX]),
    ],
)
def test_a_labelled_secret_cut_by_a_space(text, parts):
    shown = publishable_line(text)
    assert not any(part in shown for part in parts)


def test_a_labelled_secret_cut_anywhere_on_one_line():
    rng, missed = random.Random(11), []
    chars = string.ascii_letters + string.digits
    for _ in range(400):
        value = "".join(rng.choice(chars) for _ in range(rng.randint(14, 32)))
        if "withheld" not in publishable_line(f"The {LABEL} {value}"):
            continue  # shown even when nothing cuts it
        at = rng.randint(3, len(value) - 3)
        for gap in (" ", "<br>"):
            text = f"The {LABEL} {value[:at]}{gap}{value[at:]}"
            if value[at:] in publishable_line(text):
                missed.append(text)
    assert not missed


@pytest.mark.parametrize("on, off", [("\u201c", "\u201d"), ("\x1b[31m", "\x1b[0m")])
def test_the_short_rest_of_a_marked_secret(on, off):
    rest = ["37d7", "a0d747862"]
    lines = [f"{LABEL} {HEX[:21]}", *rest]
    shown = publishable_lines("\n".join(on + x + off for x in lines), 4000)
    assert not any(part in shown for part in rest)


def test_a_long_wrapped_web_token():
    token = web_token(random.Random(8), 30, 2500, 43)
    lines = [token[n : n + 70] for n in range(0, len(token), 70)]
    assert not any(line in withhold_lines("\n".join(lines)) for line in lines)


def test_a_line_withheld_keeps_its_issue():
    """Its card, and closed when its issue is."""
    row = _row("a", f"merge o/r#3, the {LABEL} {PASSWORD}")
    found = _found(row)
    assert [c["rows"] for c in found["by_ref"]] == [[row]] and not found["no_ref"]
    assert PASSWORD not in digest.render(found)


def test_a_question_and_a_line_of_a_prompt_the_model_sees():
    text = f"use {A} {B}?"
    shown = gists.brief_of({"prompt": text, "reply": "ok", "questions": [text]})
    assert B not in str(shown) and B not in str(gists.pair_brief(text, []))


@pytest.mark.parametrize("label", [LABEL, "tok" + "en:", "sec" + "ret:"])
def test_a_secret_of_parts_after_its_label(label):
    """A UUID, words joined by hyphens, a key with slashes: "x-y" alone is no date."""
    parts = "0f1e2d3c", "4b5a", "4c6d", "8e7f", "a1b2c3d4e5f6"
    for value in ("-".join(parts), "abcde-fghij-klmno-" + "pqrst-47"):
        assert value not in publishable_line(f"The {label} is {value}")
        cut = f"The {label} {value[:15]} {value[15:]}"
        assert value[15:] not in publishable_line(cut)


def test_a_withheld_line_makes_no_link_of_what_it_hides():
    odd = "Zq7Kx2" + "Lm9Pw4"
    row = _row("a", f"the {LABEL}\n  {odd}/{odd}#77")
    found = digest.collect(_triage(row), ref_state=lambda url: None)  # no such issue
    assert odd not in digest.render(found)


def test_a_key_in_an_ask_takes_no_other_lines_issue():
    key = "-----BEGIN PRIVATE " + "KEY-----\nabc\nabd\n-----END PRIVATE " + "KEY-----"
    found = _found(_row("a", f"merge o/r#3, the {LABEL} {PASSWORD}\n{key}"))
    assert len(found["by_ref"]) == 1 and PASSWORD not in digest.render(found)


# A text judged as it came, not after it was split, squeezed or cut ---------------------

TABLE = (
    (
        f"The logins:\n\n| who | {LABEL[:-1]} | note |\n|---|---|---|\n"
        f"| ana | {PASSWORD} | old |\n| bo | none | - |"
    ),
    (PASSWORD,),
)
SPACED = (f"| who | API key |\n| --- | --- |\n| ana | {PASSWORD} |", (PASSWORD,))
LOOSE = (f"who | {LABEL[:-1]}\n--- | ---\nana | {PASSWORD}\nbo | none", (PASSWORD,))
ROWS = (f"| what | value |\n|---|---|\n| {LABEL[:-1]} | {PASSWORD} |", (PASSWORD,))
SHAPES = pytest.mark.parametrize(
    "text, secret",
    [CUT, FENCED, TABLE, SPACED, LOOSE, ROWS],
    ids=["cut", "fenced", "table", "spaced", "loose", "rows"],
)


@SHAPES
def test_the_relations_page_and_the_inbox_document(text, secret):
    from crowsnest import inboxes
    from crowsnest.relations import relations
    from crowsnest.relations_page import inbox_answers

    row = {
        "question": text,
        "answer": text,
        "a_gist": text,
        "unread": True,
        "session_id": "a",
        "label": "w",
    }
    ours = inbox_answers([row])
    theirs = inboxes._answer({"q": text, "a": text, "gist": text, "id": ""})
    read = inboxes._answer(ours["rows"][0])
    for shown in (ours["rows"][0], theirs, read):
        assert not any(s in str(shown) for s in secret), shown
        assert all("withheld" in shown[k] for k in ("q", "a", "gist"))
    squeezed = " ".join(text.split())
    for ask in (text, squeezed):
        verdict = {"group": "needs_you", "reason": squeezed, "asks": [{"text": ask}]}
        page = relations([{"session_id": "a", "label": "w", "verdict": verdict}])
        assert "withheld" in str(page) and not any(s in str(page) for s in secret)
        sent = inboxes._ask({"session_id": "a", "verdict": verdict})
        assert not any(s in str(sent) for s in secret)


@SHAPES
def test_a_text_on_one_line_everywhere(text, secret):
    one = " ".join(text.split())
    row = {"verdict": {"asks": [{"text": one}], "reason": one}}
    said = recap_lines({"label": "f"}, {"last_assistant_text": one}, None)
    from crowsnest import day

    for shown in (
        publishable_line(one),
        publishable_lines(one, 4000),
        withhold_lines(one),
        actions.brief_of(row),
        said,
        day._line(one),
        digest.render(_found(_row("a", one))),
    ):
        assert "withheld" in str(shown) and not any(s in str(shown) for s in secret)


@SHAPES
def test_the_days_page(text, secret):
    from crowsnest import day

    shown = [day._line(item) for item in day._items(text)]
    assert "withheld" in str(shown) and not any(s in str(shown) for s in secret)


@SHAPES
def test_an_ask_that_is_not_waiting_any_more(text, secret):
    found = _found()
    found["not_waiting"] = [{"row": _row("a", text), "why": "done", "ask": text}]
    assert not any(s in digest.render(found) for s in secret)


def test_the_clip_of_an_ask_that_is_not_waiting_cuts_no_secret():
    link = "https://ana:" + PASSWORD + "@example.org/x"
    for secret in (TOKEN, link):
        for n in range(90, 165):
            ask = ("word " * 40)[:n].rstrip() + " " + secret + " and then more of it"
            found = _found()
            found["not_waiting"] = [{"row": _row("a", ask), "why": "done", "ask": ask}]
            shown = digest.render(found)
            assert TOKEN[:9] not in shown and PASSWORD[:7] not in shown, n


def test_a_tile_cuts_no_secret():
    from crowsnest.report import _first_clause, _tile_line

    for n in range(60, 145):
        text = ("word " * 40)[:n].rstrip() + f"\n{A}\n{B} and then more of it"
        row = {"status": "idle", "activity": {"last_assistant_text": text}}
        assert A[:9] not in _tile_line(row, "pair")[0], n
    assert A[:9] not in _first_clause(f"Use this one {A} 2. {B} for the upload")
    assert A[:9] not in _first_clause(f"Use this one {A}\n; {B} for the upload")


@pytest.mark.parametrize(
    "text",
    [
        "| file | tokens | state |\n|---|---|---|\n| docs/ops/runbook-2026.md | 1200 | ok |",
        "| token | expires |\n|---|---|\n| the npm one | 2026-12-30 |",
        "| step | note |\n|---|---|\n| rotate the API key | tests/test_a.py |",
        "| API key | where |\n|---|---|\n| the old one | docs/ops/runbook-2026.md |",
    ],
)
def test_a_table_about_a_token_is_shown(text):
    one = " ".join(text.split())
    assert squeezed_note(one) == "" and withhold_lines(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "| " * 20_000,
        "|---" * 9_000,
        "a | --- | " * 5_000,
        "-" * 40_000 + "|",
        ":-" * 20_000,
    ]
    + [f"| {LABEL[:-1]} |" * 200 + "---|" * 200 + "| x1 " * 3_000],
    ids=range(6),
)
def test_a_long_squeezed_table_is_read_in_a_moment(text):
    import time

    from crowsnest.live import _squeezed_table

    began = time.monotonic()
    _squeezed_table(text)
    assert time.monotonic() - began < 3


CODE = "Run it so:\n\n```yaml\non:\n  push:\n    branches: [main]\n```\n\n- a\n  - b\n\n\tx = 1    # note"


def test_code_in_an_answer_keeps_its_spaces():
    from crowsnest.inboxes import _answers
    from crowsnest.relations_page import inbox_answers

    row = inbox_answers([{"question": "how", "answer": CODE, "unread": True}])["rows"][0]
    assert row["a"] == CODE
    assert _answers({"rows": [{"a": CODE}]})["rows"][0]["a"] == CODE


def test_the_words_shown_of_a_long_line_and_of_a_long_word():
    from crowsnest.live import shown_line

    words = "one two three " * 90
    assert 380 < len(shown_line(words, limit=400)) <= 400
    link = "https://example.org/" + "page/" * 300
    shown = shown_line(f"Which of these? {link}", limit=400)
    assert (
        shown.startswith("Which of these? https://example.org/page/")
        and len(shown) <= 400
    )
    assert shown_line(" \n" * 9000 + "the end", limit=40) == "the end"


def test_a_cell_that_names_an_issue_or_a_file_is_no_value():
    text = "| step | token |\n|---|---|\n| mint | done, see o/app#851 and docs/ops/2026-runbook.md |"
    assert squeezed_note(" ".join(text.split())) == ""
    assert squeezed_note(f"| step | token | |---|---| | mint | see {A} there |")


@pytest.mark.parametrize(
    "answer",
    ["a\n" * 1500, "| a | b |" + "---|" * 2 + "| x1 | y2 " * 2400, "word " * 600],
)
def test_a_file_of_long_answers_is_read_in_a_few_seconds(answer):
    import time

    from crowsnest.inboxes import MAX_ANSWERS, _answers

    began = time.process_time()
    rows = _answers({"rows": [{"a": answer}] * MAX_ANSWERS})["rows"]
    assert time.process_time() - began < 20 and rows[0]["a"].startswith(answer[:1])


@pytest.mark.parametrize("unit", ["word ", "| a | b |\n", "a\n"])
@pytest.mark.parametrize("times, limit", [(300, None), (10_000, 400)])
def test_one_line_of_a_long_text_is_shown_in_a_moment(unit, times, limit):
    """Four times the text takes about four times the time, on a slow machine as on a fast
    one: a cost that grew with the square would take sixteen. All of the text is judged
    where no ``limit`` is given."""
    from crowsnest.live import shown_line

    line = unit * times
    assert shown_line(line, limit=limit)
    assert _times_longer(lambda text: shown_line(text, limit=limit), line) < 8


def _times_longer(run, text, tries=3):
    """How many times longer ``run`` takes for four of ``text`` than for one: the least
    of a few tries, since another process can only make one look slower. No answer kept
    from before is used."""
    import time

    from crowsnest import live

    kept = [f for f in vars(live).values() if hasattr(f, "cache_clear")]

    def took(given, rounds):
        began = time.process_time()
        for _ in range(rounds):
            for f in kept:
                f.cache_clear()
            run(given)
        return time.process_time() - began

    rounds = 1  # as many as a coarse clock can tell (Windows: 16 ms)
    while took(text, rounds) < 0.2:
        rounds *= 2
    pairs = [(took(text, rounds), took(text * 4, rounds)) for _ in range(tries)]
    once, four = map(min, zip(*pairs, strict=True))
    return four / once


def test_a_cost_that_grows_with_the_square_is_seen():
    def squares(text):
        return sum(1 for _ in text for _ in text)

    assert _times_longer(squares, "x" * 1000) > 8


def test_a_cost_behind_a_kept_answer_is_seen(monkeypatch):
    from crowsnest import live

    def squares(text):
        sum(1 for _ in text for _ in text)
        return ""

    monkeypatch.setattr(live, "_squeezed_table", squares)
    assert _times_longer(live.squeezed_note, "a word " * 400) > 8


HALVES = f"use {A} {B} for the upload"
FLAT_TABLE = f"| who | {LABEL[:-1]} | |---|---| | ana | {PASSWORD} |"


@pytest.mark.parametrize("line", [HALVES, f"- {HALVES}", FLAT_TABLE])
def test_a_squeezed_line_beside_others(line):
    """What one line hides when it is alone, it hides in a text of several."""
    text = f"Two things.\n{line}\n\nThat is all."
    for shown in (withhold_lines(text), publishable_lines(text, 3000)):
        assert "withheld" in shown and "Two things." in shown and "That is all." in shown
        assert not any(s in shown for s in (A, B, PASSWORD))


def test_what_a_live_row_says_of_a_call():
    from crowsnest.live import live_row

    row = {
        "label": "w",
        "status": "waiting",
        "waiting_for": f"The {LABEL} ``` {PASSWORD} ```",
        "activity": {"in_flight": [f"SendMessage: {HALVES}"]},
    }
    shown = live_row(row, text_limit=400)
    assert "withheld" in shown["waiting_for"] and "withheld" in shown["in_flight"][0]
    assert not any(s in str(shown) for s in (A, B, PASSWORD))


@pytest.mark.parametrize("lengths", [(20, 20), (14, 13, 13)])
def test_a_clip_in_the_last_part_of_a_wrapped_token_shows_no_part(lengths):
    """A call's argument is cut to 80 characters and a reply to 240 before any page."""
    from crowsnest.activity import describe_tool
    from crowsnest.live import live_row
    from crowsnest.tools import _clip

    parts, at = [], 0
    for n in lengths:
        parts.append(TOKEN[at : at + n])
        at += n
    for lead in range(80):
        text = ("word " * 60)[:lead].rstrip() + " use " + "\n".join(parts) + " now"
        call = describe_tool("Bash", {"command": text})
        said = _clip(("word " * 32) + text, 240)
        live = live_row({"activity": {"in_flight": [call]}}, text_limit=400)
        for shown in (publishable_line(call), publishable_line(said), str(live)):
            assert not any(p[:9] in shown for p in parts), (lead, shown)


def test_words_before_a_persons_own_ellipsis_stay():
    from crowsnest.egress import drop_cut_words

    assert drop_cut_words("merge 77af081 \u2026 then") == "merge 77af081 \u2026 then"
    assert drop_cut_words("in tests/test_a1.py the\u2026") == "in tests/test_a1.py \u2026"


ONE_DASH = f"| who | {LABEL[:-1]} |\n| - | - |\n| ana | {PASSWORD} |\n| bo | - |"
LED = f"open questions: | who | {LABEL[:-1]} |\n|---|---|\n| ana | {PASSWORD} |"
EMPTY = f"| who | {LABEL[:-1]} |\n|---|---|\n| bo | - |\n| - | - |\n| ana | {PASSWORD} |"


@pytest.mark.parametrize("text", [ONE_DASH, LED, EMPTY], ids=["one dash", "led", "empty"])
def test_a_table_however_it_is_drawn(text):
    assert PASSWORD not in withhold_lines(text) and "ana" not in withhold_lines(text)
    assert squeezed_note(" ".join(text.split()))


def test_a_heading_squeezed_onto_its_value():
    assert squeezed_note(f"Here: ## {LABEL[:-1]} {PASSWORD} then go")
    assert squeezed_note("## token budget 2026-12 is spent, see #12 and # 3") == ""


def test_the_cut_end_of_a_long_reply_is_not_shown_to_a_model():
    from crowsnest.questions import TURN_REPLY_KEPT

    for shown in (5, 20, 38):
        text = "word " * 2000
        cut = text[: TURN_REPLY_KEPT - shown - 1] + " " + TOKEN[:shown]
        assert len(cut) == TURN_REPLY_KEPT
        assert TOKEN[:5] not in halves.brief_of(cut)["reply"]


BESIDE = ["{}", "> {}", "- {}", "| {}", '"{}" +', "{} \\", "`{}`", "# {}"]


@pytest.mark.parametrize("wrap", BESIDE)
@pytest.mark.parametrize("parts", [2, 3])
def test_a_clip_shows_no_part_whatever_stands_between_the_parts(wrap, parts):
    rng, chars = random.Random(7), string.ascii_letters
    token = "gh" + "p_" + "".join(rng.choice(chars) for _ in range(36))
    token = token[:9] + "7" + token[10:]
    size = -(-len(token) // parts)
    cut = [token[i : i + size] for i in range(0, len(token), size)]
    text = "Use this one now:\n" + "\n".join(wrap.format(x) for x in cut)
    from crowsnest.report import _Sanitizer

    first = text.index(cut[1])
    for at in range(first + 1, len(text)):
        line = " ".join(text[:at].split()) + "\u2026"
        for shown in (_Sanitizer().text(line), publishable_line(line)):
            assert cut[0] not in shown, (at, shown)


@pytest.mark.parametrize(
    "text",
    [
        "Merge acme/app#851 th\u2026",
        "issue-1234 issue-1235 issue-1236 and\u2026",
        "Bump to v0.0.484 no\u2026",
        "it ends 2026-12-24T10:00 so\u2026",
        "read open_questions_and_answers la\u2026",
        "in tests/test_a1.py th\u2026",
        "see build a1b2c3d4e5 yesterday\u2026",
    ],
)
def test_only_the_cut_word_goes_from_ordinary_text(text):
    from crowsnest.egress import drop_cut_words

    assert drop_cut_words(text) == text.rpartition(" ")[0] + " \u2026"


def test_a_long_key_before_a_token_and_words_after_a_long_key():
    """What is read of a text ends at a word, and says that there is more."""
    from crowsnest.live import shown_line

    body = "\n".join(["Ab3" * 21] * 33)
    key = "-----BEGIN " + f"PRIVATE KEY-----\n{body}\n-----END " + "PRIVATE KEY-----"
    for lead in range(0, 400, 7):
        text = f"Here:\n{key}\n" + ("word " * 90)[:lead] + f"\nuse {TOKEN} for it"
        assert TOKEN[:12] not in shown_line(text, limit=240), lead
    assert shown_line(f"{key}\nshall we?", limit=240).endswith("shall we?")
    words = "one two three. " * 400
    assert shown_line(f"{key} {words}", limit=240).endswith("\u2026")


def test_a_web_token_longer_than_what_is_read():
    from crowsnest.live import shown_line

    token = web_token(random.Random(3), 30, 2600, 43)
    for limit in (80, 240):
        assert token[:20] not in shown_line("use " + token, limit=limit)


@pytest.mark.parametrize(
    "said",
    [
        f"## {LABEL[:-1]} `{PASSWORD}`",
        f"## **{LABEL[:-1]}** {PASSWORD}",
        f"## {LABEL[:-1]} - {PASSWORD}",
        f"## The new {LABEL[:-1]} ``` {PASSWORD} ```",
        f"# the token ab12cd ## {LABEL[:-1]} {PASSWORD}",
        f"## auth0-prod {LABEL[:-1]} {PASSWORD}",
        f"## issue-1234 the {LABEL[:-1]} {PASSWORD}",
        f"| a | b | |---|---| | 1 | 2 | | who | {LABEL[:-1]} | | - | - | | x | {PASSWORD} |",
        f"who | {LABEL[:-1]} - | - ana | {PASSWORD}",
    ],
)
def test_a_heading_or_a_table_on_one_line(said):
    assert PASSWORD not in publishable_line("Look: " + said)


@pytest.mark.parametrize("unit", ["a1b2c3d4e5f6\u2026 ", "a\u2026 ", "# token ab12cd "])
def test_many_cut_words_are_read_in_a_moment(unit):
    import time

    text = unit * (30_000 // len(unit))
    began = time.process_time()
    publishable_line(text)
    publishable_lines(text, 6000)
    assert time.process_time() - began < 12


def test_a_clip_soon_after_a_web_tokens_dot():
    from crowsnest.egress import drop_cut_words

    rng = random.Random(11)
    for _ in range(20):
        token = web_token(rng, 33, 60, 43)
        a, b, c = token[:30], token[30:60], token[60:]
        for n in range(1, len(c)):
            said = drop_cut_words(f"use {a} {b} {c[:n]}\u2026")
            assert a not in said, n


def test_a_key_in_three_strings():
    key = "sk-" + "ant-" + "a1B2c3D4" * 5
    size = -(-len(key) // 3)
    parts = [key[i : i + size] for i in range(0, len(key), size)]
    text = "Set it so:\n" + "\n".join(f'"{x}" +' for x in parts)
    for shown in (withhold_lines(text), publishable_lines(text, 500)):
        assert not any(x in shown for x in parts), shown


def test_the_beginning_of_a_long_branch_is_shown():
    from crowsnest.live import shown_line

    branch = "a-session-that-asks-its-owner-something-is-kept"
    assert shown_line(branch, limit=20).startswith("a-session-that")


#: What stands around each part of a cut secret, one entry for each kind of mark.
LISTED = {
    "bar": "{n} | {}",
    "arrow": "  {n}\u2192{}",
    "file": "src/a.py:{n}:{}",
    "context": "src/a.py-{n}-{}",
    "bracket": "[{n}] {}",
    "prompt": ">>> {}",
    "c comment": "/* {} */",
    "html comment": "<!-- {} -->",
    "shell string": "$'{}'",
    "title": "\x1b]0;a window\x07{}",
    "character set": "\x1b(B{}",
    "cursor": "\x1b[>4;2m{}\x1b[2 q",
    "shell prompt": "$ {}",
    "file without an ending": "Makefile:{n}:{}",
    "bar and comment": "{n} | /* {} */",
    "quoted arrow": "> {n}\u2192{}",
    "listed bar": "- {n} | {}",
    "changed arrow": "+{n}\u2192{}",
    "file and arrow": "src/a.py:{n}:{n}\u2192{}",
}


@pytest.mark.parametrize("mark", LISTED.values(), ids=LISTED)
@pytest.mark.parametrize("on_one_line", [False, True], ids=["lines", "one line"])
def test_a_part_of_a_secret_behind_a_mark(mark, on_one_line):
    parts = [mark.replace("{n}", str(12 + i)).format(x) for i, x in enumerate((A, B))]
    if on_one_line:
        shown = publishable_line("see " + " ".join(parts) + " there")
    else:
        shown = withhold_lines("\n".join(["see", *parts, "there"]))
    assert "withheld" in shown and A not in shown and B not in shown


@pytest.mark.parametrize(
    "text",
    [
        "\x1b]0;password:\x07" + A + B,
        "\x1b]0;password:\x07\n" + A + B,
        "\x1b]0;" + A + "\x07" + B,
        "\x1b]8;;http://x/" + A + "\x08" + B + "\x1b\\here",
        "\x1b]0;password: " + A + "\x01" + B + "\x07",
        "\x1b[ " + A + "\x1b[0m" + B,
        "\x1b[=" + A + B,
    ],
)
@pytest.mark.parametrize("shows", [withhold_lines, publishable_line, publishable])
def test_what_a_terminals_code_holds_is_judged_too(shows, text):
    if shows is not withhold_lines:
        text = text.replace("\n", " ")
    assert B not in shows(text)


@pytest.mark.parametrize("mark", ["{n} | > {}", ">>> {}", "{n} | {}"])
@pytest.mark.parametrize("width", [8, 12, 20])
def test_no_part_of_a_secret_of_many_lines_is_left_on_one(mark, width):
    from crowsnest.live import shown_line

    long = "sk-" + "ant-api03-" + (A[4:] + B) * 3
    parts = [long[i : i + width] for i in range(0, len(long), width)]
    lines = [mark.replace("{n}", str(12 + i)).format(x) for i, x in enumerate(parts)]
    for limit in (None, 200):
        shown = shown_line("\n".join(["see", *lines, "there"]), limit=limit)
        assert "withheld" in shown and not any(x in shown for x in parts if len(x) > 5)


@pytest.mark.parametrize("mark", ["{n} | > {}", ">>> {}", "{n} | {}", "{}"])
@pytest.mark.parametrize("width", [8, 12, 20])
def test_no_part_of_a_secret_of_many_lines_is_left_in_a_ledgers_entry(mark, width):
    from crowsnest.day import _items, _line

    long = "sk-" + "ant-api03-" + (A[4:] + B) * 3
    parts = [long[i : i + width] for i in range(0, len(long), width)]
    lines = [mark.replace("{n}", str(12 + i)).format(x) for i, x in enumerate(parts)]
    entry = "\n".join(
        ["- is this one used:", *(f"  {x}" for x in lines), "- squash\n  it?"]
    )
    shown = [_line(x) for x in _items(entry)]
    assert shown[-1] == "squash it?" and "withheld" in str(shown[:-1])
    assert not any(x in str(shown) for x in parts if len(x) > 5)


@pytest.mark.parametrize("run", ["x" + " " * 40_000 + "x", "x" + "*" * 40_000 + "/x"])
def test_a_long_run_of_one_mark_is_judged_in_a_moment(run):
    import time

    began = time.process_time()
    withhold_lines(run)
    squeezed_note(run)
    assert time.process_time() - began < 5


@pytest.mark.parametrize("mark", LISTED.values(), ids=LISTED)
def test_ordinary_text_behind_a_mark_is_shown(mark):
    said = ["def read(path, *, limit=None):", "return path.read_text()[:limit]"]
    lines = [mark.replace("{n}", str(12 + i)).format(x) for i, x in enumerate(said)]
    assert withhold_lines("\n".join(lines)) == "\n".join(lines)
    assert squeezed_note(" ".join(lines)) == ""
