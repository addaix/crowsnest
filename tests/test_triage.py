"""Triage: the four groups, and the discipline of not guessing.

The assertions that matter most are the ones about `unclassified`. A wrong
`safe_to_close` is the expensive error -- somebody closes a terminal on unfinished work
and nothing ever tells them -- so silence must never become a verdict.
"""

from __future__ import annotations

import pytest

from crowsnest.ledger import read_ledger
from crowsnest.triage import (
    GROUPS,
    REASON_LIMIT,
    Verdict,
    classify,
    classify_row,
    from_registry,
)


def _ledger(free: str = "", **fields) -> dict:
    return {"free": free, "fields": {"open_questions": "", "state": "", **fields}}


def _row(label: str = "s", status: str = "idle", **extra) -> dict:
    return {"label": label, "status": status, **extra}


# --------------------------------------------------------------------------------------
# Silence is not a verdict


def test_a_session_that_says_nothing_is_unclassified_not_safe_to_close():
    """The whole discipline of this module, in one assertion."""
    found = classify_row(_row(), ledger=_ledger())
    assert found["group"] == "unclassified"
    assert found["reason"]  # and it says *why* it could not classify


def test_an_idle_session_with_no_ledger_at_all_is_unclassified():
    assert classify_row(_row(status="idle"), ledger={})["group"] == "unclassified"


def test_a_ledger_full_of_prose_that_says_nothing_conclusive_is_unclassified():
    page = _ledger("Spent the afternoon on the parser. It is going fine.")
    assert classify_row(_row(), ledger=page)["group"] == "unclassified"


@pytest.mark.parametrize(
    "text",
    [
        "Nothing needs recomputing",  # not about a person
        "nothing is faster than this",
        "all green on CI",  # a test suite, not the work
    ],
)
def test_things_that_sound_like_an_all_clear_and_are_not(text):
    assert classify_row(_row(), ledger=_ledger(text))["group"] != "safe_to_close"


# --------------------------------------------------------------------------------------
# The live signal outranks the written one


def test_a_waiting_session_needs_you_whatever_its_ledger_says():
    row = _row(status="waiting", waiting_for="input needed")
    found = classify_row(row, ledger=_ledger("Nothing outstanding."))
    assert found["group"] == "needs_you"
    assert found["source"] == "registry"


def test_the_question_a_waiting_session_asked_is_the_reason_verbatim():
    row = _row(
        status="waiting",
        waiting_for="input needed",
        activity={"pending_question": "Squash or rebase for the release?"},
    )
    found = classify_row(row, ledger=_ledger())
    assert found["reason"] == "Squash or rebase for the release?"
    assert found["why"] == "decision"


def test_a_busy_session_is_working():
    row = _row(status="busy", activity={"in_flight": ["Bash: run the suite"]})
    found = classify_row(row, ledger=_ledger("Nothing outstanding."))
    assert found["group"] == "working" and "run the suite" in found["reason"]


def test_an_idle_session_is_left_to_its_ledger():
    assert from_registry(_row(status="idle"), {}) is None


# --------------------------------------------------------------------------------------
# What a ledger says, in the shapes sessions actually write


@pytest.mark.parametrize(
    "free",
    [
        "## For Thor\n\nattach the GIF to #604",
        "## Open, for Thor\n\nattach the GIF to #604",
        "**Open for Thor:** attach the GIF to #604",
        "Outstanding for Thor: attach the GIF to #604",
        "FOR THOR: attach the GIF to #604",
        "### Open questions for Thor\n\nattach the GIF to #604",
        "## For you\n\nattach the GIF to #604",
    ],
)
def test_the_for_a_person_family_as_sessions_actually_write_it(free):
    found = classify_row(_row(), ledger=_ledger(free))
    assert found["group"] == "needs_you", free
    assert "attach the GIF" in found["reason"]


def test_the_headings_own_punctuation_is_not_part_of_the_reason():
    found = classify_row(_row(), ledger=_ledger("**Open for Thor:** attach the GIF"))
    assert found["reason"] == "attach the GIF"


def test_a_word_that_merely_starts_with_the_name_is_not_a_section():
    page = _ledger("Ran it again for thorough coverage; all fine.")
    assert classify_row(_row(), ledger=page)["group"] != "needs_you"


def test_the_structured_field_is_read_first_because_filling_it_in_was_deliberate():
    page = _ledger("some notes", open_questions="- squash or rebase?")
    found = classify_row(_row(), ledger=page)
    assert found["group"] == "needs_you"
    assert found["source"] == "ledger:open questions"


def test_a_section_ends_at_the_next_heading():
    page = _ledger("## For Thor\n\nattach the GIF\n\n## Notes to self\n\nirrelevant")
    assert "irrelevant" not in classify_row(_row(), ledger=page)["reason"]


@pytest.mark.parametrize(
    "free",
    [
        "Nothing outstanding.",
        "nothing else is open",
        "No open questions.",
        "All landed.",
        "Closed out.",
        "no outstanding blockers",
        "Nothing needs you.",
        "The work is complete.",
    ],
)
def test_the_ways_a_session_says_it_is_finished(free):
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "safe_to_close", free


def test_needing_a_person_beats_being_otherwise_finished():
    """A ledger that says both is not finished."""
    page = _ledger("All landed.\n\n## For Thor\n\nattach the GIF to #604")
    assert classify_row(_row(), ledger=page)["group"] == "needs_you"


