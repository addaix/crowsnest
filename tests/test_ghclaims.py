"""Claims on GitHub (ADR 0002), against a fake forge: nothing here reaches GitHub."""

from __future__ import annotations

import itertools
import json
from datetime import datetime, timedelta, timezone

import pytest

from crowsnest import ghclaims
from crowsnest.ghclaims import ClaimHeld, claim, claims_on, release, release_all

NOW = datetime(2026, 12, 4, 20, 0, tzinfo=timezone.utc)
ME = {
    "session_id": "11111111-aaaa",
    "name": "fixer",
    "account": "iqc",
    "link": "https://claude.ai/code/session_01Mine",
}
OTHER = {"session_id": "22222222-bbbb", "name": "other", "account": "twc", "link": ""}
URL = "https://github.com/o/r/issues/7"
ALLOW = {"repos": ["o/*"]}


def _status(name):
    """A status as GitHub's REST payload gives it, category and all."""
    started = name in ("In progress", "In review")
    return {"name": name, "category": "started" if started else "backlog"}


class Forge:
    """Enough of GitHub's REST API for one repository's issues and their comments."""

    def __init__(
        self, *, private=True, status="Backlog", state="open", statuses=True, moved_to=""
    ):
        self.private = private
        self.issue = {"number": 7, "title": "t", "state": state}
        if statuses:
            self.issue["status"] = _status(status)
        self.comments: list[dict] = []
        self.ids = itertools.count(100)
        self.calls: list[tuple] = []
        self.before_reread = None  # a hook to post a racing comment
        self.full_name = moved_to or "o/r"
        self.moved_to = moved_to  # transferred: writes by the old name get a 307

    login = "me"

    def __call__(self, method, path, body=None):
        path = path.replace("repos/O/R", "repos/o/r")  # GitHub ignores case
        self.calls.append((method, path, body))
        if self.moved_to:
            if path.startswith("repos/o/r") and method != "GET":
                raise ghclaims.ForgeError(f"gh api {method} {path}: gh: HTTP 307")
            path = path.replace(f"repos/{self.moved_to}", "repos/o/r")
        if path == "user":
            return {"login": self.login}
        if path == "repos/o/r":
            return {
                "full_name": self.full_name,
                "visibility": "private" if self.private else "public",
            }
        if path == "repos/o/r/issues/7" and method == "GET":
            return dict(self.issue)
        if path == "repos/o/r/issues/7" and method == "PATCH":
            if "status" in self.issue:
                self.issue["status"] = _status(body["status"])
            return dict(self.issue)
        if path == "repos/o/r/issues/7/comments" and method == "GET":
            if self.before_reread and self.comments:
                hook, self.before_reread = self.before_reread, None
                hook(self)
            return [dict(c) for c in self.comments]
        if path == "repos/o/r/issues/7/comments" and method == "POST":
            return self._add(body["body"])
        if path.startswith("repos/o/r/issues/comments/") and method == "PATCH":
            cid = int(path.rsplit("/", 1)[1])
            for c in self.comments:
                if c["id"] == cid:
                    c["body"] = body["body"]
                    return dict(c)
        if method == "GET":  # another repository: gh would fail on it
            raise ghclaims.ForgeError(f"gh api GET {path}: Not Found")
        raise AssertionError(f"unexpected call {method} {path}")

    def _add(self, body, login=None):
        cid = next(self.ids)
        c = {
            "id": cid,
            "body": body,
            "html_url": f"{URL}#issuecomment-{cid}",
            "user": {"login": login or self.login},
        }
        self.comments.append(c)
        return dict(c)

    def post_claim(self, me, *, until=None, state="claimed", login=None):
        doc = {
            "session": me["session_id"],
            "state": state,
            "at": ghclaims._iso(NOW),
            "until": ghclaims._iso(until or NOW + timedelta(hours=5)),
        }
        return self._add(ghclaims.render(doc, private=self.private, who=me), login)


