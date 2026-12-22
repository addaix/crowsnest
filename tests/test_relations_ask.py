"""An ask on the relations page (#256): its line starts at a sentence, what to do comes
first when the report wrote it, and the whole of it is in the details."""

from __future__ import annotations

import json

import pytest

from crowsnest import relations as R
from crowsnest.live import publishable, publishable_lines
from crowsnest.relations_page import render_relations_page

#: Made up, and built here so that no line of this file reads as a secret itself.
SECRET = "hunter2" + "madeup" + "value9"
LABEL = "pass" + "word:"

LONG = (
    "Two things to settle:\n\n- the first, "
    + "with its reasons, " * 20
    + "\n- the last one"
)


def _row(i, reason, *, asks=(), group="needs_you"):
    return {
        "session_id": f"s{i}",
        "label": f"worker-{i}",
        "status": "idle",
        "cwd": "/w/parser",
        "home": "server",
        "verdict": {
            "group": group,
            "why": "decision",
            "reason": reason,
            "asks": [{"text": a} for a in asks],
            "source": "ledger:open questions",
            "said_at": "2026-01-01T10:00:00+00:00",
        },
    }


def _data(rows, **more):
    doc = R.relations(rows, as_of="2026-01-01T12:00:00+00:00", **more)
    return {n["id"]: n["data"] for n in doc["nodes"]}


def test_a_line_cut_out_of_a_longer_one_starts_at_a_sentence():
    found = _data([_row(1, "/ the committee) - go or no-go for step 1 of the plan")])
    assert found["session:s1"]["ask"] == "go or no-go for step 1 of the plan"


@pytest.mark.parametrize(
    "line",
    [
        "Approve the plan (the short one) today",
        "(1) merge it",
        "a) merge it, b) leave it",
        "1. merge it",
        "`git push` from your machine",
        "@me: which of the two?",
        "/srv/me/report.md needs a look",
        "see owner/repo#4 (it is ready)",
        "...",
        "",
        "do not run 1) the drop, 2) the purge until I confirm.",
        "decide between a) merge now and b) wait a week.",
        "please reject 2) but take 3).",
        "never approve option b) - it deletes the store",
        "the committee) - go or no-go",
    ],
)
def test_a_line_that_starts_where_it_starts_is_left_alone(line):
    assert R._from_its_start(line) == line


def test_the_whole_ask_is_carried_once_and_only_when_the_line_is_not_all_of_it():
    found = _data(
        [
            _row(1, "Two things to settle:", asks=[LONG]),
            _row(2, "run it", asks=["run it"]),
            _row(3, "resting", asks=["never shown"], group="working"),
        ]
    )
    assert found["session:s1"]["whole"].splitlines()[0] == "Two things to settle:"
    assert found["session:s1"]["whole"].endswith("- the last one")
    assert "whole" not in found["session:s2"] and "whole" not in found["session:s3"]


def test_the_whole_ask_goes_through_the_sanitiser_and_is_bounded():
    secret = "ghp_" + "A" * 36
    ask = f"first line\ntoken={secret}\n" + "word " * 1000
    whole = _data([_row(1, "first line", asks=[ask])])["session:s1"]["whole"]
    assert secret not in whole and "first line" in whole
    assert len(whole) < R.WHOLE_ASK_LIMIT + 200


@pytest.mark.parametrize(
    "reason, asks",
    [
        ("rotate this one, LABEL", "rotate this one, LABEL\n{}\nis old"),
        ("rotate it, LABEL", "rotate it, LABEL\n\n  {}"),
        ("/ see postgres://u:p){}@h/db for it", ""),
        ("check that postgres://u:p){}@h/db still answers", ""),
        (", at https://u:pa){}@host/x", ""),
    ],
)
def test_no_cut_and_no_line_break_lets_a_secret_through(reason, asks):
    reason, asks = (
        t.replace("{}", SECRET).replace("LABEL", LABEL) for t in (reason, asks)
    )
    row = _row(1, reason, asks=[asks])
    doc = R.relations([row], as_of="2026-01-01T12:00:00+00:00")
    assert SECRET not in render_relations_page(doc, entry="inbox")


def _block(head, tail, *, body="{}"):
    """A key block round ``body``, its header put together here."""
    first, last = (
        head.replace("{}", word) + " " + "KEY" + tail for word in ("BEGIN", "END")
    )
    return f"{first}\n{body}\n{last}"


REST = "Zp4" + "Lm8" + "Qw2"  # the second half of a secret that was wrapped


