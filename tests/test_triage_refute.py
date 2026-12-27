"""What an adversarial review proved wrong about the first draft of triage.

Every test here failed before its fix, and most of them were failing on the real fleet at
the time: `safe_to_close` was wrong on four live sessions out of four, and every "Needs
you" row was rendered twice with a duplicate HTML id.

Kept verbatim in intent rather than folded into `test_triage.py`, because the value of a
refutation is that somebody who did not write the code chose the input.
"""

from __future__ import annotations

import re

import pytest

from crowsnest import triage
from crowsnest.report import render_report
from crowsnest.triage import Verdict, classify_row

MADE_AT = "2026-01-01T12:00:00+00:00"
NOW = 1767268800.0  # == MADE_AT


def _ledger(free: str = "", **fields) -> dict:
    return {"free": free, "fields": {"open_questions": "", "state": "", **fields}}


def _row(label: str = "s", status: str = "idle", **extra) -> dict:
    return {
        "label": label,
        "project": "demo",
        "status": status,
        "status_since": NOW - 60,
        **extra,
    }


def _page(rows):
    return render_report({"sessions": rows, "counts": {}}, made_at=MADE_AT)


# ----------------------------------------------------------------------------------
# 1. A wrong `safe_to_close` is the expensive error.


def test_an_all_clear_does_not_survive_a_blocker_written_after_it():
    """`thoremin-aigen` on the live fleet: a dated all-clear, then newer open work."""
    page = _ledger(
        "## 2026-09-08 — #188\n\n"
        "Worktree detached, clean. #188 complete; nothing pending on me.\n\n"
        "## 2026-09-09 — #209 smoke harness\n\n"
        "- PR open. Adversarial review running. #201's ratchet left to the user.\n"
    )
    assert classify_row(_row(), ledger=page)["group"] != "safe_to_close"


def test_a_negated_all_clear_is_not_an_all_clear():
    assert (
        classify_row(_row(), ledger=_ledger("This is NOT closed out."))["group"]
        != "safe_to_close"
    )
    assert (
        classify_row(_row(), ledger=_ledger("I can't say nothing is outstanding yet."))[
            "group"
        ]
        != "safe_to_close"
    )


def test_an_all_clear_about_another_session_does_not_close_this_one():
    """`cn-cosm-align` on the live fleet, whose ledger ends with 'Still open: cosm#6'."""
    page = _ledger(
        "## Ruling\n\n`cn-cosm-supply` closed out, then reopened one row.\n\n"
        "## Where it stands\n\n**Still open: thorwhalen/cosm#6.** "
        "The study ships labelled wave one because of it.\n"
    )
    assert classify_row(_row(), ledger=page)["group"] != "safe_to_close"


def test_an_all_clear_about_a_different_thing_does_not_close_the_session():
    """`vg-mixing-43` / `liaise-fixes` / `correspond-v01` shapes, in one line each."""
    for free in (
        "Three nits, all done in 4b14848. The release itself is not cut yet.",
        "Adversarial review: no blockers, 3 should-fix. Waiting on Thor to approve.",
        "PR #12 is all landed, but the migration is still open.",
    ):
        assert classify_row(_row(), ledger=_ledger(free))["group"] != "safe_to_close", (
            free
        )


def test_a_quoted_or_fenced_all_clear_is_not_the_session_speaking():
    quoted = 'The user said "nothing outstanding" but I have not verified the deploy.'
    fenced = "```\n# nothing outstanding\n```\nStill blocked on the API key."
    assert classify_row(_row(), ledger=_ledger(quoted))["group"] != "safe_to_close"
    assert classify_row(_row(), ledger=_ledger(fenced))["group"] != "safe_to_close"


def test_a_section_that_is_titled_open_is_not_an_all_clear():
    """`cn-cosm-synth` on the live fleet: reported safe to close, and blocked on Thor."""
    page = _ledger(
        "## Open / not done\n\n"
        "- **Nothing outstanding on either collecting session.**\n"
        "- **Discord is still blocked** on thorwhalen/cosm#6.\n"
        "- **Not landed.** Landing is Thor's by instruction.\n"
    )
    assert classify_row(_row(), ledger=page)["group"] != "safe_to_close"


# ----------------------------------------------------------------------------------
# 2. The other half: a session that genuinely needs a person, silently dropped.


def test_a_for_the_user_section_needs_a_person():
    """Nine real ledgers write 'for the user'; none of them classifies."""
    page = _ledger(
        "## Where it stands\n\n"
        "**Decisions for the user (nothing done):**\n"
        "1. whether to split #321.\n"
    )
    assert classify_row(_row(), ledger=page)["group"] == "needs_you"