def test_claim_posts_who_and_sets_the_status():
    forge, store = Forge(), {}
    out = claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    assert out["posted"] and out["status_set"]
    assert forge.issue["status"]["name"] == "In progress"
    (body,) = [c["body"] for c in forge.comments]
    assert "fixer" in body and "iqc" in body and "session_01Mine" in body
    assert ghclaims.parse_body(body)["session"] == ME["session_id"]
    assert store[ME["session_id"]]["claims"]["o/r#7"]["state"] == "claimed"


def test_a_public_repo_gets_the_session_id_and_nothing_else():
    forge = Forge(private=False)
    claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    (body,) = [c["body"] for c in forge.comments]
    assert ME["session_id"] in body
    for private in ("fixer", "iqc", "claude.ai", "session_01Mine"):
        assert private not in body


def test_an_unreadable_repo_posts_nothing():
    forge = Forge(private=True)

    def failing(method, path, body=None):
        if path == "repos/o/r":
            raise ghclaims.ForgeError("gh: offline")
        return forge(method, path, body)

    with pytest.raises(ghclaims.ForgeError):
        claim(URL, ME, **ALLOW, gh=failing, store={}, now=NOW)
    assert not forge.comments


def test_internal_is_not_private():
    forge = Forge(private=True)
    real = forge.__call__

    def internal(method, path, body=None):
        if path == "repos/o/r":
            return {"full_name": "o/r", "visibility": "internal", "private": True}
        return real(method, path, body)

    claim(URL, ME, **ALLOW, gh=internal, store={}, now=NOW)
    assert "claude.ai" not in forge.comments[0]["body"]


def test_another_live_claim_refuses_and_posts_nothing():
    forge = Forge()
    forge.post_claim(OTHER)
    with pytest.raises(ClaimHeld) as held:
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    assert held.value.holder["session"] == OTHER["session_id"]
    assert len(forge.comments) == 1


def test_a_stale_claim_blocks_nobody():
    forge = Forge(status="In progress")
    forge.post_claim(OTHER, until=NOW - timedelta(minutes=1))
    out = claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    assert out["posted"]


def test_a_released_claim_blocks_nobody():
    forge = Forge()
    forge.post_claim(OTHER, state="released")
    assert claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)["posted"]


def test_status_in_progress_with_no_claim_is_someone_unnamed():
    forge = Forge(status="In progress")
    with pytest.raises(ClaimHeld) as held:
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    assert held.value.holder["session"] == ""
    assert not forge.comments


def test_take_over_claims_anyway():
    forge = Forge()
    forge.post_claim(OTHER)
    out = claim(URL, ME, **ALLOW, take_over=True, gh=forge, store={}, now=NOW)
    assert out["posted"] and len(forge.comments) == 2


def test_claiming_again_renews_the_same_comment():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    later = NOW + timedelta(hours=20)
    out = claim(URL, ME, **ALLOW, gh=forge, store=store, now=later)
    assert len(forge.comments) == 1
    assert ghclaims.parse_body(forge.comments[0]["body"])["until"] == out["until"]
    assert out["status_set"], "a renewal remembers that this claim set the status"


def test_the_earlier_of_two_racing_claims_wins():
    forge = Forge()

    def other_posts_first(f):
        # The other session posted between our read and our post: an earlier id.
        f.comments.insert(0, {**f.post_claim(OTHER), "id": 1})
        f.comments.pop()

    forge.before_reread = other_posts_first
    with pytest.raises(ClaimHeld):
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    mine = [c for c in forge.comments if ME["session_id"] in c["body"]]
    assert ghclaims.parse_body(mine[0]["body"])["state"] == "released"
    assert forge.issue["status"]["name"] == "Backlog", "the loser sets no status"


def test_a_repo_not_allowed_is_kept_locally_and_github_is_untouched():
    forge, store = Forge(), {}
    out = claim(URL, ME, repos=["o/*"], never=["o/r"], gh=forge, store=store, now=NOW)
    assert not out["posted"] and out["checked"]
    assert not [c for c in forge.calls if c[0] != "GET"], "read, never written"
    assert store[ME["session_id"]]["claims"]["o/r#7"]["state"] == "claimed"
    out = claim(URL, ME, gh=forge, store={}, now=NOW)
    assert not out["posted"], "no repos configured posts nowhere"