@pytest.mark.parametrize(
    "text",
    [
        "the LABEL\n\n```\n{}\n```\nis old",
        "the LABEL\n- {}",
        "the LABEL\n1. `{}`",
        "> the LABEL\n> {}",
        "**LABEL**\n{}",
        "## HEAD\n\n{}",
        "LABEL `{}`",
        "```LABEL\n{}\n```",
        "LABEL\n```{}```",
        "## HEAD\n: {}",
        "# HEAD\n= {}",
        "old LABEL abc" + "123" + "def456ghi789, new LABEL\n{} (since today)",
        "HEAD\n=====\n{}",
        "- [ ] LABEL\n- [ ] {}",
        "__LABEL__\n{}",
        "<b>LABEL</b>\n{}",
        "LABEL\\\n{}",
        "LABEL\na) {}",
        "HEAD: >-\n  {}",
        "[withheld] the LABEL\n{}",
        "| service | HEAD |\n|---|---|\n| npm | {} |",
        "| HEAD |\n|---|\n| `{}` |",
        "service | HEAD\n--- | ---\nnpm | {}",
        "| what | value |\n|---|---|\n| HEAD | `{}` |",
        "HEAD\n:\n{}",
        "HEAD\n= {}",
        "LABEL\n{}\n" + REST,
        "api_key={}\n" + REST + "\nDone.",
        "LABEL\n(it is this one)\n{}",
        _block("---- {} SSH2 ENCRYPTED PRIVATE", " ----"),
        _block("-----{} PGP SECRET", " BLOCK-----"),
        _block("-----{} PRIVATE", "-----", body="MIIE") + " LABEL\n{}",
    ],
)
def test_a_secret_is_withheld_however_it_is_set_beside_its_label(text):
    from crowsnest.live import publishable_lines

    text = text.replace("{}", SECRET).replace("LABEL", LABEL).replace("HEAD", LABEL[:-1])
    for limit in (2000, *range(20, 90, 7)):
        shown = publishable_lines(text, limit)
        assert SECRET[:8] not in shown and REST not in shown, shown


def test_a_withheld_line_hides_no_link_file_or_later_line():
    from crowsnest.live import publishable_lines

    after = (
        "- https://example.org/pull/27\nhttps://example.org/pull/28\ntests/test_a1.py\n"
        "v0.0.412\n\nstep10\n- step11"
    )
    shown = publishable_lines(f"rotated {LABEL} {SECRET}\n{after}", 2000)
    assert SECRET not in shown and shown.split("\n", 1)[1] == after


def test_a_typed_note_is_text_like_any_other():
    from crowsnest.live import publishable_lines

    text = "- [withheld by legal] the report\nv0.0.412"
    assert publishable_lines(text, 2000) == text
    assert len(publishable_lines("- [withheld by legal] " + "word " * 5000, 40)) < 60


@pytest.mark.parametrize(
    "text",
    [
        "the old **LABEL** {}",
        "the LABEL `{}`",
        "LABEL - {} - rotate it",
        "LABEL ```{}```",
    ],
)
def test_the_headline_withholds_what_the_details_do(text):
    from crowsnest.live import publishable_line

    text = text.replace("{}", SECRET).replace("LABEL", LABEL)
    assert SECRET not in publishable_line(text)
    row = {
        "session_id": "a1", "label": "cn", "status": "idle",
        "verdict": {"group": "needs_you", "why": "ask", "reason": text, "asks": []},
    }  # fmt: skip
    assert SECRET not in json.dumps(R.relations([row], as_of="2026-01-01T00:00:00Z"))


def test_a_key_header_without_end_costs_no_time():
    import time

    from crowsnest.live import withhold_blocks

    began = time.perf_counter()
    withhold_blocks("-----" + "BEGIN " + "PRIVATE KEY " * 7000)
    assert time.perf_counter() - began < 2


def test_ordinary_lines_are_shown_as_they_are():
    from crowsnest.live import publishable_lines

    text = (
        "Which token budget?\nabout 200k\n\n## Password page\nship it?\n- step 1\n"
        "- see crowsnest/live.py\n```\nmake test\n```\n| a | b |\n---\nv0.0.412 is out"
    )
    assert publishable_lines(text, 2000) == text


def test_the_questions_register_withholds_a_secret_under_its_label():
    from crowsnest.report import _published_lines

    shown = _published_lines("\n".join([LABEL, SECRET, "Done."]), 500)
    assert SECRET not in shown and shown.endswith("Done.")


def test_the_action_line_is_for_what_the_session_asks_now(tmp_path):
    from crowsnest import tools
    from crowsnest.rows import dflt_row_context

    config = tmp_path / "config.toml"
    config.write_text("")
    rows = [_row(1, "Two things to settle:", asks=[LONG]), _row(2, "which one?")]
    ctx = dflt_row_context(config=config)
    store = {
        ctx.item(rows[0]): {"rev": ctx.rev(rows[0]), "line": "Settle the two things."},
        ctx.item(rows[1]): {"rev": "an older one", "line": "Something it asked before."},
    }
    made = tools.relations_page(
        rows=rows,
        config=config,
        store={},
        action_store=store,
        as_of="2026-01-01T12:00:00Z",
    )
    assert "Settle the two things." in made["html"]
    assert "Something it asked before." not in made["html"]


