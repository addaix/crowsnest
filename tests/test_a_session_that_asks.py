"""A session that still asks its owner something is never closed as finished, whatever it
said about being done: the ask is read off its ledger and off its last message.

Every case is a session with nothing unlanded, resting in a clean checkout, that said
``crowsnest archivable`` or wrote ``state: done`` -- so the ask alone keeps it.
"""

from __future__ import annotations

import pytest
from fixtures import assistant, user
from test_guard import (  # noqa: F401 -- fixtures
    LATER,
    _append,
    _call,
    _closing,
    _ctx,
    _worker,
    git_env,
    repo,
)

from crowsnest import guard, tools
from crowsnest.__main__ import _finished_page
from crowsnest.config import GuardSettings
from crowsnest.ledger import ledger_path, read_ledger, update_ledger
from crowsnest.resources import proposal
from crowsnest.triage import classify_row

AT = "2026-01-01T00:05:00Z"  # when it said it is done
AFTER = "2026-01-01T00:06:00Z"  # its last message
ASK = "Merged acme/app#3.\n\nThe only thing waiting on you is the yes for acme/app#12."


class Asker:
    """One finished-looking session, and every path that could close it."""

    def __init__(self, checkout, tmp_path):
        self.tmp_path = tmp_path
        self.folder = tmp_path / "ledgers"
        self.claims = {}
        self.s = _worker(checkout, tmp_path, 1, name="w")
        _append(self.s, user("go", at="2026-01-01T00:00:30Z"))

    def writes(self, **fields):
        update_ledger("w", ledger_dir=self.folder, **fields)

    def notes(self, text):
        self.writes(state="working")
        page = ledger_path("w", ledger_dir=self.folder)
        page.write_text(page.read_text() + f"\n{text}\n")

    def says_archivable(self, *, recorded=""):
        _append(self.s, _call("crowsnest archivable 'PR #3 merged'", at=AT))
        tools.archivable(
            "PR #3 merged",
            recorded=recorded,
            ledger_dir=self.folder,
            store=self.claims,
            session={"session_id": self.s.session_id, "name": "w"},
            gh=lambda *a, **k: None,
            gh_claims_store={},
        )
        self.claims[self.s.session_id]["at"] = AT  # the fixture's clock

    def ends_with(self, text):
        _append(self.s, assistant(text, at=AFTER))

    def ctx(self):
        page = read_ledger("w", ledger_dir=self.folder)
        verdict = classify_row({"label": "w", "status": "idle"}, ledger=page)
        ctx = _ctx(
            claims=self.claims,
            ledger_dir=self.folder,
            verdicts={self.s.session_id: {**verdict, "said_at": AT}},
            touched_cache=self.tmp_path / "c",
            prs=lambda slug, branch: [],
        )
        ctx.now = guard._epoch("2026-01-03T00:00:00Z")  # idle long enough for the reaper
        return ctx

    def why_kept(self):
        """Why each path keeps it; fails when one would close it or proposes to."""
        closed = []
        how = _closing(self.tmp_path, closed)
        settings = how["settings"]
        ctx = self.ctx()
        found = guard.finished(
            sessions=[self.s], ctx=ctx, settings=settings, words=lambda s: "words"
        )
        assert (found["archivable"], found["finished"], found["review"]) == ([], [], [])
        assert (found["command"], found["archive_command"]) == ("", "")
        reaped = guard.reap(apply=True, sessions=[self.s], ctx=self.ctx(), **how)
        why = reaped["plan"][0]["keep_because"]
        if self.claims:
            mark = guard.archivable([self.s], ctx=self.ctx())[self.s.session_id]
            assert mark["archivable"] is False
            named = guard.close(
                [self.s.session_id],
                sessions=[self.s],
                ctx=self.ctx(),
                archivable=True,
                **how,
            )
            assert named["plan"][0]["keep_because"] == why == [mark["why"]]
        assert closed == []
        return "; ".join(why)


@pytest.fixture
def asker(repo, tmp_path):  # noqa: F811
    return Asker(repo, tmp_path)


def test_with_nothing_asked_it_closes(asker):
    """The control: the same session, asking nothing, is archivable and is reaped."""
    asker.writes(open_questions="none")
    asker.says_archivable()
    asker.ends_with("Merged acme/app#3. Nothing is waiting on you.")
    found = guard.finished(sessions=[asker.s], ctx=asker.ctx(), words=lambda s: "words")
    assert found["archivable"] == [asker.s.session_id]
    closed = []
    guard.reap(
        apply=True,
        sessions=[asker.s],
        ctx=asker.ctx(),
        **_closing(asker.tmp_path, closed),
    )
    assert closed == ["w"]


