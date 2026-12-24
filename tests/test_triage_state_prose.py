"""A ledger ``state`` written as a sentence needs the evidence a status word needs."""

import pytest

from crowsnest.triage import from_ledger


def _verdict(state, free="", **fields):
    return from_ledger({}, {"fields": {"state": state, **fields}, "free": free})


@pytest.mark.parametrize(
    "state",
    [
        "in progress: lane A all merged; lane B still running",
        "all merged, but the docs PR is a draft",
        "two of three all landed; #13 awaits review",
        "nothing outstanding on main\nnow working on #14",
        "done: all merged; #12 still open",
        "everything done; the deploy needs the user",
        "work is done; the fix is in stash@{0}",
        "all merged\n\nlane B is still running",
        "lane B pending; lane A all merged",
    ],
)
def test_a_state_that_mixes_done_and_unfinished_work_is_not_safe_to_close(state):
    assert _verdict(state) is None


@pytest.mark.parametrize(
    "state",
    [
        "in progress: lane A all merged; lane B still running",
        "lane B pending; lane A all merged",
        "all merged\n\nlane B is still running",
    ],
)
def test_an_all_clear_the_state_takes_back_is_not_given_again_by_a_section(state):
    """The section's date is the file's last write, which would make it look fresh."""
    assert _verdict(state, "### 2026-01-05 lane A\nnothing outstanding\n") is None


def test_a_status_word_with_an_all_clear_keeps_its_verdict_and_reason():
    """A blank line ends a status word's evidence, as it did."""
    verdict = _verdict("done: all merged\n\nlane B still running")
    assert (verdict.group, verdict.reason) == ("safe_to_close", "all merged")


@pytest.mark.parametrize(
    "state, reason",
    [
        ("all merged", "all merged"),
        ("last round finished: PR 5; nothing open", "nothing open"),
        ("work is complete, no open PRs, no branch left", "work is complete"),
        ("everything merged; the red is filed as #12", "everything merged"),
    ],
)
def test_a_state_whose_sentence_is_borne_out_reads_as_before(state, reason):
    verdict = _verdict(state)
    assert (verdict.group, verdict.source) == ("safe_to_close", "ledger:state")
    assert verdict.reason == reason


def test_an_unfinished_state_does_not_withdraw_an_older_request():
    free = (
        "## For the user\npick a name for the package\n\n"
        "### 2026-01-05 lane A\nmerged it\n"
    )
    verdict = _verdict("lane A all merged; lane B running", free, open_questions="none")
    assert verdict.group == "needs_you"
    assert _verdict("all merged", free, open_questions="none").group == "safe_to_close"


@pytest.mark.parametrize(
    "state",
    [
        "almost all merged",
        "nearly everything done",
        "everything merged? no",
        "all merged, right?",
        "if all merged, close me",
        "two of three all landed",
        "3 of the 4 lanes all merged",
        "all merged; lane B under way",
        "all merged; lane B underway",
        "all merged; #14 has conflicts",
        "all merged; #14 conflicts with main",
        "all merged; deploying",
        "done — PR #12 merged, rebasing #14",
        "done — PR #12 merged; publishing.",
        # an all-clear that is hedged is not mended by a second one, nor by a status word
        "almost all merged; nothing else is open",
        "if all merged, close me; nothing else is open",
        "if CI is green, all merged",
        "everything merged? nothing else is pending",
        "two of three all landed; nothing else is left",
        "done — almost all merged",
        "done: all merged? no",
        "done — if all merged, close me",
        "done — two of three merged",
        "done — 2 out of the 5 landed",
        "when all merged, close me",
        "assuming all merged, close me",
        "hopefully all merged",
        "all merged, if CI passes",
        "goal: all merged",
        # in conflict
        "all merged; conflicts on #14",
        "all merged; #14: conflicts",
        "all merged; #14 is conflicted",
        "all merged; the docs PR conflicts",
        "done — resolved #14, conflicts on #15",
        "done — not all conflicts resolved",
        # in hand, wherever the clause names it
        "all merged; rebasing lane B",
        "all merged; testing whether it works",
        "all merged; #14 rebasing",
        "all merged; CI building",
        "all merged - rebasing #14",
        "all merged: rebasing #14",
        "all merged\n- **rebasing** #14",
        "all merged; lane B ongoing",
        "all merged; deploy started",
        "all merged; writing the docs",
        "all merged; uploading the finished video",
        "all merged; building on the page #12 added",
        # a "no" answers its own clause alone
        "done — no PRs, deploy pending",
        "done — no deploy, release pending",
        "all merged; no issues, builds pending",
        "done — no manual step, deploy needed",
        "all merged; no blockers and deploy pending",
        "done — PR merged with no changes, release needed",
        "done — resolved 3 conflicts, conflicts on #15",
        "done — conflicts with open, pending resolved",
        "done — merged #12; no deploy pending approval",
        "done — merged; no release pending CI",
        "all merged; no deploy waiting on CI",
        "done — no build pending on #13",
        "all merged; no deploy scheduled",
        "done — merged #12, landing #13",
        "all merged; landing the last PR",
        "all merged; rebasing #14 now #12 merged",
        "all merged; testing before it is done",
        "all merged; uploading my finished video",
    ],
)
def test_a_hedged_or_asked_all_clear_and_work_under_way_are_not_done(state):
    assert _verdict(state) is None
    assert _verdict(state, "### 2026-01-05 lane A\nnothing outstanding\n") is None