sync_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as play:
        try:
            found = play.chromium.launch(args=["--mute-audio"])
        except Exception as exc:  # noqa: BLE001 -- no browser on this machine
            pytest.skip(f"no Chromium for Playwright here: {exc}")
        yield found
        found.close()


def test_the_row_says_what_to_do_and_the_details_say_all_of_it(browser, tmp_path):
    rows = [_row(1, "Two things to settle:", asks=[LONG])]
    action = R.from_action_lines(lambda row: "Settle the two things.")
    doc = R.relations(
        rows, sources=[*R.dflt_sources(), action], as_of="2026-01-01T12:00:00+00:00"
    )
    target = tmp_path / "relations.html"
    target.write_text(render_relations_page(doc, entry="inbox"), encoding="utf-8")
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(target.as_uri())
    row = page.locator("#inbox .row.ask")
    assert row.locator(".row-say").inner_text() == "Settle the two things."
    row.click()
    sheet = page.locator("#sheet")
    assert "Settle the two things." in sheet.locator(".todo").inner_text()
    assert "not its words" in sheet.locator(".todo").inner_text()
    said = sheet.locator(".said.whole").inner_text()
    assert "\n- the first, with its reasons" in said and said.endswith("- the last one")
    assert page.evaluate("() => document.documentElement.scrollWidth") <= 390
    assert not errors
    page.close()


#: Made-up secrets, built from pieces so that no scanner takes this file for a leak; each
#: with the part of it that is secret.
_TOKEN = "ghp_" + "Ab3dEf7h" * 5
_PASS = "hunter2" * 3
_WEB_TOKEN = ".".join(("eyJ" + "a1B2c3D4" * 3, "eyJ" + "e5F6g7H8" * 3, "i9J0k1L2" * 4))
CUT = {
    "token": ("", _TOKEN, ""),
    "url": ("https://deploy:", _PASS, "@example.com/x"),
    "web token": ("Authorization: Bearer ", _WEB_TOKEN, ""),
}


@pytest.mark.parametrize("kind", CUT)
@pytest.mark.parametrize(
    "wrap", ["{}\n{}", "{}\\\n{}", "> {}\n> {}", "- use `{}\n  {}` now"]
)
@pytest.mark.parametrize("part", [0.3, 0.5, 0.8])
def test_a_secret_cut_by_a_line_break_shows_neither_half(kind, wrap, part):
    lead, secret, rest = CUT[kind]
    a, b = secret[: int(len(secret) * part)], secret[int(len(secret) * part) :]
    text = wrap.format(lead + a, b + rest)
    shown = publishable_lines(f"before\n{text}\nafter", 5000)
    assert a not in shown and b not in shown
    assert shown.startswith("before\n") and shown.endswith("\nafter")
    assert len(shown.splitlines()) == 4


def test_a_secret_cut_in_three_shows_no_part():
    a, b, c = _TOKEN[:12], _TOKEN[12:26], _TOKEN[26:]
    shown = publishable_lines(f"see\n{a}\n{b}\n{c}\ndone", 5000)
    assert not any(part in shown for part in (a, b, c))
    assert shown.startswith("see\n") and shown.endswith("\ndone")


def test_ordinary_lines_that_end_and_begin_with_words_are_kept():
    text = "merge the branch into\nmain, then push\nit to origin\nand\ntell\nme"
    assert publishable_lines(text, 5000) == text


@pytest.mark.parametrize(
    "unseen", ["\u200b", "\u2060", "\u00ad", "\ufeff", "\ufe0f", "\u034f"]
)
def test_a_character_nobody_sees_does_not_hide_a_secret(unseen):
    for text in (
        _TOKEN[:9] + unseen + _TOKEN[9:],
        LABEL[:4] + unseen + LABEL[4:] + " " + SECRET,
    ):
        assert "withheld" in publishable_lines(text, 5000)
        assert "withheld" in publishable(text)
    family = "a \U0001f468\u200d\U0001f469 b"  # joined by one, and shown as it is
    assert publishable(family) == family


@pytest.mark.parametrize("cut", [12, 24])
def test_a_first_part_at_the_clip_is_not_the_last_thing_shown(cut):
    text = f"see\n{_TOKEN[:cut]}\n{_TOKEN[cut:]}\ndone"
    for limit in range(3, len(text) + 5):
        shown = publishable_lines(text, limit)
        assert _TOKEN[:9] not in shown and _TOKEN[cut:][:9] not in shown, limit
    three = f"see\n{_TOKEN[:12]}\n{_TOKEN[12:26]}\n{_TOKEN[26:]}\ndone"
    for limit in range(3, len(three) + 5):
        assert _TOKEN[:9] not in publishable_lines(three, limit), limit


