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

4. A session that ended while it waited cannot be told. When what it waited for closes, and
   its ledger is still its own and still names it, a *brief* says so: a text that somebody
   who knows nothing of the session can start from (:func:`brief`). It is only listed, for
   as long as that holds (at most :data:`KEEP_DAYS` after the session was last seen): it is
   sent to nobody and starts nothing. A session that lives again is told itself.

A wrong or repeated notice costs more than a missed one: a session acts on what it is sent.
So a notice carries no words of anybody else, no title, comment, command output or list of
what else the close freed (all of which strangers can write on a public repository), only
the session's own references, times and line, cleaned of credentials. ``ol unblocks <ref>``
answers what a close freed.

**Nothing is told unless asked** (``tell_them``, ``crowsnest after-close --tell``), and nothing
is remembered either: without it a tick only reports. Nothing schedules it.

Seams of :func:`tick`: ``ledger_of=`` (``(name) -> fields``), ``repo_of=`` (``(cwd) ->
url``), ``resume_of=`` (``(session) -> shell line``), ``ref_state=`` (``(url) -> {state, closed_at} | None``), ``not_now=`` (``(session)
-> why it cannot be told now``), ``tell=`` (``(session, text) -> Any``, raising to refuse)
and ``store=`` (a ``MutableMapping`` by session id, by default one JSON file each under
``<data dir>/after-close/``).
"""

from __future__ import annotations

import contextlib
import functools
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
    "brief",
    "dflt_store",
    "dflt_tell",
    "ended",
    "not_now",
    "notice",
    "repo_then",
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

#: A session not seen for this long has ended: a restart takes a few minutes.
ENDED_S = 1800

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
    lines += _closed_lines(due, whose="Your line")
    lines.append(
        "Closed does not say how it ended: read it first. If it frees your work, carry on "
        "within what you were already asked to do. Then update your ledger's open questions."
    )
    return "\n".join(lines)


_TAKE_IT_UP = (
    "Nothing was started. Closed does not say how it ended: read it first, then the ledger. "
    "This allows nothing the session was not already asked to do. Once the work is taken up, "
    "or no longer matters, take the line out of the ledger's open questions: this brief goes "
    "with it."
)


def _code(text: str) -> str:
    """``text`` on one line as Markdown code, whatever backticks it holds.

    >>> _code('/w/a b'), _code('a `b`')
    ('`/w/a b`', '`` a `b` ``')
    """
    text = " ".join(str(text).split())
    if "`" not in text:
        return f"`{text}`"
    ticks = "`" * (1 + max(map(len, re.findall("`+", text))))
    return f"{ticks} {text} {ticks}"


def brief(
    session: LiveSession, due: Iterable[Mapping], *, resume: str = "", state: str = ""
) -> str:
    """What somebody who takes up an ended session's work needs, as Markdown: ``due`` rows
    are as :func:`notice` takes them, ``resume`` the shell line that brings it back (none:
    its folder is gone), ``state`` what its ledger says of the whole."""
    from crowsnest.ledger import ledger_path

    lines = [
        f"# {' '.join(session.name.split())} ended while it waited, and its wait is over",
        "",
        *_closed_lines(due, whose="Its line"),
        "",
        f"- It worked in: {_code(session.cwd)}",
        f"- Its ledger: {_code(ledger_path(session.name))}",
    ]
    if state:
        lines.append(f'- Its state there: "{_quoted(state)}"')
    if resume:
        fence = "```" if "```" not in resume else "`" * len(resume)
        lines += ["- To go on in the same conversation:", "", fence, resume, fence]
    else:
        lines.append(
            "- Its folder is gone, and its conversation can only be resumed there: start "
            "from the ledger."
        )
    lines += [
        "",
        _TAKE_IT_UP,
    ]
    return "\n".join(lines)


def _closed_lines(due: Iterable[Mapping], *, whose: str) -> list[str]:
    lines = []
    for row in due:
        when = f" {row['closed_at']}" if row.get("closed_at") else ""
        lines.append(f"- {_label(row['url'])}: {row['state']}{when}. {row['url']}")
        lines.append(f'  {whose}: "{_quoted(row["line"])}"')
    return lines


def ended(
    store: Mapping[str, Any], *, live: Iterable[LiveSession], now: float | None = None
) -> list[LiveSession]:
    """The sessions ``store`` remembers a wait of that ended over :data:`ENDED_S` and under
    :data:`KEEP_DAYS` ago, as far as it holds them (name, folder, transcript). None that is
    in ``live``, or whose name is: that one has the ledger now, or will at its first stop."""
    now = time.time() if now is None else now
    ids, names, found = set(), set(), []
    for session in live:
        ids.add(session.session_id)
        names.add(session.name)
    for sid in store:
        doc = None if sid in ids else store.get(sid)
        was = doc.get("session") if isinstance(doc, Mapping) else None
        at = _epoch(doc.get("at")) if was else None
        if not isinstance(was, Mapping) or at is None:
            continue
        name, cwd, transcript = (
            str(was.get(k) or "") for k in ("name", "cwd", "transcript")
        )
        with contextlib.suppress(OSError):  # it may have worked on after the last look
            at = max(at, Path(transcript).stat().st_mtime if transcript else 0)
        if not ENDED_S <= now - at <= KEEP_DAYS * 86400:
            continue
        if name and name not in names and _noted(doc, "seen_open"):
            blank = dict.fromkeys(("kind", "status", "waiting_for", "version"), "")
            found.append(
                LiveSession(
                    pid=0, session_id=sid, name=name, cwd=cwd, transcript=transcript,
                    status_since=at, started_at=0.0, remote_control=False, **blank,
                )
            )  # fmt: skip
    return found


def _resume_line(session: LiveSession) -> str:
    """The line that resumes it, or ``""``: only its own folder finds the conversation."""
    from crowsnest.guard import resume_line

    return resume_line(session) if session.cwd and Path(session.cwd).is_dir() else ""


def repo_then(
    store: Mapping[str, Any], repo_of: Callable[[str], str] = _repo
) -> Callable[[str], str]:
    """``repo_of``, which for a folder that is gone gives the repository ``store`` remembers
    it was of: a ledger's ``#1`` still says which issue."""

    @functools.cache  # the store is read once, and only for a folder with no repository
    def seen() -> dict[str, str]:
        held = [d for d in map(store.get, list(store)) if isinstance(d, Mapping)]
        # a folder's name may be used again: the last one seen in it
        held.sort(key=lambda d: str(d.get("at") or ""))
        was = [w for d in held if isinstance(w := d.get("session"), Mapping)]
        return {str(w.get("cwd")): str(w["repo"]) for w in was if w.get("repo")}

    def found(cwd: str) -> str:
        return repo_of(cwd) or seen().get(cwd, "")

    return found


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
    resume_of: Callable[[LiveSession], str] = _resume_line,
    store: MutableMapping[str, dict] | None = None,
    now: float | None = None,
) -> dict:
    """One look at what every session waits on; ``{"waiting", "due"}``, with ``briefs``
    when there are any.

    ``waiting``: ``{session, session_id, url, state}`` for each reference a session waits on
    that is not due (``state`` ``unknown`` when the store does not know it). ``due``:
    ``{session, session_id, refs, result}`` per session owed a notice, with ``result``
    ``told``, ``not told`` (without ``tell_them``) or ``later: <why>``. ``briefs``:
    ``{session, session_id, refs, text}`` per ended session whose wait is over, the same on
    every run for as long as that holds.

    With ``tell_them`` a notice is recorded as given just before it is posted, and taken back
    when the post is refused: a second tick never repeats one, and a refusal loses none. One
    that cannot be recorded is not posted, and one session's failure never stops the rest.
    """
    store = dflt_store() if store is None else store
    now = time.time() if now is None else now
    waiting: list[dict] = []
    due: list[dict] = []
    # its worktree may go before the session does
    repo_of = repo_then(store, repo_of)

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
                    "session": {  # what a brief needs once it is gone
                        "name": session.name,
                        "cwd": session.cwd,
                        "repo": repo_of(session.cwd),
                        "transcript": str(session.transcript or ""),
                    },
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

    briefs: list[dict] = []

    def look_back(session: LiveSession, who: dict) -> None:
        doc = store.get(session.session_id)
        before, told = _noted(doc, "seen_open"), _noted(doc, "told")
        over = []
        waits = _waits(session, ledger_of=ledger_of, repo_of=repo_of)
        for url, line in waits.items():
            state = ref_state(url) or {} if url in before else {}
            if state.get("state", "unknown") in ("open", "unknown"):
                continue
            if _later(state.get("closed_at"), told.get(url)):
                over.append({"url": url, "line": line, **state})
        if over:
            state = str(ledger_of(session.name).get("state") or "").strip()
            state = state.partition("\n")[0]
            text = brief(session, over, resume=resume_of(session), state=state)
            briefs.append({**who, "refs": [r["url"] for r in over], "text": text})

    def each(found: Iterable[LiveSession], look: Callable[..., None]) -> None:
        for session in found:
            who = {"session": session.label, "session_id": session.session_id}
            try:
                look(session, who)
            except Exception as exc:  # noqa: BLE001 -- one session never stops the rest
                log_failure(f"after-close {session.label!r}: {exc!r}")

    listed = list(sessions)
    live = {session.session_id for session in listed}
    each(listed, look)
    each(ended(store, live=listed, now=now), look_back)
    if tell_them:
        _prune(store, live=live, now=now)
    return {"waiting": waiting, "due": due, **({"briefs": briefs} if briefs else {})}