@pytest.mark.parametrize(
    "state",
    [
        "all merged, but the docs PR is a draft",
        "PR #12 is still open",
        "waiting for the review of #12",
    ],
)
def test_a_section_does_not_say_done_for_a_state_that_says_it_is_not(state):
    assert _verdict(state, "### 2026-01-05 lane A\nnothing outstanding\n") is None


@pytest.mark.parametrize("state", ["", "lane A", "notes on the parser"])
def test_a_state_that_says_nothing_of_the_kind_leaves_the_section_read(state):
    verdict = _verdict(state, "### 2026-01-05 lane A\nnothing outstanding\n")
    assert (verdict.group, verdict.source) == ("safe_to_close", "ledger:last section")


@pytest.mark.parametrize(
    "state",
    [
        "done — merged, no conflicts, tests pass",
        "done — merge conflicts resolved, #12 merged",
        "done — the build is green",
        "done — the test of the build passed, tested on staging",
        "all merged, see https://x.example/runs?id=4",
        "both lanes all merged",
        "done — merged, no conflicts with main",
        "done — conflicts with main resolved, #12 merged",
        "done — resolved the conflicts with main and merged #12",
        "all merged; #14 conflicts resolved",
        "done — no PR in conflict",
        "all merged; nothing underway",
        "done — no deploy under way",
        "done — finished deploying",
        "done — testing #12 passed",
        "done — merged #12; landing page updated",
        "all merged; testing done",
        "all merged; testing: green",
        "all merged; cleaning up done",
        "all merged; testing confirmed the fix",
        "all merged; monitoring added",
        "done — #12 testing guide landed",
        "done — PR building the docs index merged",
        "done — no deploy pending",
        "done — no migration under way",
        "done — resolved 3 conflicts, merged #12",
        "done — rebased, resolved two conflicts, merged",
        "done — conflicts in triage.py and report.py resolved, merged",
        "done — handled the conflicts, merged",
        "done — migrating the store is finished",
        "done — three of three merged",
        "done — queue of 10 done, every PR merged",
        "done — cap of 20 reached; every PR merged",
        "done — #12 merged with its release run started; #13 merged",
        "each of the three lanes all merged",
        "checked whether it holds, all merged",
    ],
)
def test_words_of_finished_work_still_read_as_done(state):
    assert _verdict(state).group == "safe_to_close"


def test_a_state_too_long_to_read_bears_nothing_out_and_costs_nothing():
    import time

    started = time.monotonic()
    assert _verdict("all merged, " + "no a, " * 8_000) is None
    assert _verdict("done — " + "no a, " * 8_000) is None
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    "line", ["state: all merged; lane B under way", "state: done; lane B running"]
)
def test_a_state_line_in_the_notes_is_read_as_the_field_is(line):
    free = f"### 2026-01-05 lane A\n{line}\nnothing outstanding\n"
    assert _verdict("", free) is None


def test_a_hedged_state_does_not_withdraw_an_older_request():
    free = "## For the user\npick a name\n\n### 2026-01-05 lane A\nran the tests\n"
    fields = {
        "state": "almost all merged; nothing else is open",
        "open_questions": "none",
    }
    verdict = from_ledger({}, {"fields": fields, "free": free, "updated_at": 0})
    assert (verdict.group, verdict.reason) == ("needs_you", "pick a name")


def test_a_hedge_does_not_change_which_texts_are_asks():
    from crowsnest.triage import asks_in

    errand = "blocked on the user to rotate the key."
    assert asks_in(f"{errand}\n\n**For the user:** all merged, unless you object.") == [
        errand
    ]
    assert asks_in("**For the user:** all merged, once CI was green.") == []


def test_a_section_ends_above_the_blank_and_quote_lines_before_a_heading():
    from crowsnest.triage import asks_in

    free = "## For the user\npick a name\n>\n\n> # Notes\nran the tests\n"
    assert asks_in(free) == ["pick a name"]