# --------------------------------------------------------------------------------------
# Which kind of needing


@pytest.mark.parametrize(
    "text, why",
    [
        ("squash or rebase for the release?", "decision"),
        ("which base branch should this target", "decision"),
        ("attach the GIF to #604", "action"),
        ("rotate the staging credentials", "action"),
        ("have a look when you get a chance", "question"),
    ],
)
def test_what_kind_of_needing_it_is(text, why):
    page = _ledger(f"## For Thor\n\n{text}")
    assert classify_row(_row(), ledger=page)["why"] == why


def test_whichever_was_asked_for_first_wins():
    """An errand with a question three paragraphs later is still an errand."""
    page = _ledger("## For Thor\n\nattach the GIF to #604.\n\nSeparately, which branch?")
    assert classify_row(_row(), ledger=page)["why"] == "action"


# --------------------------------------------------------------------------------------
# Asks: what a needs_you verdict asks of a person, whole (#67)


def _texts(verdict):
    return [ask["text"] for ask in verdict["asks"]]


def test_the_reason_is_clipped_and_the_ask_is_not():
    ask = "which base branch? " + "Some context on why. " * 12 + "The PR is o/r#46."
    found = classify_row(_row(), ledger=_ledger(f"## For Thor\n\n{ask}"))
    assert len(found["reason"]) <= REASON_LIMIT and "o/r#46" not in found["reason"]
    assert _texts(found) == [ask]


@pytest.mark.parametrize(
    "below",
    [
        "\n\nparser tidied",
        "\n- Committed 7d30838.",
        "\n| parser | done |",
        "\n---",
        "\n## N",
    ],
)
def test_a_statements_ask_runs_to_the_end_of_its_block_and_no_further(below):
    said = "Blocked on Thor. Please approve https://github.com/o/r/pull/45 first."
    found = classify_row(_row(), ledger=_ledger(said + below))
    assert found["reason"] == "Blocked on Thor."
    assert _texts(found) == [said]


def test_the_line_above_a_statement_is_not_its_ask():
    found = classify_row(_row(), ledger=_ledger("Checked 10:02.\nBlocked on Thor. Go."))
    assert _texts(found) == ["Blocked on Thor. Go."]


def test_every_for_person_section_is_an_ask_and_the_log_between_them_is_not():
    text = (
        "## For Thor\n\nwhich base branch?\n\n### 2026-09-16 notes\n\nCommitted 7d3.\n\n"
        "still blocked on Thor.\n\n## For Thor\n\nattach the GIF"
    )
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == [
        "which base branch?",
        "attach the GIF",
    ]


def test_a_list_under_a_for_person_heading_is_part_of_its_ask():
    text = "## For Thor\n\nTwo things:\n\n- attach the GIF\n- rotate the key\n\n### Log\n\nDone."
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == [
        "Two things:\n\n- attach the GIF\n- rotate the key"
    ]


@pytest.mark.parametrize(
    "text",
    [
        "**Open for Thor (2 items):**\n1. attach the GIF\n2. rotate the key",
        "## For Thor\n\n**1. attach the GIF**\n\n**2. rotate the key**",
    ],
)
def test_a_request_section_runs_across_its_blocks(text):
    # The shapes real ledgers write. Ending the ask at its first gap cut three of four
    # such sections short on the ledgers this was measured on.
    assert "rotate the key" in _texts(classify_row(_row(), ledger=_ledger(text)))[0]


@pytest.mark.parametrize(
    "text, asks",
    [
        ("## For Thor\n\nattach the GIF\n\n---\n\nparser notes", ["attach the GIF"]),
        (
            "**Open for Thor:** attach the GIF\n**Decision for Thor:** squash or rebase?",
            ["attach the GIF", "squash or rebase?"],
        ),
    ],
    ids=["a-rule", "another-lead-in"],
)
def test_a_rule_or_another_lead_in_ends_a_request_section(text, asks):
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == asks


def test_a_statement_ending_in_a_colon_takes_the_list_under_it():
    said = "Blocked on Thor for two things:\n- approve pull/45\n- rotate the key"
    found = classify_row(_row(), ledger=_ledger(said + "\n\nparser tidied"))
    assert _texts(found) == [said]


def test_a_bold_lead_in_holding_a_statement_is_one_ask():
    text = "**Open for Thor:** only you can approve the spend."
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == [
        "only you can approve the spend."
    ]


def test_a_section_repeated_word_for_word_is_one_ask():
    text = "## For Thor\n\nattach the GIF\n\n## For Thor\n\nattach  the GIF"
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == ["attach the GIF"]


def test_a_command_a_person_is_asked_to_run_is_part_of_the_ask():
    text = "## For Thor\n\nPlease run:\n\n```\nexport TOKEN=v2\n```\n"
    assert "TOKEN=v2" in _texts(classify_row(_row(), ledger=_ledger(text)))[0]


def test_crlf_ends_a_statements_ask_at_its_blank_line():
    text = "Blocked on Thor. Approve pull/45.\r\n\r\nparser tidied, committed 7d30838."
    assert _texts(classify_row(_row(), ledger=_ledger(text))) == [
        "Blocked on Thor. Approve pull/45."
    ]


