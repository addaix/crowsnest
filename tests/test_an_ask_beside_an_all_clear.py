"""An all-clear never hides what is asked beside it, in a section for the owner, in a
closing sentence, or in the ledger's ``state``."""

from __future__ import annotations

import pytest

from crowsnest import tools
from crowsnest.triage import asks_in, classify_row


def _group(state="", *, free="", questions="none"):
    fields = {"state": state, "open_questions": questions}
    row = {"label": "w", "status": "idle"}
    return classify_row(row, ledger={"fields": fields, "free": free})["group"]


ASKS = [
    "## For Thor\n\nLane A: all merged.\n\n1. Rotate the staging key\n2. Pick a name",
    "**For Thor:** everything is merged. Two things remain: rotate the key, pick a name.",
    "## For Thor\n\nNothing blocking. When you have a minute, pick a name: atlas or orbit.",
    "## For Thor\n\nAll merged; approve acme/app#12.",
    "## For Thor\n\nEverything is done, one yes: acme/app#12.",
    "**For Thor:** all merged, please pick a name.",
    "For Thor: lane A is in and the work is done. Which name?",
    "## For Thor\n\nEverything is done. The report is at https://example.org/r.",
    "Everything is landed, the only thing waiting on you is the yes for acme/app#12.",
    "All merged, waiting on you for acme/app#12.",
    "## For Thor\n\nAll merged. #12 is green, review it.",
    "## For Thor\n\nAll merged. #12 is ready to merge.",
    "## For Thor\n\nAll merged, once you approve acme/app#12.",
    "All merged; blocked on Thor for the staging key.",
    "The work is done, it only needs you to press Approve in acme/app#12.",
    "## For Thor\n\nAll merged. Run this on the Mac:\n\n```\nmake ship\n```",
    "## For Thor\n\nAll merged.\n```\nmake ship\n```",
    "## For Thor\n\nAll merged. Merge acme/app#12 (CI green).",
    "## For Thor\n\nAll merged. Check the deployed page on a phone.",
    "## For Thor\n\nAll merged. Delete the merged branch.",
    "## For Thor\n\nAll merged. Publish 1.0 (tests passed).",
    "## For Thor\n\nAll merged. Go live.",
    "## For Thor\n\nAll merged.\n- [ ] close acme/app#12 as done",
    "Needs you: all merged; merge #12 (green).",
    "All merged. manual-task: publish the fixed page.",
    "Waiting on your yes for acme/app#12.",
    "Merged two. Please approve acme/app#12.",
    "**For Thor:** Nothing: please send me the token",
]


@pytest.mark.parametrize("text", ASKS)
def test_what_is_asked_beside_an_all_clear_is_told_and_kept(text):
    assert asks_in(text)
    assert _group("done — PR #3 merged", free=text) == "needs_you"
    assert _group(free=text) == "needs_you"


@pytest.mark.parametrize(
    "text",
    [
        "## For Thor\n\nNothing blocking.",
        "## For Thor\n\n- Nothing blocking.",
        "## For Thor\n\nAll merged. #12 landed, CI green.",
        "**For Thor:** everything is merged.",
        "## For Thor\n\nAll merged. PR #12 merged, #13 closed.",
        "## For Thor\n\nLane A: all merged.\nLane B: all landed.",
        "For Thor: all done, nothing outstanding.",
        "All merged. Nothing is waiting on you.",
        "**For Thor:** all merged. No action needed.",
        "**For Thor:** All merged. No open PRs.",
        "**For Thor:** all merged. Tests: 812 passed, 0 failed.",
        "**For Thor:** all merged. Deployed to production.",
        "**For Thor:** all merged. This session can be archived.",
        "**For Thor:** all merged. write-back: none.",
        "**For Thor:** all merged. Merge conflicts fixed, test suite green.",
    ],
)
def test_an_all_clear_with_reports_alone_still_asks_nothing(text):
    assert asks_in(text) == []


STATES_THAT_ASK = [
    "PR #3 merged. Should I delete the old bucket?",
    "one question: squash or rebase?",
    "one question: squash or rebase",
    "merged; Thor to rotate the staging key",
    "merged. Please rotate the key.",
    "PR #14 ready for review",
    "PR #14 up for review",
    "report published, pick an option",
    "report ready, tell me which option",
    "merged; your yes on acme/app#12 is what it takes",
    "merged. Question for Thor: keep the old bucket",
    "merged; you can delete the bucket now",
    "merged; say yes and I deploy",
    "merged; two questions below",
    "merged\n- pick a name",
    "merged\n- **Pick a name**",
    "merged\n- [ ] confirm the price",
    "merged (pick a name)",
    "merged. Rotate the staging key",
    "merged. Thor: rotate the key",
    "merged, over to you",
    "merged; shall I deploy",
    "#14 is green, merge it",
    "merged; delete the old bucket?!",
]


@pytest.mark.parametrize("said", STATES_THAT_ASK)
def test_a_done_state_that_asks_is_not_safe_to_close(said, tmp_path):
    assert _group(f"done — {said}") == "unclassified"
    assert _group(f"all merged; {said}") == "unclassified"
    with pytest.raises(ValueError, match="reads as unfinished"):
        tools.archivable(
            said,
            ledger_dir=tmp_path,
            store={},
            session={"session_id": "s1", "name": "w"},
            gh=lambda *a, **k: None,
            gh_claims_store={},
        )


@pytest.mark.parametrize(
    "said",
    [
        "PR #3 merged; regressions? none.",
        "merged; one question settled in #14, two decisions recorded",
        "landed what was asked in Thor's note",
        "merged, see https://example.org/x?tab=1&y=2",
        "the decision log landed, the review page released",
        "13 PRs merged, two asks answered",
        "implemented your decision (option B)",
        "merged per your ok",
        "addressed your review comments",
        "merged; you can now pass --foo",
        "merged, as you can see on the page",
        "one ask: answered in #14",
        "merged; regressions? no new ones",
        "#12 merged: confirm dialog before delete",
        '"please wait" spinner fixed',
    ],
)
def test_a_done_state_that_only_reports_is_still_safe_to_close(said):
    assert _group(f"done — {said}") == "safe_to_close"


@pytest.mark.parametrize(
    "text",
    [
        "Paste this:\n````\n" + "x = 1\n" * 2_000 + "````",
        "_" * 9_000 + " (x)",
        "*" * 9_000,
        "- " * 9_000,
        "[ " * 9_000 + "merge",
        ": ".join(["nothing left"] * 2_000),
        " - ".join(["lane A: all merged"] * 2_000),
        "no " * 9_000,
        "please " * 5_000,
    ],
    ids=range(9),
)
def test_a_long_text_beside_an_all_clear_is_read_in_a_moment(text):
    import time

    began = time.monotonic()
    asks_in(f"## For Thor\n\nAll merged. {text}")
    _group(f"done: {text[:7_900]}")
    assert time.monotonic() - began < 3
