"""After a waited-on issue closes, tell the sessions that were waiting on it (#215).

A session that waits on a person writes what it waits for in its ledger's ``open
questions``, and usually names the issue. When that issue closes, nothing tells the session:
it sits idle on work that is free. :func:`tick` closes that gap, one step per call:

1. Read what each live session of this machine waits on: the issues and pull requests its
   *own* ledger names under ``open questions``, or in a ``state`` that says it is blocked or
   waiting (:func:`waits_of`). A state that says what it is working on is no wait, nor is a
   line that says nothing is asked, reports finished work or lists follow-ups.
2. Look each one up in :mod:`crowsnest.refstate`'s store. One that is open is remembered as
   *seen open*. One that is closed now, and was seen open for this session before, is due. An
   issue that was closed already when the session first named it is never due, so an old
   mention says nothing.
3. Tell each idle session once, in one message, about everything due to it: which reference
   closed and when, and its own ledger line. A session that is busy, waits on a prompt, or
   does not accept messages is not told now; what it is owed stays remembered and the next
   tick tries again. A close that was told is remembered by its time, for a while also once
   its line is gone, and only a later close is news: an older listing that says *open* once
   more, or an older close, is not.

A wrong or repeated notice costs more than a missed one: a session acts on what it is sent.
So a notice carries no words of anybody else, no title, comment, command output or list of
what else the close freed (all of which strangers can write on a public repository), only
the session's own references, times and line, cleaned of credentials. ``ol unblocks <ref>``
answers what a close freed.

**Nothing is told unless asked** (``tell_them``, ``crowsnest after-close --tell``), and nothing
is remembered either: without it a tick only reports. Nothing schedules it.

Seams of :func:`tick`: ``ledger_of=`` (``(name) -> fields``), ``repo_of=`` (``(cwd) ->
url``), ``ref_state=`` (``(url) -> {state, closed_at} | None``), ``not_now=`` (``(session)
-> why it cannot be told now``), ``tell=`` (``(session, text) -> Any``, raising to refuse)
and ``store=`` (a ``MutableMapping`` by session id, by default one JSON file each under
``<data dir>/after-close/``).
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from crowsnest.digest import _identity, _label, clean, refs_of
from crowsnest.hook import log_failure
from crowsnest.recent import JsonFiles, _epoch, _ledger, _own, _repo, stamp
from crowsnest.registry import LiveSession

__all__ = [
    "dflt_store",
    "dflt_tell",
    "not_now",
    "notice",
    "repos_named",
    "tick",
    "waits_of",
]

#: The document's version. A session's document is stored data: add a field only as optional.
VERSION = 1

#: What a message is signed.
SENDER = "crowsnest after-close"

#: A session's document not written for this long is dropped once the session is gone.
KEEP_DAYS = 14

#: The longest piece of a ledger line a notice quotes.
MAX_LINE = 300

#: At most this many closed references in one notice; the rest go in the next one.
MAX_REFS = 10

#: A ``state`` that says the session waits, as opposed to one that says what it works on.
_WAITING_STATE = re.compile(r"\W*(blocked|waiting|waits)\b", re.IGNORECASE)

#: A line that opens like this asks for nothing or reports what is done, and one that says
#: this anywhere lists work for later. The digest reads such lines more kindly
#: (:func:`crowsnest.digest.asks_nothing`): there, hiding an ask is the expensive error.
_NO_WAIT = re.compile(
    r"\W*((all\s+)?(closed|merged|landed|done|fixed|shipped|resolved|answered)"
    r"|none|nothing|no|n/a|not|nobody|partial|skipped|noissue)\b"
    r"|.*\b(follow-?ups?|filed)\b",
    re.IGNORECASE,
)

#: Words that ask, wherever they stand. Where missing an answer is the expensive error
#: (:mod:`crowsnest.aftercomment`), a line or a ``state`` with one of them waits.
_ASKS = re.compile(
    r"\b(a?wait(s|ing)?|blocked|needs?|decide|decision|approv(e|al)|answer|unanswered|nobody|your|yes)\b|\?",
    re.IGNORECASE,
)

#: What opens a list item, and a ticked one, which is done.
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TICKED = re.compile(r"^\[[xX]\]\s")


def _asking(text: str, *, loosely: bool = False) -> list[str]:
    """The lines of an ``open questions`` field that ask something, bullets off.

    A paragraph that asks nothing ends the field's asks: what follows it is its list, or the
    ledger's free text, which often names the session's own issue. A list item that asks
    nothing speaks for what is indented under it. ``loosely``, a line with a word that asks
    (:data:`_ASKS`) asks, however it opens.

    >>> _asking('none for you.\\nFollow-ups filed:\\n- tidy o/r#1\\n- flaky o/r#2')
    []
    >>> _asking('- none\\n- squash o/r#1?\\n- [x] key for o/r#2\\n\\nAlso: approve o/r#3')
    ['squash o/r#1?', 'Also: approve o/r#3']
    >>> _asking('- Filed o/r#1 for your decision\\n- closed o/r#2', loosely=True)
    ['Filed o/r#1 for your decision']
    """
    asking: list[str] = []
    silenced: int | None = None  # lines indented deeper than this ask nothing
    for raw in text.expandtabs(4).splitlines():
        if not raw.strip():
            continue
        item = _ITEM.match(raw)
        depth = len(raw) - len(raw.lstrip())
        line = (raw[item.end() :] if item else raw).strip()
        if silenced is not None and depth > silenced:
            continue
        silenced = None
        quiet = _NO_WAIT.match(line) and not (loosely and _ASKS.search(line))
        if quiet or _TICKED.match(line):
            if item is None:
                break
            silenced = depth
            continue
        asking.append(line)
    return asking


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per session id under ``root`` (default ``<data dir>/after-close``)."""
    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "after-close"
    return JsonFiles(Path(root))