def test_no_manual_task_is_not_a_request_and_no_reply_yet_hides_none():
    nothing = classify_row(_row(), ledger=_ledger("No manual-task needed; tests pass."))
    assert nothing["group"] != "needs_you"
    found = classify_row(
        _row(), ledger=_ledger("No reply yet; blocked on Thor for the key.")
    )
    assert found["group"] == "needs_you"


def test_a_waiting_sessions_ask_is_the_question_it_asked_whole():
    asked = "Squash or rebase? " + "Some context on why. " * 12
    found = classify_row(_row(status="waiting", activity={"pending_question": asked}))
    assert _texts(found) == [asked] and len(found["reason"]) <= REASON_LIMIT


def test_only_a_needs_you_verdict_has_asks():
    assert classify_row(_row(status="busy"))["asks"] == []
    assert classify_row(_row(), ledger=_ledger("Nothing outstanding."))["asks"] == []


def test_classify_reads_ledgers_for_the_owner_it_is_given():
    # #68: `classify` took `owner` and never passed it on.
    ledgers = {"a": _ledger("## For Ana\n\npick the base branch")}
    assert classify([_row("a")], ledgers=ledgers, owner="ana")["counts"]["needs_you"] == 1
    assert classify([_row("a")], ledgers=ledgers)["counts"]["needs_you"] == 0


# --------------------------------------------------------------------------------------
# The seam


def test_verdicts_is_the_seam():
    def everything_is_fine(row, ledger):
        return Verdict("safe_to_close", reason="because I said so", source="test")

    found = classify_row(_row(), ledger=_ledger(), verdicts=[everything_is_fine])
    assert found == {
        "group": "safe_to_close",
        "why": "",
        "reason": "because I said so",
        "source": "test",
        "said_at": "",
        "said_at_basis": "",
        "asks": [],
    }


def test_the_first_reader_to_reach_a_verdict_wins():
    first = lambda row, ledger: Verdict("working", source="first")
    second = lambda row, ledger: Verdict("needs_you", source="second")
    assert classify_row(_row(), verdicts=[first, second])["source"] == "first"


def test_a_reader_that_declines_passes_to_the_next():
    nothing = lambda row, ledger: None
    found = classify_row(_row(status="waiting"), verdicts=[nothing, from_registry])
    assert found["group"] == "needs_you"


def test_a_reader_that_raises_does_not_lose_the_others():
    def angry(row, ledger):
        raise RuntimeError("no")

    found = classify_row(_row(status="waiting"), verdicts=[angry, from_registry])
    assert found["group"] == "needs_you"


def test_a_reader_returning_an_unknown_group_lands_in_unclassified():
    """A group nobody knows is not silently a fifth group on the page."""
    odd = lambda row, ledger: Verdict("brilliant")
    found = classify([_row()], verdicts=[odd])
    assert found["counts"]["unclassified"] == 1


# --------------------------------------------------------------------------------------
# The whole fleet


def test_classify_groups_every_session_exactly_once():
    rows = [
        _row("a", status="waiting", waiting_for="input"),
        _row("b", status="busy"),
        _row("c"),
        _row("d"),
    ]
    found = classify(rows, ledgers={"c": _ledger("Nothing outstanding.")})
    assert set(found["groups"]) == set(GROUPS)
    assert sum(found["counts"][g] for g in GROUPS) == len(rows)
    assert [r["label"] for r in found["groups"]["needs_you"]] == ["a"]
    assert [r["label"] for r in found["groups"]["safe_to_close"]] == ["c"]
    assert [r["label"] for r in found["groups"]["unclassified"]] == ["d"]


def test_the_counts_say_how_many_are_a_decision_and_how_many_an_errand():
    rows = [_row("a"), _row("b")]
    ledgers = {
        "a": _ledger("## For Thor\n\nwhich base branch?"),
        "b": _ledger("## For Thor\n\nattach the GIF"),
    }
    counts = classify(rows, ledgers=ledgers)["counts"]
    assert (counts["needs_you_decision"], counts["needs_you_action"]) == (1, 1)


def test_rows_keep_the_order_they_arrived_in():
    rows = [_row(f"s{n}") for n in range(5)]
    found = classify(rows, ledgers={})
    assert [r["label"] for r in found["groups"]["unclassified"]] == [
        f"s{n}" for n in range(5)
    ]


def test_a_row_keeps_everything_it_came_with():
    rows = [_row("a", project="demo", links=[{"url": "https://x"}])]
    row = classify(rows)["groups"]["unclassified"][0]
    assert row["project"] == "demo" and row["links"] == [{"url": "https://x"}]


# --------------------------------------------------------------------------------------
# On the page


def _page(rows):
    from crowsnest.report import render_report

    return render_report({"sessions": rows, "counts": {}}, made_at="2026-01-01T00:00:00Z")


def test_a_triaged_roster_organises_the_page_by_what_each_session_needs():
    rows = [
        {
            "label": "a",
            "status": "idle",
            "status_since": 0,
            "verdict": {
                "group": "needs_you",
                "why": "action",
                "reason": "attach the GIF",
                "source": "ledger:for you",
            },
        },
        {
            "label": "b",
            "status": "idle",
            "status_since": 0,
            "verdict": {
                "group": "safe_to_close",
                "why": "",
                "reason": "all landed",
                "source": "ledger",
            },
        },
    ]
    html = _page(rows)
    assert "Needs you" in html and "Safe to close" in html
    assert "attach the GIF" in html and "all landed" in html
    assert ">do<" in html  # the chip says which kind of needing