def test_a_claim_beside_an_open_question_is_kept(asker):
    asker.writes(open_questions="squash or rebase acme/app#12?")
    asker.says_archivable()
    assert asker.why_kept() == "its ledger asks the owner: squash or rebase acme/app#12?"


def test_a_claim_beside_a_section_for_the_owner_is_kept(asker):
    asker.notes("## For Thor\n\nPick a name for the package: atlas or orbit.")
    asker.says_archivable()
    assert "its ledger asks the owner: Pick a name" in asker.why_kept()


def test_a_question_written_after_the_claim_keeps_it(asker):
    asker.says_archivable()
    asker.writes(open_questions="delete the old bucket?")
    assert "its ledger asks the owner: delete the old bucket?" in asker.why_kept()


def test_a_last_message_that_asks_keeps_a_claimer(asker):
    asker.says_archivable()
    asker.ends_with(ASK)
    assert "its last message asks the owner: " in asker.why_kept()


def test_a_last_message_that_asks_keeps_a_session_whose_state_says_done(asker):
    asker.writes(state="done — PR #3 merged", open_questions="none")
    asker.ends_with(ASK)
    assert "its last message asks the owner: " in asker.why_kept()


def test_the_roster_check_reads_the_ledger_the_claim_names(asker):
    """The roster's context holds no triage and no ledger folder: the claim says where."""
    asker.writes(open_questions="squash or rebase?")
    asker.says_archivable()
    ctx = _ctx(claims=asker.claims, touched_cache=asker.tmp_path / "c")
    ctx.now = guard._epoch(LATER)
    mark = guard.archivable([asker.s], ctx=ctx)[asker.s.session_id]
    assert mark == {
        "archivable": False,
        "why": "its ledger asks the owner: squash or rebase?",
    }


@pytest.mark.parametrize("said, asks", [("All landed.", False), (ASK, True)])
def test_a_last_message_that_asks_is_not_even_for_review(asker, said, asks):
    """A ledger that says nothing is for review, and once old proposed for closing; one
    whose session asks is neither."""
    asker.writes(open_questions="none")
    asker.ends_with(said)
    found = guard.finished(sessions=[asker.s], ctx=asker.ctx(), words=lambda s: "words")
    sid = asker.s.session_id
    assert found["finished"] == []
    assert (found["review"], found["asking"]) == (([], [sid]) if asks else ([sid], []))
    old = GuardSettings(resources=True, propose_idle_days=1)
    command = proposal(found, {}, old, sessions=[asker.s])["command"]
    assert (sid in command) is not asks


def test_a_last_message_that_cannot_be_read_keeps_the_session(asker, monkeypatch):
    def broken(session):
        raise OSError("no such disk")

    monkeypatch.setattr(guard, "_last_message_asks", broken)
    asker.writes(open_questions="none")
    asker.ends_with("All landed.")
    found = guard.finished(sessions=[asker.s], ctx=asker.ctx(), words=lambda s: "words")
    assert (found["finished"], found["review"]) == ([], [])
    assert "could not be read" in found["plan"][0]["keep_because"][0]


@pytest.mark.parametrize(
    "said",
    [
        ASK,
        "## For Thor (acme/app#12)\n\nPick a name: atlas or orbit.",
        "Waiting on you for acme/app#12:\n\n- pick a name",
        "Waiting on you to delete the old bucket so acme/app#12 can go.",
        "Waiting on you for acme/app#12 & #13.",
    ],
)
def test_an_ask_about_what_was_recorded_keeps_it_too(asker, said):
    """Telling an ask that is all recorded from one that adds to it lost real asks."""
    asker.says_archivable(recorded="acme/app#12")
    asker.ends_with(said)
    assert "its last message asks the owner: " in asker.why_kept()


def test_a_claim_taken_back_by_a_prompt_and_then_an_ask_is_kept(asker):
    asker.says_archivable(recorded="acme/app#12")
    _append(asker.s, user("go on with #12", at="2026-01-01T00:05:30Z"))
    asker.ends_with(ASK)
    assert "it was prompted after it said it can be archived" in asker.why_kept()


def test_the_page_a_person_reads_shows_who_asks(asker):
    asker.writes(open_questions="none")
    asker.ends_with(ASK)
    found = guard.finished(sessions=[asker.s], ctx=asker.ctx(), words=lambda s: "words")
    assert found["asking"] == [asker.s.session_id]
    page = _finished_page(found)
    assert "Asks you (kept until you answer):" in page
    assert "The only thing waiting on you is the yes for acme/app#12" in page