def test_a_closed_issue_cannot_be_claimed():
    forge = Forge(state="closed")
    with pytest.raises(ValueError):
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)


def test_a_repo_without_statuses_still_gets_the_comment():
    forge = Forge(statuses=False)
    out = claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)
    assert out["posted"] and not out["status_set"]


def test_release_says_released_and_puts_the_status_back():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    out = release(URL, ME, gh=forge, store=store, now=NOW)
    assert out["status_reset"]
    assert forge.issue["status"]["name"] == "Todo"
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    assert "Released" in forge.comments[0]["body"]
    assert store[ME["session_id"]]["claims"]["o/r#7"]["state"] == "released"
    assert claims_on(URL, gh=forge, now=NOW)["holders"] == []


def test_release_leaves_a_status_github_moved_on():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    forge.issue["status"] = _status("In review")  # a PR was linked
    release(URL, ME, gh=forge, store=store, now=NOW)
    assert forge.issue["status"]["name"] == "In review"


def test_release_never_resets_a_status_it_did_not_set():
    forge, store = Forge(status="In progress"), {}
    claim(URL, ME, **ALLOW, take_over=True, gh=forge, store=store, now=NOW)
    release(URL, ME, gh=forge, store=store, now=NOW)
    assert forge.issue["status"]["name"] == "In progress"


def test_release_all_releases_every_live_claim_and_reports_failures():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    claim("o/other#1", ME, gh=forge, store=store, now=NOW)  # local only
    done = release_all(ME, gh=forge, store=store, now=NOW)
    assert sorted(d["target"] for d in done) == [
        "https://github.com/o/other/issues/1",
        URL,
    ]
    assert not [c for c in ghclaims.local_claims(store, now=NOW) if c["live"]]


def test_local_claims_expire_by_time():
    store = {}
    claim("o/other#1", ME, hours=1, gh=Forge(), store=store, now=NOW)
    assert ghclaims.local_claims(store, now=NOW)[0]["live"]
    assert not ghclaims.local_claims(store, now=NOW + timedelta(hours=2))[0]["live"]


def test_outside_a_session_claim_refuses():
    with pytest.raises(ValueError):
        claim(URL, {"session_id": ""}, **ALLOW, gh=Forge(), store={}, now=NOW)


def test_marker_round_trips_and_ignores_lookalikes():
    body = ghclaims.render(
        {"session": "s", "state": "claimed", "at": "a", "until": "u"}, private=False
    )
    marker = body.split("<!-- crowsnest-claim ", 1)[1].split(" -->", 1)[0]
    assert json.loads(marker) == {
        "v": 1,
        "session": "s",
        "state": "claimed",
        "at": "a",
        "until": "u",
    }
    assert ghclaims.parse_body("<!-- crowsnest-claim {not json} -->") is None
    assert ghclaims.parse_body('<!-- crowsnest-claim {"state": "claimed"} -->') is None


def test_a_name_cannot_inject_markdown_into_a_private_claim():
    body = ghclaims.render(
        {"session": "s", "state": "claimed", "at": "a", "until": "u"},
        private=True,
        who={"name": "x](https://evil)<!--", "account": "", "link": ""},
    )
    assert "](https://evil)" not in body and "<!--" not in body.split("<sub>")[0]


def test_parse_target_forms():
    assert ghclaims.parse_target("o/r#3").url == "https://github.com/o/r/issues/3"
    assert ghclaims.parse_target("https://github.com/o/r/pull/9").kind == "pull"
    with pytest.raises(ValueError):
        ghclaims.parse_target("not an issue")


