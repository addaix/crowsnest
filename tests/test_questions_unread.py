"""Unread answers first, on their own page, with a count (#233).

An answer is *probably unread* when the person typed nothing more in that session after
it (openloops' ``followed_up_at``). It is a ranking, never a verdict. Synthetic
transcripts and synthetic rows only."""

from __future__ import annotations

from fixtures import assistant, demo_home, stamp, user
from test_questions import MADE, NOW, Home, asked, page, register, rows, transcript

from crowsnest import questions, tools
from crowsnest.report import render_report


def two_sessions(tmp_path):
    """One answer the person walked away from, one they typed after."""
    transcript(
        tmp_path,
        "away",
        user("Why is CI slow?", at=stamp(1, 1), session="away", uuid="a1"),
        assistant(
            "Because the cache was cold.", at=stamp(1, 2), session="away", uuid="r-away"
        ),
    )
    transcript(
        tmp_path,
        "here",
        user("Why is the build red?", at=stamp(1, 3), session="here", uuid="h1"),
        assistant("A flaky test.", at=stamp(1, 4), session="here"),
        user("Thanks, rerunning.", at=stamp(1, 5), session="here", uuid="h2"),
    )
    found = questions.scan([Home("main", tmp_path)], now=NOW, cache_dir=tmp_path / "c")
    return questions.question_rows(found, now=NOW)


def test_an_answer_with_nothing_typed_after_it_is_probably_unread(tmp_path):
    by_q = {r["question"]: r for r in two_sessions(tmp_path)}
    assert by_q["Why is CI slow?"]["probably_unread"] is True
    assert by_q["Why is CI slow?"]["followed_up_at"] == ""
    assert by_q["Why is the build red?"]["probably_unread"] is False
    assert by_q["Why is the build red?"]["followed_up_at"]
    assert by_q["Why is CI slow?"]["answer_uuid"] == "r-away"


def test_no_answer_and_an_unknown_follow_up_are_decided_without_guessing():
    assert not questions.probably_unread("unanswered", {"followed_up_at": ""})
    assert not questions.probably_unread("pending", {"followed_up_at": ""})
    # openloops without the field: unknown reads as unread, as every answer did before
    assert questions.probably_unread("answered", {})
    assert questions.probably_unread("answered", {"followed_up_at": None})


def test_the_register_opens_on_the_unread_and_folds_the_rest(tmp_path):
    html = register(page(two_sessions(tmp_path)))
    shown, fold = html.split('<details class="more more--read">', 1)
    assert "Why is CI slow?" in shown and "Why is the build red?" not in shown
    assert "probably read · 1" in fold and "Why is the build red?" in fold
    assert '<span class="figure">1</span>' in html


def test_seen_moves_an_unread_answer_to_the_fold_and_later_keeps_it_out(tmp_path):
    from crowsnest import attention

    found = two_sessions(tmp_path)
    away = next(r for r in found if r["question"] == "Why is CI slow?")
    store = {}
    attention.update(
        attention.item_id(away),
        lambda rec: attention.seen(rec, attention.fingerprint(away)),
        store=store,
    )
    html = register(page(found, store=store))
    assert "probably read · 2" in html and '<span class="figure">0</span>' in html


def test_rows_that_do_not_say_keep_the_older_register(tmp_path):
    (row,) = rows(tmp_path)
    plain = {k: v for k, v in row.items() if k != "probably_unread"}
    html = register(page([plain]))
    assert "probably read" not in html and "Unread until you say Seen" in html


def test_the_count_is_the_same_on_the_register_the_entry_page_and_the_cli(tmp_path):
    from crowsnest.relations_page import inbox_answers
    from crowsnest.report import question_marks

    found = two_sessions(tmp_path)
    marks = question_marks(found, store={}, made_at=MADE)
    merged = [{**r, **m} for r, m in zip(found, marks)]
    assert sum(m["probably_unread"] for m in marks) == 1
    assert inbox_answers(merged)["unread"] == 1
    assert '<a href="#questions"><b>1</b> <span>unread</span></a>' in page(found)


def test_the_questions_command_says_which_answers_are_probably_unread(tmp_path):
    from datetime import datetime, timedelta, timezone

    def ago(minutes):
        then = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        return then.isoformat().replace("+00:00", "Z")

    transcript(
        tmp_path,
        "away",
        user("Why is CI slow?", at=ago(30), session="away", uuid="a1"),
        assistant("Because the cache was cold.", at=ago(29), session="away"),
    )
    found = tools.questions(home=tmp_path, config=tmp_path / "none.toml")
    assert found["counts"]["probably_unread"] == 1
    assert [q["probably_unread"] for q in found["questions"]] == [True]


