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
    "Needs you: all merged. Merge acme/app#12.",
    "Needs you: all merged.\n- rotate the staging key",
    "manual-task: all merged. Rotate the staging key.",
    "CI green, waiting on your yes for acme/app#12.",
    "Review done, waiting on your yes for acme/app#12.",
    "## For Thor\n\nAll merged. Verify the deployed page on a phone.",
    "## For Thor\n\nAll merged. Tell Alice that #12 landed.",
    "## For Thor\n\nAll merged. Mark #12 as done.",
    "## For Thor\n\nAll merged. Now merge #12 (green).",
    "## For Thor\n\nAll merged. Merge **#12** (green).",
    "## For Thor\n\nAll merged. Merge https://example.org/pull/12 (green).",
    "## For Thor\n\nAll merged. Rotate the staging key:",
    "**For Thor:** Nothing: merge acme/app#12",
    "**For Thor:** none: could you send the token",
    "**For Thor:** none, waiting on your yes for #12",
    "**For Thor:** none. Can you send the token? It expires Friday.",
    "**For Thor:** all merged, #12 is live if the DNS record is right.",
    "**For Thor:** all merged, should #12 be closed.",
    "Waiting for your yes on acme/app#12.",
    "**For Thor:** " + ": ".join(["nothing left"] * 12) + ": the staging key",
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
        "**For Thor:** all merged. Tests pass.",
        "**For Thor:** all merged. Nothing to do.",
        "**For Thor:** all merged. Safe to close.",
        "**For Thor:** all merged. Worktree removed. Ledger updated.",
        "**For Thor:** all merged. Review passed.",
        "**For Thor:** all merged, unless you object.",
        "**For Thor:** all merged, nothing outstanding, the work is finished.",
        "## Needs the user\n- All merged.",
        "**For Thor:** none; confirm dialog landed",
        "**For Thor:** none. Let me know if anything looks off.",
        "Needs you: all merged.\n- #12 landed\n- #13 closed",
        "## Manual tasks\n\nAll merged.",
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
    "merged; send me the token",
    "report published, which do you prefer",
    "report published - which one do you want",
    "merged #3; merge #14",
    "merged. Can you delete the bucket",
    "merged; run the migration on the Mac",
    "merged\n1) pick a name",
    "merged, waiting on your ok",
    "merged; you can close the PR",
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
        "merged; you can close this session",
        "merged; you can archive this session",
        "deployed; you can view it at https://example.org/x",
        "merged on your ok",
        "recorded your decision in ADR 3",
        "your review addressed, merged",
        "#14: choose the account at spawn time",
        "report sent to Thor: all good",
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


KEY = "Blocked on Thor for the staging key."


@pytest.mark.parametrize(
    "above",
    [
        "## For Thor\n\nAll merged. The page looks fine.\n\n## Log",
        "If a hook needs your approval it now says so.",
        "Waiting on your yes for acme/app#12.",
        "Please confirm acme/app#12.",
        "CI green, waiting on you for acme/app#12.",
        "Needs you: all merged. Merge acme/app#12.",
    ],
)
def test_an_ask_told_whatever_stands_beside_it_stays_the_first(above):
    text = f"{above}\n\n{KEY}"
    assert asks_in(text)[0] == KEY
    row = {"label": "w", "status": "idle"}
    verdict = classify_row(row, ledger={"fields": {}, "free": text})
    assert verdict["reason"] == KEY and verdict["asks"][0]["text"] == KEY


@pytest.mark.parametrize(
    "none", ["None, but please skim the log.", "none; can you skim the log?"]
)
def test_a_none_that_asks_after_all_hides_no_other_ask(none):
    row = {"label": "w", "status": "idle"}

    def asks(questions, free=""):
        fields = {"state": "done, PR #3 merged", "open_questions": questions}
        found = classify_row(row, ledger={"fields": fields, "free": free})
        assert found["group"] == "needs_you"
        return [ask["text"] for ask in found["asks"]]

    assert asks(none) == [none]
    assert asks(f"{none}\n\nShould I delete it?") == ["Should I delete it?", none]
    assert asks(f"none\n\nThor: {none}") == [none]
    below = asks(none, "## For Thor\n\nRotate the staging key")
    assert below == ["Rotate the staging key", none]


@pytest.mark.parametrize("line", ["all merged; needs you\n", "waiting on your yes\n"])
def test_many_statements_beside_an_all_clear_are_read_in_a_moment(line):
    import time

    began = time.monotonic()
    asks_in(line * 700)
    assert time.monotonic() - began < 3


@pytest.mark.parametrize(
    "beside",
    [
        "Approuve le devis.",
        "Signe le contrat.",
        "Tu peux supprimer le dossier.",
        "\u00c0 toi de jouer.",
        "Merci de relire la page.",
        "Dis-moi quel nom.",
    ],
)
def test_a_line_that_may_ask_in_french_makes_the_message_new(beside):
    from crowsnest.repeats import ask_key

    ask = "The only thing waiting on you is acme/app#12."
    assert ask_key(f"Rebased.\n\n{ask}") and not ask_key(f"{beside}\n\n{ask}")


def _told(state, *, free="", questions="none"):
    fields = {"state": state, "open_questions": questions}
    row = {"label": "w", "status": "idle"}
    return classify_row(row, ledger={"fields": fields, "free": free})


def test_the_words_before_a_name_do_not_make_an_ask_a_lesser_one():
    left = "none\n\nLeft on your side for Thor: rotate the staging key."
    said = _told("done, PR #3 merged", questions=left)
    assert said["group"] == "needs_you" and "rotate the staging key" in said["reason"]
    free = "## Left after your review, for Thor\n\nRotate the key.\n\n"
    free += "## Log\n\nIt needs a human to sign in."
    assert "Rotate the key" in _told("", free=free, questions="")["reason"]


@pytest.mark.parametrize(
    "state, older",
    [("done: PR #14 merged", False), ("done: PR #14 ready for review", True)],
)
def test_a_done_state_that_asks_puts_the_latest_ask_first(state, older):
    """One that asks nothing withdraws the older ask; one that asks keeps it, after."""
    free = "## 2026-12-21\n\n**For Thor:** rotate the staging key.\n\n"
    free += "## 2026-12-23\n\nBlocked on Thor for the lease."
    said = _told(state, free=free)
    assert said["group"] == "needs_you" and "the lease" in said["reason"]
    assert any("staging key" in ask["text"] for ask in said["asks"]) is older