def test_blocked_on_a_named_person_needs_that_person():
    """`cn-ai-mo` on the live fleet, reported `unclassified`."""
    page = _ledger("- Blocked on Thor (priv#145): the rename needs him to quit them.")
    assert classify_row(_row(), ledger=page)["group"] == "needs_you"


def test_a_manual_only_section_needs_a_person():
    """`thoremin-0908` on the live fleet, reported `unclassified`."""
    page = _ledger("## Manual (only the user can do)\n\n- #146 A1: a 2-min webcam run.\n")
    assert classify_row(_row(), ledger=page)["group"] == "needs_you"


def test_an_errand_only_a_human_can_run_is_not_safe_to_close():
    """`studio-deploy` on the live fleet: reported safe to close, needs a human sign-in."""
    page = _ledger(
        "I cannot complete the one remaining piece from here: it needs a human to "
        "sign in at apps.example.com and click the Feedback button.\n\n"
        "**Not touched:** the other repos — all landed by other sessions before I "
        "started.\n"
    )
    found = classify_row(_row(), ledger=page)
    assert found["group"] == "needs_you", found


# ----------------------------------------------------------------------------------
# 3. `open questions` is a field the shipped skill now teaches every session to write.


def test_an_open_questions_field_that_says_none_does_not_need_a_person():
    """`cn-crowsnest-report`'s own ledger says `open questions: - none blocking`."""
    for value in ("none", "- none blocking", "None.", "-"):
        found = classify_row(_row(), ledger=_ledger(open_questions=value))
        assert found["group"] != "needs_you", (value, found)


def test_a_for_person_section_that_says_nothing_is_needed_does_not_need_a_person():
    page = _ledger("## For Thor\n\nNothing — all handled, no blockers.\n")
    assert classify_row(_row(), ledger=page)["group"] != "needs_you"


# ----------------------------------------------------------------------------------
# 4. The page.


def test_a_needs_you_row_appears_exactly_once_on_the_page():
    """All five `needs_you` rows on the live fleet are idle, so all five duplicate."""
    row = _row("cn-x")
    row = {
        **row,
        "verdict": classify_row(row, ledger=_ledger("## For Thor\nattach the GIF")),
    }
    html = _page([row])
    assert html.count('id="session-cn-x"') == 1, "row rendered twice"


def test_the_page_has_no_duplicate_element_ids():
    row = _row("cn-x")
    row = {
        **row,
        "verdict": classify_row(row, ledger=_ledger("## For Thor\nattach the GIF")),
    }
    html = _page([row])
    ids = re.findall(r'id="([^"]+)"', html)
    assert len(ids) == len(set(ids)), sorted(i for i in ids if ids.count(i) > 1)


def test_the_verdicts_seam_never_drops_a_session_off_the_page():
    """`verdicts=` is the documented seam; using it must not hide a live session."""
    row = _row("w1", status="waiting", waiting_for="approve the spend?")
    row = {
        **row,
        "verdict": classify_row(row, verdicts=(lambda r, l: Verdict("working"),)),
    }
    assert "session-w1" in _page([row])


def test_a_later_line_that_says_the_work_goes_on_takes_done_back():
    """#611: a state whose later line or clause says the work goes on is not done."""
    from crowsnest.triage import _stated_status

    going = [
        "done\nworking on Y now",
        "done\n- now investigating Y",
        "done\n**Working on** #13",
        "done\n\u2022 working on #13",
        "done\n+ working on #13",
        "done\n> working on #13",
        "done\n- [ ] working on #13",
        "done\ncurrently: working on #13",
        "done — merged #12; now working on #13",
        "done\nswitching to the docs",
    ]
    for text in going:
        assert not _stated_status(text), text
    finished = [
        "done — verified working on staging",
        "done — CI green, everything working on main",
        "done\n- switched to uv in #12 (merged)",
        "done\nmerged",
    ]
    for text in finished:
        assert _stated_status(text), text


def test_a_long_run_of_emphasis_is_read_in_linear_time():
    """#611's verifier: two emphasis runs in a row backtracked quadratically."""
    import time

    from crowsnest.triage import _stated_status

    start = time.monotonic()
    _stated_status("done\n" + "*" * 50_000)
    assert time.monotonic() - start < 1.0