def test_the_register_alone_is_a_small_page_with_the_same_count(tmp_path):
    (one,) = rows(tmp_path, found=asked(tmp_path, more=False))
    many = [
        {
            **one,
            "prompt_uuid": f"p{i}",
            "asked_epoch": NOW - i,
            "probably_unread": i % 7 == 0,
            "prompt": f"Context {i}. Why is CI slow? " + "More words. " * 25,
            "answer": "Because the cache was cold. " * 55,
        }
        for i in range(500)
    ]
    alone = render_report(
        {"sessions": [], "counts": {}},
        made_at=MADE,
        tz="UTC",
        questions=many,
        only="questions",
        title="Your questions",
    )
    assert len(alone.encode()) < 300_000
    assert '<span class="figure">72</span>' in alone
    assert 'id="needs-you"' not in alone and "Who started whom" not in alone
    assert "<title>Your questions (72)</title>" in alone
    whole = render_report(
        {"sessions": [], "counts": {}}, made_at=MADE, tz="UTC", questions=many
    )
    assert '<a href="#questions"><b>72</b> <span>unread</span></a>' in whole


def test_publish_sends_the_register_to_its_own_destination(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    home = demo_home(tmp_path)
    out = tmp_path / "out"
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"[publish]\nto = '{out / 'index.html'}'\nquestions = true\n"
        f"[questions]\nto = '{out}/'\n"
    )
    result = tools.publish(config=cfg, home=home, page_path=tmp_path / "k.html", tz="UTC")
    sent = (out / "questions.html").read_text()
    assert result["questions"]["bytes"] == (out / "questions.html").stat().st_size
    assert "Your questions" in sent
    # without the table, nothing is sent
    cfg.write_text(f"[publish]\nto = '{out / 'i2.html'}'\nquestions = true\n")
    other = tools.publish(config=cfg, home=home, page_path=tmp_path / "k.html", tz="UTC")
    assert "questions" not in other


def test_a_questions_destination_may_not_be_the_reports_file(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="another page's destination"):
        tools._questions_destination("/o/index.html", "/o/index.html", "")


def test_the_questions_table_knows_its_keys(tmp_path):
    import pytest

    from crowsnest.config import question_keep_days, questions_settings

    cfg = tmp_path / "c.toml"
    cfg.write_text("[questions]\nkeep_days = 7\nto = 'box:/srv/q/'\n")
    assert questions_settings(path=cfg).to == "box:/srv/q/"
    assert question_keep_days(path=cfg) == 7
    cfg.write_text("[questions]\nbogus = true\n")
    with pytest.raises(ValueError, match="has no bogus"):
        questions_settings(path=cfg)


def test_the_interactive_page_marks_the_rows_its_script_must_not_count(tmp_path):
    from crowsnest.report import CONSOLE_SCRIPT, DECK_SCRIPT

    html = page(two_sessions(tmp_path), interactive=True)
    assert html.count(" data-by-reply") == 1
    assert 'hasAttribute("data-by-reply")' in CONSOLE_SCRIPT + DECK_SCRIPT
    assert " data-by-reply" not in page(two_sessions(tmp_path / "s"))


def test_a_follow_up_before_the_answer_came_does_not_make_it_read():
    assert questions._unread_after("", "2026-11-30T10:00:00Z")
    assert questions._unread_after("2026-11-30T09:00:00Z", "2026-11-30T10:00:00Z")
    assert not questions._unread_after("2026-11-30T11:00:00Z", "2026-11-30T10:00:00Z")
    assert not questions._unread_after("garbled", "2026-11-30T10:00:00Z")


def test_a_wrong_pair_is_not_counted_by_the_page_script_either(tmp_path):
    from test_questions import noted

    from crowsnest import attention

    (row,) = rows(tmp_path, found=asked(tmp_path, more=False))
    store = {}
    noted(store, row, f"wrong pair: {row['answer_hash']}")
    html = page([row], interactive=True, store=store)
    assert " data-by-reply" in html and '<span class="figure">0</span>' in html
    assert attention  # the record is the page's own


def test_a_questions_destination_alone_asks_for_the_register(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "live_sessions", lambda *a, **k: [])
    monkeypatch.setenv("CROWSNEST_DATA_DIR", str(tmp_path / "data"))
    home = demo_home(tmp_path)
    out = tmp_path / "o"
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        f"[publish]\nto = '{out / 'index.html'}'\n[questions]\nto = '{out}/'\n"
    )
    tools.publish(config=cfg, home=home, page_path=tmp_path / "k.html", tz="UTC")
    assert (out / "questions.html").exists()


def test_a_report_destination_that_is_a_directory_is_still_guarded(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="another page's destination"):
        tools._questions_destination("box:/srv/index.html", "box:/srv/", "")
    assert (
        tools._questions_destination("box:/srv/q/", "box:/srv/", "")
        == "box:/srv/q/questions.html"
    )


def test_the_kept_report_may_not_take_a_beside_pages_name(tmp_path):
    import pytest

    with pytest.raises(ValueError, match="kept beside the report"):
        tools.publish(to=str(tmp_path / "x.html"), page_path=tmp_path / "questions.html")


