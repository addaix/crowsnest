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