@pytest.mark.parametrize(
    "state",
    [
        "done, merged #12, working on #13",
        "done — merged #12 — working on #13",
        "done — merged #12, now working on the parser",
        "done — merged #12, then rebase #13",
        "done\non to #12",
        "done — merged\nthen rebase #12",
        "done; picking up #12",
        "done. back to #13",
        "done — merged #12. now debugging",
        "done — merged #12, now refactoring the store",
        "done\nfocusing on the parser",
        # an answered list ends with its line (#686)
        "done\nworktrees: none\nopen or draft PRs: #46",
        "done\nbranches: none\npending or blocked: #46 CI",
    ],
)
def test_more_ways_to_say_the_work_goes_on(state):
    """#705, #686."""
    assert not triage._stated_status(state)


@pytest.mark.parametrize(
    "state",
    [
        "done — verified working on staging",
        "done — merged #12 — working on staging",
        "done — merged #12, now passing",
        "done — merged #12, now using the new store",
        "done — merged #12. now working",
        "done — rebased, then merged #12",
        "done — starting from a clean tree, merged #12",
        "done: investigating showed no bug",
        "done — merged #12, back to green",
        "done — no branch, worktree or draft PR, merged #12",
    ],
)
def test_what_is_finished_still_reads_as_done(state):
    assert triage._stated_status(state)


def test_the_openers_are_read_in_linear_time():
    import time

    text = "done — " + ", now — then [ ] **" * 4000
    began = time.perf_counter()
    triage._stated_status(text)
    assert time.perf_counter() - began < 2


# ------------------------------------------------------- gaps in reading the asks (#696)


def test_a_paragraph_to_the_person_under_a_none_asks():
    asked = _ledger(state="done", open_questions="- none\n\nThor: wipe prod today")
    got = classify_row(_row(), ledger=asked)
    assert got["group"] == "needs_you" and "wipe prod" in got["reason"]
    for quiet in ("Thor: none", "Brief: wiped the test bucket"):
        said = _ledger(state="done", open_questions=f"- none\n\n{quiet}")
        assert classify_row(_row(), ledger=said)["group"] == "safe_to_close"


def test_a_list_under_a_manual_tasks_heading_asks():
    asked = _ledger("## Manual tasks\n\n- #1 wipe the prod bucket\n", state="done")
    assert classify_row(_row(), ledger=asked)["group"] == "needs_you"
    for quiet in (
        "## Manual tasks\n\n- none\n",
        "## No manual tasks\n\nmerged #12\n",
        "## Log\n\nran the two manual tasks myself\n",
        "## 2026-12-01 manual tasks page merged\n\n- #1 landed\n",
    ):
        said = _ledger(quiet, state="done")
        assert classify_row(_row(), ledger=said)["group"] == "safe_to_close", quiet


def test_a_reference_names_a_repository():
    from crowsnest.links import from_repo_refs

    assert not from_repo_refs("see step/1#1 and phase/2.0#3", {})
    assert from_repo_refs("see o/2048-ui#4", {})
    assert not triage._ISSUE_REF.search("step/1#1")
    assert triage._ISSUE_REF.search("o/r#1")


def test_a_long_line_of_requests_is_read_in_linear_time():
    import time

    line = " ".join(f"- o/r#{n} manual-task" for n in range(3200))
    began = time.perf_counter()
    classify_row(_row(), ledger=_ledger(line, state="done"))
    assert time.perf_counter() - began < 5  # 12 s and more when each reads it all


# --------------------------------------------- a label that asks, under a "none" (#871)

_ALL_DONE = "done — every PR merged, CI green"


@pytest.mark.parametrize(
    "line",
    [
        "decision: squash or rebase the branch",
        "sign: the contract in the inbox",
        "blocker: billing is off",
        "from you: the API key",
        "Decision needed: the name of the package",
        "Blocked on: the staging key",
        "needs: a bigger disk",
        "Your call (no hurry): keep the old name",
        "Brief: see the plan\ndecision: squash or rebase the branch",
        "decision: squash,\nor rebase the branch",
        "blocker: #12 is merged, billing is off",
        "action needed: rotate the token before Friday",
        "owner: pick a colour for the header",
        "PR 41: needs a yes, it touches the billing code",
        "one thing left: the DNS record",
        "decision:\nsquash or rebase the branch",
        "decision:\n- squash\n- rebase",
        "sign: the merged contract",
        "sign: the paper filed in the inbox",
        "sign: contract updated on the drive",
        "decide: live or test mode",
        "question: is it live",
        "decision :\u00a0squash or rebase the branch",
        "Brief: see the plan\nblocker: none (all merged)\nneeds: a bigger disk",
        "Brief: see the plan\nrotate the staging key today",
        "Brief: see the plan\n- [ ] decision: squash or rebase",
        "Brief: see the plan\n### Decision/sign-off: squash or rebase",
        "Brief: see the plan\n(a) sign: the lease",
        "Brief: see the plan\ndecision:squash or rebase",
        "status: the billing is off, it needs a card",
        "note: please rotate the key",
        "pr: acme/app#3 waits for your approval",
        "summary: squash or rebase?",
        "sign: signed copy of the lease",
        "confirm: closed on Friday",
        "blocker: solved with a bigger disk",
        "blocker: none; the key is stale",
        "sign the terms: filed as acme/app#5",
        "needs: #12 merged",
        "Brief: see the plan\n- decision: squash or rebase the branch",
        "Brief: see the plan\n**Decision:** squash or rebase the branch",
    ],
)
@pytest.mark.parametrize("gap", ["\n\n", "\n\n\n", "\n\nBrief: see the plan\n\n"])
def test_a_label_that_asks_is_seen_below_a_blank_line_too(line, gap):
    ledger = _ledger(state=_ALL_DONE, open_questions=f"none{gap}{line}")
    got = classify_row(_row(), ledger=ledger)
    assert got["group"] == "needs_you"
    asked = line.removeprefix("Brief: see the plan\n")
    asked = asked.removeprefix("blocker: none (all merged)\n")
    assert " ".join(asked.split()) in got["reason"]
    assert triage.ledger_asks(ledger)  # what keeps the session from being closed