def test_a_session_that_said_it_is_finished_is_not_also_listed_as_quiet():
    row = {
        "label": "b",
        "status": "idle",
        "status_since": 0,
        "verdict": {
            "group": "safe_to_close",
            "why": "",
            "reason": "all landed",
            "source": "ledger",
        },
    }
    html = _page([row])
    assert html.count('id="session-b"') == 1


def test_a_roster_with_no_verdicts_renders_the_page_it_always_did():
    """An older caller, and `render_report` on a bare roster, are untouched."""
    rows = [
        {"label": "a", "status": "waiting", "status_since": 0, "waiting_for": "input"}
    ]
    html = _page(rows)
    assert "Waiting on you" in html and "Needs you" not in html


# --------------------------------------------------------------------------------------
# The verb


def test_the_triage_verb_reads_ledgers_and_groups_the_roster(tmp_path):
    from crowsnest import tools

    found = tools.triage(home="/nonexistent", ledger_dir=tmp_path)
    assert set(found["groups"]) == set(GROUPS)
    assert found["counts"]["unclassified"] == 0
    assert found["made_at"]


# --------------------------------------------------------------------------------------
# Answers that say "nothing", and people named as data (the action-first pass)


@pytest.mark.parametrize(
    "free",
    [
        "## For Thor\n\n(none)\n",
        "## For Thor\n\n_(none yet)_\n",
        "## For Thor\n\n- none for the user yet\n",
    ],
)
def test_a_request_section_that_answers_none_in_any_spelling_asks_nothing(free):
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "unclassified"


def test_an_open_questions_field_that_opens_with_none_asks_nothing():
    field = "- none for the user yet; tw#182 stays open for later"
    assert (
        classify_row(_row(), ledger=_ledger(open_questions=field))["group"]
        == "unclassified"
    )


@pytest.mark.parametrize(
    "field",
    [
        "none (optional, nothing blocked on it: the issue's body asks whether to reopen)",
        "(no longer needs the owner, 2026-01-21: triaged to automation, see the issue)",
    ],
)
def test_a_field_that_says_none_in_a_sentence_asks_nothing(field):
    """#223: the two real shapes that landed in Needs you."""
    assert (
        classify_row(_row(), ledger=_ledger(open_questions=field))["group"]
        == "unclassified"
    )


def test_none_of_the_branches_is_merged_still_asks():
    field = "none of the three branches is merged, which do I keep?"
    assert (
        classify_row(_row(), ledger=_ledger(open_questions=field))["group"] == "needs_you"
    )


def test_none_blocking_with_a_call_left_to_the_person_still_asks():
    free = "## For Thor\n\nNone blocking. The rollout window is your call.\n"
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "needs_you"


def test_a_table_row_naming_a_person_asks_nothing():
    free = (
        "## Status\n\n| column | meaning |\n|---|---|\n| needs you | blocked on Thor |\n"
    )
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "unclassified"


# --------------------------------------------------------------------------------------
# The `state` field's status token (the vocabulary crowsnest-worker teaches)


def _skill_state_example() -> str:
    """The ``state:`` line of the example block in the shipped crowsnest-worker skill."""
    from pathlib import Path

    import crowsnest

    skill = Path(crowsnest.__file__).parent / "data/skills/crowsnest-worker/SKILL.md"
    lines = skill.read_text(encoding="utf-8").splitlines()
    return next(l for l in lines if l.startswith("state: ")).split(": ", 1)[1]


def test_the_skills_own_state_example_is_safe_to_close():
    """Skill and code agree: what the worker skill teaches is what triage reads."""
    found = classify_row(_row(), ledger=_ledger(state=_skill_state_example()))
    assert found["group"] == "safe_to_close"


def test_a_done_state_is_dated_by_its_own_stamp_never_the_files_time():
    """#312: the file's time moves every turn; an unstamped state is undated."""
    stamped = _ledger(state="done — merged", state_at="2026-12-01T10:00:00+00:00")
    stamped["updated_at"] = 1796688000  # a later turn rewrote the file
    got = classify_row(_row(), ledger=stamped)
    assert got["group"] == "safe_to_close"
    assert got["said_at"] == "2026-12-01T10:00:00+00:00"
    bare = _ledger(state="done — merged")
    bare["updated_at"] = 1796688000
    assert classify_row(_row(), ledger=bare)["said_at"] == ""


@pytest.mark.parametrize(
    "state",
    [
        "done",
        "safe_to_close",
        "safe to close",
        "DONE.",
        "safe_to_close: PR #52 merged, nothing waits on the user",
        "**done** — landed and released",
        "safe_to_close\n- PR #279 merged (closes #259)",
        "- done — merged",
        "safe-to-close",
        "done — PR merged, no open PRs, nothing pending, nothing left for the user",
        # the forms the fleet's real ledgers use (sampled 2026-11-24, crowsnest#230)
        "done — thorwhalen/crowsnest#195 and #205 merged (CI green), released; Mac editable on main",
        "safe_to_close — done: PR #130 merged, installed and verified on the Mac",
        "done — every PR merged, CI green; no branch, worktree or open PR left",
        "safe to close — everything is landed on main; no uncommitted change, branch or PR",
        "done · page published 2026-11-20 13:35 (see Result)",
        "safe_to_close · all landed: engine #1691 live, host guard merged",
        "safe_to_close (2026-11-21 ~15:05 CET). Both PRs merged, work landed",
        "done -- crowsnest#171 landed and live on tw",
        "done, idle. Audit of 29 packages; no code or branches changed",
    ],
)
def test_a_status_token_in_the_state_field_is_safe_to_close(state):
    found = classify_row(_row(), ledger=_ledger(state=state))
    assert found["group"] == "safe_to_close", state