def waits_of(
    fields: Mapping, *, repo_url: str = "", loosely: bool = False
) -> dict[str, str]:
    """``{url: the ledger line that names it}`` for what a ledger's fields say is waited on;
    ``loosely``, also for what only reads as if it is (:data:`_ASKS`).

    >>> fields = {'state': 'working on o/r#9', 'open_questions':
    ...           '- squash o/r#1 or rebase?' + chr(10) + '- none. Follow-ups: o/r#2'}
    >>> waits_of(fields)
    {'https://github.com/o/r/issues/1': 'squash o/r#1 or rebase?'}
    >>> list(waits_of({'state': 'blocked: #7 needs a key'}, repo_url='https://github.com/o/r'))
    ['https://github.com/o/r/issues/7']
    >>> list(waits_of({'state': 'idle, waiting on o/r#1'}, loosely=True))
    ['https://github.com/o/r/issues/1']
    """
    lines = _asking(str(fields.get("open_questions") or ""), loosely=loosely)
    state = str(fields.get("state") or "").strip()
    first = state.partition("\n")[0]
    if _WAITING_STATE.match(state) or (loosely and _ASKS.search(first)):
        lines.append(state.splitlines()[0])
    found: dict[str, tuple[str, str]] = {}
    for line in lines:
        for url in refs_of({"repo_url": repo_url}, line):
            found.setdefault(_identity(url), (url, line))  # /issues/5 and /pull/5 are one
    return dict(found.values())


def _waits(
    session: LiveSession, *, ledger_of, repo_of, loosely: bool = False
) -> dict[str, str]:
    """What ``session`` waits on, from its own ledger. A ledger is keyed by name, so one
    another session wrote last says nothing about this one."""
    fields = ledger_of(session.name)
    if not _own(fields, session.session_id):
        return {}
    return waits_of(fields, repo_url=repo_of(session.cwd), loosely=loosely)


def repos_named(
    sessions: Iterable[LiveSession],
    *,
    ledger_of: Callable[[str], Mapping] = _ledger,
    repo_of: Callable[[str], str] = _repo,
) -> list[str]:
    """Every ``owner/repo`` the sessions wait on something in, to refresh before a tick. A
    ledger that cannot be read names none, and stops nobody else's."""
    found: set[str] = set()
    for session in sessions:
        try:
            urls = _waits(session, ledger_of=ledger_of, repo_of=repo_of)
        except Exception as exc:  # noqa: BLE001 -- the tick says the same of it
            log_failure(f"after-close {session.label!r}: {exc!r}")
            continue
        found.update("/".join(url.split("/")[3:5]) for url in urls)
    return sorted(found)


def not_now(session: LiveSession) -> str:
    """Why ``session`` cannot be told now, or ``''``: it is busy or waiting, or its home does
    not accept messages (they would wait for its person, or expire unread)."""
    from crowsnest import switchboard

    if why := switchboard.deliverable(session):
        return why
    if switchboard.inbound_of(session) != "accept":
        return f"{session.label}'s home does not accept messages"
    return ""


def dflt_tell(session: LiveSession, text: str) -> dict:
    """Post ``text`` to an idle session that accepts messages; raises for any other."""
    from crowsnest import switchboard

    return switchboard.tell(session, text, sender=SENDER, require_accept=True)


def _quoted(line: str) -> str:
    """A ledger line as a notice shows it: cleaned of credentials, on one line, cut."""
    text = " ".join(clean(line).split())
    return text if len(text) <= MAX_LINE else text[:MAX_LINE].rstrip() + "…"


def notice(due: Iterable[Mapping]) -> str:
    """The message for one session: ``due`` rows are ``{url, state, closed_at, line}``.

    >>> print(notice([{'url': 'https://github.com/o/r/issues/1', 'state': 'closed',
    ...                'closed_at': '2026-02-01T10:00:00Z', 'line': 'rotate the key (o/r#1)'}]))
    Closed since your ledger named it as something you wait on:
    - o/r#1: closed 2026-02-01T10:00:00Z. https://github.com/o/r/issues/1
      Your line: "rotate the key (o/r#1)"
    Closed does not say how it ended: read it first. If it frees your work, carry on within what you were already asked to do. Then update your ledger's open questions.
    """
    lines = ["Closed since your ledger named it as something you wait on:"]
    for row in due:
        when = f" {row['closed_at']}" if row.get("closed_at") else ""
        lines.append(f"- {_label(row['url'])}: {row['state']}{when}. {row['url']}")
        lines.append(f'  Your line: "{_quoted(row["line"])}"')
    lines.append(
        "Closed does not say how it ended: read it first. If it frees your work, carry on "
        "within what you were already asked to do. Then update your ledger's open questions."
    )
    return "\n".join(lines)


