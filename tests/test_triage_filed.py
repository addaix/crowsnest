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
        "- approve the spend: filed as manual-task https://github.com/o/r/issues/192\n"
    ),
    (
        "For Thor: both asks filed as manual-task issues: o/r#191 (rotate the key) "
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
    oq = (
        "- rotate the key: filed as manual-task o/r#191\n"
        "- approve: filed as manual-task o/r#192"
    )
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


# round 2 of review


@pytest.mark.parametrize(
    "free",
    [
        "For Thor: filed o/r#5 for the key, and rotate the DNS token today.\n",
        "For Thor: filed o/r#5 for the key then rotate the DNS token.\n",
        "For Thor: filed o/r#5 for the key \u2014 pay the invoice too.\n",
        "For Thor: Manual-task: rotate the AWS key, context in o/r#5\n",
        "For Thor: to be filed as manual-task in o/r#5\n",
        "For Thor: Filed nothing, rotate the key per o/r#5\n",
        "For Thor: without it filed in o/r#5 the deploy stalls\n",
        "## For Thor\n\n- rotate: filed as o/r#1\n**Sign the DPA today**\n",
        "## For Thor\n\nAsks filed as manual-task:\n- o/r#1 rotate\n\n- o/r#9 compare o/r#10\n",
        "For Thor: change the colour to #123 filed\n",
    ],
)
def test_round_two_asks_that_are_not_filed_still_need_the_person(free):
    assert _group(free, state=DONE) == "needs_you"


def test_a_filed_first_paragraph_does_not_hide_the_questions_after_it():
    oq = "- rotate key: filed as manual-task o/r#5\n\n- should I delete the prod bucket?"
    assert _group(state=DONE, open_questions=oq) == "needs_you"


def test_a_filed_answer_does_not_withdraw_an_older_request():
    free = (
        "## For Thor\n\nApprove the spend for the new box.\n\n## Later\n\nWrote notes.\n"
    )
    oq = "- rotate key: filed as manual-task o/r#5"
    assert _group(free, state=DONE, open_questions=oq) == "needs_you"


@pytest.mark.parametrize(
    "line",
    [
        "a" * 10_000,
        "-" * 10_000,
        "#1 " * 3_000,
        "filed " * 2_000,
        "o/r" + "/r" * 3_000 + "#1",
        "- rotate: filed as " + "o/r#1, " * 1_500,
    ],
)
def test_a_long_line_is_read_in_linear_time(line):
    import time

    from crowsnest.triage import _all_filed

    began = time.perf_counter()
    _all_filed(line)
    assert time.perf_counter() - began < 0.25


# round 3 of review


@pytest.mark.parametrize(
    "oq",
    [
        "### Not filed yet\n- o/r#3 rotate the key",
        "## Wipe the prod bucket today\n- dns: filed as manual-task o/r#3",
        "## You must do these before Friday (filed as manual-task)\n- o/r#3",
        "- rotate key: filed as manual-task o/r#5\n\nThor: wipe prod today",
        "- rotate key: filed as manual-task o/r#5\n\nNext: delete the prod bucket today",
        "rotate the key: filed as manual-task o/r#5 (and pay the 400 EUR invoice)",
    ],
)
def test_round_three_asks_in_the_field_still_need_the_person(oq):
    assert _group(state=DONE, open_questions=oq) == "needs_you"


@pytest.mark.parametrize(
    "free",
    [
        "For Thor: rotate the key: filed o/r#5 (and pay the 400 EUR invoice)\n",
        "For Thor: prod login is broken: tracked as o/r#5\n",
        "## For Thor\n\n- rotate the key: filed as o/r#5\n",
    ],
)
def test_only_manual_task_issues_track_an_ask(free):
    assert _group(free, state=DONE) == "needs_you"


def test_a_long_paragraph_of_statements_is_read_once(monkeypatch):
    from crowsnest import triage

    calls = []
    real = triage._all_filed
    monkeypatch.setattr(triage, "_all_filed", lambda text: calls.append(1) or real(text))
    free = "## For Thor\n\n" + "- o/r#1 manual-task " * 200 + "\n"
    _group(free, state=DONE)
    assert len(calls) <= 3  # once per paragraph, not once per statement


# the check of round 3's fixes


@pytest.mark.parametrize(
    "oq",
    [
        "## Manual tasks\n- #1 wipe the prod bucket\n- #2 pay the invoice",
        "Manual tasks:\n- #1 wipe the prod bucket",
        "**Manual tasks**\n- wipe the prod bucket: #1",
        "## Manual-task: wipe the prod bucket today\n- o/r#1 backups",
        "- rotate: filed as manual-task o/r#1 (wipe the prod bucket too)",
    ],
)
def test_a_list_under_a_manual_tasks_heading_still_asks(oq):
    assert _group(state=DONE, open_questions=oq) == "needs_you"


@pytest.mark.parametrize(
    "oq",
    [
        "## Manual-task: wipe the prod bucket today\n- rotate: filed as manual-task o/r#1",
        "**Wipe the prod bucket (manual-task)**\n- rotate: filed as manual-task o/r#1",
        "Wipe the prod bucket, manual-task:\n- rotate: filed as manual-task o/r#1",
        "## Filed manual-task: wipe the prod bucket today\n- o/r#1 backups",
    ],
)
def test_a_heading_that_asks_is_not_a_lead_in(oq):
    assert _group(state=DONE, open_questions=oq) == "needs_you"


@pytest.mark.parametrize(
    "head",
    [
        "## Filed manual-task wipe prod today",
        "## Filed manual-task \u2014 wipe prod today",
        "## Wipe the prod bucket today (filed manual-task issues)",
        "## Wipe prod today, filed manual-task issues below",
        "**Filed manual-task issues, wipe prod today**",
        "**Filed manual-task issues** wipe prod today:",
        "Wipe prod today, filed manual-task issues:",
    ],
)
def test_only_a_closed_lead_in_carries(head):
    oq = head + "\n- o/r#1 backups"
    assert _group(state=DONE, open_questions=oq) == "needs_you"
    assert _group(f"## For Thor\n\n{oq}\n", state=DONE) == "needs_you"


@pytest.mark.parametrize(
    "head",
    [
        "Asks for Thor, filed as manual-task issues:",
        "**Filed as manual-task issues**",
        "## Tracked in manual-task issues",
        "Both asks filed as manual-task issues:",
    ],
)
def test_a_closed_lead_in_carries(head):
    oq = head + "\n- o/r#1 rotate the key\n- o/r#2 approve the spend"
    assert _group(state=DONE, open_questions=oq) == "safe_to_close"