@pytest.mark.parametrize(
    "state",
    [
        "done — not merged yet",
        "done — 2 PRs open awaiting review",
        "done with phase 1, phase 2 next",
        "safe_to_close except the docs PR",
        "done — main CI being confirmed",
        "safe_to_close\n- #279 merged\n- #280 still open",
        "not done",
        "undone",
        # from the adversarial review: open, running, to come, partial, failed, for a person
        "done — PR open",
        "done — PR #12 opened; CI running",
        "done — will merge after CI",
        "done — no PR yet",
        "done — unlanded",
        "done — uncommitted changes in src/",
        "done — dirty worktree",
        "done, partially",
        "done — mostly; tests flaky",
        "done (1 of 3 PRs merged)",
        "done — phase 1 of 3",
        "done — only the docs left",
        "done. Next: phase 2",
        "done (for now)",
        "done — needs a deploy",
        "done — failed; gave up",
        "done — reverted",
        "done — CI red (flaky)",
        "done\n- merged\n- deploy needed by the user",
        "safe_to_close\n- PR #3 open, CI green",
        "done — #8 checkpointed on a wip branch",
        "done — one manual task left for the user",
    ],
)
def test_evidence_that_takes_the_status_back_is_not_safe_to_close(state):
    found = classify_row(_row(), ledger=_ledger(state=state))
    assert found["group"] != "safe_to_close", state


def test_a_ledger_with_no_state_line_is_unclassified_not_safe_to_close():
    """567 of 760 real ledgers had none; silence is never an all-clear."""
    found = classify_row(_row(), ledger=_ledger("Session: building the thing.\n"))
    assert found["group"] == "unclassified"


def test_a_status_token_in_the_free_part_is_still_not_an_all_clear():
    """Only the structured field has a vocabulary; prose keeps the stricter rules."""
    found = classify_row(_row(), ledger=_ledger("## 2026-11-19 — wrap\n\ndone\n"))
    assert found["group"] == "unclassified"


# --------------------------------------------------------------------------------------
# The structured fields are the session's latest word, but not newer than its last section


_OLD_ASK = (
    "## 2026-11-19\n\n- Next: one manual-task issue; then stop and discuss with the user "
    "before building.\n"
)
_LATER = "\n## 2026-11-20\n\n- Built and merged the reminders; CI green.\n"
_DONE = "done — PR #12 merged, CI green"


def test_a_none_and_a_borne_out_done_state_withdraw_an_ask_in_an_older_section():
    found = classify_row(
        _row(), ledger=_ledger(_OLD_ASK + _LATER, open_questions="- none", state=_DONE)
    )
    assert found["group"] == "safe_to_close"


def test_an_ask_in_the_latest_section_is_never_withdrawn():
    """The fields carry no date: a "none" written at the start cannot outrank a new ask."""
    found = classify_row(
        _row(), ledger=_ledger(_LATER + _OLD_ASK, open_questions="- none", state=_DONE)
    )
    assert found["group"] == "needs_you"


def test_a_done_token_whose_evidence_takes_it_back_withdraws_nothing():
    free = "## Earlier\n\nFor Thor: rotate the JEV key.\n\n## Later\n\nNothing outstanding.\n"
    found = classify_row(
        _row(),
        ledger=_ledger(free, open_questions="- none", state="done — not merged yet"),
    )
    assert found["group"] == "needs_you"


def test_an_empty_open_questions_field_withdraws_nothing():
    found = classify_row(_row(), ledger=_ledger(_OLD_ASK + _LATER, state=_DONE))
    assert found["group"] == "needs_you"


def test_prose_after_none_is_not_one_long_question():
    """`- none`, a blank line, then a `Brief:` line read as "- none Brief: ..." before."""
    found = classify_row(
        _row(),
        ledger=_ledger(open_questions="- none\n\nBrief: see the plan", state=_DONE),
    )
    assert found["group"] == "safe_to_close"


def test_a_request_after_none_in_the_same_field_is_still_read():
    found = classify_row(
        _row(),
        ledger=_ledger(
            open_questions="- none\n\nFor Thor: please approve the purchase of the domain."
        ),
    )
    assert found["group"] == "needs_you"


@pytest.mark.parametrize(
    "field",
    [
        "- none yet\n\n- decide whether to squash or rebase the release?",
        "- none\n\nThor, please approve the purchase of the domain.",
    ],
)
def test_a_real_question_below_none_still_asks(field):
    assert (
        classify_row(_row(), ledger=_ledger(open_questions=field))["group"] == "needs_you"
    )


def test_an_empty_trailing_stub_is_not_the_latest_section():
    free = "## For Thor\n\n- rotate the key\n\n## Notes\n"
    found = classify_row(
        _row(), ledger=_ledger(free, open_questions="- none", state=_DONE)
    )
    assert found["group"] == "needs_you"


# --------------------------------------------------------------------------------------
# Where the `state:` line was written, and what a "no" answers