def test_a_long_run_of_quote_marks_is_read_in_linear_time():
    import time

    from crowsnest.triage import asks_in

    started = time.monotonic()
    assert asks_in(">\n" * 20_000) == []
    assert asks_in("> \n" * 20_000 + "\n**For the user:** pick a name.") == [
        "pick a name."
    ]
    (ask,) = asks_in("**For the user:** pick a name.\n" + ">\n" * 20_000)
    assert ask.startswith("pick a name.")
    assert time.monotonic() - started < 5


def test_a_request_under_blank_lines_and_a_dated_heading_is_dated_by_it():
    from datetime import datetime, timezone

    free = "merged\n\n> \n\n### 2026-01-05 — Open for the user\npick a name\n"
    at = datetime(2026, 2, 1, tzinfo=timezone.utc).timestamp()
    verdict = from_ledger({}, {"fields": {}, "free": free, "updated_at": at})
    assert (verdict.group, verdict.said_at) == ("needs_you", "2026-01-05")


@pytest.mark.parametrize(
    "evidence",
    [
        "PR #12 merged after its gate passed",
        "merged after their gates passed",
        "all landed after CI went green, nothing pending",
        "the repo was made public after a privacy review",
        "released after its last audit",
        "made public after a privacy review",
        "#12 merged after #11 landed; released",
        "the token has read-only access",
        "read-only access",
        "the log is append-only",
        "nothing of mine uncommitted",
        "merged; nothing of mine is left behind",
        "merged, nothing of mine open.",
    ],
)
def test_a_word_that_only_looks_unfinished_takes_nothing_back(evidence):
    assert _verdict(f"done: {evidence}").group == "safe_to_close"


@pytest.mark.parametrize(
    "evidence",
    [
        "done after the review",
        "only the docs are done",
        "not merged yet",
        # a plan, or a wait
        "#12 can be merged after a review",
        "#12 ready, merged after the review",
        "gets merged after the review",
        "to be released after the audit",
        "if #11 is fine, merged after the review",
        "#12 merged after CI passes",
        "#12 merged after the gate is green",
        "#12 merged after your review",
        "#12 merged after the owner's review",
        "published after the next review",
        "merged after the review of #13 comes in",
        "deployed after the review and before the audit",
        # what stands beside the "after" is still read
        "merged after the failed build passed",
        "#12 merged after its gate passed, #13 after the review",
        "merged after the draft landed",
        "closed after #11 landed, reopened",
        # a plan said elsewhere in the evidence
        "#12 should get\n  merged after the review",
        "#12 can be\nmerged after the review",
        "#12 is ready for review; merged after the review",
        "#12 is ready. Merged after the review",
        "merged after the review, if it goes well",
        "- [ ] #13 merged after the review",
        "#13 soon merged after the review",
        "released after the upcoming audit",
        "released after the planned review",
        "goal: #13 merged after #12 landed",
        "#12 merged, then #13 merged after CI passed",
        "#13 merged after CI has passed",
        "#13 merged after its gate passed, assuming the others agree",
        "unclear whether #13 merged after its gate passed",
        "please have #13 merged after its gate passed",
        # none of it, or a part
        "one PR merged after its gate passed",
        "most merged after the review",
        "none merged after the review",
        "nothing landed after the audit",
        "no PR merged after the review",
        "#12 and #13 weren't merged after the review",
        "it wasn\u2019t merged after the review",
        "#12 merged, the rest merged after the review",
        "half merged after the review",
        # an open PR is pushed to, and may be closed with its work lost
        "#12: fixes pushed after the review",
        "#12 pushed after the rebase",
        "#12 closed after the review, work lost",
        # a part, not a kind of access
        "main-thread-only part merged",
        "main-thread-only path works",
        "the read-only half merged",
        "docs-only part merged",
        "read only the first half",
        "backend-only",
        # something of mine is left
        "nothing of mine uncommitted but the notes",
        "nothing of mine merged",
        "nothing of mine kept",
        "no of mine open",
        "#13 is mine",
        "nothing lost, mine uncommitted",
        "nothing of mine left to merge",
    ],
)
def test_the_same_words_about_unfinished_work_still_take_it_back(evidence):
    for state in (f"done: {evidence}", f"safe_to_close \u2014 all pushed. {evidence}"):
        assert _verdict(state) is None


def test_a_long_run_of_afters_is_read_in_a_moment():
    import time

    from crowsnest.triage import _obstacle

    started = time.monotonic()
    _obstacle(("merged after a b c d " * 400)[:8_000])
    _obstacle(("merged after a b passed, " * 400)[:8_000])
    assert time.monotonic() - started < 2


def test_a_plan_beside_an_all_clear_written_as_a_sentence_is_read_too():
    assert _verdict("ready, nothing outstanding, merged after the review") is None