def test_recover_finds_the_link_in_a_transcript(tmp_path):
    folder = tmp_path / "projects" / "-x"
    folder.mkdir(parents=True)
    sid = "abcdef12-3456"
    (folder / f"{sid}.jsonl").write_text(
        json.dumps({"type": "bridge-session", "bridgeSessionId": "cse_01Zed"}) + "\n"
    )
    found = ghclaims.recover(sid, homes=[tmp_path])
    assert found["link"] == "https://claude.ai/code/session_01Zed"
    with pytest.raises(KeyError):
        ghclaims.recover("../../etc", homes=[tmp_path])
    with pytest.raises(KeyError):
        ghclaims.recover("00000000-0000", homes=[tmp_path])


def test_a_local_only_claim_still_keeps_this_machines_sessions_apart():
    store = {}
    claim("o/other#1", OTHER, gh=Forge(), store=store, now=NOW)
    with pytest.raises(ClaimHeld) as held:
        claim("o/other#1", ME, gh=Forge(), store=store, now=NOW)
    assert "other" in str(held.value)
    assert "ledger" in str(held.value), "the refusal says what an agent can do"


def test_an_unexplained_status_on_a_quiet_issue_is_stale():
    forge = Forge(status="In progress")
    forge.issue["updated_at"] = ghclaims._iso(NOW - timedelta(hours=30))
    assert claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)["posted"]
    forge = Forge(status="In progress")
    forge.issue["updated_at"] = ghclaims._iso(NOW - timedelta(hours=2))
    with pytest.raises(ClaimHeld):
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)


def test_tick_renews_the_living_and_releases_the_dead():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, hours=24, gh=forge, store=store, now=NOW)
    claim("o/other#1", OTHER, gh=forge, store=store, now=NOW)  # local only
    early = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store, now=NOW)
    assert early["renewed"] == [] and early["released"] == [
        "https://github.com/o/other/issues/1"
    ]
    later = NOW + timedelta(hours=13)
    out = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store, now=later)
    assert out["renewed"] == [URL] and len(forge.comments) == 1
    until = ghclaims.parse_body(forge.comments[0]["body"])["until"]
    assert until == ghclaims._iso(later + timedelta(hours=24))
    gone = ghclaims.tick(set(), **ALLOW, gh=forge, store=store, now=later)
    assert gone["released"] == [URL]
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    assert forge.issue["status"]["name"] == "Todo"


def test_tick_lets_go_of_a_claim_taken_over():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    forge.post_claim(OTHER, until=NOW + timedelta(hours=30))  # on the owner's word
    later = NOW + timedelta(hours=13)
    out = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store, now=later)
    assert out["lost"] == [URL]
    entry = store[ME["session_id"]]["claims"]["o/r#7"]
    assert entry["state"] == "released" and "target" not in entry
    mine = ghclaims.parse_body(forge.comments[0]["body"])
    assert mine["state"] == "released", "a lost claim says so on GitHub"
    assert forge.issue["status"]["name"] == "In progress", "the new holder's status"


# --- the adversarial review's findings, one test each ---------------------------------


def test_a_strangers_marker_is_not_a_claim():
    forge = Forge(private=False)
    forge.post_claim(OTHER, login="stranger", until=NOW + timedelta(days=999))
    assert claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)["posted"]


def test_a_stranger_cannot_release_my_claim():
    forge, store = Forge(private=False), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    forge.post_claim(ME, state="released", login="stranger")
    seen = claims_on(URL, gh=forge, now=NOW)
    assert [h["session"] for h in seen["holders"]] == [ME["session_id"]]


def test_a_quoted_marker_is_not_a_claim():
    body = ghclaims.render(
        {"session": "s", "state": "claimed", "at": "a", "until": "u"}, private=False
    )
    assert ghclaims.parse_body(f"> {body}\nwhat is this?") is None


def test_reclaiming_after_release_posts_a_new_comment():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    release(URL, ME, gh=forge, store=store, now=NOW)
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    assert len(forge.comments) == 2, "a new claim is a new comment: ids keep the order"