def test_a_state_line_below_a_heading_counts_from_the_latest_section():
    """A session that put its `state:` line in its notes (seen on a real ledger)."""
    free = "## Work\n\nbuilt it\n\n## Status\nstate: safe_to_close\nPR #290 merged.\n"
    found = classify_row(_row(), ledger=_ledger(free))
    assert found["group"] == "safe_to_close"


def test_a_state_line_in_an_older_section_is_history_not_now():
    free = "## Mon\nstate: done\n\n## Wed\n\nhit a blocker on the key\n"
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "unclassified"


def test_the_field_wins_over_a_state_line_in_the_notes():
    free = "## Status\nstate: done\n"
    found = classify_row(_row(), ledger=_ledger(free, state="working — on #12"))
    assert found["group"] != "safe_to_close"


def test_a_state_line_in_the_notes_still_has_its_evidence_read():
    free = "## Status\nstate: done\n- #280 still open\n"
    assert classify_row(_row(), ledger=_ledger(free))["group"] == "unclassified"


@pytest.mark.parametrize(
    "state",
    [
        "safe_to_close — merged; no branch, worktree or open PR of mine left",
        "safe_to_close — videos published; no branches, PRs or uncommitted changes of mine",
        "safe_to_close\n\nsummary: done. Open questions were all answered.",
    ],
)
def test_a_no_over_a_list_and_prose_after_a_blank_line(state):
    assert classify_row(_row(), ledger=_ledger(state=state))["group"] == "safe_to_close"


@pytest.mark.parametrize(
    "state",
    [
        "done — no PRs, CI running",
        "done — no tests yet, but PR open",
        "done — no docs or tests yet",
        "done — no blockers or questions and PR open",
        "done — no blockers or questions, PR open",
    ],
)
def test_a_no_answers_only_its_own_list(state):
    assert classify_row(_row(), ledger=_ledger(state=state))["group"] != "safe_to_close"


@pytest.mark.parametrize(
    "text",
    [
        "done — failure is tracked in #12, and blocks the merge",
        "done — the red is filed as #12; breaks prod on deploy",
        "done — the red is filed as #12 — blocks the release",
        "done — failure is tracked in #12 and blocks the merge",
    ],
)
def test_a_remainder_after_a_comma_is_not_a_hand_off(text):
    """#392: punctuation after the reference does not end the clause on its own."""
    from crowsnest.triage import _stated_status

    assert _stated_status(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "done — the red is filed as #1892; I'm fixing it now",
        "done — red is filed as #12, and #13 is mine",
        "done — the red is filed as #12; I'll look tomorrow",
        "done — PR is held for the owner's review",
        "done — the change blocks the release",
    ],
)
def test_work_still_in_a_hand_is_not_done(text):
    """#356: fixing, I'm, I'll, mine, held, blocks and tomorrow take a status back."""
    from crowsnest.triage import _stated_status

    assert _stated_status(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "done — the night red is filed as #1892.",
        "done — red filed as #12",
        "done — the red is filed as #12, the audio failure is tracked in #13",
        "done — (failure tracked in #12)",
    ],
)
def test_a_real_hand_off_still_reads_as_done(text):
    from crowsnest.triage import _stated_status

    assert _stated_status(text) is not None


@pytest.mark.parametrize(
    "state",
    [
        "done — PR merged; no open PRs/worktrees, nothing owed to the owner",
        "done — no branch/worktree/open PR left",
        "done — no open PRs left",
        "done — no PRs open; nothing needed from you",
        "done — merged; no manual step for the user.",
        "done — PR #12 auto-merged, CI green; no PRs open",
        "done — fixed the save dialog and the status bar; no open PRs left",
        "done — no PRs open - all merged",
        "done — no open PRs left (all merged)",
        "done — no follow-up needed",
        "done — no PRs are open",
    ],
)
def test_a_no_answers_a_state_word_or_a_person_it_owes_nothing(state):
    """#656: evidence that says nothing remains reads as finished."""
    assert classify_row(_row(), ledger=_ledger(state=state))["group"] == "safe_to_close"


@pytest.mark.parametrize(
    "text",
    [
        "done — no reply from the owner",
        "done — no PR open but CI running",
        "done — no tests and PR open",
        "done — no one merged it, PR left open",
        "done — no one left",
        "done — nothing owed to the owner but PR open",
        "done — nothing owed to the owner; PR #3 open",
        "done — no reply for the owner yet",
        "done — no time for the owner's review",
        # #656's review: a "no" must not reach the next bullet, the next clause, a
        # "yes/no", a "No 12", a resource that ran out, or a wait on a person.
        "done\n- no regressions\n- #9 open",
        "done — no merge as CI pending",
        "done — no deploy because #9 open",
        "done — nothing merged PR left open",
        "done — a yes/no decision pending",
        "done — go/no go decision pending for the owner",
        "done — PR No 12 open",
        "done — no tokens left",
        "done — no time remaining",
        "done — no merge for the owner to approve",
        "done — no PR merged waiting on the owner",
        "done — no word from you pending",
        # #656's second review: an exception or a wait after the all-clear, read past
        # the first 40 characters, and "no other PRs open".
        "done — PR #7 merged (closes #3), CI green on main; no open PRs left, apart from #44",
        "done — PR #7 merged (closes #3), CI green on main; no open PRs left (other than #44)",
        "done — PR #7 merged (closes #3), CI green on main; no PRs open, besides the docs one",
        "done\n- PR #7 merged\n- no open PRs left, apart from #44",
        "done — PR #7 merged (closes #3), CI green on main; nothing owed to the owner, aside from approving #44",
        "done — PR #7 merged (closes #3), CI green on main; nothing owed to the owner (bar the rename decision)",
        "done — PR #7 merged (closes #3), CI green on main; no other PRs open",
        "done — PR #7 merged (closes #3), CI green on main; no PRs open; #12 awaits review",
        "done — PR #7 merged (closes #3), CI green on main; no PRs open; deploy queued",
        "done — PR #7 merged (closes #3), CI green on main; no PRs open; #12 set to auto-merge",
        "done — PR #7 merged (closes #3), CI green on main; nothing needed from you; Thor approves the deploy",
        "done — PR #7 merged (closes #3), CI green on main; no follow-ups needed; follow up with the reviewer",
        "done — PR #7 merged (closes #3), CI green on main; no work pending; on hold for the reviewer",
    ],
)
def test_a_no_answers_only_its_own_phrase(text):
    """#656: the "no" reaches no further than its own phrase, and never a wait."""
    from crowsnest.triage import _stated_status

    assert _stated_status(text) is None


