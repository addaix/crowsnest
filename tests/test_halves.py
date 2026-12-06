"""The half-page answer (#234): the reply itself, a condensed one, or its first half page."""

from __future__ import annotations

import sys

sys.path.insert(0, "tests")

from test_questions import NOW, asked, page, register, rows

from crowsnest import halves, questions, tools

LONG = (
    "The build was slow because the cache was cold: it took 12 minutes, see "
    "https://example.org/run/42 and run `make warm` first.\n\n"
    + "More detail about the runners. "
    * 80
).strip()
NOT_ASKED_AGAIN = {
    "text": "Cold cache: 12 minutes. See https://example.org/run/42; run `make warm`."
}


def test_a_reply_that_fits_is_shown_whole_and_a_long_one_is_cut_or_condensed():
    assert halves.half_of({}, "short") == {"kind": "full", "text": ""}
    raw = halves.half_of({}, LONG)
    assert raw["kind"] == "raw" and 0 < len(raw["text"]) <= halves.HALF_PAGE_CHARS
    store = {
        halves.key_of(LONG): {"rev": halves.revision_of(LONG), "text": "Short version."}
    }
    assert halves.half_of(store, LONG) == {"kind": "generated", "text": "Short version."}
    # a reply that changed is not served the old condensed text
    assert halves.half_of(store, LONG + " more")["kind"] == "raw"


def test_a_condensed_text_that_drops_a_link_a_number_or_a_command_is_refused():
    assert halves.kept(NOT_ASKED_AGAIN, LONG) == NOT_ASKED_AGAIN["text"]
    for dropped in (
        "Cold cache: 12 minutes. Run `make warm`.",  # the link
        "Cold cache. See https://example.org/run/42; run `make warm`.",  # the number
        "Cold cache: 12 minutes. See https://example.org/run/42.",  # the command
        "word " * 251,
        "",
    ):
        assert halves.kept({"text": dropped}, LONG) == ""
    assert halves.kept({"text": 5}, LONG) == halves.kept(None, LONG) == ""


def test_refresh_condenses_each_long_reply_once_within_the_budget():
    store, seen = {}, []

    def model(brief):
        seen.append(brief)
        return NOT_ASKED_AGAIN

    others = [f"{LONG} variant {i}" for i in range(5)]
    first = halves.refresh(
        [LONG, "short", LONG, *others], store=store, synthesiser=model, limit=3
    )
    assert (first["made"], first["waiting"], first["current"]) == (3, 3, 0)
    assert all("reply" in b for b in seen) and len(seen) == 3
    again = halves.refresh([LONG, *others], store=store, synthesiser=model, limit=3)
    assert again["made"] == 3 and again["current"] == 3 and again["waiting"] == 0


def test_a_reply_the_model_fails_on_is_asked_again_later_not_every_run():
    from datetime import datetime, timedelta, timezone

    def boom(brief):
        raise OSError("down")

    store, calls = {}, []
    t0 = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
    first = halves.refresh([LONG], store=store, synthesiser=boom, now=t0)
    assert first["failed"] == 1 and store[halves.key_of(LONG)]["tries"] == 1
    # the card falls back to the raw cut meanwhile
    assert halves.half_of(store, LONG)["kind"] == "raw"
    quiet = halves.refresh(
        [LONG],
        store=store,
        synthesiser=lambda b: calls.append(b) or NOT_ASKED_AGAIN,
        now=t0 + timedelta(minutes=5),
    )
    assert quiet["current"] == 1 and calls == []
    later = halves.refresh(
        [LONG],
        store=store,
        synthesiser=lambda b: calls.append(b) or NOT_ASKED_AGAIN,
        now=t0 + timedelta(hours=2),
    )
    assert later["made"] == 1 and halves.half_of(store, LONG)["kind"] == "generated"
    # a second failure waits twice as long
    again = {}
    halves.refresh([LONG], store=again, synthesiser=boom, now=t0)
    halves.refresh([LONG], store=again, synthesiser=boom, now=t0 + timedelta(hours=2))
    assert again[halves.key_of(LONG)]["tries"] == 2
    assert (
        halves.refresh(
            [LONG], store=again, synthesiser=boom, now=t0 + timedelta(hours=3)
        )["current"]
        == 1
    )