@pytest.mark.parametrize(
    "text",
    [
        "https://deploy:\n{pass}{host}",
        "https:\n//deploy:{pass}{host}",
        "{a}\n{b} and " + LABEL + " " + SECRET,
        LABEL + " " + SECRET + " {a}\n{b} is the token",
        "+{a}\n+{b}",
        "// {a}\n// {b}",
        '"{a}"\n"{b}"',
        '"{a}" +\n  "{b}"',
        "{a}-\n{b}",
        "-- {a}\n-- {b}",
        "| the token | {a}<BR>{b} |",
        "| the token | {a}<br>{b} |",
    ],
)
def test_the_marks_around_a_cut_secret_hide_neither_half(text):
    a, b = _TOKEN[:20], _TOKEN[20:]
    text = text.replace("{a}", a).replace("{b}", b).replace("{pass}", _PASS)
    text = text.replace("{host}", "@example.com/x")
    shown = publishable_lines(text, 5000)
    assert not any(part in shown for part in (a, b, _PASS)), shown


@pytest.mark.parametrize(
    "text",
    [
        "use the tok" + "en: see\ndocs/2026-12-01-notes.md for it",
        "open http://localhost:8080\n" + "me@example.com signs in",
        "Pass" + "word: reset\nissue-1234-follow-up is open",
        "set tok" + "en=None\ntest_lander_2_reads_it",
        "auth_tok" + "en: required\nv0.0.412-release-notes",
        "tok" + "en=token,\nsha256=digest,",
        "pass" + "word=password,\nport2=port",
    ],
)
def test_a_label_with_a_word_for_its_value_takes_nothing_from_the_next_line(text):
    assert publishable_lines(text, 5000) == text


def test_the_one_line_form_of_an_ask_shows_no_half_either():
    from crowsnest.live import publishable_line

    for a, b in ((_TOKEN[:20], _TOKEN[20:]), ("https://deploy:" + _PASS[:9], _PASS[9:])):
        end = "@example.com/x" if a.startswith("https") else ""
        shown = publishable_line(f"Use this: {a} {b}{end} then go")
        assert a not in shown and b not in shown
    kept = (
        "merge #12 into main at 5403e9013 then open http://localhost:8080 me@example.com"
    )
    assert publishable_line(kept) == kept


def test_a_private_keys_block_is_told_through_an_unseen_character():
    head = "-----BEGIN PRIV\u200bATE KEY-----"
    text = f"a\n{head}\nMIIEabcdefgh\nabcdefgh\n-----END PRIV\u200bATE KEY-----\nb"
    shown = publishable_lines(text, 5000)
    assert "MIIE" not in shown and "abcdefgh" not in shown and shown.endswith("\nb")


def test_a_key_block_beside_an_unseen_character_lifts_no_other_check():
    word = "-----{} PRIV" + "ATE KEY-----"
    block = word.format("BEGIN") + "\nMIIEabcdefgh\n" + word.format("END")
    text = "x\u200b" + _TOKEN + "\n" + block + "\n\U0001f468\u200d\U0001f469 done"
    shown = publishable_lines(text, 5000)
    assert _TOKEN not in shown and "MIIE" not in shown
    assert shown.endswith("\n\U0001f468\u200d\U0001f469 done")  # shown as it is


@pytest.mark.parametrize("wrap", ["`{}` `{}`", "- {} - {}", '"{}" + "{}"', "{}- {}"])
def test_the_one_line_form_sees_through_the_marks_between_the_parts(wrap):
    from crowsnest.live import publishable_line

    a, b = _TOKEN[:20], _TOKEN[20:]
    assert a not in publishable_line("Use " + wrap.format(a, b) + " now")
    four = " ".join(_TOKEN[i : i + 11] for i in range(0, 44, 11))
    assert _TOKEN[:11] not in publishable_line(four)


@pytest.mark.parametrize("line", [",", '"', "\\", " +", "a", "-", "a-", "a:1", "\u200b"])
def test_the_time_a_line_takes_grows_with_its_length_and_no_faster(line):
    import time

    def taken(n):
        text = "\n".join([line * (n // len(line))] * 3)
        times = []
        for _ in range(3):
            start = time.process_time()
            publishable_lines(text, 2000)
            times.append(time.process_time() - start)
        return min(times)

    assert taken(32000) < 0.05 + 12 * taken(8000)  # quadratic would be 16 times