_DONE = "done — PR #7 merged (closes #3), CI green on main; "


@pytest.mark.parametrize(
    ("tail", "word"),
    [
        # #662: waits in words _UNSAID lacked, after an answered all-clear
        ("no PRs open; CI should go green on the rerun", "should go green"),
        ("no PRs open; deploy scheduled for tonight", "scheduled"),
        ("no PRs open; deploy is scheduled tonight", "scheduled"),
        ("no PRs open; deploy runs tonight", "tonight"),
        ("no PRs open; #46 stuck", "46 stuck"),
        ("no worktrees left; stash was kept", "stash was kept"),
        ("no worktrees left; kept one stash", "kept one stash"),
        ("nothing for you; Thor merges the PR", "merges"),
        ("nothing for you; Alice reviews pull request #45", "reviews"),
        ("no PRs open; CI rerunning", "rerunning"),
        ("no PRs open; Alice to review #45", "to review"),
        ("no PRs open; #45 under review", "under review"),
        ("no PRs open (Alice holds #45)", "holds"),
        ("no PRs open; #46 is stuck on CI", "is stuck"),
        ("no PRs open; #46 parked", "parked"),
        ("no PRs open; #46 deferred", "deferred"),
        ("no PRs pending; #46 approved, merge on green", "on green"),
        ("no work remaining; just the docs PR #46", "just the"),
        # unlanded work stated outright
        ("no stash left; branch fix-x pushed without a PR", "without a pr"),
        ("no worktrees left; fix-x lives on in the main checkout", "lives on"),
        ("no worktrees left; one stash kept", "stash kept"),
        # a hand-off to a third person
        ("nothing for the owner: Alice reviews #45", "reviews"),
        ("nothing for you (Alice merges #45 Monday)", "merges"),
        ("nothing for you (Alice reviews PR #45)", "reviews"),
        ("nothing for you (Alice reviews acme/app#45)", "reviews"),
        ("nothing for you; Alice merges it Monday", "merges"),
        # the round-1 review's other waits
        ("no PRs open; Alice is reviewing #45", "reviewing"),
        ("no PRs open; #46 shelved", "shelved"),
        ("no PRs open; #46 postponed", "postponed"),
        ("no PRs open; merge when green", "when green"),
        ("no PRs open; auto merge set", "auto merge"),
        ("no PRs open; CI re-triggered", "re-triggered"),
    ],
)
def test_a_wait_after_an_answered_all_clear_is_not_done(tail, word):
    from crowsnest.triage import _stated_status, _state_and_obstacle

    assert _stated_status(_DONE + tail) is None
    assert _state_and_obstacle(_DONE + tail)[1].lower() == word


@pytest.mark.parametrize(
    "tail",
    [
        "no PRs open; nothing pending",
        "no stash left, no worktrees left",
        "merged cleanly; the review found nothing",
        "the docs were reviewed and merged",
        # #662's words where they wait for nothing
        "kept the old API",
        "should be fine",
        "the invariant holds",
        "tests rerun green",
        "flaky test retried, green",
        "the stuck worker bug is fixed",
        "ran tonight's backup",
        "#45 was under review and is now merged",
        "the scheduled job ran",
        "nothing stuck",
        "none stuck",
        "no stash kept",
        "nothing kept",
        "nothing scheduled",
        "nothing should block",
        "nothing left to review",
        "nothing parked",
        "nothing left to do",
        "merged on green",
        "the fix lives on main now",
        "pushed to main without a PR",
        "CI rerun: green",
        "rerun passes",
        "retry passed",
        "just one commit",
    ],
)
def test_a_finished_state_with_those_neighbours_is_still_done(tail):
    """#662's words in the form that waits for nothing, and answered by a no."""
    from crowsnest.triage import _stated_status, _state_and_obstacle

    assert _stated_status(_DONE + tail) is not None, _state_and_obstacle(_DONE + tail)


@pytest.mark.parametrize(
    "state",
    [
        "done — nothing pending\nto merge: #46 (Alice)",
        "done — nothing open\nto review: #46",
    ],
)
def test_a_no_never_answers_the_next_line(state):
    """#662's review: "nothing pending" answers its own line, not a wait on the next."""
    from crowsnest.triage import _stated_status

    assert _stated_status(state) is None