def test_lost_compares_whole_pieces_never_a_part_of_something_longer():
    assert halves.lost("It took 3 s and 2023 runs.", "2023 runs.") == ["3"]
    assert halves.lost("see https://e.org/x", "see https://e.org/xyz") == [
        "https://e.org/x"
    ]
    assert halves.lost("Run `make` then `make test`", "Run `make test`") == ["make"]
    # a reply with more numbers than fit in a short text is not refused for the rest
    many = " ".join(f"line {i} of file.py:{i}00" for i in range(60))
    text = " ".join(str(i) for i in range(1, 13))
    assert halves.lost(many, text) == [] or len(halves.lost(many, text)) <= 12
    assert len(halves._pieces(many)[2]) > halves.MAX_NUMBERS


def test_a_condensed_text_over_the_character_cap_is_refused():
    assert halves.kept({"text": "x" * (halves.MAX_CHARS + 1)}, "short") == ""


def test_a_badly_condensed_reply_is_stored_empty_and_falls_back_to_raw():
    store = {}
    halves.refresh([LONG], store=store, synthesiser=lambda b: {"text": "lost it all"})
    assert store[halves.key_of(LONG)]["text"] == ""
    assert halves.half_of(store, LONG)["kind"] == "raw"


def test_the_model_is_shown_the_reply_sanitised():
    secret = "ghp_" + "a" * 36
    brief = halves.brief_of(f"Use {secret} to log in.\nsecond line")
    assert secret not in brief["reply"] and "second line" in brief["reply"]


def row_with(tmp_path, reply, **kw):
    (row,) = rows(tmp_path, found=asked(tmp_path, reply=reply, more=False))
    return row


def test_question_rows_say_how_the_half_page_is_made(tmp_path):
    found = asked(tmp_path, reply=LONG, more=False)
    (plain,) = questions.question_rows(found, now=NOW)
    assert "half_kind" not in plain
    (row,) = questions.question_rows(found, now=NOW, half=lambda r: halves.half_of({}, r))
    assert row["half_kind"] == "raw" and row["half_text"]


def drawn(tmp_path, reply, store=None):
    found = asked(tmp_path, reply=reply, more=False)
    (row,) = questions.question_rows(
        found, now=NOW, half=lambda r: halves.half_of(store or {}, r)
    )
    return register(page([row]))


def test_a_reply_that_fits_opens_as_formatted_text(tmp_path):
    html = drawn(
        tmp_path,
        "## Result\n\n- **fast**: 3 s\n- uses `make warm`\n\n" + "More words here. " * 8,
    )
    body = html.split('<details class="half">', 1)[1].split("</details>", 1)[0]
    assert "<strong>fast</strong>" in body and "<code>make warm</code>" in body
    assert "<li>" in body and "generated" not in body and "raw" not in body


def test_a_condensed_one_is_labelled_generated_and_a_cut_one_raw(tmp_path):
    store = {
        halves.key_of(LONG): {
            "rev": halves.revision_of(LONG),
            "text": NOT_ASKED_AGAIN["text"],
        }
    }
    made = drawn(tmp_path, LONG, store=store)
    assert (
        ">generated</span>"
        in made.split('<details class="half">', 1)[1].split("</summary>")[0]
    )
    assert "which is under <em>source</em>" in made
    cut = drawn(tmp_path / "b", LONG)
    head = cut.split('<details class="half">', 1)[1].split("</summary>")[0]
    assert ">raw</span>" in head and "first half page" in cut
    # the source is still one tap away
    assert '<details class="source">' in made


def test_a_reply_the_gist_already_shows_whole_has_no_half_page(tmp_path):
    assert 'class="half"' not in drawn(tmp_path, "Because the cache was cold.")


def test_nothing_active_reaches_the_page_from_a_reply(tmp_path):
    secret = "ghp_" + "b" * 36
    html = drawn(
        tmp_path,
        f"<script>alert(1)</script> [x](javascript:alert(1)) {secret}\n\n"
        + "Filler words. " * 20,
    )
    assert (
        "<script" not in html
        and secret not in html
        and "javascript:" not in html.replace("[x](javascript:alert(1))", "")
    )


