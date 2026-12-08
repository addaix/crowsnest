"""A session says on GitHub which issue or PR it is working on (ADR 0002).

Sessions on two accounts and several machines pick work up from GitHub on their own, and
nothing told one that another already had it. A **claim** is two writes on the issue:

* its native status, set to ``In progress`` (issues only; GitHub's own "someone has
  it" bit, which ``ge`` and ``github-memory`` already treat as the lock), and
* one comment per session, saying *who*: on a private repository the session's name,
  account and claude.ai link; on a public one only the opaque session id, which
  :func:`recover` turns back into the link on a machine that has its transcript.

Every claim comment ends with a machine line, the same on both kinds of repository::

    <!-- crowsnest-claim {"v": 1, "session": "<id>", "state": "claimed", "at": ..., "until": ...} -->

Only a comment by the authenticated GitHub login, whose *last* line is the marker, is a
claim: anyone can write the marker into a public issue, and a thread that discusses the
format quotes it.

A session holds its claim until it releases it (``crowsnest release``: the comment says
*released*, and a status it set goes back to ``Todo`` when nobody else holds the issue),
the issue closes, or ``until`` passes (a stale claim blocks nobody). :func:`tick`, run
by a timer, renews the claims of this machine's live sessions and releases those of
sessions that ended. Before posting, :func:`claim` reads the issue and refuses when
another session holds a live claim, or the status says someone has it and no claim
explains who: that check *is* the "look before you take it". After posting it reads
again, and the earlier of two racing claims wins: a new claim is always a new comment,
so comment ids follow the order claims were made.

A claim comment may also link to a **resolver** (``[gh_claims] resolver``, a URL with
``{session}``): a page behind the owner's own login that turns the id into the session's
name, account, machine, state, claude.ai link and what it is working on. The comment
itself still carries nothing but the id on a public repository; the page is built from
the **cards** (:func:`session_cards`) each machine's publisher pushes beside its page.

Claims are posted only where the person's ``[gh_claims] repos`` patterns allow the
repository's *canonical* name (a transferred repository answers to its new one), and
never where ``never`` matches (team repositories). Elsewhere the claim is kept locally
only, so this machine's sessions still keep off it and its roster shows it.

:func:`parse_body`, :func:`claims_in` and :func:`holders` import nothing from crowsnest,
so a reader elsewhere (openloops) can take them as they are. Nothing here reads a
transcript's content.

>>> body = render({'session': 's-1', 'state': 'claimed', 'at': '2026-12-04T20:00:00Z',
...                 'until': '2026-12-05T20:00:00Z'}, private=False)
>>> 'claude.ai' in body, 's-1' in body
(False, True)
>>> parse_body(body)['session']
's-1'
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from openloops.claims import (
    DFLT_HOURS,
    HELD_STATUSES,
    MARKER,
    Claim,
    claims_in,
    holders,
    parse_body,
)

from crowsnest.paths import data_dir

__all__ = [
    "Claim",
    "ClaimHeld",
    "ForgeError",
    "NotOpen",
    "Target",
    "claim",
    "claims_in",
    "claims_on",
    "dflt_store",
    "gh_api",
    "holders",
    "local_claims",
    "may_post",
    "parse_body",
    "parse_target",
    "recover",
    "release",
    "release_all",
    "render",
    "resolver_url",
    "session_cards",
    "tick",
]

#: The comment's version is the format's; the marker, the reader (``Claim``,
#: ``parse_body``, ``claims_in``, ``holders``) and the held statuses live in
#: ``openloops.claims``, which imports nothing from here (#391).
VERSION = 1

CLAIM_STATUS = "In progress"
RELEASE_STATUS = "Todo"

#: How long one ``gh`` call may take, and all of :func:`release_all`.
GH_TIMEOUT = 30
RELEASE_DEADLINE = 90.0
#: How long a released or lapsed claim stays in this machine's record.
KEEP_DAYS = 7

_URL = re.compile(
    r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/(issues|pull)/(\d+)(?:[/#?].*)?$"
)
_SHORT = re.compile(r"^([\w.-]+)/([\w.-]+)#(\d+)$")


class ClaimHeld(RuntimeError):
    """Another session (or the issue's status) holds the target; ``holder`` says who."""

    def __init__(self, message: str, holder: Mapping) -> None:
        """``message`` says what to do about it; ``holder`` is who has the target."""
        super().__init__(message)
        self.holder = dict(holder)


class NotOpen(ValueError):
    """The issue or PR is closed (or merged): there is nothing to claim."""


class ForgeError(RuntimeError):
    """GitHub could not be read or written: ``gh`` failed, timed out or said nonsense."""


@dataclass(frozen=True)
class Target:
    """One issue or pull request."""

    owner: str
    name: str
    number: int
    kind: str = "issues"  # or "pull"; GitHub's URL word

    @property
    def repo(self) -> str:
        """``owner/name``."""
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        """The target's GitHub URL."""
        return f"https://github.com/{self.repo}/{self.kind}/{self.number}"

    @property
    def ref(self) -> str:
        """``owner/name#N``."""
        return f"{self.repo}#{self.number}"

    @property
    def key(self) -> str:
        """The one name this machine's record files it under: an issue and a PR share
        numbers, and GitHub names are case-insensitive.

        >>> parse_target('https://github.com/O/R/pull/7').key == parse_target('o/r#7').key
        True
        """
        return f"{self.repo.lower()}#{self.number}"


def parse_target(text: str) -> Target:
    """An issue or PR from its URL or ``owner/name#N``.

    >>> parse_target('https://github.com/o/r/pull/7#issuecomment-1').url
    'https://github.com/o/r/pull/7'
    >>> parse_target('o/r#12').ref
    'o/r#12'
    """
    text = str(text or "").strip()
    found = _URL.match(text)
    if found:
        owner, name, kind, number = found.groups()
        return Target(owner, name, int(number), kind)
    found = _SHORT.match(text)
    if found:
        owner, name, number = found.groups()
        return Target(owner, name, int(number))
    raise ValueError(f"not an issue or PR: {text!r} (give its URL, or owner/name#N)")


# --------------------------------------------------------------------------------------
# The comment (pure: nothing here reaches GitHub or crowsnest)


def render(
    doc: Mapping,
    *,
    private: bool,
    who: Mapping | None = None,
    resolver: str = "",
) -> str:
    """The comment for ``doc`` (``session``, ``state``, ``at``, ``until``).

    On a private repository ``who`` (``name``, ``account``, ``link``) is shown; on a
    public one nothing but the session id is, whatever ``who`` holds. ``resolver`` (a URL
    with ``{session}``, :func:`resolver_url`) adds a "who is this?" link beside the id on
    both: the page it opens is behind the owner's login, so it names nothing here.

    >>> b = render({'session': 'sess-1', 'state': 'claimed', 'at': 'a', 'until': 'u'},
    ...            private=False, who={'name': 'fixer'},
    ...            resolver='https://example.org/claims/{session}')
    >>> 'https://example.org/claims/sess-1' in b, 'fixer' in b
    (True, False)

    >>> b = render({'session': 's', 'state': 'claimed', 'at': 'a', 'until': 'u'},
    ...            private=True, who={'name': 'fixer', 'account': 'iqc',
    ...                               'link': 'https://claude.ai/code/session_1'})
    >>> 'fixer' in b and 'session_1' in b
    True
    """
    who = who or {}
    released = doc.get("state") != "claimed"
    if private and who:
        name, account = _plain(who.get("name")), _plain(who.get("account"))
        account = f" ({account})" if account else ""
        link = str(who.get("link") or "")
        link = f" · [open it]({link})" if _LINK.fullmatch(link) else ""
        holder = f"agent session **{name or '(unnamed)'}**{account}{link}"
    else:
        holder = "an agent session"
    if released:
        how = doc.get("why") or "Released"
        head = f"**{_plain(how)}**: {holder}, {_short_time(doc.get('at'))}."
    else:
        head = (
            f"**Claimed** by {holder}: working on this until "
            f"{_short_time(doc.get('until'))} unless released or renewed."
        )
    marker = {
        "v": VERSION,
        "session": str(doc["session"]),
        "state": "released" if released else "claimed",
        "at": str(doc.get("at") or ""),
        "until": str(doc.get("until") or ""),
    }
    url = resolver_url(resolver, marker["session"])
    whois = f" · [who is this?]({url})" if url else ""
    return (
        f"{head}\n\n<sub>session `{marker['session']}`{whois}</sub>\n\n"
        f"<!-- {MARKER} {json.dumps(marker, sort_keys=True)} -->\n"
    )


def resolver_url(template: str, session_id: str) -> str:
    """The resolver's URL for ``session_id``, or ``''`` when ``template`` is not an https
    URL with ``{session}`` (and nothing that could break out of a markdown link).

    >>> resolver_url('https://example.org/claims/{session}', 'abc-1')
    'https://example.org/claims/abc-1'
    >>> resolver_url('http://example.org/{session}', 'abc-1'), resolver_url('https://x/', 'a')
    ('', '')
    """
    template = str(template or "").strip()
    sid = str(session_id or "")
    if "{session}" not in template or not _SESSION_ID.fullmatch(sid):
        return ""
    url = template.replace("{session}", sid)
    return url if _RESOLVER.fullmatch(url) else ""


# --------------------------------------------------------------------------------------
# GitHub, through one seam: gh(method, path, body=None) -> JSON, raising ForgeError


def gh_api(method: str, path: str, body: Mapping | None = None):
    """``gh api`` as JSON. Raises :class:`ForgeError` with gh's last line when it fails,
    times out or prints something that is not JSON. A ``GET`` of comments is read whole.
    """
    argv = ["gh", "api", "-X", method, path]
    if method == "GET" and path.rstrip("/").endswith("comments"):
        argv += ["--paginate", "--slurp"]
    try:
        done = subprocess.run(
            argv + (["--input", "-"] if body is not None else []),
            input=json.dumps(dict(body)) if body is not None else None,
            capture_output=True,
            text=True,
            check=False,
            timeout=GH_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ForgeError(f"gh api {method} {path}: {exc}") from exc
    if done.returncode:
        said = (done.stderr or done.stdout).strip().splitlines()
        raise ForgeError(f"gh api {method} {path}: {said[-1] if said else 'failed'}")
    try:
        value = json.loads(done.stdout or "null")
    except ValueError as exc:
        raise ForgeError(f"gh api {method} {path}: not JSON") from exc
    if "--slurp" in argv and isinstance(value, list):
        value = [item for page in value for item in (page or [])]
    return value


def _viewer(gh: Callable[..., Any]) -> str:
    """The login every claim is written by: only its comments count as claims."""
    login = str((gh("GET", "user") or {}).get("login") or "")
    if not login:
        raise ForgeError("gh api user: no login (is gh authenticated?)")
    return login


def _repo_info(repo: str, gh: Callable[..., Any]) -> dict:
    """The repository's canonical name and whether it is private. ``internal`` (visible
    across an enterprise) is not private; without ``visibility``, ``private`` decides."""
    info = gh("GET", f"repos/{repo}") or {}
    visibility = info.get("visibility")
    private = visibility == "private" if visibility else bool(info.get("private"))
    return {"full_name": str(info.get("full_name") or repo), "private": private}


def claims_on(
    target: Target | str,
    *,
    gh: Callable = gh_api,
    author: str | None = None,
    stale_after: float = DFLT_HOURS,
    now=None,
) -> dict:
    """What GitHub says about ``target``: its state, status, claims and holders. Only
    ``author``'s comments are claims (the authenticated login when not given)."""
    target = parse_target(target) if isinstance(target, str) else target
    author = _viewer(gh) if author is None else author
    issue = gh("GET", f"repos/{target.repo}/issues/{target.number}") or {}
    raw = issue.get("status") if isinstance(issue.get("status"), dict) else {}
    status = raw.get("name") if raw else None
    category = raw.get("category") if raw else None
    if isinstance(category, dict):
        category = category.get("key")
    comments = gh("GET", f"repos/{target.repo}/issues/{target.number}/comments") or []
    found = claims_in(comments, author=author)
    state = str(issue.get("state") or "open")
    return {
        "target": target.url,
        "ref": target.ref,
        "title": str(issue.get("title") or ""),
        "state": state,
        "status": status,
        "claims": [c.as_dict() for c in found],
        "holders": holders(
            found,
            status=status,
            category=category,
            state=state,
            updated_at=str(issue.get("updated_at") or ""),
            stale_after=stale_after,
            now=now,
        ),
    }


# --------------------------------------------------------------------------------------
# Where a claim may be posted


def may_post(repo: str, *, repos: Iterable[str] = (), never: Iterable[str] = ()) -> bool:
    """Whether a claim may be posted on ``repo``: a ``repos`` pattern matches it and no
    ``never`` pattern does (``fnmatch``, case-insensitive). No ``repos``: nowhere.

    >>> may_post('me/app', repos=['me/*'], never=['me/shared'])
    True
    >>> may_post('me/shared', repos=['me/*'], never=['me/shared'])
    False
    >>> may_post('me/app')
    False
    """
    repo = repo.lower()
    if any(fnmatchcase(repo, p.lower()) for p in never):
        return False
    return any(fnmatchcase(repo, p.lower()) for p in repos)


# --------------------------------------------------------------------------------------
# The local record (this machine's roster reads it; nothing is fetched)


def dflt_store():
    """This machine's claims, one JSON file per session id under ``data_dir()/gh_claims/``:
    ``{session_id, name, account, link, home, cwd, claims: {key: {url, state, at, until, ...}}}``."""
    from crowsnest.claims import ClaimStore

    return ClaimStore(data_dir() / "gh_claims")


def _remember(store: MutableMapping, me: Mapping, target: Target, entry: Mapping) -> None:
    sid = str(me["session_id"])
    try:
        doc = dict(store[sid])
    except KeyError:
        doc = {"session_id": sid, "claims": {}}
    for field in ("name", "account", "link", "home", "cwd"):
        if me.get(field):
            doc[field] = str(me[field])
    doc["claims"] = {
        **(doc.get("claims") or {}),
        target.key: {**dict(entry), "url": target.url},
    }
    store[sid] = doc


def local_claims(store: Mapping | None = None, *, now=None) -> list[dict]:
    """Every claim this machine's sessions made, newest first: each entry with its
    session's ``session_id``, ``name``, ``account``, ``link``, its ``target`` (URL) and
    ``live``. An unreadable document is skipped."""
    store = dflt_store() if store is None else store
    now = now or _now()
    out = []
    for sid in list(store):
        try:
            doc = store[sid]
            entries = dict(doc.get("claims") or {})
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
        for key, entry in entries.items():
            if not isinstance(entry, dict):
                continue
            live = entry.get("state") == "claimed" and (
                (_when(entry.get("until")) or now) > now
            )
            out.append(
                {
                    **entry,
                    "session_id": sid,
                    "name": doc.get("name", ""),
                    "account": doc.get("account", ""),
                    "link": doc.get("link", ""),
                    "home": doc.get("home", ""),
                    "cwd": doc.get("cwd", ""),
                    "target": entry.get("url") or key,
                    "key": key,
                    "live": live,
                }
            )
    return sorted(out, key=lambda e: str(e.get("at") or ""), reverse=True)


def _local_entry(store: Mapping, sid: str, target: Target) -> dict:
    try:
        return dict((store[sid].get("claims") or {}).get(target.key) or {})
    except (KeyError, AttributeError, TypeError):
        return {}


# --------------------------------------------------------------------------------------
# Claim and release


def claim(
    target: Target | str,
    me: Mapping,
    *,
    repos: Iterable[str] = (),
    never: Iterable[str] = (),
    hours: float = DFLT_HOURS,
    take_over: bool = False,
    resolver: str = "",
    gh: Callable = gh_api,
    store: MutableMapping | None = None,
    now: datetime | None = None,
) -> dict:
    """Claim ``target`` for the session ``me`` (``session_id``, ``name``, ``account``,
    ``link``). Renews a live claim it already holds.

    Raises :class:`ClaimHeld` when another session holds a live claim, here or on
    GitHub, or the issue's status says someone has it and no claim says who
    (``take_over`` claims anyway, only on the owner's word, and marks the other claims
    taken over). GitHub is read wherever it can be; it is written only on a repository
    whose canonical name the patterns allow. Elsewhere the claim is kept on this
    machine (``posted: False``), and a GitHub that cannot be read there is reported
    (``checked: False``), not fatal. Raises :class:`ForgeError` when a repository it may
    post on cannot be read or written.
    """
    target = parse_target(target) if isinstance(target, str) else target
    sid = str(me.get("session_id") or "")
    if not sid:
        raise ValueError("run it from inside the session that is taking the work")
    if not _SESSION_ID.fullmatch(sid):
        raise ValueError(f"not a session id: {sid!r}")
    store = dflt_store() if store is None else store
    now = now or _now()
    doc = {
        "session": sid,
        "state": "claimed",
        "at": _iso(now),
        "until": _iso(now + timedelta(hours=hours)),
    }
    entry = {"state": "claimed", "at": doc["at"], "until": doc["until"], "posted": False}
    result = {"target": target.url, "ref": target.ref}
    # This machine's own record first: it keeps two sessions here off one issue whatever
    # GitHub says, and it is all a repository we may not post on has.
    here = [
        c
        for c in local_claims(store, now=now)
        if c["key"] == target.key and c["live"] and c["session_id"] != sid
    ]
    if here and not take_over:
        holder = {
            "session": here[0]["session_id"],
            "name": here[0].get("name", ""),
            "until": here[0].get("until", ""),
            "why": "claimed on this machine",
        }
        raise ClaimHeld(_held_line(target, holder), holder)
    allowed = may_post(target.repo, repos=repos, never=never)
    try:
        viewer = _viewer(gh)
        seen = claims_on(target, gh=gh, author=viewer, stale_after=hours, now=now)
    except ForgeError as exc:
        if allowed:
            raise
        _remember(store, me, target, entry)
        return {**result, **entry, "checked": False, "why": f"kept here; {exc}"}
    if seen["state"] != "open":
        raise NotOpen(f"{target.ref} is {seen['state']}: nothing to claim")
    others = [h for h in seen["holders"] if h.get("session") != sid]
    if others and not take_over:
        raise ClaimHeld(_held_line(target, others[0]), others[0])
    info = _repo_info(target.repo, gh) if allowed else {}
    if not (allowed and may_post(info["full_name"], repos=repos, never=never)):
        _remember(store, me, target, entry)
        return {
            **result,
            **entry,
            "checked": True,
            "why": f"{info.get('full_name') or target.repo} is not in [gh_claims] repos "
            "(or is in never): kept on this machine only",
        }
    private = info["private"]
    body = render(doc, private=private, who=me, resolver=resolver)
    # Writes go through the canonical name: GitHub redirects a transferred repository's
    # old name with a 307, which a PATCH or POST does not follow (reads do).
    written = _renamed(target, info["full_name"])
    path = f"repos/{written.repo}/issues"
    mine = next((c for c in seen["claims"] if c["session"] == sid), None)
    renewing = mine is not None and mine["state"] == "claimed"
    if renewing:
        posted = gh("PATCH", f"{path}/comments/{mine['comment_id']}", {"body": body})
    else:  # a new claim is a new comment, so ids keep the order claims were made in
        posted = gh("POST", f"{path}/{target.number}/comments", {"body": body})
    entry.update(
        posted=True,
        private=private,
        comment_id=int((posted or {}).get("id") or 0),
        comment_url=str((posted or {}).get("html_url") or ""),
        status_set=bool(renewing and _local_entry(store, sid, target).get("status_set")),
    )
    _remember(store, me, target, entry)  # before anything else can fail
    if take_over:
        for other in others:
            if other.get("comment_id"):
                gone = {
                    "session": other["session"],
                    "state": "released",
                    "at": _iso(now),
                    "why": f"Taken over by session {sid}",
                }
                gh(
                    "PATCH",
                    f"{path}/comments/{other['comment_id']}",
                    {"body": render(gone, private=False, resolver=resolver)},
                )
    # The race: two sessions that read "free" at once both post. The earlier comment wins.
    after = claims_on(target, gh=gh, author=viewer, stale_after=hours, now=now)
    first = next(iter(after["holders"]), None)
    if first and first.get("session") not in (sid, "") and not take_over:
        lost = dict(doc, state="released", at=_iso(now), why="Withdrawn")
        gh(
            "PATCH",
            f"{path}/comments/{entry['comment_id']}",
            {"body": render(lost, private=private, who=me, resolver=resolver)},
        )
        _remember(
            store, me, target, {**entry, "state": "released", "released_at": _iso(now)}
        )
        raise ClaimHeld(_held_line(target, first), first)
    if target.kind == "issues" and not _held_status(seen):
        entry["status_set"] = _set_status(written, CLAIM_STATUS, gh)
        _remember(store, me, target, entry)
    return {**result, **entry, "checked": True}


def release(
    target: Target | str,
    me: Mapping,
    *,
    gh: Callable = gh_api,
    store: MutableMapping | None = None,
    reset_status: bool = True,
    resolver: str = "",
    now: datetime | None = None,
) -> dict:
    """Release ``me``'s claim on ``target``: its comment says *released*, and a status
    the claim set goes back to ``Todo`` when it still reads ``In progress``, the issue
    is open, and nobody else holds it (``In review``, a closed issue, or another
    holder's status is left alone). Reads GitHub for ``me``'s claim unless this
    machine's record says it was never posted."""
    target = parse_target(target) if isinstance(target, str) else target
    store = dflt_store() if store is None else store
    now = now or _now()
    sid = str(me.get("session_id") or "")
    if not sid:
        raise ValueError("run it from inside the session that holds the claim")
    record = _local_entry(store, sid, target)
    result = {"target": target.url, "ref": target.ref, "state": "released"}
    if not record or record.get("posted"):
        viewer = _viewer(gh)
        seen = claims_on(target, gh=gh, author=viewer, now=now)
        mine = next((c for c in seen["claims"] if c["session"] == sid), None)
        written = _canonical(target, gh) if mine or record.get("status_set") else target
        if mine and mine["state"] == "claimed":
            private = bool(record.get("private"))
            body = render(
                {"session": sid, "state": "released", "at": _iso(now)},
                private=private,
                who=me,
                resolver=resolver,
            )
            gh(
                "PATCH",
                f"repos/{written.repo}/issues/comments/{mine['comment_id']}",
                {"body": body},
            )
            result["comment_url"] = mine["comment_url"]
        others = [h for h in seen["holders"] if h.get("session") not in (sid, "")]
        if (
            reset_status
            and record.get("status_set")
            and target.kind == "issues"
            and not others
        ):
            result["status_reset"] = _reset_status(written, gh)
    if record or result.get("comment_url"):
        _remember(
            store,
            {**me, "session_id": sid},
            target,
            {**record, "state": "released", "released_at": _iso(now)},
        )
    return result


def release_all(
    me: Mapping,
    *,
    gh: Callable = gh_api,
    store: MutableMapping | None = None,
    deadline: float = RELEASE_DEADLINE,
    resolver: str = "",
    now=None,
) -> list[dict]:
    """Release every claim ``me`` still marks claimed by this machine's record, lapsed
    ones too (their comment and status are still on GitHub). One failing is reported in
    its entry (``error``) and never stops the others; past ``deadline`` seconds the rest
    are reported as skipped. Never raises."""
    store = dflt_store() if store is None else store
    sid = str(me.get("session_id") or "")
    out: list[dict] = []
    started = time.monotonic()
    for c in local_claims(store, now=now):
        if c["session_id"] != sid or c.get("state") != "claimed":
            continue
        if time.monotonic() - started > deadline:
            out.append({"target": c["target"], "error": "skipped: past the deadline"})
            continue
        try:
            out.append(
                release(c["target"], me, gh=gh, store=store, resolver=resolver, now=now)
            )
        except Exception as exc:  # noqa: BLE001 -- reported per entry, never raised
            out.append({"target": c["target"], "error": f"{type(exc).__name__}: {exc}"})
    return out


def tick(
    alive: Iterable[str],
    *,
    renew_within: float = DFLT_HOURS / 2,
    hours: float = DFLT_HOURS,
    repos: Iterable[str] = (),
    never: Iterable[str] = (),
    gh: Callable = gh_api,
    store: MutableMapping | None = None,
    keep_days: float = KEEP_DAYS,
    resolver: str = "",
    now: datetime | None = None,
) -> dict:
    """Keep this machine's claims true, so no session has to remember to. A claim still
    marked claimed whose session is not in ``alive`` (this machine's live session ids)
    has ended (closed, reaped, crashed) and is released, lapsed or not. A live one of a
    session in ``alive`` is renewed once its ``until`` is within ``renew_within`` hours.
    Entries released or lapsed more than ``keep_days`` ago are dropped. Returns
    ``{renewed, released, lost, errors}``; one claim failing never stops the others.

    A session blocked on the owner takes no turns and could not renew itself; the
    timer does it. ``alive`` must be read, not guessed: a caller that cannot read the
    registry must not call this, or every claim here is released.
    """
    store = dflt_store() if store is None else store
    now = now or _now()
    alive = set(alive)
    out: dict = {"renewed": [], "released": [], "lost": [], "errors": []}
    for c in local_claims(store, now=now):
        if c.get("state") != "claimed":
            continue
        me = {
            k: c.get(k, "")
            for k in ("session_id", "name", "account", "link", "home", "cwd")
        }
        try:
            if c["session_id"] not in alive:
                release(c["target"], me, gh=gh, store=store, resolver=resolver, now=now)
                out["released"].append(c["target"])
            elif c["live"] and (_when(c.get("until")) or now) - now < timedelta(
                hours=renew_within
            ):
                claim(
                    c["target"],
                    me,
                    repos=repos,
                    never=never,
                    hours=hours,
                    resolver=resolver,
                    gh=gh,
                    store=store,
                    now=now,
                )
                out["renewed"].append(c["target"])
        except NotOpen:
            # It closed (a merged `Closes #N`) or vanished while claimed: finished, so let
            # go of it, and leave the status, which GitHub moved on its own.
            try:
                release(
                    c["target"],
                    me,
                    gh=gh,
                    store=store,
                    reset_status=False,
                    resolver=resolver,
                    now=now,
                )
                out["released"].append(c["target"])
            except Exception as exc:  # noqa: BLE001 -- reported, never raised
                out["errors"].append(
                    {"target": c["target"], "error": f"{type(exc).__name__}: {exc}"}
                )
        except ClaimHeld:
            # Someone took it over (on the owner's word): it is no longer ours. Say so
            # on GitHub, and leave the status, which is the new holder's now.
            try:
                release(
                    c["target"],
                    me,
                    gh=gh,
                    store=store,
                    reset_status=False,
                    resolver=resolver,
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001 -- reported, never raised
                out["errors"].append({"target": c["target"], "error": str(exc)})
            out["lost"].append(c["target"])
        except Exception as exc:  # noqa: BLE001 -- reported, never raised
            out["errors"].append(
                {"target": c["target"], "error": f"{type(exc).__name__}: {exc}"}
            )
    _prune(store, now - timedelta(days=keep_days))
    return out


def _prune(store: MutableMapping, before: datetime) -> None:
    """Drop entries released or lapsed before ``before``, and documents left empty."""
    for sid in list(store):
        try:
            doc = dict(store[sid])
            entries = dict(doc.get("claims") or {})
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
        kept = {
            k: e
            for k, e in entries.items()
            if isinstance(e, dict)
            and (
                e.get("state") == "claimed"
                and (_when(e.get("until")) or before) >= before
                or (_when(e.get("released_at") or e.get("until")) or before) >= before
            )
        }
        if kept == entries:
            continue
        try:
            if kept:
                store[sid] = {**doc, "claims": kept}
            else:
                del store[sid]
        except (KeyError, OSError):
            continue


# --------------------------------------------------------------------------------------
# Cards: what the resolver page shows about a session that claimed something

#: A card's format; the page server reads ``v`` and ignores fields it does not know.
CARD_VERSION = 1
_CARD_CLAIM_FIELDS = ("state", "at", "until", "released_at", "comment_url", "posted")


def session_cards(
    store: Mapping | None = None,
    *,
    status: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> dict[str, dict]:
    """One card per session in this machine's claim record, keyed by session id: what the
    resolver page (``page_server``'s ``/claims/<id>``) shows when someone follows a claim
    comment's "who is this?" link.

    ``status`` maps the ids of this machine's live sessions to their registry status;
    a session not in it has ended, and its card says how to resume it. A card holds the
    session's name, account, claude.ai link, Claude home, working directory and its
    claims (each with its issue URL and state), never transcript text. Cards go only to
    the owner's own server, behind their login: they name the session, which a public
    comment never does. An unreadable record is skipped.

    >>> store = {'sess-1': {'name': 'fixer', 'claims': {'o/r#1': {
    ...     'url': 'https://github.com/o/r/issues/1', 'state': 'claimed',
    ...     'at': '2026-12-08T10:00:00Z', 'until': '2099-01-01T00:00:00Z'}}}}
    >>> card = session_cards(store, status={'sess-1': 'busy'})['sess-1']
    >>> card['name'], card['live'], card['status'], card['claims'][0]['live']
    ('fixer', True, 'busy', True)
    """
    store = dflt_store() if store is None else store
    status = dict(status or {})
    now = now or _now()
    out: dict[str, dict] = {}
    for c in local_claims(store, now=now):
        sid = c["session_id"]
        if not _SESSION_ID.fullmatch(str(sid)):
            continue
        card = out.setdefault(
            sid,
            {
                "v": CARD_VERSION,
                "session_id": sid,
                **{f: str(c.get(f) or "") for f in ("name", "account", "home", "cwd")},
                "link": c["link"] if _LINK.fullmatch(str(c.get("link") or "")) else "",
                "live": sid in status,
                "status": str(status.get(sid) or ""),
                "as_of": _iso(now),
                "claims": [],
            },
        )
        card["claims"].append(
            {
                "url": str(c["target"]),
                "live": bool(c["live"]),
                **{f: c[f] for f in _CARD_CLAIM_FIELDS if f in c},
            }
        )
    return out


# --------------------------------------------------------------------------------------
# From an opaque session id back to its link


def recover(session_id: str, *, homes: Iterable[Path]) -> dict:
    """The session a public claim names: its transcript under one of ``homes`` and its
    claude.ai link (``''`` when it ran without Remote Control). Raises ``KeyError`` when
    no home here has it: try the machine and account it ran on."""
    from crowsnest.guard import _bridge_in
    from crowsnest.questions import bridge_url

    if not re.fullmatch(r"[A-Za-z0-9-]{8,}", str(session_id or "")):
        raise KeyError(session_id)
    for home in homes:
        for path in sorted(Path(home).glob(f"projects/*/{session_id}.jsonl")):
            return {
                "session_id": session_id,
                "transcript": str(path),
                "home": str(home),
                "link": bridge_url(_bridge_in(path)),
            }
    raise KeyError(session_id)


# --------------------------------------------------------------------------------------
# Small things


def _held_status(seen: Mapping) -> bool:
    return seen.get("status") in HELD_STATUSES


def _renamed(target: Target, full_name: str) -> Target:
    """``target`` under the repository name GitHub gives as canonical (``owner/name``)."""
    owner, _, name = str(full_name or "").partition("/")
    if not (owner and name):
        return target
    return Target(owner, name, target.number, target.kind)


def _canonical(target: Target, gh: Callable[..., Any]) -> Target:
    """``target`` under its repository's canonical name, read from GitHub (a read follows
    a transferred repository's redirect, a write does not); as it is when unreadable."""
    try:
        return _renamed(
            target, (gh("GET", f"repos/{target.repo}") or {}).get("full_name")
        )
    except ForgeError:
        return target


def _set_status(target: Target, status: str, gh: Callable[..., Any]) -> bool:
    """Set the issue's native status; ``False`` where GitHub has none for it (best effort)."""
    try:
        got = (
            gh("PATCH", f"repos/{target.repo}/issues/{target.number}", {"status": status})
            or {}
        )
    except ForgeError:
        return False
    found = got.get("status")
    return isinstance(found, dict) and found.get("name") == status


def _reset_status(target: Target, gh: Callable[..., Any]) -> bool:
    """Put ``In progress`` back to ``Todo``, re-reading first: setting an open status on
    an issue that closed meanwhile (a merged ``Closes #N``) would reopen it."""
    try:
        issue = gh("GET", f"repos/{target.repo}/issues/{target.number}") or {}
    except ForgeError:
        return False
    status = issue.get("status") if isinstance(issue.get("status"), dict) else {}
    if issue.get("state") != "open" or status.get("name") != CLAIM_STATUS:
        return False
    return _set_status(target, RELEASE_STATUS, gh)


def _held_line(target: Target, holder: Mapping) -> str:
    """What to do about a held target, as steps an agent can take: the holder may be on
    another machine or account, where no message reaches it."""
    then = (
        "Take another issue and note this one in your ledger; "
        "--take-over only on the owner's word"
    )
    if not holder.get("session"):
        return f"{target.ref} looks taken: {holder.get('why')}. {then}"
    who = holder.get("name") or holder["session"]
    where = holder.get("comment_url") or holder.get("why") or "its claim"
    return (
        f"{target.ref} is claimed by session {who} until "
        f"{_short_time(holder.get('until'))} ({where}). {then}"
    )


#: The only link a claim shows: a claude.ai session.
_LINK = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9]+")
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{3,63}")
_RESOLVER = re.compile(r"https://[A-Za-z0-9.-]+(?::\d+)?(?:/[A-Za-z0-9._~%/-]*)?")


def _plain(text) -> str:
    """A name or account as plain words: anything markdown, HTML or a mention could
    read is a ``-``.

    >>> _plain('x](https://evil)<!--'), _plain('a@someone')
    ('x--https---evil-----', 'a-someone')
    """
    return re.sub(r"[^\w. -]", "-", str(text or ""))[:60].strip()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _short_time(text) -> str:
    moment = _when(text)
    return moment.strftime("%Y-%m-%d %H:%M UTC") if moment else str(text or "")