def test_unread_keeps_the_unread_answers_and_prints_only_their_short_forms(
    tmp_path, monkeypatch
):
    from crowsnest import __main__ as cli

    row = {
        "asked_at": "2026-11-30T10:00:00Z",
        "label": "away",
        "question": "Long context. Why is CI slow? More words.",
        "q_gist": "Why is CI slow?",
        "answer": "SECRET-REPLY the whole reply text",
        "a_gist": "The cache was cold.",
        "state": "answered",
        "probably_unread": True,
    }
    read = {**row, "question": "Read one?", "probably_unread": False}
    bare = {**row, "q_gist": "", "a_gist": "", "question": "No gist yet?"}

    def fake(*, unread=False, **_):
        rows = [row, read, bare]
        rows = [r for r in rows if r["probably_unread"]] if unread else rows
        return {"questions": rows, "counts": {"asked": 3, "probably_unread": 2}}

    monkeypatch.setattr(cli.tools, "questions", fake)
    out = cli.questions(unread=True)
    assert "Why is CI slow?" in out and "The cache was cold." in out
    assert "Read one?" not in out and "Long context" not in out
    assert "SECRET-REPLY" not in out
    assert "No gist yet?" in out and "(no short form of the answer yet)" in out
    assert "SECRET-REPLY" in cli.questions()  # the default view keeps the first words


def test_the_questions_command_keeps_u_for_unanswered():
    import contextlib
    import io

    from crowsnest.__main__ import main

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.suppress(SystemExit):
        main(["questions", "--help"])
    text = buf.getvalue()
    assert "--unanswered, -u" in text or "-u, --unanswered" in text
    assert "--unread" in text


def test_tools_questions_unread_keeps_only_probably_unread(tmp_path):
    from datetime import datetime, timedelta, timezone

    def ago(minutes):
        then = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        return then.isoformat().replace("+00:00", "Z")

    transcript(
        tmp_path,
        "away",
        user("Why is CI slow?", at=ago(30), session="away", uuid="a1"),
        assistant("Because the cache was cold.", at=ago(29), session="away"),
    )
    transcript(
        tmp_path,
        "here",
        user("Why is the build red?", at=ago(20), session="here", uuid="h1"),
        assistant("A flaky test.", at=ago(19), session="here"),
        user("Thanks, rerunning.", at=ago(18), session="here", uuid="h2"),
    )
    cfg = tmp_path / "none.toml"
    every = tools.questions(home=tmp_path, config=cfg)
    unread = tools.questions(home=tmp_path, config=cfg, unread=True)
    assert [q["question"] for q in unread["questions"]] == ["Why is CI slow?"]
    assert all(q["probably_unread"] for q in unread["questions"])
    assert unread["counts"] == every["counts"]


def test_questions_without_the_unread_flag_lists_every_question(tmp_path):
    """`unread` is a flag, not the count of unread answers: a count of 1 once turned it on."""
    from datetime import datetime, timedelta, timezone

    def ago(minutes):
        then = datetime.now(timezone.utc) - timedelta(minutes=minutes)
        return then.isoformat().replace("+00:00", "Z")

    transcript(
        tmp_path,
        "a",
        user("Why is CI slow?", at=ago(50), session="a", uuid="a1"),
        assistant("Cold cache.", at=ago(49), session="a"),
    )
    transcript(
        tmp_path,
        "b",
        user("Why is it red?", at=ago(40), session="b", uuid="b1"),
        assistant("A flaky test.", at=ago(39), session="b"),
        user("thanks", at=ago(38), session="b", uuid="b2"),
    )
    config = tmp_path / "none.toml"
    everything = tools.questions(home=tmp_path, config=config)
    assert len(everything["questions"]) == 2
    assert everything["counts"]["probably_unread"] == 1
    only = tools.questions(home=tmp_path, config=config, unread=True)
    assert [q["question"] for q in only["questions"]] == ["Why is CI slow?"]


def test_a_row_the_figure_leaves_out_is_marked_for_the_live_recount(tmp_path):
    """#255: `recount` skips what the rendered rule (`_is_unread`) never counted."""
    from crowsnest.report import CONSOLE_SCRIPT, DECK_SCRIPT

    unsure = [{**r, "unsure": True} for r in two_sessions(tmp_path)[:1]]
    live = page(unsure, interactive=True)
    assert live.count(" data-uncounted") == 1
    assert " data-uncounted" not in page(unsure)  # a static page has no script to read it
    assert 'hasAttribute("data-uncounted")' in CONSOLE_SCRIPT
    assert 'hasAttribute("data-uncounted")' in DECK_SCRIPT
    sure = page(two_sessions(tmp_path / "s"), interactive=True)
    assert " data-uncounted" not in sure
