"""After a waited-on issue closes, tell the sessions that were waiting on it (#215).

A session that waits on a person writes what it waits for in its ledger's ``open
questions``, and usually names the issue. When that issue closes, nothing tells the session:
it sits idle on work that is free. :func:`tick` closes that gap, one step per call:

1. Read what each live session of this machine waits on: the issues and pull requests its
   *own* ledger names under ``open questions``, or in a ``state`` that says it is blocked or
   waiting (:func:`waits_of`). A state that says what it is working on is no wait.
2. Look each one up in :mod:`crowsnest.refstate`'s store. One that is open is remembered as
   *seen open*. One that is closed now, and was seen open for this session before, is due. An
   issue that was closed already when the session first named it is never due, so an old
   mention says nothing.
3. Tell each idle session once, in one message, about everything due to it: which reference
   closed and when, its own ledger line, and what openloops says the close freed
   (:func:`openloops.unblocks.unblocks`, ADR-015 section 5). A session that is busy, waits
   on a prompt, or does not accept messages is not told now; what it is owed stays
   remembered and the next tick tries again.

A notice carries no words of anybody else: no title, no comment, no command output. Those can
be written by strangers on a public repository, and a session reads a message as a request.
It carries references, times and the session's own line, cleaned of credentials.

**Nothing is told unless asked** (``tell_them``, ``crowsnest after-close --tell``), and nothing
is remembered either: without it a tick only reports. Nothing schedules it.

Seams of :func:`tick`: ``ledger_of=`` (``(name) -> fields``), ``repo_of=`` (``(cwd) ->
url``), ``ref_state=`` (``(url) -> {state, closed_at} | None``), ``plan_of=`` (``(url) ->
openloops' plan``), ``not_now=`` (``(session) -> why it cannot be told now``), ``tell=``
(``(session, text) -> Any``, raising to refuse) and ``store=`` (a ``MutableMapping`` by session id, by default one JSON file each under ``<data
dir>/after-close/``).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from pathlib import Path
from typing import Any

from crowsnest.digest import _identity, _label, asks_nothing, clean, lines_of, refs_of
from crowsnest.recent import JsonFiles, _epoch, _ledger, _own, _repo, stamp
from crowsnest.registry import LiveSession

__all__ = [
    "dflt_store",
    "dflt_tell",
    "not_now",
    "notice",
    "plan_of",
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

Plan = Mapping[str, Any]


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per session id under ``root`` (default ``<data dir>/after-close``)."""
    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "after-close"
    return JsonFiles(Path(root))


def waits_of(fields: Mapping, *, repo_url: str = "") -> dict[str, str]:
    """``{url: the ledger line that names it}`` for what a ledger's fields say is waited on.

    >>> fields = {'state': 'working on o/r#9', 'open_questions':
    ...           '- squash o/r#1 or rebase?' + chr(10) + '- none (#2 landed)'}
    >>> waits_of(fields)
    {'https://github.com/o/r/issues/1': 'squash o/r#1 or rebase?'}
    >>> list(waits_of({'state': 'blocked: #7 needs a key'}, repo_url='https://github.com/o/r'))
    ['https://github.com/o/r/issues/7']
    """
    lines = lines_of(str(fields.get("open_questions") or ""))
    state = str(fields.get("state") or "").strip()
    if _WAITING_STATE.match(state):
        lines.append(state)
    found: dict[str, tuple[str, str]] = {}
    for line in lines:
        line = re.sub(r"^[-*+]\s+", "", line)
        if asks_nothing(line):
            continue
        for url in refs_of({"repo_url": repo_url}, line):
            found.setdefault(_identity(url), (url, line))  # /issues/5 and /pull/5 are one
    return dict(found.values())


def _waits(session: LiveSession, *, ledger_of, repo_of) -> dict[str, str]:
    """What ``session`` waits on, from its own ledger. A ledger is keyed by name, so one
    another session wrote last says nothing about this one."""
    fields = ledger_of(session.name)
    if not _own(fields, session.session_id):
        return {}
    return waits_of(fields, repo_url=repo_of(session.cwd))


def repos_named(
    sessions: Iterable[LiveSession],
    *,
    ledger_of: Callable[[str], Mapping] = _ledger,
    repo_of: Callable[[str], str] = _repo,
) -> list[str]:
    """Every ``owner/repo`` the sessions wait on something in, to refresh before a tick."""
    return sorted(
        {
            "/".join(url.split("/")[3:5])
            for s in sessions
            for url in _waits(s, ledger_of=ledger_of, repo_of=repo_of)
        }
    )


def plan_of(url: str) -> Plan:
    """What openloops says closing ``url`` freed. Reads GitHub; changes nothing."""
    from openloops.unblocks import unblocks

    return unblocks(url, loops_source=tuple)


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


