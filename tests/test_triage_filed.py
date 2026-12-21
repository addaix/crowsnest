"""An ask the session filed as an issue is tracked there, not waiting on the person (#616)."""

from __future__ import annotations

import pytest

from crowsnest.triage import classify_row


def _ledger(free: str = "", **fields) -> dict:
    return {"free": free, "fields": {"open_questions": "", "state": "", **fields}}


def _group(free="", **fields) -> str:
    return classify_row({"label": "s", "status": "idle"}, ledger=_ledger(free, **fields))[
        "group"
    ]


DONE = "done — every PR merged, issues closed"

FILED = [
    (
        "## For Thor\n\n- rotate the key: filed as manual-task "
        "https://github.com/o/r/issues/191\n"
        "- approve the spend: filed as https://github.com/o/r/issues/192\n"
    ),
    (
        "For Thor: two asks, both filed as manual-task issues: o/r#191 (rotate the key) "
        "and o/r#192 (approve the spend).\n"
    ),
    (
        "## Needs you\n\n- o/r#191 manual-task: rotate the key\n"
        "- o/r#192 manual-task: approve the spend\n"
    ),
    (
        "Asks for Thor, filed as manual-task issues:\n"
        "- https://github.com/o/r/issues/191 rotate the key\n"
        "- https://github.com/o/r/issues/192 approve\n"
    ),
]


@pytest.mark.parametrize("free", FILED)
def test_a_done_session_whose_asks_are_all_filed_is_safe_to_close(free):
    assert _group(free, state=DONE) == "safe_to_close"


@pytest.mark.parametrize("free", FILED)
def test_filed_asks_without_a_done_state_are_not_called_finished(free):
    assert _group(free) != "safe_to_close"


def test_the_issues_own_case_is_safe_to_close():
    oq = "none (asks filed as manual-task: addaix/crowsnest#191, #192)"
    assert _group(state=DONE, open_questions=oq) == "safe_to_close"


def test_an_open_questions_field_of_filed_asks_is_answered():
    oq = "- rotate the key: filed as manual-task o/r#191\n- approve: filed as o/r#192"
    assert _group(state=DONE, open_questions=oq) == "safe_to_close"


@pytest.mark.parametrize(
    "free",
    [
        # one filed, one not: still asks
        "## For Thor\n\n- rotate the key: filed as o/r#191\n- approve the deploy today\n",
        # a PR for review is never filed
        "For Thor: filed PR o/r#12 for you to review.\n",
        "For Thor: please review https://github.com/o/r/pull/12 (filed as manual-task o/r#9)\n",
        # a filing word without an issue
        "For Thor: rotate the key; I filed it in my notes.\n",
        # an issue without a filing word
        "For Thor: decide o/r#191 (which backend).\n",
        # a mid-paragraph statement whose next sentence asks
        "Status: I filed o/r#5 as a manual-task for the key. Also need you to approve the deploy.\n",
        # a list item ending in a colon is an ask, not a lead-in
        "## For Thor\n\n- approve the deploy:\n- rotate: filed as o/r#1\n",
    ],
)
def test_a_request_not_wholly_filed_still_needs_the_person(free):
    assert _group(free, state=DONE) == "needs_you"


def test_an_open_questions_field_with_a_real_question_still_asks():
    oq = "- rotate the key: filed as o/r#191\n- which backend do you want?"
    assert _group(state=DONE, open_questions=oq) == "needs_you"


# round 1 of review


@pytest.mark.parametrize(
    "free",
    [
        "For Thor: filed o/r#5 as a bug, please decide the rollout.\n",
        "For Thor: filed o/r#5 — should I delete prod o/r#5?\n",
        "For Thor: I filed o/r#5 but cannot continue until you answer.\n",
        "For Thor: waiting on your answer in o/r#5 (filed as manual-task).\n",
        "For Thor: answer my question at https://github.com/o/r/issues/5#issuecomment-1 (filed)\n",
        "For Thor: not filed as manual-task, o/r#5 is unrelated: rotate the key yourself.\n",
        "For Thor: rotate the key, o/r#5 (not filed yet).\n",
        "For Thor: step #2 is filed: rotate the key on the server.\n",
        "For Thor: tracked in #12, merge it.\n",
        "For Thor: filed this morning; the deploy of o/r#5 is the next thing to run.\n",
        "Filed as manual-task: o/r#1\n- also approve the spend\n",
    ],
)
def test_round_one_asks_that_are_not_filed_still_need_the_person(free):
    assert _group(free, state=DONE) == "needs_you"


def test_an_open_questions_line_blocked_on_a_filed_issue_still_asks():
    oq = "- blocked: I filed o/r#5 but need your answer"
    assert _group(state=DONE, open_questions=oq) == "needs_you"