@pytest.mark.parametrize(
    "line",
    [
        "Brief: decide nothing here, see the plan",
        "closed: acme/app#12 https://github.com/acme/app/pull/13",
        "partial: acme/app#14 — the names are done",
        "needs-deploy: acme/app — the new page",
        "Lane: signatures and approvals",
        "Last result: the choice of colours is on the page",
        "decision: none",
        "blockers: none left",
        "question: n/a",
        "blocker: fixed in #12, CI green",
        "sign: done",
        "decision: filed as manual-task acme/app#15",
        "Last result (2026-01-01): the page loads on a phone",
        "tests: 214 passed, 2 skipped",
        "blocker: resolved",
        "blockers: 0",
        "blockers: none known",
        "approval: granted, #12 merged",
        "waiting on: nobody",
        "question: already answered",
        "blocker: none\nneeds: nothing\nbranch: main",
        "closed: acme/app#12\nnoissue: acme/app#13\nside-effects: a scratch folder",
        "Brief: see the plan\n- branch: main",
        "partial: acme/app#14 — the filter waits on acme/lib#2",
        "resume: ```\ndecision: x\n```",
    ],
)
def test_a_label_that_tells_still_asks_nothing(line):
    ledger = _ledger(state=_ALL_DONE, open_questions=f"none\n\n{line}")
    assert classify_row(_row(), ledger=ledger)["group"] == "safe_to_close"


def test_an_ask_under_a_label_hides_no_other():
    ledger = _ledger(
        "## For Thor\n\nwipe the staging bucket today",
        state=_ALL_DONE,
        open_questions="none\n\nchoice: a table or a list\nsign: the lease\n\nneeds: a disk",
    )
    verdict = triage.from_ledger({}, ledger)
    assert "wipe the staging bucket" in verdict.reason
    texts = [ask.text for ask in verdict.asks]
    assert texts[1:] == ["choice: a table or a list", "sign: the lease", "needs: a disk"]


@pytest.mark.parametrize(
    "questions, asked",
    [  # one ask is told once, whichever reader finds it, and a longer one is another
        ("none\n\nThor: wipe prod today", ["Thor: wipe prod today"]),
        ("none\n\n\ndecision: a or b", ["decision: a or b"]),
        (
            "none\n\nsign: the lease amendment\nsign: the lease",
            ["sign: the lease amendment", "sign: the lease"],
        ),
        (
            "none\n\ncolour:\n- red\n- blue\ntest colour:\n- red\n- blue",
            ["colour:\n- red\n- blue", "test colour:\n- red\n- blue"],
        ),
        ("none\n\nfrom you:\n```\ngh auth login\n```", ["from you:\n(code)"]),
    ],
)
def test_each_ask_is_told_once(questions, asked):
    ledger = _ledger(state=_ALL_DONE, open_questions=questions)
    verdict = triage.from_ledger({}, ledger)
    assert [ask.text for ask in verdict.asks] == asked
    assert all(ask.said_at == verdict.said_at for ask in verdict.asks)


def test_the_labels_are_read_in_a_moment():
    import time

    for text in (
        "one open " * 20_000,
        "sign: a (" * 20_000,
        "sign:\t" * 30_000,
        "> *" * 40_000,
        "sign: fixed in https://a" + "." * 3_900,
    ):
        began = time.process_time()
        triage._asked_under_a_label(text)
        triage._asked_under_a_label("\n".join(text.split(" ")))
        assert time.process_time() - began < 2