def _noted(doc: Any, field: str) -> dict[str, str]:
    """``{url: time}`` under ``field`` of a stored document, whatever its shape."""
    held = doc.get(field) if isinstance(doc, Mapping) else None
    return dict(held) if isinstance(held, Mapping) else {}


def _later(closed_at: str | None, told: str | None) -> bool:
    """Whether a close at ``closed_at`` is news to a session told of one at ``told`` (GitHub's
    times, which sort as text)."""
    return told is None or (closed_at or "") > told


def _recent(at: str, now: float) -> bool:
    when = _epoch(at)
    return when is not None and now - when <= KEEP_DAYS * 86400


def _prune(store: MutableMapping[str, dict], *, live: set[str], now: float) -> None:
    for key in list(store):
        if key in live:
            continue
        doc = store.get(key)
        at = _epoch(doc.get("at")) if isinstance(doc, Mapping) else None
        if at is None or now - at > KEEP_DAYS * 86400:
            with contextlib.suppress(KeyError):  # gone, or it cannot be deleted
                del store[key]


def tick(
    sessions: Iterable[LiveSession],
    *,
    ref_state: Callable[[str], Mapping | None],
    tell_them: bool = False,
    ledger_of: Callable[[str], Mapping] = _ledger,
    repo_of: Callable[[str], str] = _repo,
    not_now: Callable[[LiveSession], str] = not_now,
    tell: Callable[[LiveSession, str], Any] = dflt_tell,
    store: MutableMapping[str, dict] | None = None,
    now: float | None = None,
) -> dict:
    """One look at what every session waits on; ``{"waiting", "due"}``.

    ``waiting``: ``{session, session_id, url, state}`` for each reference a session waits on
    that is not due (``state`` ``unknown`` when the store does not know it). ``due``:
    ``{session, session_id, refs, result}`` per session owed a notice, with ``result``
    ``told``, ``not told`` (without ``tell_them``) or ``later: <why>``.

    With ``tell_them`` a notice is recorded as given just before it is posted, and taken back
    when the post is refused: a second tick never repeats one, and a refusal loses none. One
    that cannot be recorded is not posted, and one session's failure never stops the rest.
    """
    store = dflt_store() if store is None else store
    now = time.time() if now is None else now
    waiting: list[dict] = []
    due: list[dict] = []
    live = set()

    def look(session: LiveSession, who: dict) -> None:
        sid = session.session_id
        doc = store.get(sid)
        before, told = _noted(doc, "seen_open"), _noted(doc, "told")
        still: dict[str, str] = {}  # seen open, and not known closed
        waits = _waits(session, ledger_of=ledger_of, repo_of=repo_of)
        # told: kept while the line stands, and as long as an older listing may contradict it
        said = {u: t for u, t in told.items() if u in waits or _recent(t, now)}
        closed = []
        for url, line in waits.items():
            state = ref_state(url) or {}
            what = state.get("state", "unknown")
            if what == "open":
                still[url] = before.get(url) or stamp(now)
            elif what == "unknown" and url in before:
                still[url] = before[url]
            elif url in before and _later(state.get("closed_at"), told.get(url)):
                closed.append({"url": url, "line": line, **state})
                continue
            waiting.append({**who, "url": url, "state": what})
        now_due, rest = closed[:MAX_REFS], closed[MAX_REFS:]

        def keep(owed: Iterable[Mapping], given: Iterable[Mapping] = ()) -> None:
            seen = {**still, **{r["url"]: before[r["url"]] for r in owed}}
            done = {**said, **{r["url"]: r.get("closed_at", "") for r in given}}
            if seen or done or sid in store:
                store[sid] = {
                    "v": VERSION,
                    "at": stamp(now),
                    "seen_open": seen,
                    "told": done,
                }

        if not closed:
            if tell_them:
                keep(())
            return
        row = {**who, "refs": [r["url"] for r in now_due], "result": "not told"}
        due.append(row)
        if not tell_them:
            return
        row["result"] = "later: it could not be recorded"
        if why := not_now(session):
            keep(closed)
            row["result"] = f"later: {why}"
            return
        keep(rest, now_due)
        try:
            tell(session, notice(now_due))
        except Exception as exc:  # noqa: BLE001 -- refused: owed again
            row["result"] = f"later: {exc}"
            keep(closed)
        else:
            row["result"] = "told"

    for session in sessions:
        live.add(session.session_id)
        who = {"session": session.label, "session_id": session.session_id}
        try:
            look(session, who)
        except Exception as exc:  # noqa: BLE001 -- one session never stops the rest
            log_failure(f"after-close {session.label!r}: {exc!r}")
    if tell_them:
        _prune(store, live=live, now=now)
    return {"waiting": waiting, "due": due}