def test_gh_failures_are_forge_errors(monkeypatch):
    import subprocess

    def hang(*a, **k):
        raise subprocess.TimeoutExpired("gh", 30)

    monkeypatch.setattr(subprocess, "run", hang)
    with pytest.raises(ghclaims.ForgeError):
        ghclaims.gh_api("GET", "user")


def test_release_all_never_raises():
    def broken(method, path, body=None):
        raise KeyError("anything at all")

    store = {}
    claim("o/other#1", ME, gh=Forge(), store=store, now=NOW)
    store[ME["session_id"]]["claims"]["o/other#1"]["posted"] = True
    done = release_all(ME, gh=broken, store=store, now=NOW)
    assert done and "error" in done[0]


def test_a_released_claim_does_not_explain_a_status_someone_set_since():
    forge = Forge(status="In review")
    forge.post_claim(OTHER, state="released")
    forge.issue["status"] = ghclaims_status = {
        "name": "In progress",
        "category": "started",
    }
    assert ghclaims_status
    with pytest.raises(ClaimHeld):
        claim(URL, ME, **ALLOW, gh=forge, store={}, now=NOW)


def test_release_keeps_the_status_while_another_holds_the_issue():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    claim(URL, OTHER, **ALLOW, take_over=True, gh=forge, store={}, now=NOW)
    release(URL, ME, gh=forge, store=store, now=NOW)
    assert forge.issue["status"]["name"] == "In progress"


def test_release_by_another_spelling_finds_the_claim():
    forge, store = Forge(), {}
    claim("o/r#7", ME, **ALLOW, gh=forge, store=store, now=NOW)
    out = release("https://github.com/O/R/issues/7", ME, gh=forge, store=store, now=NOW)
    assert out.get("comment_url")
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"


def test_release_without_a_local_record_still_finds_the_claim_on_github():
    forge = Forge()
    forge.post_claim(ME)
    out = release(URL, ME, gh=forge, store={}, now=NOW)
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    assert out.get("comment_url")


def test_the_local_record_is_written_right_after_the_post():
    forge, store = Forge(), {}

    def fails_after_post(method, path, body=None):
        if method == "GET" and path.endswith("/comments") and forge.comments:
            raise ghclaims.ForgeError("gh: offline")
        return forge(method, path, body)

    with pytest.raises(ghclaims.ForgeError):
        claim(URL, ME, **ALLOW, gh=fails_after_post, store=store, now=NOW)
    assert store[ME["session_id"]]["claims"]["o/r#7"]["posted"]


def test_a_transferred_repository_is_judged_by_its_new_name():
    forge = Forge(private=True)
    forge.full_name = "client/r"
    out = claim(URL, ME, repos=["o/*"], never=["client/*"], gh=forge, store={}, now=NOW)
    assert not out["posted"] and not forge.comments


def test_release_never_reopens_an_issue_that_closed_meanwhile():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    real = forge.__call__
    reads = {"n": 0}

    def closes_during_release(method, path, body=None):
        if method == "GET" and path == "repos/o/r/issues/7":
            reads["n"] += 1
            if reads["n"] == 2:  # the re-read just before the reset
                forge.issue["state"] = "closed"
        return real(method, path, body)

    release(URL, ME, gh=closes_during_release, store=store, now=NOW)
    assert forge.issue["status"]["name"] == "In progress"
    assert not [c for c in forge.calls if c[0] == "PATCH" and c[2] == {"status": "Todo"}]


def test_take_over_marks_the_previous_claim_taken_over():
    forge = Forge()
    forge.post_claim(OTHER)
    claim(URL, ME, **ALLOW, take_over=True, gh=forge, store={}, now=NOW)
    theirs = ghclaims.parse_body(forge.comments[0]["body"])
    assert theirs["state"] == "released" and "Taken over" in forge.comments[0]["body"]
    seen = claims_on(URL, gh=forge, now=NOW)
    assert [h["session"] for h in seen["holders"]] == [ME["session_id"]]