def _freed(plan: Plan) -> str:
    """What a close freed, in one line: references only.

    >>> _freed({'blocked': [{'ref': 'o/r#2', 'free': True, 'other_blockers': []},
    ...                     {'ref': 'o/r#3', 'free': False, 'other_blockers': ['o/r#4']},
    ...                     {'ref': 'o/r#5', 'free': None, 'other_blockers': None}]})
    'It blocked o/r#2 (free now), o/r#3 (still waits on o/r#4), o/r#5 (its other blockers could not be read).'
    """
    said = []
    for row in plan.get("blocked") or ():
        if row.get("free"):
            now = "free now"
        elif row.get("free") is None:
            now = "its other blockers could not be read"
        else:
            now = f"still waits on {', '.join(row.get('other_blockers') or ())}"
        said.append(f"{row['ref']} ({now})")
    return f"It blocked {', '.join(said)}." if said else ""


def notice(due: Iterable[Mapping]) -> str:
    """The message for one session: ``due`` rows are ``{url, state, closed_at, line, freed}``.

    >>> print(notice([{'url': 'https://github.com/o/r/issues/1', 'state': 'closed',
    ...                'closed_at': '2026-02-01T10:00:00Z', 'line': 'rotate the key (o/r#1)',
    ...                'freed': ''}]))
    Closed since your ledger named it as something you wait on:
    - o/r#1: closed 2026-02-01T10:00:00Z. https://github.com/o/r/issues/1
      Your line: "rotate the key (o/r#1)"
    Closed does not say how it ended: read it first. If it frees your work, carry on within what you were already asked to do. Then update your ledger's open questions.
    """
    lines = ["Closed since your ledger named it as something you wait on:"]
    for row in due:
        when = f" {row['closed_at']}" if row.get("closed_at") else ""
        lines.append(f"- {_label(row['url'])}: {row['state']}{when}. {row['url']}")
        quoted = " ".join(clean(row["line"]).split())
        if len(quoted) > MAX_LINE:
            quoted = quoted[:MAX_LINE].rstrip() + "…"
        lines.append(f'  Your line: "{quoted}"')
        if row.get("freed"):
            lines.append(f"  {row['freed']}")
    lines.append(
        "Closed does not say how it ended: read it first. If it frees your work, carry on "
        "within what you were already asked to do. Then update your ledger's open questions."
    )
    return "\n".join(lines)


def _seen_open(doc: Mapping | None) -> dict[str, str]:
    """``{url: when it was first seen open}`` of a stored document, whatever its shape."""
    seen = doc.get("seen_open") if isinstance(doc, Mapping) else None
    return dict(seen) if isinstance(seen, Mapping) else {}


def _prune(store: MutableMapping[str, dict], *, live: set[str], now: float) -> None:
    for key in list(store):
        if key in live:
            continue
        at = _epoch((store.get(key) or {}).get("at"))
        if at is None or now - at > KEEP_DAYS * 86400:
            store.pop(key, None)


def tick(
    sessions: Iterable[LiveSession],
    *,
    ref_state: Callable[[str], Mapping | None],
    tell_them: bool = False,
    ledger_of: Callable[[str], Mapping] = _ledger,
    repo_of: Callable[[str], str] = _repo,
    plan_of: Callable[[str], Plan] = plan_of,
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
    when the post is refused: a second tick never repeats one, and a refusal loses none.
    """
    store = dflt_store() if store is None else store
    now = time.time() if now is None else now
    waiting, due = [], []
    plans: dict[str, str] = {}
    live = set()

    def freed(url: str) -> str:
        if url not in plans:
            try:
                plans[url] = _freed(plan_of(url))
            except Exception:  # noqa: BLE001 -- the close is worth telling without its plan
                plans[url] = ""
        return plans[url]

    for session in sessions:
        live.add(session.session_id)
        who = {"session": session.label, "session_id": session.session_id}
        before = _seen_open(store.get(session.session_id))
        after: dict[str, str] = {}
        closed = []
        for url, line in _waits(session, ledger_of=ledger_of, repo_of=repo_of).items():
            state = ref_state(url)
            if state is not None and state["state"] != "open" and url in before:
                closed.append({"url": url, "line": line, **state})
                continue
            if state is not None and state["state"] == "open":
                after[url] = before.get(url) or stamp(now)
            elif state is None and url in before:
                after[url] = before[url]
            waiting.append(
                {**who, "url": url, "state": (state or {}).get("state", "unknown")}
            )
        owed = {row["url"]: before[row["url"]] for row in closed}

        def keep(seen: Mapping[str, str], *, sid: str = session.session_id) -> None:
            if seen or sid in store:
                store[sid] = {"v": VERSION, "at": stamp(now), "seen_open": dict(seen)}

        if tell_them:
            keep({**after, **owed})
        if not closed:
            continue
        now_due, rest = closed[:MAX_REFS], closed[MAX_REFS:]
        result = "not told"
        if tell_them and (why := not_now(session)):
            result = f"later: {why}"
        elif tell_them:
            keep({**after, **{row["url"]: owed[row["url"]] for row in rest}})
            try:
                tell(
                    session,
                    notice({**row, "freed": freed(row["url"])} for row in now_due),
                )
                result = "told"
            except Exception as exc:  # noqa: BLE001 -- one session never stops the rest
                keep({**after, **owed})
                result = f"later: {exc}"
        due.append({**who, "refs": [row["url"] for row in now_due], "result": result})
    if tell_them:
        _prune(store, live=live, now=now)
    return {"waiting": waiting, "due": due}