@pytest.mark.parametrize(
    "tail",
    [
        "#46 has been under review since Monday",
        "#46 gets merged on green",
        "fix-x rebased onto main without a PR",
        "CI stuck",
        "deploy stuck",
    ],
)
def test_the_third_reviews_waits_are_not_done(tail):
    from crowsnest.triage import _stated_status

    assert _stated_status(_DONE + tail) is None


@pytest.mark.parametrize(
    "word", ["rerun", "retry", "scheduled", "stuck", "kept", "reviews", "tonight"]
)
def test_a_long_run_of_blanks_after_a_word_is_read_in_linear_time(word):
    """#662's third review: `[ \\t]*:?[ \\t]+` took 61 s on 50 KB of spaces."""
    import time

    from crowsnest.triage import _state_and_obstacle

    for blank in (" ", "\t", " :"):
        started = time.monotonic()
        _state_and_obstacle(f"done — {word}" + blank * 50_000)
        assert time.monotonic() - started < 2


# --------------------------------------------------------------------------------------
# Whose attention it is about: a state's evidence is read with the owner's name too


@pytest.mark.parametrize(
    "said",
    [
        "a look for {}",
        "{} to rotate the key",
        "{}: rotate the key",
        "one more question for {}",
        "PR #3 merged; {} should publish it",
    ],
)
@pytest.mark.parametrize("owner", ["alice", "Ana Maria", "j.r"])
def test_a_state_that_names_its_owner_is_not_finished(said, owner):
    ledger = {"fields": {"state": f"done — {said.format(owner)}"}, "free": ""}
    page = {**ledger, "updated_at": 0}
    verdict = classify_row(_row(), ledger=page, owner=owner)
    assert verdict["group"] != "safe_to_close"


def test_the_same_words_about_somebody_else_leave_it_finished():
    page = {"fields": {"state": "done — a look for alice"}, "free": "", "updated_at": 0}
    assert classify_row(_row(), ledger=page, owner="bob")["group"] == "safe_to_close"


@pytest.mark.parametrize("owner", ["", "thor", "alice"])
def test_nothing_owed_to_the_owner_by_name_is_finished(owner):
    name = owner or "Thor"
    page = {
        "fields": {"state": f"done — PR #3 merged, nothing owed to {name.title()}"},
        "free": "",
        "updated_at": 0,
    }
    assert classify_row(_row(), ledger=page, owner=owner)["group"] == "safe_to_close"


def test_an_owners_name_is_text_and_no_pattern():
    page = {"fields": {"state": "done — a look for jxr"}, "free": "", "updated_at": 0}
    assert classify_row(_row(), ledger=page, owner="j.r")["group"] == "safe_to_close"


# A line the ledger does not know, right under "open questions: none" (#846)


def _finished_with(tmp_path, *lines):
    """The verdict on a finished session whose ledger goes on so after its state."""
    page = tmp_path / "s.md"
    page.write_text("\n".join(["state: done — every PR merged, CI green", *lines]) + "\n")
    return classify_row(_row(), ledger=read_ledger("s", ledger_dir=tmp_path))


@pytest.mark.parametrize(
    "below",
    ["resume from: nothing to resume", "branch: none left\nblockers: none"],
)
@pytest.mark.parametrize("none", ["none", "None.", "- none", "n/a"])
def test_a_line_of_its_own_under_no_question_is_no_question(tmp_path, none, below):
    got = _finished_with(tmp_path, f"open questions: {none}", below)
    assert got["group"] == "safe_to_close"


@pytest.mark.parametrize(
    "below",
    [
        "squash or rebase?",
        "one thing: squash or rebase?",
        "resume from: nothing\nshould I delete the branch?",
        "Thor: rotate the key",
        "for you: rotate the key",
        "please rotate the key: it expires today",
        "blocked on: a token",
        "still open: the merge of #3",
        "decision: squash or rebase the branch",
        "resume from: nothing\ndecision: squash or rebase the branch",
        "resume from: nothing\nsquash or rebase",
        "question 1: which name do you want",
        "choice: A or B, you pick",
        "note: which of the two names do you want",
        "from you: the API key",
        "sign: the contract in the inbox",
        "blocker: billing is off",
        "reminder: renew the certificate before Friday",
        "handoff: enable billing in the console",
        "warning: production is down",
        "branch: squash or rebase",
        "backlog: none, renew the certificate before Friday",
        "branch: none left, the key is to be rotated",
        "resume from: nothing works before billing is on",
        "branch: none; the deploy is yours",
        "PR 12 merged: no",
        "blocker: no",
        "API key: none",
        "disk space: none left",
        "resume from: nothing\n\ndecision: squash or rebase",
        "resume from: nothing\n\nsign: the contract in the inbox",
        "resume from: nothing\n\nfrom you: the API key",
    ],
)
def test_what_is_asked_under_a_none_is_still_asked(tmp_path, below):
    got = _finished_with(tmp_path, "open questions: none", below)
    assert got["group"] == "needs_you"


def test_a_question_over_several_lines_stays_whole(tmp_path):
    asked = "Squash or rebase the branch\nnote: it has two authors"
    got = _finished_with(tmp_path, f"open questions: {asked}")
    assert got["group"] == "needs_you" and "two authors" in got["reason"]