def test_a_name_cannot_mention_anyone():
    body = ghclaims.render(
        {"session": "s", "state": "claimed", "at": "a", "until": "u"},
        private=True,
        who={"name": "hey @someone", "account": "", "link": ""},
    )
    assert "@" not in body


def test_tick_releases_a_lapsed_claim_of_an_ended_session_and_prunes():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, hours=1, gh=forge, store=store, now=NOW)
    later = NOW + timedelta(hours=3)
    out = ghclaims.tick(set(), **ALLOW, gh=forge, store=store, now=later)
    assert out["released"] == [URL]
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    ghclaims.tick(set(), **ALLOW, gh=forge, store=store, now=later + timedelta(days=8))
    assert ME["session_id"] not in store


def test_an_unreadable_record_is_skipped():
    store = {"x1234": {"claims": "garbage"}, "y1234": "not a dict"}
    assert ghclaims.local_claims(store, now=NOW) == []


# --- coverage lane: the transport, the guards and the per-entry error paths ----------


class _Done:
    def __init__(self, out="", err="", rc=0):
        self.stdout, self.stderr, self.returncode = out, err, rc


def _run(monkeypatch, done, seen=None):
    import subprocess

    def fake(argv, **kw):
        if seen is not None:
            seen.update(argv=argv, **kw)
        return done

    monkeypatch.setattr(subprocess, "run", fake)


def test_gh_api_reads_comments_whole_and_sends_a_body_on_stdin(monkeypatch):
    seen = {}
    _run(monkeypatch, _Done('[[{"id": 1}], [{"id": 2}], null]'), seen)
    got = ghclaims.gh_api("GET", "repos/o/r/issues/7/comments")
    assert got == [{"id": 1}, {"id": 2}] and "--slurp" in seen["argv"]
    _run(monkeypatch, _Done('{"id": 3}'), seen)
    assert ghclaims.gh_api("POST", "repos/o/r/issues/7/comments", {"body": "x"}) == {
        "id": 3
    }
    assert seen["argv"][-2:] == ["--input", "-"] and json.loads(seen["input"]) == {
        "body": "x"
    }
    _run(monkeypatch, _Done(""), seen)
    assert ghclaims.gh_api("GET", "user") is None  # an empty answer is null


def test_gh_api_failures_say_what_gh_said(monkeypatch):
    _run(monkeypatch, _Done(err="HTTP 404\nNot Found", rc=1))
    with pytest.raises(ghclaims.ForgeError, match="Not Found"):
        ghclaims.gh_api("GET", "repos/o/r")
    _run(monkeypatch, _Done(rc=1))
    with pytest.raises(ghclaims.ForgeError, match="failed"):
        ghclaims.gh_api("GET", "repos/o/r")
    _run(monkeypatch, _Done("<html>"))
    with pytest.raises(ghclaims.ForgeError, match="not JSON"):
        ghclaims.gh_api("GET", "repos/o/r")


def test_no_login_means_gh_is_not_authenticated():
    with pytest.raises(ghclaims.ForgeError, match="authenticated"):
        ghclaims._viewer(lambda m, p, b=None: {})


def test_claim_and_release_need_a_session_id_that_looks_like_one():
    with pytest.raises(ValueError, match="inside the session"):
        claim(URL, {"name": "x"}, **ALLOW, gh=Forge(), store={}, now=NOW)
    with pytest.raises(ValueError, match="not a session id"):
        claim(URL, {"session_id": "../etc"}, **ALLOW, gh=Forge(), store={}, now=NOW)
    with pytest.raises(ValueError, match="inside the session"):
        release(URL, {"name": "x"}, gh=Forge(), store={}, now=NOW)


def test_a_repo_that_cannot_be_read_is_kept_locally_when_posting_is_not_allowed():
    def down(method, path, body=None):
        raise ghclaims.ForgeError("offline")

    store = {}
    got = claim(URL, ME, gh=down, store=store, now=NOW)  # no repos allowed
    assert got["checked"] is False and "kept here" in got["why"]
    assert store[ME["session_id"]]["claims"]
    with pytest.raises(ghclaims.ForgeError):
        claim(
            URL, ME, **ALLOW, gh=down, store={}, now=NOW
        )  # allowed: the failure is real