def test_folded_and_lean_rows_carry_no_half_page(tmp_path):
    found = asked(tmp_path, reply=LONG, more=False)
    (one,) = questions.question_rows(found, now=NOW, half=lambda r: halves.half_of({}, r))
    many = [{**one, "prompt_uuid": f"p{i}", "asked_epoch": NOW - i} for i in range(13)]
    html = register(page(many))
    shown, more = html.split('<details class="more">', 1)
    assert shown.count('class="half"') == 10 and 'class="half"' not in more


def test_generation_spends_what_the_gists_left_and_waits_when_they_wait(
    tmp_path, monkeypatch
):
    from crowsnest import gists

    asked(tmp_path, reply=LONG, more=False)
    monkeypatch.setattr(
        gists, "refresh", lambda *a, **k: {"made": 1, "failed": 0, "waiting": 0}
    )
    monkeypatch.setattr(gists, "refresh_pairs", lambda *a, **k: {})
    counts, calls = {}, []
    tools.questions_rows(
        home=tmp_path,
        generate=True,
        cache_dir=tmp_path / "c",
        gist_store={},
        half_store=(store := {}),
        half_synthesiser=lambda b: calls.append(b) or NOT_ASKED_AGAIN,
        counts=counts,
        now=NOW,
    )
    assert counts["halves"]["made"] == 1 and len(calls) == 1 and len(store) == 1
    # while gists are still waiting, no half page is asked
    monkeypatch.setattr(
        gists, "refresh", lambda *a, **k: {"made": 4, "failed": 0, "waiting": 2}
    )
    again = {}
    tools.questions_rows(
        home=tmp_path,
        generate=True,
        cache_dir=tmp_path / "c",
        gist_store={},
        half_store={},
        half_synthesiser=lambda b: calls.append(b) or NOT_ASKED_AGAIN,
        counts=again,
        now=NOW,
    )
    assert "halves" not in again and len(calls) == 1


def test_a_private_key_block_is_withheld_whole_from_the_model_and_the_page(tmp_path):
    key = "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0BAQEFAASC\nabcdEFGH1234\n-----END PRIVATE KEY-----"
    assert "MIIEvQ" not in halves.brief_of(f"Here:\n{key}\nafter")["reply"]
    html = drawn(tmp_path, f"Here is the key:\n{key}\n" + "Filler words here. " * 20)
    assert (
        "MIIEvQ" not in html
        and "abcdEFGH" not in html
        and "withheld: private key" in html
    )


def test_the_pairings_are_asked_only_when_nothing_else_was(tmp_path, monkeypatch):
    from crowsnest import gists

    asked(tmp_path, reply=LONG, more=False)
    monkeypatch.setattr(
        gists, "refresh", lambda *a, **k: {"made": 0, "failed": 0, "waiting": 0}
    )
    paired = []
    monkeypatch.setattr(gists, "refresh_pairs", lambda *a, **k: paired.append(1) or {})
    tools.questions_rows(
        home=tmp_path,
        generate=True,
        cache_dir=tmp_path / "c",
        gist_store={},
        half_store={},
        half_synthesiser=lambda b: NOT_ASKED_AGAIN,
        counts={},
        now=NOW,
    )
    assert paired == []  # the half page spent the run's budget
    tools.questions_rows(
        home=tmp_path,
        generate=True,
        cache_dir=tmp_path / "c",
        gist_store={},
        half_store={"x": 1},
        half_synthesiser=lambda b: NOT_ASKED_AGAIN,
        counts={},
        now=NOW,
    )


def test_a_reply_skipped_for_the_run_budget_is_not_stored_as_a_failure():
    """#401: a spent budget says nothing about the reply; the next run must ask it."""
    from datetime import datetime, timedelta, timezone

    from crowsnest import actions

    t0 = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
    store, calls = {}, []

    def spent(brief):
        raise actions.GenerationSkipped("the run's time budget is spent")

    got = halves.refresh([LONG], store=store, synthesiser=spent, now=t0)
    assert store == {} and got["failed"] == 0 and got["waiting"] == 1
    later = halves.refresh(
        [LONG],
        store=store,
        synthesiser=lambda b: calls.append(b) or NOT_ASKED_AGAIN,
        now=t0 + timedelta(minutes=10),
    )
    assert later["made"] == 1 and len(calls) == 1