def test_release_all_skips_what_is_past_its_deadline():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    done = release_all(ME, gh=forge, store=store, deadline=-1, now=NOW)
    assert done == [{"target": URL, "error": "skipped: past the deadline"}]
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "claimed"


def test_tick_reports_a_failing_entry_and_goes_on():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)

    class Broken(Forge):
        def __call__(self, method, path, body=None):
            raise RuntimeError("boom")

    out = ghclaims.tick(set(), **ALLOW, gh=Broken(), store=store, now=NOW)
    assert out["released"] == [] and "RuntimeError: boom" in out["errors"][0]["error"]


def test_tick_reports_a_lost_claim_whose_release_fails(monkeypatch):
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, hours=5, gh=forge, store=store, now=NOW)

    def held(*a, **k):
        raise ClaimHeld("taken", {})

    def broken(*a, **k):
        raise RuntimeError("cannot release")

    monkeypatch.setattr(ghclaims, "claim", held)
    monkeypatch.setattr(ghclaims, "release", broken)
    out = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store,
                        now=NOW + timedelta(hours=4))  # fmt: skip
    assert out["lost"] == [URL] and out["errors"][0]["error"] == "cannot release"


def test_prune_skips_unreadable_records_and_keeps_what_is_recent():
    store = {
        "good1234": {"claims": {"o/r#1": {"state": "claimed", "until": ghclaims._iso(NOW)}}},
        "bad12345": {"claims": 5},
        "old12345": {"claims": {"o/r#2": {"state": "released",
                                          "released_at": "2020-01-01T00:00:00Z"}},
                     },
    }  # fmt: skip
    ghclaims._prune(store, NOW - timedelta(days=1))
    assert set(store) == {"good1234", "bad12345"}


def test_setting_and_resetting_a_status_fail_soft():
    target = ghclaims.parse_target(URL)

    def down(method, path, body=None):
        raise ghclaims.ForgeError("no")

    assert ghclaims._set_status(target, "Todo", down) is False
    assert ghclaims._reset_status(target, down) is False
    assert (
        ghclaims._set_status(target, "Todo", lambda m, p, b=None: {"status": "Todo"})
        is False
    )


# --- found by the first refresh of live claims ----------------------------------------


def test_a_transferred_repository_is_written_through_its_new_name():
    forge, store = Forge(private=False, moved_to="n/r"), {}
    out = claim(URL, ME, repos=["o/*", "n/*"], gh=forge, store=store, now=NOW)
    assert out["posted"] and forge.issue["status"]["name"] == "In progress"
    renewed = claim(URL, ME, repos=["o/*", "n/*"], gh=forge, store=store, now=NOW)
    assert renewed["posted"] and len(forge.comments) == 1
    done = release(URL, ME, gh=forge, store=store, now=NOW)
    assert "comment_url" in done and done.get("status_reset") is True
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    writes = [c for c in forge.calls if c[0] != "GET"]
    assert writes and all(c[1].startswith("repos/n/r") for c in writes)


def test_the_tick_releases_a_claim_whose_issue_closed():
    forge, store = Forge(), {}
    claim(URL, ME, **ALLOW, gh=forge, store=store, now=NOW)
    forge.issue["state"] = "closed"
    forge.issue["status"] = _status("Done")
    later = NOW + timedelta(hours=13)
    out = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store, now=later)
    assert out["released"] == [URL] and out["errors"] == []
    assert ghclaims.parse_body(forge.comments[0]["body"])["state"] == "released"
    assert forge.issue["status"]["name"] == "Done", "a closed issue's status is GitHub's"
    again = ghclaims.tick({ME["session_id"]}, **ALLOW, gh=forge, store=store, now=later)
    assert again == {"renewed": [], "released": [], "lost": [], "errors": []}
