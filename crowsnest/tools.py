"""The operations, as plain functions: JSON-able arguments in, JSON-able dicts out.

This is the single list every surface dispatches from. The CLI renders these; an MCP
server or an HTTP endpoint would reference them by name and get the same dicts. Nothing
here prints, exits, or knows which surface called it.

>>> roster(home='/nonexistent-dir-for-doctest')['counts']
{'waiting': 0, 'busy': 0, 'shell': 0, 'idle': 0, 'other': 0}
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import time
import warnings
from collections import Counter
from collections.abc import (
    Callable,
    Collection,
    Iterable,
    Mapping,
    MutableMapping,
    Sequence,
)
from dataclasses import replace
from datetime import datetime, timezone
from functools import lru_cache, partial
from pathlib import Path
from typing import Any

from openloops.tools import show as _openloops_digest

from crowsnest import groupings
from crowsnest.activity import RECENT_TOOLS, read_activity, read_turns
from crowsnest.assistant import assistant_marker
from crowsnest.config import (
    attention_settings,
    configured_homes,
    homes,
    liveness_rule,
    theme_table,
)
from crowsnest.lineage import from_records as _from_records
from crowsnest.lineage import open_command as _open_command
from crowsnest.lineage import spawned_sessions
from crowsnest.registry import (
    STATUSES,
    LiveSession,
    claude_home,
    live_sessions,
)
from crowsnest.report import DFLT_TITLE, question_marks, render_report
from crowsnest.rows import RowContext, dflt_row_context

__all__ = [
    "attention_export",
    "attention_import",
    "backfill_lineage",
    "brief",
    "close",
    "done",
    "finished",
    "guard_tick",
    "guard_units",
    "later",
    "lineage",
    "live",
    "log",
    "note",
    "publish",
    "reap",
    "recap",
    "repo_url",
    "report",
    "resolve",
    "revive",
    "revive_killed",
    "roster",
    "seen",
    "sessions",
    "show",
    "tell",
    "told",
    "triage",
    "turns",
    "typed_by_session",
    "undo",
    "unseen",
]

#: How many issue or PR references a roster row carries. The page shows them; ``show``
#: carries them all.
ROSTER_LOCATORS = 4

#: How many resolved links a roster row carries. More than the locator cap because these
#: are the row's whole reference list -- what it said, what it wrote down, what it is
#: waiting on -- rather than the pull requests alone.
ROSTER_LINKS = 8

_SSH_REMOTE = re.compile(r"^([\w.-]+)[:/](.+)$")


def _normalise_remote(raw: str) -> str:
    """An ``origin`` URL as a browser link, or ``''`` when it is not one.

    >>> _normalise_remote('git@github.com:o/r.git')
    'https://github.com/o/r'
    >>> _normalise_remote('https://github.com/o/r.git')
    'https://github.com/o/r'
    >>> _normalise_remote('ssh://git@github.com/o/r')
    'https://github.com/o/r'
    >>> _normalise_remote('/local/bare/repo.git')
    ''

    A name or a token written into the address is no part of the link:

    >>> _normalise_remote('https://' + 'me:made-up' + '@github.com/o/r.git/')
    'https://github.com/o/r'
    >>> _normalise_remote('ssh://' + 'me:made/up' + '@github.com/o/r?token=x')
    'https://github.com/o/r'
    """
    scheme, _, rest = raw.strip().rpartition("://")
    # up to the last `@` before the path's end: a password may hold a slash
    rest = re.split(r"[?#]", rest.rsplit("@", 1)[-1])[0].rstrip("/").removesuffix(".git")
    if scheme.lower() in ("http", "https"):
        return f"{scheme.lower()}://{rest}"
    if rest.startswith("/") or not rest:
        return ""
    m = _SSH_REMOTE.match(rest)
    return f"https://{m.group(1)}/{m.group(2)}" if m else ""


@lru_cache(maxsize=256)
def repo_url(cwd: str) -> str:
    """The browser URL of the repository at ``cwd``'s ``origin``, or ``''``.

    Read once per directory per process: a roster asks for forty directories, most of
    them the same few repositories.
    """
    if not cwd:
        return ""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return _normalise_remote(out.stdout) if out.returncode == 0 else ""


#: How much of a prompt or a reply a roster row carries. ``show`` carries it whole.
ROSTER_TEXT_LIMIT = 240


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def sessions(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
) -> list[LiveSession]:
    """The live sessions of one home, or of every configured home when ``all_homes``.

    With ``all_homes`` each record carries the name of the home it came from, and a home
    marked ``remote`` in the config is read with a freshness rule instead of a pid check.
    Rows keep the roster order within each home; homes come in config order.
    """
    if not all_homes:
        return live_sessions(home=home)
    found: list[LiveSession] = []
    for h in homes(path=config):
        rule = liveness_rule(h)
        found.extend(live_sessions(home=h.path, home_name=h.name, is_live=rule))
    return found


def _tag(session: LiveSession) -> str:
    return f"{session.label}@{session.home}" if session.home else session.label


def _candidates(sessions_: Iterable[LiveSession]) -> list[str]:
    """The candidates of an ambiguity: one per session, and each one pasteable back in.

    Two sessions sharing a name *within* one home share a tag (crowsnest#42's family), so
    a set of tags would answer an ambiguity with a single candidate. Where the tag does
    not tell them apart, the session id does -- and the id, not a tag with the id in
    parentheses, because every candidate here is an argument the person is about to
    re-run: ``resolve`` takes a whole id before anything else, and ids are unique within
    a home, so no two candidates can come out the same.

    A session is addressed by home *and* id, because a synced home holds another
    machine's ids: the same id under two homes is two rows, and its two tags differ.
    """
    found = {(s.home, s.session_id): s for s in sessions_}.values()
    shared = Counter(_tag(s) for s in found)
    return sorted(_tag(s) if shared[_tag(s)] == 1 else s.session_id for s in found)


def _home_to_pin(
    *, home: str | Path | None, all_homes: bool, config: str | Path | None
) -> Path | None:
    """The directory a printed ``crowsnest open`` must name to reach rows read this way.

    ``None`` when the rows come from homes the config file's ``[[homes]]`` entries name:
    ``--all-homes`` reads that file, which is the same whichever account the pasting
    terminal runs. Otherwise the directory itself. That covers one home read, and
    ``--all-homes`` with a config file that names no homes (or no file at all). That case
    falls back to the *current* ``$CLAUDE_CONFIG_DIR``: the pasting shell's, not this one's.
    """
    if all_homes and configured_homes(path=config):
        return None
    return claude_home(None if all_homes else home)


class AmbiguousSession(KeyError):
    """A name that matches several live sessions (still a ``KeyError``: one that matches
    none is a plain one, and the courier tells the two apart, #460)."""


class NoSuchSession(KeyError):
    """A name or id that matches no live session (#564): ``crowsnest tell`` exits with its
    own status for it, so a caller can deliver elsewhere. Still a ``KeyError``."""


def resolve(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    exact: bool = False,
) -> LiveSession:
    """The live session a human means by ``session``.

    ``exact`` takes only a whole label (the name, or an unnamed session's id head) or a
    whole id, for a caller with nobody to catch a wrong pick: an intent delivered by the
    courier names a row of a page published a minute ago, whose session may have exited
    while another, whose name it begins, lives on.

    Tried in order: the exact session id, the exact registry name, a unique name prefix, a
    unique session-id prefix, the pid. ``name@home`` names a session in one home when
    several homes are read. Raises ``KeyError`` naming the candidates when nothing or too
    much matches -- an ambiguous pick is a wrong pick half the time.

    The exact id comes first because it is what a printed ``crowsnest open`` names
    (:func:`crowsnest.lineage.open_command`), and a whole id must not lose to its own
    prefix: an id that happens to begin another session's id would otherwise be ambiguous.
    """
    wanted = session.strip()
    candidates = sessions(home=home, all_homes=all_homes, config=config)
    if "@" in wanted and all_homes:
        wanted, _, in_home = wanted.rpartition("@")
        candidates = [s for s in candidates if s.home == in_home]
    if exact:
        found = [s for s in candidates if wanted and wanted in (s.label, s.session_id)]
        if len(found) == 1:
            return found[0]
        if found:
            raise AmbiguousSession(
                f"{session!r} is the whole name or id of more than one live session: "
                f"{', '.join(_candidates(found))}"
            )
        near = _candidates(
            c
            for c in candidates
            if wanted and (c.name.startswith(wanted) or c.session_id.startswith(wanted))
        )
        hint = f"; did you mean {', '.join(near)}? (name it whole)" if near else ""
        raise NoSuchSession(
            f"{session!r} is the whole name or id of no live session{hint}"
        )
    sessions_ = candidates
    by_whole_id = [s for s in sessions_ if s.session_id == wanted]
    if len(by_whole_id) == 1:
        return by_whole_id[0]
    exact = [s for s in sessions_ if s.name == wanted]
    if len(exact) == 1:
        return exact[0]
    by_name = [s for s in sessions_ if s.name.startswith(wanted)]
    by_id = [s for s in sessions_ if s.session_id.startswith(wanted)]
    by_pid = [s for s in sessions_ if wanted.isdigit() and s.pid == int(wanted)]
    for group in (by_name, by_id, by_pid):
        if len(group) == 1:
            return group[0]
    matches = _candidates(exact + by_name + by_id + by_pid)
    if matches:
        raise AmbiguousSession(f"{wanted!r} is ambiguous: {', '.join(matches)}")
    raise NoSuchSession(f"no live session matches {wanted!r}")


def roster(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    activity: bool = True,
    links: bool | None = None,
    ledger_dir: str | Path | None = None,
    resolvers: Iterable[Callable[..., Any]] | None = None,
    text_limit: int = ROSTER_TEXT_LIMIT,
    archive: bool = False,
    claims_store: MutableMapping[str, Any] | None = None,
    background=None,
    memory: bool = False,
    watches: bool = False,
    scheduler=None,
    _pages: dict | None = None,
) -> dict:
    """Every live session, most urgent first, each with a clipped view of its activity.

    ``background`` (a callable returning :func:`crowsnest.agents.blocked_background`'s
    list, or ``None``) adds ``background_blocked``: the background sessions that wait on
    the person and hold no process, which the registry cannot list (#187). Off by default
    (``None``): the command costs a subprocess, and reads only this machine's own account.

    ``activity=False`` skips the transcript tails and answers from the registry alone --
    instant, and enough to know who is waiting. ``all_homes`` reads every configured
    home (see :mod:`crowsnest.config`) and stamps each row with its home's name.

    ``links`` resolves the references each session wrote -- in its last words, in the
    question it is waiting on, and in its ledger -- into URLs, so the page can render
    every one of them as a link rather than as text a reader has to reconstruct
    (:mod:`crowsnest.links`; ``resolvers`` is that module's seam, and ``ledger_dir`` says
    where the ledgers are).

    **It follows ``activity`` unless it is asked for.** Resolving costs a ledger read per
    session, which is nothing next to a transcript tail and everything next to a registry
    listing -- and ``activity=False`` promises "instant". Pass ``links=True`` to have both.

    ``ledger_dir=None`` is the config file's ``[report] ledger_dir``
    (:func:`crowsnest.config.report_settings`), the ledgers the report reads, else
    ``<data dir>/ledger``.

    Every row carries ``model`` and ``model_source``: the model the session was started
    on and where that was read (``'flag'``, ``'settings'`` for the account's default it
    inherited, ``''`` when unknown or on another machine; :func:`crowsnest.spawn.session_model`).

    Every row carries ``add_dirs``: the folders the session was started with beside its
    ``cwd`` (:func:`crowsnest.lineage.added_folders`), ``[]`` for none, and ``None`` when
    nobody recorded it, as for a session ``crowsnest spawn`` did not start. What was added
    later, in the session or by a resume by hand, is not seen. A home that is a copy of
    another machine's says it only when the copy brings that machine's record along
    (:func:`crowsnest.lineage.brought_path`).

    Every row carries ``said_at`` and ``said_at_basis``, which say when the thing the row
    quotes was said, taken from its source (:mod:`crowsnest.said`). That thing is the last
    words, the question the session waits on, or the call in flight. Both are empty when
    no source gives a time. Every surface renders the time from these two fields.

    ``archive=True`` (#303) gives each session that said it can be archived
    (:func:`archivable`) an ``archive`` field, ``{"archivable": bool, "why": str}``:
    archivable only when the closing checks agree (:func:`crowsnest.guard.archive_state`),
    so one with unlanded work of its own is not, whatever it said. Off by default, since
    it runs git for those sessions; a session on another machine is never judged (its
    checkouts are not here), and a failure leaves the rows unmarked and says why in
    ``archive_error``.

    ``memory=True`` (#516, off by default: it costs one ``ps`` call) gives each session of
    this machine an ``rss_mb``, the resident size of its process tree
    (:mod:`crowsnest.memory`); a session on another machine gets none.

    ``watches=True`` (#373, off by default: it reads whenthen) gives a session whose
    standing watch is overdue a ``watch_overdue`` field, the names of those watches
    (:func:`crowsnest.standing.overdue_by_session`; ``scheduler`` is its seam).

    A session holding a live claim on GitHub (:func:`claim`, ADR 0002) gets a ``claims``
    field, the URLs it holds, from this machine's record (``claims_store``); nothing is
    fetched, and a row with none has no such field.
    """
    links = activity if links is None else links
    if links:  # the only use of a ledger; `--brief` reads no config table it does not use
        ledger_dir = _configured_ledgers(ledger_dir, config=config)
    found = sessions(home=home, all_homes=all_homes, config=config)
    # Every row carries the command that reaches it from a terminal, pinned to the home it
    # was read from -- otherwise it reads whichever account the pasting shell selects.
    read_from = _home_to_pin(home=home, all_homes=all_homes, config=config)
    # One read per ledger for the whole roster. `links` and `triage` both want the same
    # file, and reading it twice is the kind of waste that only shows up when `ledger_dir`
    # points at a synced home, which is what that seam is for.
    pages = (
        _pages
        if _pages is not None
        else (_ledgers_for({s.label for s in found}, ledger_dir) if links else {})
    )
    rows = [
        _roster_row(
            s,
            activity=activity,
            links=links,
            ledger_dir=ledger_dir,
            resolvers=resolvers,
            text_limit=text_limit,
            page=pages.get(s.label),
            home_dir=read_from,
        )
        for s in found
    ]
    for s, row in zip(found, rows):
        row["model"], row["model_source"] = _model_row(
            s, home=home, all_homes=all_homes, config=config
        )
    added = _added_folders(found, home=home, all_homes=all_homes, config=config)
    for s, row in zip(found, rows):
        row["add_dirs"] = added.get((s.home, s.session_id))
    out = {}
    if archive:
        states = _archive_states(found, config=config)
        if "" in states:
            out["archive_error"] = states.pop("")["error"]
        for s, row in zip(found, rows):
            if s.session_id in states:
                row["archive"] = states[s.session_id]
    if memory:
        from crowsnest import memory as _memory
        from crowsnest.registry import is_local

        # this machine's process table only: a remote pid is another machine's (#521)
        here = [s for s in found if is_local(s.pid_domain)]
        sizes = _memory.rss_by_session(sessions=lambda: here)
        for s, row in zip(found, rows):
            if s.session_id in sizes:
                row["rss_mb"] = sizes[s.session_id]
    if watches:
        from crowsnest.standing import overdue_by_session

        late = overdue_by_session(scheduler=scheduler)
        for row in rows:
            if late.get(row["label"]):
                row["watch_overdue"] = late[row["label"]]
    held = _held_claims(claims_store)
    for s, row in zip(found, rows):
        if held.get(s.session_id):
            row["claims"] = held[s.session_id]
    if background is not None:
        # one the roster already lists (a live process with a registry record) is not
        # a session that "holds no process" (#402)
        shown = {s.session_id for s in found}
        waiting = [w for w in background() or [] if w.get("session_id") not in shown]
        if waiting:
            out["background_blocked"] = waiting
    _add_session_links(rows, home=home, config=config)
    from crowsnest.said import with_said

    return {"sessions": [with_said(r) for r in rows], "counts": _counts(rows), **out}


def _add_session_links(rows: list[dict], *, home=None, config=None) -> None:
    """Give each row with a claude.ai link a ``session_link``: the same link with its
    home's ``link_scheme`` (#563). A row of a one-home roster names no home: it is the
    one asked about, else the default one."""
    from crowsnest.config import link_scheme
    from crowsnest.registry import with_scheme

    schemes: dict[str, str] = {}
    for row in rows:
        if not row.get("session_url"):
            continue
        where = str(row.get("home") or home or "")
        if where not in schemes:
            schemes[where] = link_scheme(where, path=config)
        row["session_link"] = with_scheme(row["session_url"], schemes[where])


def session_link(
    url: str, *, home: str | Path | None = None, config: str | Path | None = None
) -> str:
    """``url`` with the ``link_scheme`` of ``home`` (a ``[[homes]]`` name or folder;
    none: the default home), for a surface that prints a session's link (#563).

    >>> session_link("", home="main")
    ''
    """
    from crowsnest.config import link_scheme
    from crowsnest.registry import with_scheme

    return with_scheme(url, link_scheme(home, path=config)) if url else ""


def memory(*, top: int | None = None, ps=None, sessions=None, machine=None) -> dict:
    """What each live session of this machine holds in memory (#516): the size of its
    process tree, its largest children by command name, the total and the machine's own
    figure. Read-only (:func:`crowsnest.memory.measure`; ``ps``, ``sessions`` and
    ``machine`` are its seams)."""
    from crowsnest import memory as _memory

    return _memory.measure(
        ps=ps,
        sessions=sessions,
        machine=machine,
        **({} if top is None else {"top": top}),
    )


def memory_kill_orphans(targets, **seams) -> dict:
    """SIGTERM those ``(pid, token)`` that :func:`memory_orphans` still lists now (#547);
    the others are kept, with why (:func:`crowsnest.memory.kill_orphans`)."""
    from crowsnest import memory as _memory

    return _memory.kill_orphans(targets, **seams)


def memory_orphans(*, ps=None, env=None, names=None, command=None) -> dict:
    """The processes sessions left running after they exited (#518), with one ``kill``
    line to propose, never run. Read-only (:func:`crowsnest.memory.orphans`)."""
    from crowsnest import memory as _memory

    return _memory.orphans(ps=ps, env=env, names=names, command=command)


def _held_claims(store: MutableMapping[str, Any] | None = None) -> dict[str, list[str]]:
    """Each session's live claims by this machine's record; ``{}`` when unreadable."""
    from crowsnest import ghclaims

    held: dict[str, list[str]] = {}
    try:
        for c in ghclaims.local_claims(store):
            if c["live"]:
                held.setdefault(c["session_id"], []).append(c["target"])
    except Exception:  # noqa: BLE001 -- a decoration; it must never cost the roster
        return {}
    return held


def _archive_states(found, *, config: str | Path | None) -> dict[str, dict]:
    """:func:`crowsnest.guard.archivable` for this machine's sessions among ``found``.

    Every row of ``found``, other machines' included, tells who is a parent; only this
    machine's are judged, since only their checkouts are here. A failure judges none:
    the mark decorates the roster and must never cost it.
    """
    from crowsnest import guard
    from crowsnest.registry import is_local

    try:
        # A mark, not a close: answers read from unchanged transcripts are reused (#638).
        ctx = guard.archive_context(
            sessions=found, config=config, derived=guard.derived_store()
        )
        here = [s for s in found if is_local(s.pid_domain)]
        marks = guard.archivable(here, ctx=ctx)
        guard.prune_derived()
        return marks
    except Exception as exc:  # noqa: BLE001 -- decoration; reported, never raised
        return {"": {"error": f"{type(exc).__name__}: {exc}"}}


def _session_model(pid: int, *, home: str | Path | None = None) -> tuple[str, str]:
    """:func:`crowsnest.spawn.session_model`, looked up late so a test can replace it."""
    from crowsnest.spawn import session_model

    return session_model(pid, home=home)


def _model_row(
    s: LiveSession, *, home: str | Path | None, all_homes: bool, config: str | Path | None
) -> tuple[str, str]:
    """``(model, source)`` for a roster row (#160); ``('', '')`` for another machine's.

    Read off the local process's command line, so a home marked ``remote`` -- whose pids
    belong to another machine -- is never asked.
    """
    if not all_homes:
        return _session_model(s.pid, home=home)
    found = {h.name: h for h in homes(path=config)}.get(s.home)
    if found is None or found.remote:
        return "", ""
    return _session_model(s.pid, home=found.path)


def _added_folders(
    found: Sequence[LiveSession],
    *,
    home: str | Path | None,
    all_homes: bool,
    config: str | Path | None,
) -> dict[tuple[str, str], list[str]]:
    """The ``add_dirs`` of each session of ``found`` they are known of, by home and id: what
    this machine recorded when it started it, else what its home brought along; the other
    way round for a home of another machine, whose own record is the one it brought."""
    from crowsnest.lineage import added_folders, brought_path

    where = (
        {h.name: (h.path, h.remote) for h in homes(path=config)}
        if all_homes
        else {s.home: (claude_home(home), False) for s in found}
    )
    here = added_folders() if found else {}
    by_home = {}
    for name, (path, remote) in where.items():
        brought = added_folders(lineage_path=brought_path(path))
        by_home[name] = {**here, **brought} if remote else {**brought, **here}
    return {
        (s.home, s.session_id): by_home[s.home][s.session_id]
        for s in found
        if s.session_id in by_home.get(s.home, {})
    }


def _counts(rows) -> dict:
    """How many rows are in each registry status, and how many in none of them."""
    counts = {status: sum(r["status"] == status for r in rows) for status in STATUSES}
    counts["other"] = len(rows) - sum(counts.values())
    return counts


def _tail_cache():
    """The tail cache the roster reads through (:func:`crowsnest.activity.dflt_cache`):
    most sessions sit idle, and re-reading their unchanged transcripts every minute was
    the page's main cost."""
    from crowsnest.activity import dflt_cache

    return dflt_cache()


def _roster_row(
    s: LiveSession,
    *,
    activity: bool = True,
    links: bool = True,
    ledger_dir: str | Path | None = None,
    resolvers: Iterable[Callable[..., Any]] | None = None,
    text_limit: int = ROSTER_TEXT_LIMIT,
    page: dict | None = None,
    home_dir: Path | None = None,
) -> dict:
    """One roster row: the registry record, a clipped view of its activity, its links.

    The one place a row is built, so that the attention verbs pin a revision computed from
    exactly the row the page shows -- clipping and link cap included. ``home_dir`` is what
    the row's ``open_command`` pins (:func:`_home_to_pin`).
    """
    row = s.as_dict()
    row["open_command"] = _open_command(row, home_dir=home_dir)
    row["repo_url"] = repo_url(s.cwd)
    marker = assistant_marker(s.cwd)
    if marker is not None:
        row["assistant"] = marker  # an embedded assistant (crowsnest.assistant)
    if activity:
        act = read_activity(
            s.transcript, session_id=s.session_id, recent=3, cache=_tail_cache()
        )
        row["activity"] = {
            "last_event_at": act.last_event_at,
            "last_user_prompt": _clip(act.last_user_prompt, text_limit),
            "last_assistant_text": _clip(act.last_assistant_text, text_limit),
            "recent_tools": list(act.recent_tools),
            "in_flight": list(act.in_flight),
            "pending_question": act.pending_question,
            "turn_open": act.turn_open,
            "errored": act.errored,
            "git_branch": act.git_branch,
            "last_text_at": act.last_text_at,
            "tail_turns": act.tail_turns,
            "locators": list(act.locators[-ROSTER_LOCATORS:]),
        }
    if links:
        row["links"] = _links_of(
            row,
            ledger_dir=ledger_dir,
            resolvers=resolvers,
            limit=ROSTER_LINKS,
            page=page,
        )
    return row


#: The resolvers that attach a loose reference to *this* session's repository. They are
#: the ones that must only be shown text the session wrote **about its own work**.
_NEEDS_THE_REPO = ("from_issue_refs", "from_commits")


def _links_of(
    row: dict,
    *,
    ledger_dir: str | Path | None = None,
    resolvers: Iterable[Callable[..., Any]] | None = None,
    limit: int | None = ROSTER_LINKS,
    page: dict | None = None,
) -> list[dict]:
    """Every reference one session wrote, resolved as far as it can honestly be.

    Three sources: the pull requests the transcript recorded for itself (openloops' own
    locators, already typed and already URLs), the session's ledger, and its last words
    plus the question it is waiting on.

    **Two pools, not one, and this is the whole subtlety.** A loose ``#17`` or a loose sha
    only means something against a repository, and the only repository crowsnest can
    supply is the one the session's working directory names. That is right for what the
    session says about its own work -- its last words, the question it is waiting on, the
    ledger's mechanical ``last asked`` / ``last said``. It is *not* right for the ledger's
    free part, which is prose where a session discusses whatever it likes: a ledger that
    quotes another project's ``#573`` would otherwise produce a link to this project's
    573, and on a repository with six hundred issues that is a page which exists and is
    about something else. So the free part is shown only the resolvers that need no
    context -- markdown links, bare URLs, ``owner/repo#N``, all of which name their own
    repository -- and loses nothing except guesses.

    ``limit=None`` keeps them all, which is what ``show`` wants; a roster row wants a few.
    """
    from crowsnest.links import DFLT_RESOLVERS, MAX_LINKS, identity, label_for
    from crowsnest.links import resolve as _resolve

    act = row.get("activity") or {}
    context = {"repo_url": row.get("repo_url") or ""}
    found: dict[str, dict] = {}
    for loc in act.get("locators") or ():
        if isinstance(loc, Mapping) and loc.get("url"):
            url = str(loc["url"])
            found.setdefault(
                identity(url), {**loc, "text": label_for(url, loc.get("text", ""))}
            )
    page = (
        page
        if page is not None
        else _ledger_page(str(row.get("label") or ""), ledger_dir)
    )
    chosen = DFLT_RESOLVERS if resolvers is None else tuple(resolvers)
    own_work = "\n".join(
        part
        for part in (
            str(act.get("last_assistant_text") or ""),
            str(act.get("pending_question") or ""),
            str(row.get("waiting_for") or ""),
            page["fields"].get("last_asked", ""),
            page["fields"].get("last_said", ""),
        )
        if part
    )
    pools = (
        (own_work, chosen),
        (
            page["free"],
            [r for r in chosen if getattr(r, "__name__", "") not in _NEEDS_THE_REPO],
        ),
    )
    for text, pool in pools:
        for link in _resolve(text, context=context, resolvers=pool, limit=MAX_LINKS):
            found.setdefault(identity(link["url"]), link)
    values = list(found.values())
    return values if limit is None else values[:limit]


def _ledger_page(name: str, ledger_dir: str | Path | None) -> dict:
    """One session's ledger, or an empty one -- never an exception.

    A ledger is a file a human edits, so it may be half-written, may hold a byte that is
    not UTF-8, may be anything. The roster is read every few seconds and by a page that
    is published; one bad ledger out of two hundred may not take the whole fleet's roster
    down with it.
    """
    from crowsnest.ledger import read_ledger

    try:
        return read_ledger(name, ledger_dir=ledger_dir)
    except Exception:  # noqa: BLE001 -- a broken ledger costs its own links, nothing else
        return {"fields": {}, "free": "", "text": ""}


def triage(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    verdicts: Sequence[Callable[..., Any]] | None = None,
    owner: str = "",
    activity: bool = True,
    landers: Callable[[], Mapping[str, Sequence[Mapping]]] | None = None,
) -> dict:
    """Every live session grouped by what it needs: the three-line answer to "where are we".

    :func:`crowsnest.triage.classify` over the same rows :func:`roster` reports, with each
    session's ledger read for what it wrote down. ``verdicts`` is that module's seam.

    Four groups (see :data:`crowsnest.triage.GROUPS`), and the one that makes it honest is
    ``unclassified``: a session that has not said where it stands is reported as not
    having said, never guessed into ``safe_to_close``. A wrong "safe to close" is the
    expensive error -- somebody closes a terminal on unfinished work and nothing tells
    them.

    ``landers`` (the CLI gives :func:`stopped_landers`) adds ``landers``: the merge
    landers that are switched on and that nothing ticks, whose changes wait on a person
    though no session says so (#655), apart from those it could not find out about. What
    goes wrong there is its ``error``, and costs none of the rest. Without ``landers``
    nothing is asked and there is no such key.
    """
    from crowsnest.triage import classify

    ledger_dir = _configured_ledgers(ledger_dir, config=config)
    # `links=False`: this verb reports what needs a person, and never renders a link.
    rows = roster(
        home=home,
        all_homes=all_homes,
        config=config,
        activity=activity,
        links=False,
        ledger_dir=ledger_dir,
    )["sessions"]
    ledgers = _ledgers_for({str(r.get("label") or "") for r in rows}, ledger_dir)
    found = classify(rows, ledgers=ledgers, verdicts=verdicts, owner=owner)
    if landers is not None:
        try:
            found["landers"] = {
                kind: [dict(doc) for doc in docs] for kind, docs in landers().items()
            }
        except Exception as exc:  # noqa: BLE001 -- an extra: triage is owed all the same
            found["landers"] = {"error": str(exc) or repr(exc)}
    return {**found, "made_at": _now()}


def digest(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    with_finished: bool = False,
    refresh: bool = False,
    cards: bool = False,
    card_limit: int | None = None,
    ref_state: Callable[..., Any] | None = None,
    card_store: MutableMapping[str, Any] | None = None,
    card_fetch: Callable[..., Any] | None = None,
    synthesiser: Callable[..., Any] | None = None,
) -> dict:
    """What the person has to do (:mod:`crowsnest.digest`, #213): ``{"found", "markdown",
    "refresh", "made_at"}``. ``found`` is :func:`crowsnest.digest.collect`'s sections,
    ``markdown`` the page: one card per open issue the asks name, the sessions blocked on
    a prompt, the asks with no issue, and, folded, the rows that are not waiting.

    Issue states come from the refstate store; ``refresh`` first asks GitHub again about
    the repositories the asks name that the store has not seen lately
    (:func:`crowsnest.refstate.refresh`, one listing each), and its result is ``refresh``.
    Without it the digest never fetches; an issue the store has not seen within
    ``state_of``'s window counts as open and says so.

    ``cards`` makes (with ``gh`` and a local ``claude -p``) the synthesised card of the
    first ``card_limit`` issues whose stored card is out of date, then shows the cards made or
    confirmed in that run (:mod:`crowsnest.cards`, #379); its counts are ``cards``. Without it nothing is
    asked and the page is as it was.

    ``with_finished`` adds the reaper's close line (:func:`finished`; it reads git, so it
    is slower). It covers this machine's local homes, or ``home`` alone, whatever the
    triage read: a remote home's sessions cannot be closed from here.
    """
    from crowsnest import digest as _digest

    doc = triage(home=home, all_homes=all_homes, config=config, ledger_dir=ledger_dir)
    notes, refreshed = [], None
    if refresh:
        from crowsnest import refstate

        repos = _digest.named_repos(doc)
        refreshed = refstate.refresh(repos, limit=len(repos)) if repos else None
        if refreshed and refreshed.get("failed"):
            notes.append(
                f"{len(refreshed['failed'])} of {len(repos)} repositories could not be "
                "listed; their issues read as not cached"
            )
    # every local home, or `home` alone, whoever runs it (#181)
    done = (
        finished(home=home, all_homes=home in (None, ""), config=config)
        if with_finished
        else None
    )
    kw = {"ref_state": ref_state} if ref_state is not None else {}
    found = _digest.collect(doc, **kw)
    made, card_of = None, None
    fetch_kw: dict[str, Any] = {"fetch": card_fetch} if card_fetch is not None else {}
    if cards:
        from crowsnest import cards as _cards

        store = _cards.dflt_store() if card_store is None else card_store
        from crowsnest import actions as _actions

        with _actions.generation_budget():
            made = _cards.refresh(
                found,
                store=store,
                synthesiser=synthesiser,
                limit=_cards.DFLT_LIMIT if card_limit is None else card_limit,
                **fetch_kw,
            )
        if made["failed"]:
            notes.append(f"{made['failed']} cards could not be made this time")
        if made.get("outage"):
            notes.append(f"cards stopped, nothing backed off: {made['outage']}")
        if made.get("backed_off"):
            notes.append(
                f"{made['backed_off']} cards are backed off after failed fetches"
            )
        fresh = set(made["fresh"])

        def card_of(url):
            # only a card made or confirmed in this run: any other may be out of date
            if _cards.key_of(url) not in fresh:
                return None
            return _cards.card_for(url, store=store)

    markdown = _digest.render(
        found,
        finished=done,
        made_at=str(doc.get("made_at") or ""),
        notes=notes,
        card_of=card_of,
    )
    return {
        "found": found,
        "markdown": markdown,
        "refresh": refreshed,
        "cards": made,
        "made_at": doc.get("made_at"),
    }


def _ledgers_for(labels, ledger_dir: str | Path | None) -> dict:
    """The ledger page of each named session, read once. A session with no ledger gets an
    empty page rather than no entry, so a caller can tell "read it, there was nothing"
    from "not read yet" and does not go back to disk to find out."""
    return {label: _ledger_page(label, ledger_dir) for label in labels if label}


def day(
    since: str = "today",
    *,
    until: str = "",
    mirrors: str | Path | None = None,
    github: bool = False,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    sources: Mapping[str, Callable[..., Any]] | None = None,
) -> dict:
    """What every session did in a window (:mod:`crowsnest.day`, #186): ``{"found",
    "markdown"}``. ``mirrors`` (default ``[ledgers] mirrors``) is the folder other machines'
    ledgers arrive in; ``github`` also asks ``gh`` for what was merged and opened.
    ``sources`` replaces them all: names to ``(window) -> records``."""
    from crowsnest import day as _day
    from crowsnest.config import ledger_settings

    window = _day.Window.of(since, until=until)
    if sources is None:
        where = _configured_ledgers(ledger_dir, config=config)
        sources = {"ledgers": _day.from_ledgers(where)}
        if mirrors := mirrors or ledger_settings(path=config).mirrors:
            sources["mirrors"] = _day.from_mirrors(mirrors)
        if github:
            sources["github"] = _day.from_github()
    found = _day.collect(window, sources=sources)
    return {"found": found, "markdown": _day.render(found)}


def _configured_ledgers(
    ledger_dir: str | Path | None, *, config: str | Path | None = None
):
    """``ledger_dir``, or the config file's ``[report] ledger_dir`` when it is ``None``.

    Those are the ledgers the report, the verbs and the watcher read
    (:mod:`crowsnest.rows`), so a roster, ``show`` and ``triage`` read them too and agree
    with the page.
    """
    if ledger_dir is not None:
        return ledger_dir
    return RowContext.from_config(path=config).ledger_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def handoff(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    lineage_path: str | Path | None = None,
) -> dict:
    """What a fresh watcher needs to take over from one being replaced (#141, step 5).

    Built from files, never from a session's context: every ask a session has made of
    the person (:func:`triage`'s ``needs_you``, one entry per ask, on one line), every
    live session with its status, model and the brief it was spawned with
    (:func:`crowsnest.lineage.spawn_briefs`), and the ``[watch]`` filter the stream runs
    under. ``crowsnest handoff --out FILE`` writes it as a page the new watcher reads
    first; the ledgers stay where they are, one ``crowsnest ledger <name>`` away.
    """
    from crowsnest.config import watch_settings
    from crowsnest.lineage import spawn_briefs

    rows = roster(home=home, all_homes=all_homes, config=config, activity=False)[
        "sessions"
    ]
    triaged = triage(home=home, all_homes=all_homes, config=config, ledger_dir=ledger_dir)
    briefs = spawn_briefs(lineage_path=lineage_path)
    needs_you = [
        {
            "session": _tag_of(row),
            "text": " ".join(str(ask.get("text") or "").split()),
            "said_at": str(ask.get("said_at") or ""),
        }
        for row in triaged["groups"].get("needs_you", ())
        for ask in (row.get("verdict") or {}).get("asks")
        or [
            {
                "text": (row.get("verdict") or {}).get("reason"),
                "said_at": row.get("said_at"),
            }
        ]
    ]
    sessions = [
        {
            "session": _tag_of(row),
            "status": row.get("status", ""),
            "project": row.get("project", ""),
            "model": row.get("model", ""),
            "brief": briefs.get(str(row.get("session_id") or ""))
            or briefs.get(f"name:{row.get('label')}")
            or {},
        }
        for row in rows
    ]
    table = watch_settings(path=config)
    return {
        "made_at": _now(),
        "needs_you": needs_you,
        "sessions": sessions,
        "watch": {
            "kinds": sorted(table.kinds) if table.kinds is not None else None,
            "mute": sorted(table.mute),
            # only when set: the handoff's shape without them is what it was (#627)
            **{k: list(v) for k, v in (("drop", table.drop), ("keep", table.keep)) if v},
        },
    }


def link(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
) -> dict:
    """Where ``session`` is on claude.ai, and which account (home) it runs under (#252).

    ``{"name", "session_id", "home", "account", "remote_control", "url", "link",
    "markdown", "note"}``: ``url`` is the Remote Control link, ``""`` with a ``note``
    saying so plainly when the session runs with the bridge off (a link is only made from
    what its registry record holds). ``link`` is ``url`` with the home's ``link_scheme``
    and ``markdown`` is ``[name](link)`` (#563), both ``""`` without a link. ``account``
    is the ``[[homes]]`` entry's account for that home, else its name.
    """
    from crowsnest.config import homes as _homes
    from crowsnest.registry import markdown_link

    found = resolve(session, home=home, all_homes=all_homes, config=config)
    entries = _homes(path=config)
    where = found.home
    if not where:
        # a lookup in one home leaves the record's home name empty: it is the home asked
        # about (or the default one), named by its [[homes]] entry when it has one (#400)
        asked = claude_home(home)
        mine = os.path.realpath(asked)
        where = next(
            (e.name for e in entries if os.path.realpath(e.path) == mine), str(asked)
        )
    account = ""
    for entry in entries:
        if entry.name == where:
            account = entry.account or entry.name
    return {
        "name": found.label,
        "session_id": found.session_id,
        "home": where,
        "account": account,
        "remote_control": bool(found.bridge_session_id),
        "url": found.session_url,
        "link": (shown := session_link(found.session_url, home=where, config=config)),
        "markdown": markdown_link(found.label, shown, fallback=found.session_id[:8])
        if shown
        else "",
        "note": (
            ""
            if found.session_url
            else "no Remote Control link: this session runs with the bridge off"
        ),
    }


def _tag_of(row: Mapping) -> str:
    label = str(row.get("label") or "")
    return f"{label}@{row['home']}" if row.get("home") else label


def show(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    recent: int = RECENT_TOOLS,
    links: bool = True,
    ledger_dir: str | Path | None = None,
    resolvers: Iterable[Callable[..., Any]] | None = None,
) -> dict:
    """One session in full: its registry record, its activity unclipped, and its links.

    ``links`` resolves every reference the session wrote -- in its ledger and in its own
    words -- into a URL, a bare ``#17`` included (:mod:`crowsnest.links`). Unlike the
    roster's, this list is not cut short: a person asking about one session wants all of
    them.

    ``session`` carries ``session_url`` (claude.ai, when the session runs with Remote
    Control) and ``open_command`` (the terminal command that reaches it either way), as
    every :func:`roster` row does -- the two things a page naming the session links it by.
    ``memory`` is there only for a session on this machine that runs under a memory limit
    (:func:`crowsnest.memlimit.usage`).
    """
    s = resolve(session, home=home, all_homes=all_homes, config=config)
    if links:  # the only use of a ledger here, as in `roster`
        ledger_dir = _configured_ledgers(ledger_dir, config=config)
    act = read_activity(s.transcript, session_id=s.session_id, recent=recent)
    record = s.as_dict()
    row = {
        "session": {
            **record,
            "open_command": _open_command(
                record,
                home_dir=_home_to_pin(home=home, all_homes=all_homes, config=config),
            ),
        },
        "activity": act.as_dict(),
    }
    if held := _memory_of(s, config=config):
        row["memory"] = held
    if links:
        row["links"] = _links_of(
            {**s.as_dict(), "repo_url": repo_url(s.cwd), "activity": act.as_dict()},
            ledger_dir=ledger_dir,
            resolvers=resolvers,
            limit=None,
        )
    return row


#: How far back :func:`told` reads, in hours, and how far back other sessions are read for
#: an answer typed there.
DFLT_TOLD_HOURS = 48.0
#: The most it reads back: a year.
MAX_TOLD_HOURS = 24.0 * 366


def typed_by_session(
    *,
    hours: float = DFLT_TOLD_HOURS,
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
    now: float | None = None,
) -> dict[str, tuple]:
    """What the person typed in the last ``hours`` in every session, by session id
    (:class:`crowsnest.told.Typed`), through the cache of :mod:`crowsnest.questions`.

    Read once, it serves :func:`told` for any number of sessions. The brief of a session
    that crowsnest started is not the person's words. Which sessions were started on
    another machine is not known here, so no first prompt of a synced copy counts. A
    prompt that the cache cut is left out: it may have gone on to say the opposite.
    """
    from crowsnest import questions as _questions
    from crowsnest.told import Typed

    now = time.time() if now is None else now
    spawned = spawned_sessions(lineage_path=lineage_path)
    read = homes(path=config)
    far = {h.name for h in read if h.remote}
    found = _questions.scan(
        read,
        now=now,
        keep_days=float(hours) / 24,
        cache_dir=None if cache_dir is None else Path(cache_dir),
    )

    def is_whole(turn) -> bool:
        cut = _questions.MAX_KEPT if "questions" in turn else _questions.TURN_PROMPT_KEPT
        return len(str(turn["prompt"])) < cut

    typed: dict[str, dict[str, Typed]] = {}
    for doc in found:
        for turn in (*doc["exchanges"], *doc["turns"]):
            if turn.get("origin", "human") != "human" or not is_whole(turn):
                continue
            if turn.get("first") and (doc["session"] in spawned or doc["home"] in far):
                continue
            said = Typed(str(turn["uuid"]), str(turn["asked_at"]), str(turn["prompt"]))
            typed.setdefault(doc["session"], {})[said.id] = said
    return {session: tuple(by_id.values()) for session, by_id in typed.items()}


def told(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    hours: float = DFLT_TOLD_HOURS,
    said_elsewhere: Mapping[str, Iterable] | None = None,
    lineage_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
    ref_state: Callable[[str], Mapping | None] | None = None,
    now: float | None = None,
) -> dict:
    """What one session told the person in the last ``hours``, newest first, and the asks
    among it (:mod:`crowsnest.told`): ``{"session", "since", "log", "older"}``.

    An ask last made before the window is kept while it is ``open``; ``older`` counts the
    other ones that may still wait. ``said_elsewhere`` is what the person typed, by session
    (:func:`typed_by_session`, read here when it is not given; ``{}`` looks nowhere): an
    answer to a lookout settles a worker's ask. What issues have become is read from the
    store (:func:`crowsnest.refstate.state_of`): nothing is fetched. The text is as the
    session wrote it: a page sanitises it first.
    """
    from openloops.exchanges import exchanges, load_records

    from crowsnest import refstate as _refstate
    from crowsnest import told as _told

    now = time.time() if now is None else now
    if not 0 < float(hours) <= MAX_TOLD_HOURS:
        raise ValueError(f"hours is above 0 and at most {MAX_TOLD_HOURS:g}, not {hours}")
    since = datetime.fromtimestamp(now - float(hours) * 3600, timezone.utc)
    s = resolve(session, home=home, all_homes=all_homes, config=config)
    path = Path(s.transcript)
    found = exchanges(load_records(path)) if path.is_file() else []
    kept = {"briefed": s.session_id in spawned_sessions(lineage_path=lineage_path)}
    messages = _told.told(found, **kept)
    if said_elsewhere is None:
        said_elsewhere = (
            typed_by_session(
                hours=hours,
                config=config,
                lineage_path=lineage_path,
                cache_dir=cache_dir,
                now=now,
            )
            if messages
            else {}
        )
    if ref_state is None:
        ref_state = partial(_refstate.state_of, store=_refstate.dflt_store())
    asks = _told.asks_of(
        messages,
        said=_told.typed(found, **kept),
        said_elsewhere=[
            typed
            for other, theirs in said_elsewhere.items()
            if other != s.session_id
            for typed in theirs
        ],
        ref_state=ref_state,
    )
    # Every message is threaded, so that an ask keeps its first time and its id; then cut.
    recent = [a for a in asks if _is_since(a.last, since)]
    old = [a for a in asks if not _is_since(a.last, since)]
    return {
        "session": s.as_dict(),
        "since": since.isoformat(timespec="seconds"),
        "log": _told.session_log(
            [m for m in messages if _is_since(m.at, since)],
            [*recent, *(a for a in old if a.state == _told.OPEN)],
            read_to=max((m.at for m in messages), default=""),
        ),
        "older": sum(a.state == _told.UNSURE for a in old),
    }


def second_yeses(
    *,
    hours: float = 24.0,
    home: str | Path | None = None,
    sessions: Iterable[str] | None = None,
    told_of: Callable[[str], Mapping] | None = None,
) -> dict:
    """Where a session asked its person for a second yes in the last ``hours``
    (:mod:`crowsnest.secondyes`): ``{"since_hours", "sessions", "found", "failed"}``, each
    found ``{"session", "name", "ask", "text", "last", "state"}``.

    ``sessions`` are ids (default: the live sessions of ``home``, else this machine's own
    home); ``told_of(session_id)`` is :func:`told` over the window, looking for answers
    nowhere else (quick). A session that cannot be read is in ``failed`` and costs no
    other. Read-only.
    """
    from crowsnest import secondyes
    from crowsnest.registry import live_sessions

    if told_of is None:

        def told_of(session_id: str) -> Mapping:
            return told(session_id, home=home, hours=hours, said_elsewhere={})

    if sessions is None:
        sessions = [s.session_id for s in live_sessions(home=home)]
    sessions = list(sessions)
    found, failed = [], []
    for session_id in sessions:
        try:
            got = told_of(session_id)
        except Exception as exc:  # noqa: BLE001 -- one unreadable session costs no other
            failed.append({"session": session_id, "why": _one_line_of(exc)})
            continue
        name = str((got.get("session") or {}).get("label") or "")
        found += [
            {"session": session_id, "name": name, **hit}
            for hit in secondyes.second_yeses(got)
        ]
    return {
        "since_hours": float(hours),
        "sessions": len(sessions),
        "found": found,
        "failed": failed,
    }


def _one_line_of(exc: BaseException) -> str:
    return " ".join(str(exc).split())[:200] or type(exc).__name__


def _is_since(stamp: str, since: datetime) -> bool:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")) >= since
    except (ValueError, TypeError):  # no time, or one without its zone: shown
        return True


def _memory_of(session, *, config: str | Path | None = None) -> dict:
    """The memory limit ``session`` runs under and what it uses of it, ``{}`` for none."""
    from crowsnest.memlimit import usage
    from crowsnest.switchboard import Refused

    try:
        if _elsewhere(session, config=config):
            return {}
    except Refused:  # it cannot be told whose pid this is
        return {}
    return usage(proc=f"/proc/{session.pid}/cgroup")


def report(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    made_at: str | None = None,
    title: str = DFLT_TITLE,
    fragment: bool = False,
    interactive: bool = False,
    links: bool = True,
    lineage_path: str | Path | None = None,
    triage: bool = True,
    with_lineage: bool = True,
    tz=None,
    stale_after=None,
    store: MutableMapping[str, Any] | None = None,
    plain: bool = False,
    row_context: RowContext | None = None,
    open_helper: bool = False,
    console=None,
    refs: bool = False,
    ref_store: MutableMapping[str, Any] | None = None,
    actions: bool = False,
    action_store: MutableMapping[str, Any] | None = None,
    synthesiser: Callable[..., Any] | None = None,
    owed: bool = False,
    owed_path=None,
    owed_check: bool = False,
    blocked: bool = False,
    blocked_path=None,
    themes=None,
    questions: bool = False,
    question_cache=None,
    questions_page: bool = False,
    pages: bool = False,
    pages_root: str | Path | None = None,
) -> dict:
    """The roster as one self-contained HTML page: :func:`crowsnest.report.render_report`
    over what :func:`roster` returns. ``fragment`` drops the document wrapper for a host
    that supplies its own (the artifact publisher).

    ``tz`` is the zone the rows' times are shown in (an IANA name, a ``tzinfo``, or
    ``None`` for this machine's). ``stale_after`` is the age, as a ``timedelta``, past
    which an item is called stale. By default it is the ``[attention]`` table's
    ``stale_after`` (:func:`crowsnest.config.attention_settings`), the same number that
    table gives everything else, so there is no second setting for it. ``interactive``
    adds the console, whose Later sheet takes its hours and snooze limit from that same
    table.

    ``store`` is the person's attention store (:mod:`crowsnest.attention`; by default one
    JSON file per item under the data directory), and the page applies it: seen rows dim
    and sort below the rest of their register, rows put off fold into a collapsed *Later*
    block, rows handled and unchanged since are left out and counted, and the title counts
    what is new, changed or woke in *Needs you*. A store that holds no readable record
    renders the page exactly as it was before attention existed. ``plain`` ignores the
    store, for a copy to share.

    ``row_context`` is how every row is built and hashed (:class:`crowsnest.rows.RowContext`:
    the ledger directory, link resolvers, triage readers and owner, and attention's
    ``identity`` and ``material``). It must be the one the verbs and the watcher were
    given, or every seen item reads as changed; by default all three read it from the
    config file (:func:`crowsnest.rows.dflt_row_context`), so they agree unless told
    otherwise.

    ``triage=False`` ignores the store as well, because :func:`render_report` never applies
    it to a page without verdicts: the verbs pin the revision of the *triaged* row
    (:meth:`crowsnest.rows.RowContext.row`), so there every seen item would read as changed.

    ``made_at`` is the moment the snapshot claims to be from; it defaults to now, but a
    caller that wants byte-stable output passes it explicitly -- this is the one
    crowsnest function that stamps a generation time. ``all_homes`` reads every
    configured home, and each row's ``home`` field (present when it does) shows up in
    the page.

    ``triage`` classifies every row (:mod:`crowsnest.triage`; ``verdicts`` is that
    module's seam) and the page then organises itself by what each session *needs* --
    "Needs you" and "Safe to close" -- rather than by what status it happens to be in,
    which is the question a person actually has. ``triage=False`` renders the older
    status-organised page; so does calling :func:`crowsnest.report.render_report` on a
    roster whose rows carry no verdict.

    ``open_helper=True`` adds the page's open helper (:data:`crowsnest.report.OPEN_SCRIPT`):
    each account's sessions open in the browser the reader chose, and a session with no
    link gets a button that copies its ``crowsnest open`` command. For a page someone opens
    in a browser; :func:`publish` turns it on.

    ``refs=True`` first asks GitHub (the ``gh`` CLI, :func:`crowsnest.refstate.refresh`) what
    the rows' referenced issues and pull requests are now, a few repositories at a time and
    only those not asked about lately. Either way the page shows what ``ref_store`` knows
    (default :func:`crowsnest.refstate.dflt_store`): open references first with their
    titles, closed ones muted; a page whose store knows nothing renders as before.

    ``actions=True`` first writes a generated action line for a few Needs-you rows whose
    stored line is for another revision (:func:`crowsnest.actions.refresh`; ``synthesiser``
    is its seam, ``claude -p`` by default). Either way each Needs-you row leads with the
    line ``action_store`` holds for its revision, labelled *generated*.
    ``owed_check=True`` (``[publish] owed_check``) adds a *Check* button to each Owed row of
    an interactive page (:data:`crowsnest.report.CHECK_SOURCE`, #512). ``owed=True`` adds the *Owed* register: openloops' open manual-task issues, read from
    a cache (``owed_path``, :mod:`crowsnest.owed`) that this call refreshes when it is more
    than ten minutes old, never running an issue's verify command. ``blocked=True`` adds
    *Free to proceed* the same way (``blocked_path``, :mod:`crowsnest.blocked`): each issue
    that waits on another, ``ready``, ``waits`` or ``?``. Both reach GitHub when their
    cache is stale, so both are off by default and the page says so; a failure to reach it
    renders the register as unavailable, with its reason, never as empty.
    ``themes`` is the board's ``[themes]`` table; ``None`` reads the config file's.
    ``questions_page=True`` also draws the register alone, as ``"questions_html"``
    (:func:`crowsnest.report.render_report`'s ``only="questions"``; ``None`` otherwise).
    ``questions=True`` adds *Your questions* (:func:`questions`), read from a per-file
    cache (``question_cache``) that this call brings up to date.

    ``links=False`` leaves the references off the page. They are still resolved: a
    verdict reader may read them, and the verbs pin the row with them. To resolve
    nothing, or to read other ledgers, give ``row_context`` ``resolvers=()`` or a
    ``ledger_dir``, and give the verbs and the watcher the same one. A ``ledger_dir`` is
    also what lets a test of this function not read the ledgers of whoever runs it.
    """
    made_at = made_at or datetime.now(timezone.utc).isoformat()
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    found = sessions(home=home, all_homes=all_homes, config=config)
    # The rows the verbs pin and the watcher rebuilds, built the one way they build them.
    # Every ledger is read once for the whole page: `links` and `triage` want the same file.
    rows = ctx.rows(
        found,
        home_dir=_home_to_pin(home=home, all_homes=all_homes, config=config),
        pages=ctx.pages({s.label for s in found}),
        triage=triage,
    )
    # The `[attention]` table gives the stale age, the review band's thresholds on a page
    # that may draw one, and, on an interactive page, the Later sheet's hours and snooze
    # limit. It is read only when one of those is wanted, so a page that needs none does
    # not fail on a table it never uses. A band needs rows with verdicts, `plain` off, and
    # a store holding a record -- when `render_report` applies the store -- and the store
    # is opened only once the rows say it could be.
    from crowsnest import attention as _attention

    band = not plain and any(
        isinstance(row.get("verdict"), Mapping) and row["verdict"].get("group")
        for row in rows
    )
    if band:
        store = _attention.dflt_store() if store is None else store
        band = _attention.holds_a_record(store)
    wanted = stale_after is None or interactive or band
    settings = attention_settings(path=config) if wanted else None
    if stale_after is None:
        stale_after = settings.stale_after
    # `links=False` is the renderer's to honour: the rows keep their links, because a verdict
    # reader or a `material` may read them and the verbs pin the row with them. Resolving
    # nothing is `RowContext(resolvers=())`, which the verbs are then given too.
    data = {"sessions": rows, "counts": _counts(rows)}
    from crowsnest import refstate as _refstate

    ref_store = _refstate.dflt_store() if ref_store is None else ref_store
    if refs:
        _refstate.refresh(_refstate.repos_of(rows), store=ref_store)
    made = datetime.fromisoformat(made_at.replace("Z", "+00:00"))
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)
    ref_state = (
        (lambda url: _refstate.state_of(url, store=ref_store, now=made))
        if len(ref_store)
        else None
    )
    from crowsnest import actions as _actions

    action_store = _actions.dflt_store() if action_store is None else action_store
    generated: dict = {}
    if actions and triage:
        generated["actions"] = _actions.refresh(
            rows,
            item=ctx.item,
            rev=ctx.rev,
            store=action_store,
            synthesiser=synthesiser,
            ref_state=ref_state,
        )
    action_line = (
        (
            lambda row: _actions.line_for(
                row, item=ctx.item, rev=ctx.rev, store=action_store
            )
        )
        if triage and len(action_store)
        else None
    )
    owed_envelope = None
    if owed:
        from crowsnest import owed as _owed

        owed_envelope = _owed.refresh(path=owed_path, checks=owed_check)
    blocked_envelope = None
    if blocked:
        from crowsnest import blocked as _blocked

        blocked_envelope = _blocked.refresh(path=blocked_path)
    if with_lineage:
        # The rows the roster already read, not a second sweep of the registry: reading
        # twice costs a `ps` and a registry listing, and lets the two halves of one
        # snapshot disagree about who is alive.
        data = {
            **data,
            # Recorded edges only. `from_processes` runs a `ps`, and a page render is
            # the wrong place for a subprocess: it is paid on every refresh, it makes a
            # test of this function read the machine it runs on, and on a fleet started
            # through tmux it finds nothing anyway (tmux reparents to init -- see
            # `crowsnest.lineage.from_processes`). `crowsnest lineage` is where a person
            # goes to ask, and it still asks.
            "lineage": lineage(
                home=home,
                all_homes=all_homes,
                config=config,
                lineage_path=lineage_path,
                sessions_read=data["sessions"],
                sources=[lambda: _from_records(lineage_path=lineage_path)],
            ),
        }
    # Before the questions, as it was when both were arguments of one call: a config
    # file whose themes cannot be read fails here, before any gist is paid for.
    themes = theme_table(path=config) if themes is None else themes
    asked = (
        questions_rows(
            data["sessions"],
            home=home,
            all_homes=all_homes,
            config=config,
            lineage_path=lineage_path,
            cache_dir=question_cache,
            generate=actions,
            row_context=ctx,
            counts=generated,
        )
        if questions
        else None
    )
    # The sessions that get a read-only page, and each card's link into one (#235):
    # decided before the page is drawn, from what the person's record says of each row,
    # and a link only for a page that was made. A copy meant to be shared (`plain`)
    # carries no link to a session.
    session_pages = None
    if asked is not None and pages and not plain:
        from crowsnest import question_pages as _question_pages
        from crowsnest.config import questions_settings

        marks = question_marks(
            asked, made_at=made_at, store=store, plain=plain, row_context=ctx
        )
        session_pages = _question_pages.wanted(
            asked,
            marks,
            locate=_transcript_locator(home=home, all_homes=all_homes, config=config),
        )
        made_pages = _question_pages.write(session_pages, root=pages_root)
        asked = _question_pages.link(
            asked, made_pages["written"], href=questions_settings(path=config).pages_href
        )
        session_pages = {**made_pages, "wanted": len(session_pages)}
    try:  # a kept session that is not running, said plainly at the top (#561)
        down = [d["line"] for d in kept_down()]
    except Exception:  # noqa: BLE001 -- the page never fails for the keeper's notes
        down = []
    html = render_report(
        data,
        made_at=made_at,
        title=title,
        down=down,
        fragment=fragment,
        interactive=interactive,
        tz=tz,
        stale_after=stale_after,
        store=store,
        plain=plain,
        row_context=ctx,
        links=links,
        attention_settings=settings,
        open_helper=open_helper,
        console=console,
        ref_state=ref_state,
        action_line=action_line,
        owed=owed_envelope,
        owed_check=owed_check,
        blocked=blocked_envelope,
        themes=themes,
        questions=asked,
    )
    # The register on a page of its own (#233), drawn from the same rows, store and
    # moment, so that it never disagrees with the page it was taken from.
    questions_html = (
        render_report(
            {"sessions": [], "counts": {}},
            made_at=made_at,
            title="Your questions",
            fragment=fragment,
            interactive=interactive,
            tz=tz,
            stale_after=stale_after,
            store=store,
            plain=plain,
            row_context=ctx,
            links=links,
            attention_settings=settings,
            open_helper=open_helper,
            console=console,
            questions=asked,
            only="questions",
        )
        if questions_page and asked is not None
        else None
    )
    return {
        "html": html,
        "questions_html": questions_html,
        # What the session pages' folder holds after this run (`question_pages.write`'s
        # result), or `None` when pages are off (#235).
        "pages": session_pages,
        "made_at": made_at,
        "fragment": fragment,
        "interactive": interactive,
        "generated": generated,
        # The rows the page was drawn from, so a second view of the same moment (the
        # relations page) is made without reading every session again.
        "rows": rows,
        # The person's questions as the page drew them, each with what their record says
        # of it (`item`, `rev`, `shown`, `unread`): `None` when the page has no questions.
        "questions": (
            None
            if asked is None
            else [
                {**row, **mark}
                for row, mark in zip(
                    asked,
                    question_marks(
                        asked,
                        made_at=made_at,
                        store=store,
                        plain=plain,
                        row_context=ctx,
                    ),
                )
            ]
        ),
    }


def usage(
    profile: str | None = None,
    *,
    all_profiles: bool = False,
    usage_dir: str | Path | None = None,
    window: int | None = None,
    config: str | Path | None = None,
    now=None,
    probe: bool = False,
    runner: Callable[..., Any] | None = None,
) -> dict:
    """The weekly usage the status-line log holds (:mod:`crowsnest.usage`), JSON-able.

    ``{"readings": [{profile, pct, resets_at, hours_to_reset, headroom_per_day,
    age_min, reset_suspected, five_hour, ...}], "errors": {profile: why}}``. One profile
    (default: the current account's), or every logged one with ``all_profiles``. The
    profile names an account, not a machine.
    """
    from crowsnest import usage as _usage

    options = {"usage_dir_": usage_dir, "now": now}
    if window:
        options["window"] = window
    readings: list[dict] = []
    errors: dict[str, str] = {}
    if probe:
        from crowsnest.account import profile_home

        names = (
            _usage.profiles(usage_dir_=usage_dir)
            if all_profiles
            else [profile or _usage.default_profile(usage_dir_=usage_dir, config=config)]
        )
        for name in names:
            try:
                try:
                    home = profile_home(name, config=config)
                except (KeyError, ValueError):
                    # Only the current account may be probed without a home of its own:
                    # another name that resolves nowhere would measure the wrong account.
                    # (strict: a name guessed from "the only log there is" may be another
                    # account's, and the reading would land in its log, #396)
                    if name != _usage.default_profile(
                        usage_dir_=usage_dir, config=config, strict=True
                    ):
                        raise
                    home = None
                got = _usage.probe(
                    name, home=home, usage_dir_=usage_dir, runner=runner, now=now
                )
                readings.append(got.to_dict(now=now))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                errors[name] = f"probe failed: {exc}"
        return {"readings": readings, "errors": errors}
    if all_profiles:
        for name, got in _usage.read_all(**options).items():
            if isinstance(got, str):
                errors[name] = got
            else:
                readings.append(got.to_dict(now=now))
    else:
        name = profile or _usage.default_profile(usage_dir_=usage_dir, config=config)
        try:
            readings.append(_usage.read_usage(name, **options).to_dict(now=now))
        except (OSError, ValueError) as exc:
            errors[name] = str(exc)
    return {"readings": readings, "errors": errors}


def pace(*, config: str | Path | None = None, **seams) -> dict:
    """Hold each account's weekly usage to its even line (:func:`crowsnest.pace.tick`).

    Report-only unless the config file's ``[pace] act`` is ``"apply"``; ``seams`` are
    ``tick``'s (``readings``, ``lanes_for``, ``tell``, ``store_dir``, ``now``).
    """
    from crowsnest import pace as _pace

    return _pace.tick(config=config, **seams)


def publish(
    *,
    to: str | None = None,
    command: list[str] | None = None,
    publisher: Callable[..., Any] | None = None,
    relations_publisher: Callable[..., Any] | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    tz=None,
    plain: bool = False,
    row_context: RowContext | None = None,
    page_path: str | Path | None = None,
    console: str | None = None,
    refs: bool | None = None,
    actions: bool | None = None,
    owed: bool | None = None,
    owed_check: bool | None = None,
    blocked: bool | None = None,
    questions: bool | None = None,
    pages_root: str | Path | None = None,
    logs_root: str | Path | None = None,
    generation_budget: float | None = None,
) -> dict:
    """Render the report as a whole page and deliver it where its owner reads it.

    ``generation_budget`` is how many seconds the run may spend generating lines (actions,
    gists, half pages, pairings; default :data:`crowsnest.actions.DFLT_BUDGET_S`, ``0`` for
    no bound): past it, the lines not yet made are skipped for this run, the page is
    rendered without them and still delivered, and ``result["generation_budget"]`` says
    how many were skipped (#221). A ``claude`` that cannot start is not tried again in the
    run.

    The destination is ``to`` (a local path, or ``[user@]host:path`` sent by rsync over
    ssh) or ``command`` (argv with ``{page}`` for the rendered file); without either, the
    config file's ``[publish]`` table (:func:`crowsnest.config.publish_settings`).
    ``publisher`` replaces the delivery: a callable ``(page, to) -> str``
    (:mod:`crowsnest.publish`). The page is the static one with the open helper
    (``open_helper=True`` on :func:`report`), so run this on a schedule for a page that
    stays fresh with nothing awake but the scheduler.

    The relations page is sent beside it when ``[relations]`` says where (``to``, or a
    ``command`` as above), or to ``relations_publisher``, a callable of the same shape
    given ``[relations] to`` (which may be empty). It is never handed to ``publisher``:
    one made for a single page would put it over the report.

    ``console`` (default: the ``[publish]`` table's ``console``) is the base URL of a
    console store the destination serves behind its owner's login
    (:class:`crowsnest.report.ConsoleStore`). Given one, the page is the interactive one,
    and its buttons write there; ``crowsnest courier`` carries what they write, with no
    LLM. ``""`` is the static page whatever the config file says.

    ``refs`` (default: the ``[publish]`` table's ``refs``) first refreshes what the rows'
    referenced issues and pull requests are now (:func:`report`'s ``refs``), and
    ``actions`` (default: the table's ``actions``) writes a few generated action lines
    (:func:`report`'s ``actions``).

    The rendered page is kept at ``page_path`` (default ``<data dir>/publish/index.html``),
    so the last one sent can be looked at locally.
    """
    from crowsnest import publish as _publish
    from crowsnest.config import publish_settings
    from crowsnest.paths import data_dir

    began = datetime.now(timezone.utc)
    settings = publish_settings(path=config)
    from crowsnest.config import questions_settings, relations_settings

    wanted = relations_settings(path=config)
    beside_to = _relations_destination(wanted.to, to or settings.to)
    asked_to = _questions_destination(
        questions_settings(path=config).to, to or settings.to, beside_to
    )
    if relations_publisher is None:
        if wanted.command:
            relations_publisher = _publish.command_publisher(wanted.command)
            if shutil.which(wanted.command[0]) is None:  # before the report goes out
                raise ValueError(
                    f"[relations] command: there is no program {wanted.command[0]!r} to run"
                )
        elif beside_to:
            relations_publisher = _publish.dflt_publisher(beside_to)
    name = Path(page_path).name if page_path else ""
    if name in (RELATIONS_PAGE_NAME, QUESTIONS_PAGE_NAME):
        raise ValueError(
            f"page_path {name!r} is the name of a page kept beside the report; "
            "give the kept report another name"
        )
    if console is None:
        console = settings.console
    if refs is None:
        refs = settings.refs
    if actions is None:
        actions = settings.actions
    if owed is None:
        owed = settings.owed
    if owed_check is None:
        owed_check = settings.owed_check
    if blocked is None:
        blocked = settings.blocked
    if questions is None:
        questions = settings.questions
    # A destination for the register's own page, or session pages, ask for the register.
    session_settings = questions_settings(path=config)
    questions = bool(questions or asked_to or session_settings.pages)
    publishes_as_configured = (
        publisher is None
        and (to or settings.to) == settings.to
        and list(command or settings.command) == list(settings.command)
    )
    sends_by_to = False
    if publisher is None:
        if not to and not command:
            to, command = settings.to, list(settings.command)
        sends_by_to = bool(to) and not command
        if command:
            publisher = _publish.command_publisher(command)
        elif to:
            publisher = _publish.dflt_publisher(to)
        else:
            raise ValueError(
                "publish needs a destination: --to PATH or HOST:PATH, or a [publish] "
                "table in the config file with `to` or `command`"
            )
    from crowsnest import actions as _actions

    with _actions.generation_budget(generation_budget) as budget:
        made = report(
            home=home,
            all_homes=all_homes,
            config=config,
            tz=tz,
            plain=plain,
            row_context=row_context,
            open_helper=True,
            interactive=bool(console),
            console=console or None,
            refs=refs,
            actions=actions,
            owed=owed,
            owed_check=owed_check,
            blocked=blocked,
            questions=questions,
            questions_page=bool(asked_to),
            pages=session_settings.pages,
            pages_root=pages_root,
        )
    page = (
        Path(page_path).expanduser()
        if page_path
        else data_dir() / "publish" / "index.html"
    )
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(made["html"], encoding="utf-8")
    # The pages the report links to are in place before the report is: a link never
    # leads nowhere because the report arrived first. With pages off, whatever an earlier
    # run left at the destination is taken away (only files named `session-*.html`).
    sent_pages = None
    if made.get("pages") is not None:
        sent_pages = _send_session_pages(session_settings.pages_to, root=pages_root)
    elif session_settings.pages_to and not session_settings.pages and not plain:
        sent_pages = _send_session_pages(
            session_settings.pages_to, root=pages_root, empty=True
        )
    where = publisher(page, to or "")
    result = {
        "to": where,
        "bytes": page.stat().st_size,
        "made_at": made["made_at"],
        "generated": made.get("generated") or {},
        "generation_budget": budget.report(),
    }
    if relations_publisher is not None:
        # The same rows, the same moment: the relations page never disagrees with the
        # page it sits beside, and costs no second reading of the sessions.
        drawn = relations_page(
            rows=made["rows"],
            home=home,
            all_homes=all_homes,
            config=config,
            as_of=made["made_at"],
            questions=made.get("questions"),
            console=console or None,
            row_context=row_context,
        )
        beside = page.with_name("relations.html")
        beside.write_text(drawn["html"], encoding="utf-8")
        result["relations"] = {
            "to": relations_publisher(beside, beside_to),
            "bytes": beside.stat().st_size,
            "counts": drawn["counts"],
        }
    if wanted.share:
        result["inbox"] = _share_inbox(
            wanted.share,
            folder=page.parent,
            machine=wanted.machine or _machine_name(),
            rows=made["rows"],
            questions=made.get("questions"),
            home=home,
            all_homes=all_homes,
            config=config,
            as_of=made["made_at"],
            row_context=row_context,
        )
    if sent_pages is not None:
        result["pages"] = sent_pages
    # Cards go where the page went, so only when the page went by `to` (a `command` or a
    # caller's publisher may deliver somewhere `[publish] to` does not name).
    if sends_by_to:
        cards = _send_claim_cards(to, config=config)
        if cards is not None:
            result["claims"] = cards
    if asked_to and made.get("questions_html"):
        # The register on its own page: small enough to open on a phone first (#233).
        alone = page.with_name(QUESTIONS_PAGE_NAME)
        alone.write_text(made["questions_html"], encoding="utf-8")
        result["questions"] = {
            "to": _publish.dflt_publisher(asked_to)(alone, asked_to),
            "bytes": alone.stat().st_size,
        }
    # What this run did, beside the page it kept: the moment the page shows and how long
    # the run took. A run that took hours has just published an old moment, and this is
    # what lets the courier's tick (and anyone else) say so. Written last, and never a
    # reason for a run that delivered its page to fail.
    try:
        run = _publish.record_run(
            page.parent,
            made_at=made["made_at"],
            started_at=began,
            to=where,
            size=result["bytes"],
        )
        result["seconds"] = run["seconds"]
    except OSError as exc:
        result["record"] = f"not written: {exc}"
    # Last, since it may take its whole time budget: everything else is already where it
    # goes. A page made for another place (a try) leaves the config's logs alone.
    if wanted.logs_to and not publishes_as_configured:
        result["logs"] = {"skipped": "this run publishes elsewhere than [publish] says"}
    elif wanted.logs_to:
        result["logs"] = _send_session_logs(
            wanted.logs_to,
            rows=made["rows"],
            home=home,
            all_homes=all_homes,
            config=config,
            root=logs_root,
        )
    return result


#: The file name the relations page takes where its destination is a directory.
RELATIONS_PAGE_NAME = "relations.html"


def _relations_destination(to: str, report_to: str) -> str:
    """Where the relations page goes, given ``[relations] to`` and the report's ``to``.

    A destination that is a directory (it ends with a slash, or is one on this machine)
    gets :data:`RELATIONS_PAGE_NAME`, never the report's own file name. One that would
    be the report's file is refused, before anything is rendered or sent.

    >>> _relations_destination('', 'box:/srv/index.html')
    ''
    >>> _relations_destination('box:/srv/', 'box:/srv/index.html')
    'box:/srv/relations.html'
    >>> _relations_destination('box:/srv/index.html', 'box:/srv/index.html')
    Traceback (most recent call last):
      ...
    ValueError: [relations] to is the report's own destination (box:/srv/index.html); give the relations page its own file
    """
    return _beside_destination(
        to,
        [report_to],
        RELATIONS_PAGE_NAME,
        clash="[relations] to is the report's own destination ({to}); give the relations page its own file",
    )


def _beside_destination(
    to: str,
    others: Sequence[str],
    name: str,
    *,
    clash: str = "[questions] to is another page's destination ({to}); give it its own file",
) -> str:
    """Where a page that sits beside the report goes, given its ``to`` and the destinations
    already taken (the report's, and any page placed before it).

    A destination that is a directory (it ends with a slash, or is one on this machine)
    gets ``name``, never the report's own file name. One that would be another page's
    file is refused (``clash``, with ``{to}``), before anything is rendered or sent. A
    taken destination that is a directory is its ``index.html``.
    """
    to = (to or "").strip()
    if not to:
        return ""
    from crowsnest import publish as _publish

    def whole(dest: str, file: str) -> str:
        dest = dest.strip()
        local_dir = not _publish.is_remote(dest) and Path(dest).expanduser().is_dir()
        if dest.endswith(("/", os.sep)) or local_dir:
            return dest.rstrip("/" + os.sep) + "/" + file
        return dest

    to = whole(to, name)
    for other in others:
        if not other:
            continue
        other = whole(other, "index.html")
        same = to == other
        if not _publish.is_remote(to) and not _publish.is_remote(other):
            same = same or Path(to).expanduser() == Path(other).expanduser()
        if same:
            raise ValueError(clash.format(to=to))
    return to


#: The file name the questions page takes where its destination is a directory (#233).
QUESTIONS_PAGE_NAME = "questions.html"


def _questions_destination(to: str, report_to: str, relations_to: str) -> str:
    """Where the register's own page goes, given ``[questions] to``, the report's ``to`` and
    the relations page's destination.

    >>> _questions_destination('', 'box:/srv/index.html', '')
    ''
    >>> _questions_destination('box:/srv/q/', 'box:/srv/index.html', '')
    'box:/srv/q/questions.html'
    """
    return _beside_destination(to, [report_to, relations_to], QUESTIONS_PAGE_NAME)


def _send_session_pages(to: str, *, root=None, empty: bool = False) -> dict:
    """Make the destination hold exactly the pages in the staging folder
    (:mod:`crowsnest.question_pages`), or none (``empty``: pages are off, take away what an
    earlier run left). A failure is a result, never an exception: the report is still
    delivered, and a page that failed to send is a link that is not there yet."""
    from crowsnest import publish as _publish
    from crowsnest import question_pages as _question_pages

    try:
        folder = _question_pages.dflt_root() if root is None else Path(root)
        if empty:
            if not folder.is_dir():
                return {"to": to, "written": 0, "removed": 0}
            _question_pages.write({}, root=folder)
        sent = _publish.sync_dir(folder, to, pattern=_question_pages.PATTERN)
    except Exception as exc:  # noqa: BLE001 -- see above
        return {"error": f"{type(exc).__name__}: {exc}"}
    held = len(list(folder.glob(_question_pages.PATTERN)))
    return {"to": sent, "written": held}


def _send_session_logs(
    to: str,
    *,
    rows: Iterable[Mapping],
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    root: str | Path | None = None,
) -> dict:
    """Make the documents of each session's log (:mod:`crowsnest.session_logs`) and make
    the destination hold exactly those. A failure is a result, never an exception: the
    pages are already delivered."""
    from crowsnest import publish as _publish
    from crowsnest import refstate as _refstate
    from crowsnest import session_logs as _session_logs

    try:
        folder = _session_logs.dflt_root() if root is None else Path(root)
        made = _session_logs.refresh(
            rows,
            locate=_transcript_locator(home=home, all_homes=all_homes, config=config),
            # a day more than is shown: the first day shown began up to a day before
            typed=typed_by_session(
                hours=(_session_logs.DFLT_DAYS + 1) * 24, config=config
            ),
            briefed=spawned_sessions(),
            ref_state=partial(_refstate.state_of, store=_refstate.dflt_store()),
            root=folder,
        )
        sent = _publish.sync_dir(
            folder, to, pattern=_session_logs.PATTERN, last=_session_logs.CHECKED
        )
    except Exception as exc:  # noqa: BLE001 -- see above
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"to": sent, **made}


#: A claim card's file name: ``card-<session id>.json``. The prefix is the guard: a card
#: folder is replaced whole each run, and only files of this name are ever removed there,
#: so a ``cards_to`` pointed at the page's store by mistake cannot touch its documents.
CLAIM_CARD_PREFIX = "card-"
CLAIM_CARDS_PATTERN = f"{CLAIM_CARD_PREFIX}*.json"


def _cards_destination(cards_to: str, report_to: str) -> str:
    """Where the resolver's cards go: ``[gh_claims] cards_to``, else a ``claims/`` folder
    beside the published page, so the page server finds each machine's cards where it
    finds that machine's page. A ``to`` that does not end in ``.html`` is a directory.

    >>> _cards_destination('', 'box:/srv/page/index.html')
    'box:/srv/page/claims/'
    >>> _cards_destination('', 'box:/srv/page/hosts/tw/')
    'box:/srv/page/hosts/tw/claims/'
    >>> _cards_destination('', 'box:/srv/page')
    'box:/srv/page/claims/'
    >>> _cards_destination('box:/elsewhere/', 'box:/srv/index.html')
    'box:/elsewhere/'
    """
    from crowsnest import publish as _publish

    if cards_to:
        return cards_to
    report_to = (report_to or "").strip()
    if not report_to:
        return ""
    is_page = report_to.lower().endswith((".html", ".htm"))
    if not _publish.is_remote(report_to):  # a local path, in this system's own syntax
        folder = Path(report_to).expanduser()
        return str((folder.parent if is_page else folder) / "claims") + os.sep
    if not is_page:
        return report_to.rstrip("/") + "/claims/"
    head, _, _ = report_to.rpartition("/")
    return f"{head}/claims/" if head else ""


def _resume_of(card: Mapping, *, homes: Sequence[Path]) -> str:
    """The line that resumes an ended session (``guard.resume_line``: its account, folder,
    name, model and effort), or ``''`` when no home here has its transcript."""
    from crowsnest import ghclaims
    from crowsnest.guard import resume_line

    try:
        found = ghclaims.recover(card["session_id"], homes=homes)
    except KeyError:
        return ""
    session = LiveSession(
        pid=0,
        session_id=card["session_id"],
        name=card.get("name") or "",
        cwd=card.get("cwd") or "",
        kind="interactive",
        status="",
        waiting_for="",
        status_since=0.0,
        started_at=0.0,
        remote_control=bool(card.get("link")),
        version="",
        transcript=found["transcript"],
    )
    return resume_line(session)


def _send_claim_cards(
    report_to: str,
    *,
    config: str | Path | None = None,
    store: MutableMapping[str, Any] | None = None,
    status: Mapping[str, str] | None = None,
    root: str | Path | None = None,
    resume: Callable[[Mapping], str] | None = None,
) -> dict | None:
    """Push one card per session in this machine's claim record to the resolver's folder
    (ADR 0002, decision 7), replacing the cards an earlier run left there and nothing
    else. ``None`` when ``[gh_claims] resolver`` is not set or there is nowhere to send;
    a failure is a result, never an exception, so the page just delivered stays
    delivered.

    An ended session's card carries the line that resumes it (``resume``, default
    :func:`_resume_of`), worked out once and kept from the previous card after that: an
    ended session does not change, and its transcript is not read every minute.
    """
    from crowsnest import ghclaims
    from crowsnest import publish as _publish
    from crowsnest.config import gh_claims_settings
    from crowsnest.config import homes as _homes
    from crowsnest.paths import data_dir
    from crowsnest.registry import is_local

    try:
        settings = gh_claims_settings(path=config)
        if not settings.resolver:
            return None
        to = _cards_destination(settings.cards_to, report_to)
        if not to:
            return None
        if status is None:
            status = {
                s.session_id: s.status
                for s in sessions(all_homes=True, config=config)
                if is_local(s.pid_domain)
            }
        if resume is None:
            homes = [Path(h.path).expanduser() for h in _homes(path=config)]

            def resume(card):
                return _resume_of(card, homes=homes)

        cards = ghclaims.session_cards(store, status=status)
        folder = Path(root) if root is not None else data_dir() / "gh_claims_cards"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        for sid, card in cards.items():
            path = folder / f"{CLAIM_CARD_PREFIX}{sid}.json"
            if not card["live"]:
                try:
                    card["resume"] = json.loads(path.read_text(encoding="utf-8"))[
                        "resume"
                    ]
                except (OSError, ValueError, KeyError, TypeError):
                    card["resume"] = resume(card)
            tmp = folder / f".{sid}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(card, out, ensure_ascii=False, sort_keys=True)
            tmp.replace(path)
        keep = {f"{CLAIM_CARD_PREFIX}{sid}.json" for sid in cards}
        for old in folder.glob(CLAIM_CARDS_PATTERN):
            if old.name not in keep:
                old.unlink()  # a card of ours that no claim backs any more
        sent = _publish.sync_dir(folder, to, pattern=CLAIM_CARDS_PATTERN)
    except Exception as exc:  # noqa: BLE001 -- see above
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"to": sent, "cards": len(cards)}


def push_ledgers(
    *,
    mirror: str | None = None,
    ledger_dir: str | Path | None = None,
    config: str | Path | None = None,
    copy: Callable[..., Any] | None = None,
    stamp_path: str | Path | None = None,
) -> dict | None:
    """Push this machine's ledger folder to its mirror (:func:`crowsnest.ledger_mirror.push`).

    ``mirror`` defaults to the config file's ``[ledgers] mirror``; with neither, nothing is
    pushed and the result is ``None``. A failed push is a result with ``ok`` false, never
    an exception, so the scheduled page publish that runs it carries on.
    """
    from crowsnest import ledger_mirror
    from crowsnest.config import ledger_settings

    mirror = mirror or ledger_settings(path=config).mirror
    if not mirror:
        return None
    return ledger_mirror.push(
        mirror,
        ledger_dir=_configured_ledgers(ledger_dir, config=config),
        copy=copy,
        stamp_path=stamp_path,
    )


def _courier_screen(settings):
    """The courier's screen: ``None`` (the default), ``no_screen`` with ``owner_screen``
    off, and with ``model_screen`` on a model's second look chained behind the default
    (it can only tighten, and a hold needs a tap, so it needs ``owner_screen``)."""
    from crowsnest import courier as _courier

    if not settings.owner_screen:
        return _courier.no_screen
    if not settings.model_screen:
        return None
    from crowsnest import actions, modelscreen
    from crowsnest.paths import data_dir

    def record(doc, label):
        # Kept here, in the courier's own state: never in the document or the answer.
        import hashlib
        import json
        import time

        digest = hashlib.sha256(str(doc.get("text") or "").encode()).hexdigest()[:16]
        folder = data_dir() / "courier"
        folder.mkdir(parents=True, exist_ok=True)
        line = {"at": time.time(), "text_sha": digest, "label": label}
        with open(folder / "model_screen.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps(line) + "\n")

    return modelscreen.model_screen(
        _courier.default_screen,
        record=record,
        budget=actions.Budget(modelscreen.DFLT_BUDGET_S),
    )


def courier(
    *,
    remote: str | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    mirror: str | Path | None = None,
    copy: Callable[..., Any] | None = None,
    store: MutableMapping[str, Any] | None = None,
    events_path: str | Path | None = None,
    find: Callable[..., Any] | None = None,
    deliver: Callable[..., Any] | None = None,
    lookouts=None,
) -> dict:
    """One courier tick for the page's own console store (:func:`crowsnest.courier.tick`).

    ``remote`` defaults to the config file's ``[courier]`` table. Run it on the schedule
    that publishes the page: it carries the buttons' writes both ways, answers a recap from
    disk, and wakes a session (through ``crowsnest watch``) only for an ask, a tell or a
    start. ``copy`` is the transport seam, ``(src, dst, collection) -> None``. The
    ``[courier]`` table's ``deliver_intents``, ``hold_minutes`` and ``record_registry``
    turn on delivering intents to their session and recording the registry, and
    ``watcher`` posts what goes to the watching session to it by name; ``find``
    (a name to one live session) and ``deliver`` (the switchboard's transport,
    ``(session, text) -> None``) are the delivery's seams. With a ``watcher`` named,
    ``lookouts`` (default :func:`crowsnest.courier.lookout_sessions`: the live sessions
    started where `crowsnest init` set a lookout up) is tried after the names, so a
    renamed lookout still takes what is handed to it (#240).
    """
    from datetime import timedelta
    from functools import partial

    from crowsnest import courier as _courier
    from crowsnest.config import courier_settings
    from crowsnest.eventlog import record_changes

    settings = courier_settings(path=config)
    remote = remote or settings.remote
    if not remote:
        raise ValueError(
            "the courier needs the console store's root: --remote HOST:PATH or a "
            "[courier] table in the config file with `remote`"
        )
    if lookouts is None and (settings.watcher or settings.approve_sources):
        lookouts = partial(
            _courier.lookout_sessions, home=home, all_homes=all_homes, config=config
        )
    announce = None
    # a screen may hold too, and so may a held action
    if settings.approve_sources or settings.owner_sources or settings.actions:
        from crowsnest import guard as _guard
        from crowsnest.config import guard_settings

        named = settings.approve_notify or guard_settings(path=config).notify
        page_link = (
            f"{settings.approve_url.rstrip('/')}/#approvals"
            if settings.approve_url
            else ""
        )

        def announce(title: str, body: str, *, link: str = "") -> bool:
            # One card's link when the push is about one, else the page's approvals.
            return _guard.notify(
                _guard.notify_url(named),
                title,
                body,
                click=link or page_link,
                priority=_courier.APPROVAL_PRIORITY,
                actions=f"view, {_courier.PUSH_ACTION}, {link}, clear=true"
                if link
                else "",
            )

    done = None
    try:
        done = _courier.tick(
            remote,
            mirror=mirror,
            copy=copy,
            home=home,
            all_homes=all_homes,
            config=config,
            store=store,
            events_path=events_path,
            deliver_intents=settings.deliver_intents,
            deliver_sources=settings.deliver_sources,
            watcher=settings.watcher,
            lookouts=lookouts,
            hold=timedelta(minutes=settings.hold_minutes),
            record=record_changes if settings.record_registry else None,
            find=find,
            deliver=deliver,
            approve_sources=settings.approve_sources,
            approve_hold=timedelta(hours=settings.approve_hours),
            announce=announce,
            approve_url=(
                f"{settings.approve_url.rstrip('/')}/#approvals"
                if settings.approve_url
                else ""
            ),
            approve_reveal=settings.approve_reveal,
            owner_sources=settings.owner_sources,
            owner_keys=settings.owner_keys,
            page_key=settings.page_key,
            mark_destination=settings.mark_destination,
            read_back_yes=settings.read_back_yes,
            screen=_courier_screen(settings),
            burst=settings.burst_per_minute,
            limiter=(
                (
                    _courier.per_session(
                        settings.per_session,
                        minutes=settings.per_session_minutes,
                        new_per_minute=settings.new_sessions_per_minute,
                        tap_new=settings.new_sessions_tap,
                    ),
                )
                if settings.per_session or settings.new_sessions_per_minute
                else ()
            ),
            deliver_hosts=settings.deliver_hosts,
            deliver_command=settings.deliver_command,
            # with an actions_store, its own pass carries the actions, below
            actions={} if settings.actions_store else settings.actions,
            action_timeout=settings.action_timeout,
        )
    except Exception as exc:  # noqa: BLE001 -- raised after the actions pass
        failed = exc
    else:
        failed = None
    # The actions pass runs even when the main tick failed (its store out of reach);
    # the main tick's error is the one raised, the pass's logged beside it.
    if settings.actions_store:
        try:
            passed = _courier.tick(
                str(Path(settings.actions_store).expanduser()),
                copy=_courier.dir_copy,
                config=config,
                events_path=events_path,
                approve_hold=timedelta(hours=settings.approve_hours),
                announce=announce,
                approve_url=(
                    f"{settings.approve_url.rstrip('/')}/#approvals"
                    if settings.approve_url
                    else ""
                ),
                page_key=settings.page_key,
                mark_destination=settings.mark_destination,
                actions=settings.actions,
                action_timeout=settings.action_timeout,
                only_actions=True,
            )
        except Exception as exc:
            if failed is None:
                raise
            from crowsnest.hook import log_failure

            log_failure(  # its type only: no text that could carry a key
                f"courier: the actions pass failed too: {type(exc).__name__}"
            )
        else:
            for key, n in passed.items():  # one run, one summary
                if isinstance(done, dict) and type(n) is int:
                    done[key] = done.get(key, 0) + n
    if failed is not None:
        raise failed
    # The tick runs on its own schedule, so it is what can say that the publisher is
    # late: one line in the event log when the page goes stale, one when it is current
    # again. Never a reason for the tick to fail.
    try:
        from crowsnest import publish as _publish
        from crowsnest.hook import append_event
        from crowsnest.paths import data_dir

        said = _publish.staleness_event(data_dir() / "publish")
        if said:
            append_event(said, events_path=events_path)
            _publish.told(data_dir() / "publish", said)
            if isinstance(done, dict):
                done["page"] = said["event"]
    except Exception as exc:  # noqa: BLE001 -- a note about the page never stops the courier
        if isinstance(done, dict):
            done["page"] = f"not noted: {exc}"
    return done


def intent_answer(
    intent: str,
    text: str,
    *,
    status: str = "done",
    mirror: str | Path | None = None,
) -> dict:
    """A session's one-line answer to an intent the courier handed it; the next tick
    carries it to the page (:func:`crowsnest.courier.answer`)."""
    from crowsnest import courier as _courier

    return _courier.answer(intent, text, status=status, mirror=mirror)


def tell(
    session: str,
    text: str,
    *,
    busy_ok: bool = False,
    sender: str | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    deliver: Callable[..., Any] | None = None,
    events_path: str | Path | None = None,
    exact: bool = False,
    expects_reply: bool = False,
    mark: str = "",
    source: str = "",
    require_accept: bool = False,
) -> dict:
    """Message a live session through its inbox socket, from any session or process.

    ``session`` is resolved as :func:`resolve` does with ``exact``, always: a whole name,
    ``name@home`` or id, never a prefix or a pid (a prefix is refused, naming the sessions
    it begins; ``exact`` is kept for older callers and changes nothing). With no ``home``
    and no ``all_homes``, a name the caller's home does not have is looked up in every
    configured home, and the answer's ``found_in`` names the home it was found in (#602). A ``waiting`` session is refused, a
    busy one unless ``busy_ok``, and one with no inbox here always
    (:func:`crowsnest.switchboard.tell`, which also writes the ``message`` event line).
    ``deliver`` is the transport seam, ``(session, text) -> None``. ``expects_reply`` marks
    the message as one the sender waits on an answer to (the relations graph's ``waits_on``).
    The answer's ``held_likely`` is true when the receiver's home does not ``accept`` peer
    messages, so it may hold this one for its person or let it expire unread;
    ``require_accept`` refuses such a session instead (reason ``not_accepting``, #618).
    A session on another machine is refused as ``elsewhere`` before anything else, except
    that a marked message's own checks come first (#564), so a good mark to a far session
    is ``elsewhere`` and is never kept. A ``deliver`` given here is trusted to reach the
    session wherever it is, so no far check is made.

    Who the message is from (#572): with ``mark`` and ``source``, the owner mark the
    source's own writer made over :func:`crowsnest.switchboard.direct_doc` is checked
    here (a mark that does not hold refuses the message, never sends it unmarked), kept,
    and the message carries :data:`~crowsnest.switchboard.MARKED_NOTE` and a line telling
    the receiver to run ``crowsnest mark-check``: the check that counts is the
    receiver's own (:func:`mark_check`), since any process here can write a note.
    """
    from crowsnest import switchboard

    if not session.strip():
        raise switchboard.Refused("name the session to tell")
    if bool(mark) != bool(source):
        raise switchboard.MarkRefused(
            "an owner mark needs its --source, and --source a --mark"
        )
    # Whole names and ids only, always: a message delivered to the session whose name a
    # prefix happened to begin is a message to the wrong session, and nobody stops it.
    named = _tell_home(home, config=config)
    if named:
        wanted, at, in_home = session.strip().rpartition("@")
        if at and in_home != named:
            raise switchboard.Refused(
                f"{session!r} names the home {in_home!r} and --home names {named!r}",
                reason=switchboard.REFUSED,
            )
        target, found_in = _tell_target(
            f"{wanted if at else session.strip()}@{named}",
            home=None,
            all_homes=True,
            config=config,
        )
    else:
        target, found_in = _tell_target(
            session, home=home, all_homes=all_homes, config=config
        )
    far = deliver is None and _elsewhere(target, config=config)
    elsewhere = switchboard.Refused(
        f"{target.label} runs on another machine; its inbox is not here",
        reason=switchboard.ELSEWHERE,
    )
    if far and not mark:
        # Before its status: a far session waiting or busy is not "here, try later" (#564).
        raise elsewhere
    note, own, extra, ref = "", (), None, ""
    if mark:
        from crowsnest.config import courier_settings

        if session != target.session_id:
            raise switchboard.MarkRefused(
                "a marked message names its session by its whole id (the receiver checks "
                f"the mark against its own id): {target.session_id}"
            )
        settings = courier_settings(path=config)
        doc = switchboard.direct_doc(session, text, source=source, home=home or "")
        nonce = switchboard.check_mark(
            doc, mark, keys=settings.owner_keys, dest=settings.mark_destination
        )
        if far:
            # A marked message's refusal is the mark's first (#564); a good mark to a far
            # session is then elsewhere, before anything is kept and before its synced
            # settings are read as "not accepting" (#618 review)
            raise elsewhere
        ref = switchboard.keep_signed(doc, mark, nonce)
        note, own = switchboard.MARKED_NOTE, (switchboard.mark_check_line(ref),)
        extra = {"marked": source, "mark_ref": ref}
    try:
        sent = switchboard.tell(
            target,
            text,
            sender=sender,
            busy_ok=busy_ok,
            deliver=deliver,
            events_path=events_path,
            expects_reply=expects_reply,
            note=note,
            own=own,
            extra=extra,
            require_accept=require_accept,
        )
        return {**sent, "found_in": found_in} if found_in else sent
    except switchboard.Refused:
        if ref:
            switchboard.forget_signed(ref)
        raise


def _tell_target(
    session: str,
    *,
    home: str | Path | None,
    all_homes: bool,
    config: str | Path | None,
) -> tuple[LiveSession, str]:
    """The session ``tell`` means, and the home it was found in when that is not the
    caller's (``""`` otherwise).

    A whole name or id first, in the home asked for. When no home was asked for and the
    caller's own home has no such session, the other homes *on this machine* are asked
    (#602): a worker started on one account reports to a dispatcher on the other by its
    bare name, and cannot know which home that is. Exactly one session must match there;
    several are named. The first answer stands, and nothing is sent, when the name has
    lived in the caller's own home (its ledger says so: a session of that name exited or
    being revived there is the one meant, not its namesake on another account), when
    the config cannot be read, or when the one match is on another machine.
    """
    from crowsnest import switchboard

    try:
        return (
            resolve(session, home=home, all_homes=all_homes, config=config, exact=True),
            "",
        )
    except NoSuchSession as missed:
        if all_homes or home is not None:
            raise
        wanted = session.strip()
        try:
            lived_here = "@" in wanted or _lived_in_own_home(wanted, config=config)
            found = [
                s
                for s in sessions(all_homes=True, config=config)
                if wanted in (s.label, s.session_id) and not _elsewhere(s, config=config)
            ]
        except switchboard.Refused:
            raise  # a configuration that cannot say where a session runs (#589)
        except Exception:  # noqa: BLE001 -- doubt leaves the caller's own answer standing
            raise missed from None
        if lived_here:
            raise
        if len(found) > 1:
            raise AmbiguousSession(
                f"{session!r} is not live in your home, and is the whole name or id of "
                f"more than one live session in the others: {', '.join(_candidates(found))}"
            ) from None
        if not found:
            raise missed from None
        return found[0], found[0].home


def _tell_home(home: str | Path | None, *, config: str | Path | None = None) -> str:
    """The ``[[homes]]`` name ``home`` is, or ``""`` when it is a path (or none).

    A ``--home`` that is neither a ``[[homes]]`` name nor an existing folder is refused
    (#589): read as a folder that holds no sessions, a typo answered ``no_session``, which
    tells a ``--json`` caller to deliver somewhere else. A path is a value with a ``/``,
    or starting with ``~`` or ``.`` (:func:`crowsnest.guard.is_home_path`); a bare word
    is a name, as for ``reap --home``.
    """
    from crowsnest import switchboard
    from crowsnest.config import configured_homes
    from crowsnest.guard import is_home_path

    if home is None or str(home) == "":
        return ""
    text = str(home)
    if is_home_path(text) or isinstance(home, Path):
        if not Path(text).expanduser().is_dir():
            raise switchboard.Refused(
                f"--home {text}: no such folder", reason=switchboard.REFUSED
            )
        return ""
    names = {h.name for h in configured_homes(path=config)}
    if text not in names:
        # a name that reads as a path (an unnamed home's `.claude`) cannot be typed
        usable = sorted(n for n in names if not is_home_path(n))
        known = ", ".join(usable) or "none that a bare word can name"
        folder = f"; did you mean the folder ./{text}?" if Path(text).is_dir() else ""
        raise switchboard.Refused(
            f"--home {text}: no [[homes]] entry has that name (named: {known}); "
            f"a folder is given as a path (./x, ~/x, /x){folder}",
            reason=switchboard.REFUSED,
        )
    return text


def _lived_in_own_home(name: str, *, config: str | Path | None = None) -> bool:
    """Whether the ledger of ``name`` records a session of that name in the caller's own
    home: the Stop hook writes each as ``id@<home label>`` (``ledger.session_entries``),
    the label being the configured name of the home, else its folder's name."""
    from crowsnest.config import homes
    from crowsnest.ledger import read_ledger, session_entries

    given = claude_home(None)
    root = given.resolve()
    names = {given.name, root.name} | {  # the hook labels the folder as given
        h.name for h in homes(path=config) if Path(h.path).expanduser().resolve() == root
    }
    labels = {"-".join(n.split()) for n in names}  # as `record_session` writes a label
    entries = session_entries(read_ledger(name)["fields"]["sessions"])
    return any(e["home"] in labels and e["name"] == name for e in entries)


def _elsewhere(session: LiveSession, *, config: str | Path | None = None) -> bool:
    """Whether ``session`` runs on another machine: its pid domain is not this one's, or
    its home is a ``remote`` one (a synced copy, whose domain may read as local)."""
    from crowsnest import switchboard
    from crowsnest.config import configured_homes
    from crowsnest.registry import is_local

    if not is_local(session.pid_domain):
        return True
    try:
        configured = configured_homes(path=config)
    except Exception:  # noqa: BLE001 -- an unreadable config names no far home
        return False
    far = {h.name for h in configured if h.remote}
    near = {h.name for h in configured if not h.remote}
    if session.home and session.home in far and session.home in near:
        # a name defaults to the folder's (often `.claude`): left unnamed, a local and a
        # synced home share it, and every local session would read as far (#589)
        raise switchboard.Refused(
            f"the home name {session.home!r} names a local and a remote [[homes]] entry, "
            "so where its sessions run cannot be told; give each entry its own name",
            reason=switchboard.REFUSED,
        )
    return bool(session.home) and session.home in far


def mark_check(ref: str, *, config: str | Path | None = None) -> dict:
    """Check, from the session a marked message reached, the owner mark it points to
    (``crowsnest mark-check REF``, #572): :func:`crowsnest.switchboard.mark_check` with
    this process's own ``CLAUDE_CODE_SESSION_ID`` (the one input no other process can set
    for it) and this machine's ``[courier] owner_keys``. The answer names the config and
    the key it used (``config``, ``key``). Run outside a session, nothing verifies."""
    import hashlib
    import os

    from crowsnest import switchboard
    from crowsnest.config import config_path, courier_settings

    me = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not me:
        return {
            "verified": False,
            "why": "run it from the session the message reached (no session id here)",
        }
    settings = courier_settings(path=config)
    got = switchboard.mark_check(
        ref, me=me, keys=settings.owner_keys, dest=settings.mark_destination
    )
    used = settings.owner_keys.get(got.get("source", ""), "")
    return {
        **got,
        "config": str(config_path(config)),
        **({"key": hashlib.sha256(used.encode()).hexdigest()[:16]} if used else {}),
    }


def log(
    *,
    since: str | None = "1h",
    sessions: list[str] | None = None,
    events: list[str] | None = None,
    limit: int | None = None,
    events_path: str | Path | None = None,
) -> dict:
    """The event log's records, oldest first: ``{"path", "files", "records"}``.

    ``since`` is a span back from now (``90m``, ``2h``, ``3d``) or an ISO time, ``""`` or
    ``None`` for the whole log; ``sessions`` and ``events`` narrow it
    (:func:`crowsnest.eventlog.read`); ``limit`` keeps the newest that many.
    """
    from crowsnest import eventlog
    from crowsnest.hook import events_path as _path

    records = list(
        eventlog.read(
            since=since or None,
            sessions=sessions or None,
            events=events or None,
            events_path=events_path,
        )
    )
    if limit is not None and limit >= 0:
        records = records[-limit:] if limit else []
    return {
        "path": str(_path(events_path)),
        "files": [str(p) for p in eventlog.files(events_path)],
        "records": records,
    }


def _console_root(store: str | Path | None, config: str | Path | None) -> str:
    """The console store's root: ``store``, else the config file's ``[courier] remote``."""
    from crowsnest.config import courier_settings

    return str(store or courier_settings(path=config).remote)


def intent_put(
    kind: str,
    session: str,
    text: str = "",
    *,
    store: str | Path | None = None,
    idempotency_key: str | None = None,
    source: str | None = None,
    max_per_hour: int | None = None,
    mark: str | None = None,
    config: str | Path | None = None,
) -> dict:
    """Queue an intent in this machine's console store, as the page's buttons do (#192).

    ``store`` defaults to the config file's ``[courier] remote``, which must be a directory
    here. The courier carries it on its next tick (:func:`crowsnest.intents.put`, which
    says what ``source`` and ``max_per_hour`` do).
    """
    from crowsnest import intents

    return intents.put(
        kind,
        session,
        text,
        store=_console_root(store, config),
        idempotency_key=idempotency_key,
        source=source,
        max_per_hour=max_per_hour,
        mark=mark,
    )


def intent_hold(
    name: str,
    key: str,
    text: str,
    *,
    store: str | Path | None = None,
    config: str | Path | None = None,
) -> dict:
    """Hold the action ``name`` for ``key`` for the owner's Approve on the page
    (:func:`crowsnest.intents.hold_action`): refused unless the courier carrying the
    store on this machine says, at its last tick, that it runs ``name``; ``link`` is the
    card's address on the page ``[courier] approve_url`` names. ``store`` defaults to
    ``[courier] actions_store`` when set, else ``[courier] remote``."""
    from crowsnest import intents
    from crowsnest.config import courier_settings

    settings = courier_settings(path=config)
    return intents.hold_action(
        name,
        key,
        text,
        store=store or settings.actions_store or _console_root(None, config),
        approve_url=settings.approve_url,
    )


def intent_status(
    intent: str,
    *,
    store: str | Path | None = None,
    config: str | Path | None = None,
) -> dict:
    """``{"id", "status", "answer"}`` for one intent, a fixed shape (plus ``delivery`` and
    ``as`` once delivered: :func:`crowsnest.intents.status`), from the place :func:`_place_of_intent` finds."""
    from crowsnest import intents

    return intents.status(intent, store=_place_of_intent(intent, store, config))


def intent_show(
    intent: str,
    *,
    store: str | Path | None = None,
    config: str | Path | None = None,
) -> dict:
    """One intent with its whole text (:func:`crowsnest.intents.show`), from the place
    :func:`_place_of_intent` finds. ``KeyError`` when there is no such intent."""
    from crowsnest import intents

    got = intents.show(intent, store=_place_of_intent(intent, store, config))
    if got is None:
        where = "in that store" if store else "in the store or in this machine's copies"
        raise KeyError(f"no intent {intent!r} {where}")
    return got


def intent_verify(
    intent: str,
    *,
    store: str | Path | None = None,
    config: str | Path | None = None,
    now: datetime | None = None,
    taken_as: Callable[[str], tuple[str, str] | None] | None = None,
) -> dict:
    """Whether one intent is the owner's, checked here, and what it covers: ``{"id",
    "verified", "why", "source", "signed_at", "age_hours", "kind", "session", "home",
    "text", "agreed", "read_back_yes", "delivered_as"}``.

    The document is read once, and everything said comes from that one reading: its mark
    against this machine's ``[courier] owner_keys`` and ``mark_destination``, at most
    :data:`crowsnest.ownermark.MAX_AGE` old, taken by the courier here for this very id
    (``taken_as``, default :func:`_marks_taken`: the nonces in the state of every courier
    mirror on this machine), and delivered (status ``handed`` or ``done``). ``text`` is the
    text the mark covers, without control characters; ``session``/``home``/``kind`` are the
    signed ones, so the reader sees whom it was for. ``agreed`` (the owner's yes to a
    read-back, :mod:`crowsnest.readback`) only when ``[courier] read_back_yes`` is on
    (``read_back_yes`` says which); ``delivered_as`` is the courier's record, shown only
    when verified.

    Read-only: it spends no nonce and changes nothing, so the session a message was
    delivered to, and any session it is passed on to, can each check it. ``KeyError``
    when there is no such intent; a config that cannot be read is a ``why``.
    """
    from crowsnest import intents, readback
    from crowsnest.config import courier_settings

    if not intents.DOC_ID.fullmatch(intent):
        raise ValueError(f"{intent!r} is not an intent id")
    place = _place_of_intent(intent, store, config)
    doc = intents._read(intents._intents(place) / f"{intent}.json")
    if doc is None:
        raise KeyError(f"no intent {intent!r} in the store or in this machine's copies")
    out = {
        "id": intent,
        **{k: "" for k in ("source", "signed_at", "kind", "session", "home", "text")},
        "age_hours": None,
        "agreed": [],
        "read_back_yes": False,
        "delivered_as": "",
    }
    try:
        settings = courier_settings(path=config)
    except (OSError, ValueError) as exc:
        return {
            **out,
            "verified": False,
            "why": f"the courier settings cannot be read ({exc})",
        }
    got = readback.verify(
        doc,
        owner_sources=settings.owner_sources,
        owner_keys=settings.owner_keys,
        dest=settings.mark_destination,
        now=now,
        taken_as=_marks_taken(config) if taken_as is None else taken_as,
        intent=intent,
    )
    if got["verified"] and not _delivered_as_owner(doc):
        got = {
            **got,
            "verified": False,
            "why": "the courier here did not deliver it as their words",
        }
    if not got["verified"]:
        return {**out, "verified": False, "why": got["why"], "source": got["source"]}
    said = str(doc.get("delivered_as") or "")
    return {
        **out,
        **got,
        # what a person reads: the signed text, control characters taken out
        "text": "\n".join(intents._shown(ln).rstrip() for ln in got["text"].splitlines()),
        "agreed": [intents._shown(ln) for ln in got["agreed"]]
        if settings.read_back_yes
        else [],
        "read_back_yes": settings.read_back_yes,
        "delivered_as": said if said in intents._NOTE_WORDS else "",
    }


def _delivered_as_owner(doc: Mapping) -> bool:
    """Whether the courier delivered ``doc`` as the owner's: to a session (its own, or the
    lookout as for the lookout) under the owner's or the yes note. Held for a busy session,
    handed to the log with no watcher, or given to a guessed lookout as a connector's
    request, it was not. These are the courier's fields; any local writer could set them
    too, which is why the mark is checked as well, never these alone."""
    from crowsnest import courier

    return (
        doc.get("status") in ("handed", "done")
        and doc.get("delivery") in (courier.POSTED, courier.WATCHER)
        and doc.get("delivered_as") in ("owner", "yes")
    )


def _marks_taken(
    config: str | Path | None,
) -> Callable[[str], tuple[str, str] | None]:
    """A nonce to the intent id the courier here first took its mark on (``""`` when two
    showed it at once) and when (ISO, UTC), ``None`` when none did, from the state of every
    courier mirror on this machine (:func:`crowsnest.courier.mirrors_here`). Read once,
    when asked first."""
    from crowsnest import courier

    taken: dict[str, tuple[str, str]] = {}
    loaded = False

    def lookup(nonce: str) -> str | None:
        nonlocal loaded
        if not loaded:
            loaded = True
            for mirror in courier.mirrors_here(config):
                marks = courier._state(mirror).get("marks")
                for n, v in (marks if isinstance(marks, dict) else {}).items():
                    if isinstance(v, list) and len(v) >= 2:
                        got = (str(v[0]), str(v[1]))
                        was = taken.get(str(n), got)
                        taken[str(n)] = got if was[0] == got[0] else ("", got[1])
        return taken.get(nonce)

    return lookup


def _place_of_intent(
    intent: str, store: str | Path | None, config: str | Path | None
) -> str | Path:
    """Where one intent is read from: ``store`` when given, else the configured store when
    it is a folder here that holds it, else the courier's copy of a store on this machine
    that does (:func:`crowsnest.courier.mirrors_here`), so an intent is found where it was
    handed out, wherever its store is. When none does: the configured store, or the
    ``ValueError`` that says why it cannot be read here."""
    from crowsnest import courier, intents

    def holds(place: str | Path) -> bool:
        return intents.status(intent, store=place)["status"] != intents.MISSING

    if store is not None:
        return store
    if not courier.DOC_ID.fullmatch(intent):
        raise ValueError(f"{intent!r} is not an intent id")
    trouble = None
    try:
        configured = _console_root(None, config)
        if holds(configured):
            return configured
    except OSError as exc:
        trouble = ValueError(f"the config file or its store cannot be read: {exc}")
    except ValueError as exc:
        trouble = exc
    for mirror in courier.mirrors_here(config):
        if holds(mirror):
            return mirror
    if trouble is not None:
        raise trouble
    return configured


def intent_held(
    *,
    store: str | Path | None = None,
    config: str | Path | None = None,
) -> list[dict]:
    """The intents waiting for the owner's tap on the page, each ``{id, short, kind,
    session, home, text, source, asked_at, expires_at, link}``
    (:func:`crowsnest.intents.held`). ``link`` is the address of that one approval on the
    page ``[courier] approve_url`` names, and empty when the config names none."""
    from crowsnest import intents
    from crowsnest.config import courier_settings

    try:
        page = courier_settings(path=config).approve_url
    except (OSError, ValueError):
        page = ""
    return intents.held(store=_console_root(store, config), page=page)


def intent_queued(
    *,
    source: str | None = None,
    store: str | Path | None = None,
    config: str | Path | None = None,
) -> list[dict]:
    """The messages waiting behind a rate limit, each ``{id, short, kind, session, source,
    asked_at, answer}`` (:func:`crowsnest.intents.queued`): what to withdraw when a
    sender has lost an id."""
    from crowsnest import intents

    return intents.queued(store=_console_root(store, config), source=source)


def intent_limit(
    source: str,
    per_hour: int,
    *,
    store: str | Path | None = None,
    by: str | None = None,
    config: str | Path | None = None,
) -> dict:
    """Ask the courier to change a source's hourly limit (:func:`crowsnest.intents.limit`)."""
    from crowsnest import intents

    return intents.limit(source, per_hour, store=_console_root(store, config), by=by)


def intent_withdraw(
    intent: str,
    *,
    store: str | Path | None = None,
    source: str | None = None,
    config: str | Path | None = None,
) -> dict:
    """Ask the courier to take back a message still waiting (:func:`crowsnest.intents.withdraw`)."""
    from crowsnest import intents

    return intents.withdraw(intent, store=_console_root(store, config), source=source)


def _transcript_locator(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
):
    """``row -> Path | None``: where the transcript of a question's session is, in the
    home the row was read from."""
    from crowsnest.registry import transcript_path

    paths = (
        {h.name: h.path for h in homes(path=config)}
        if all_homes
        else {"": claude_home(home)}
    )

    def locate(row):
        base = paths.get(row.get("home") or "")
        if base is None or not row.get("session_id"):
            return None
        return transcript_path(row.get("cwd") or "/", str(row["session_id"]), home=base)

    return locate


def questions_rows(
    sessions: Iterable[Mapping] = (),
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    cache_dir=None,
    now: float | None = None,
    generate: bool = False,
    gist_store: MutableMapping[str, Any] | None = None,
    synthesiser: Callable[..., Any] | None = None,
    row_context: RowContext | None = None,
    counts: dict | None = None,
    half_store: MutableMapping[str, Any] | None = None,
    half_synthesiser: Callable[..., Any] | None = None,
) -> list[dict]:
    """The person's questions of the last two weeks, one row each (#129).

    Reads every home's recent transcripts (one home unless ``all_homes``) through
    :mod:`crowsnest.questions`, caching each file. ``sessions`` are the live roster rows,
    which name a session, link it, and say whether its turn is still running; a session
    crowsnest spawned has its first prompt left out, because its parent wrote it.

    Each message's gists (:mod:`crowsnest.gists`) come from ``gist_store``; ``generate``
    first asks ``claude -p`` about a few messages whose gist is missing or stale.

    A long reply to an answer probably unread is condensed to a half page by the same
    local ``claude -p`` (:mod:`crowsnest.halves`, #234), from ``half_store``, with what the
    gists left of the run's budget; every row with an answer says how its half page is
    made (``half_kind``).
    """
    import time

    from crowsnest import questions as _questions
    from crowsnest.config import Home

    now = time.time() if now is None else now
    if all_homes:
        read = homes(path=config)
    else:
        read = [Home(name="", path=claude_home(home))]
    spawned = {
        e.child_session_id
        for e in _from_records(lineage_path=lineage_path)
        if e.child_session_id
    }
    from crowsnest import gists as _gists

    live = {str(s.get("session_id")): s for s in sessions if s.get("session_id")}
    from crowsnest.config import question_keep_days

    keep = question_keep_days(path=config)
    found = _questions.scan(read, now=now, keep_days=keep, cache_dir=cache_dir)
    store = _gists.dflt_store() if gist_store is None else gist_store
    # One batch of model calls per run: each takes tens of seconds, and the page and the
    # courier behind it wait for the run. Pairings wait until every message has its gist.
    asked = {"made": 0, "failed": 0, "waiting": 0}
    if generate:
        asked = _gists.refresh(found, store=store, synthesiser=synthesiser)
        if counts is not None:
            counts["gists"] = asked

    def gist(sid, exchange):
        doc = store.get(_gists.key_of(sid, str(exchange.get("uuid") or "")))
        return doc if doc and doc.get("rev") == _gists.revision_of(exchange) else None

    # A question's id is its attention item's, named the one way a row is (#78).
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    item_of = ctx.item

    rows = _questions.question_rows(
        found, now=now, keep_days=keep, live=live, spawned=spawned, gist=gist
    )
    from crowsnest import halves as _halves

    halves_store = _halves.dflt_store() if half_store is None else half_store
    spent = asked["made"] + asked["failed"]
    if generate and not asked["waiting"]:
        # One budget for the run's model calls: the gists', then what they left for the
        # half pages, then the pairings only when neither asked anything.
        replies = [r["answer"] for r in rows if r["probably_unread"] and r["answer"]]
        made = _halves.refresh(
            replies,
            store=halves_store,
            synthesiser=half_synthesiser,
            limit=max(0, _gists.DFLT_LIMIT - spent),
        )
        spent += made["made"] + made["failed"]
        if counts is not None:
            counts["halves"] = made

    if generate and not (spent or asked["waiting"]):
        # An answer given elsewhere is asked about only for what the turn left open.
        wanted = [
            (item_of(r), r["question"], _questions.candidates(r, found))
            for r in rows
            if r["state"] in (_questions.UNANSWERED, _questions.PARTLY)
            and not r["unsure"]
        ]
        paired = _gists.refresh_pairs(wanted, store=store)
        if counts is not None:
            counts["pairs"] = paired

    def pair(row, candidates):
        return _gists.pairing(store, item_of(row), row["question"], candidates)

    return _questions.question_rows(
        found,
        now=now,
        keep_days=keep,
        live=live,
        spawned=spawned,
        gist=gist,
        pair=pair,
        half=lambda reply: _halves.half_of(halves_store, reply),
    )


def questions(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    unanswered: bool = False,
    unread: bool = False,
) -> dict:
    """What the person asked their sessions in the last two weeks, and what each answered.

    ``{"questions": [...], "counts": {...}}``, newest first; ``unanswered`` keeps only
    those no turn answered, ``unread`` only those whose answer is probably unread. Each row
    names its session, the question, the message it was
    in, the reply and its state (``answered``, ``unanswered``, ``pending``). Each row says
    whether its answer is ``probably_unread`` (#233), and ``counts`` totals them.
    """
    from crowsnest.report import question_marks

    data = roster(home=home, all_homes=all_homes, config=config)
    rows = questions_rows(data["sessions"], home=home, all_homes=all_homes, config=config)
    counts = Counter(r["state"] for r in rows)
    # What the person's marks say of each (#233): ``probably_unread`` is an answer with
    # nothing typed after it that they have not marked Seen, Later or Done.
    ctx = dflt_row_context(config=config)
    marks = question_marks(rows, row_context=ctx)
    rows = [{**r, "probably_unread": m["probably_unread"]} for r, m in zip(rows, marks)]
    probably = sum(1 for r in rows if r["probably_unread"])
    if unanswered:
        rows = [r for r in rows if r["state"] == "unanswered"]
    if unread:
        rows = [r for r in rows if r["probably_unread"]]
    return {
        "questions": rows,
        "counts": {"asked": sum(counts.values()), "probably_unread": probably, **counts},
    }


#: What ``groups`` can group by.
GROUPINGS = groupings.KINDS


def groups(
    *,
    by: str = "theme",
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    themes=None,
) -> dict:
    """Every live session under a theme (:mod:`crowsnest.themes`) or a project: the
    grouping the page's board draws, as JSON.

    ``by="theme"`` reads ``themes`` (``{theme: [value, ...]}``), else the config file's
    ``[themes]`` table, then infers; each group says ``override``, ``inferred`` or
    ``mixed`` and which rules placed its sessions. ``by="project"`` groups by the
    repository behind each session's directory, else the folder. ``by="session"`` puts
    each session under the live session that started it, or its starter's starter, as
    far up the spawn lineage as a live one goes (#108).
    """
    if by not in GROUPINGS:  # before the roster is read
        raise ValueError(f"by must be one of {', '.join(GROUPINGS)}, not {by!r}")
    rows = roster(home=home, all_homes=all_homes, config=config)["sessions"]
    graph = None
    if by != "project":
        graph = lineage(
            home=home,
            all_homes=all_homes,
            config=config,
            lineage_path=lineage_path,
            sessions_read=rows,
            sources=[lambda: _from_records(lineage_path=lineage_path)],
        )
    if by == "theme" and themes is None:
        themes = theme_table(path=config)
    place = groupings.placer(by, rows, lineage=graph, themes=themes)

    found: dict[str, dict] = {}
    for row in rows:
        at = place(row)
        group = found.setdefault(
            at.key, {"name": at.full, "rules": set(), "sessions": []}
        )
        group["rules"].add(at.rule)
        group["sessions"].append(groupings.tag_of(row))
    out = []
    for group in sorted(found.values(), key=lambda g: (-len(g["sessions"]), g["name"])):
        rules = sorted(group.pop("rules") - {0})
        how = (
            ("override" if rules == [1] else "mixed" if 1 in rules else "inferred")
            if rules
            else ""
        )
        out.append(
            {**group, "rules": rules, "how": how, "sessions": sorted(group["sessions"])}
        )
    return {
        "by": by,
        "groups": out,
        "counts": {"groups": len(out), "sessions": len(rows)},
    }


def synopsis(
    name: str,
    *,
    by: str = "theme",
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    limit: int | None = None,
) -> dict:
    """A short "what's up" for one group of :func:`groups` (#108): its asks first, then
    what is working, what finished, and what has not said, each line with its time.

    Tier 0, a template over :func:`triage`'s verdicts (:func:`crowsnest.synopsis.synopsis`):
    from ledgers and recorded asks only, never a transcript. ``sessions`` holds one name
    per session, so a name two of them share is there twice. An unknown ``name`` raises
    ``KeyError`` listing the groups there are.
    """
    from crowsnest.synopsis import DFLT_LIMIT
    from crowsnest.synopsis import synopsis as _synopsis

    found = groups(by=by, home=home, all_homes=all_homes, config=config)
    # two groups may have one name (two sessions of it): the name asks for both
    named = [g["sessions"] for g in found["groups"] if g["name"] == name]
    if not named:
        names = sorted({g["name"] for g in found["groups"]})
        raise KeyError(f"no {by} group named {name!r}; there are: {', '.join(names)}")
    members = sorted(tag for sessions in named for tag in sessions)
    triaged = triage(home=home, all_homes=all_homes, config=config, ledger_dir=ledger_dir)
    rows = [
        r
        for group in triaged["groups"].values()
        for r in group
        if (f"{r.get('label')}@{r['home']}" if r.get("home") else r.get("label"))
        in members
    ]
    return {
        "group": name,
        "by": by,
        "sessions": members,
        "lines": _synopsis(rows, limit=DFLT_LIMIT if limit is None else limit),
        "made_at": _now(),
    }


def lineage(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    sources=None,
    extra_edges=(),
    sessions_read=None,
) -> dict:
    """Who started whom: the live sessions as a forest of ``parent -> child`` edges.

    :func:`crowsnest.lineage.graph` over the same sessions :func:`roster` reports, read
    from the cheap sources only (the ``spawn`` lines crowsnest wrote, and what the process
    table still shows). A fleet whose dispatcher has exited keeps its shape: the parent
    comes back as a node with ``alive`` false, and its children are listed in ``orphans``.

    ``sources`` is :func:`crowsnest.lineage.graph`'s seam, carried through to here so that
    a surface can reach it without anything in this module changing -- a reader for
    another host's sessions is added by passing it, not by editing this function.
    ``extra_edges`` are edges to consider alongside whatever the sources find, which is
    how :func:`backfill_lineage` shows a forest including what it has not written yet.

    Run :func:`backfill_lineage` once on a machine that has been running sessions since
    before crowsnest recorded parents, or this answers with the edges of today only.
    """
    from crowsnest.lineage import dflt_sources
    from crowsnest.lineage import graph as _graph

    rows = (
        list(sessions_read)
        if sessions_read is not None
        else [
            s.as_dict() for s in sessions(home=home, all_homes=all_homes, config=config)
        ]
    )
    readers = (
        dflt_sources(home=home, lineage_path=lineage_path, sessions=rows)
        if sources is None
        else list(sources)
    )
    if extra_edges:
        readers = [lambda edges=tuple(extra_edges): list(edges), *readers]
    return _graph(sessions=rows, sources=readers, lineage_path=lineage_path)


def relations(
    *,
    rows: Sequence[Mapping] | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    since: str | None = None,
    lineage_path: str | Path | None = None,
    events_path: str | Path | None = None,
    sources=None,
    extra_sources=(),
    rules=None,
    interest=None,
    as_of: str | None = None,
) -> dict:
    """What relates to what: the sessions and the things they touch, as one typed
    nodes-and-links document (:func:`crowsnest.relations.relations`).

    Nodes are the owner, the sessions, and each session's machine, folder, repository
    and references; links say who waits on the owner, who started whom, who messaged
    whom, and where each session works; rules derive the relations nobody recorded
    (sessions that share a repository, chains of spawns and messages). Every link says
    how it is known: ``recorded``, ``observed`` or ``inferred``.

    ``rows`` are roster rows already read and classified (a report's ``rows``); without
    them the sessions are read as :func:`report` reads them, with their ledgers, verdicts
    and references. ``since`` bounds the event log read for messages (default: the
    config file's ``[relations] since``). ``sources``, ``rules`` and ``interest`` are
    :mod:`crowsnest.relations`'s seams, carried through. ``sources`` replaces the
    readers; ``extra_sources`` adds to the default ones, which is how a reader for
    something crowsnest does not own is added without giving up the spawn forest and the
    event log.

    Messages are the event log's (``crowsnest tell``) and the ones sessions sent each
    other with ``SendMessage``, read from their transcripts
    (:func:`crowsnest.messages.native_messages`: ids and times, and after the first run
    only what a transcript grew by).

    The spawn forest is read from the spawn records only, as :func:`report` reads it:
    no ``ps`` runs, so this is safe on a schedule.
    """
    from crowsnest import eventlog
    from crowsnest import relations as _relations
    from crowsnest.config import relations_settings

    as_of = as_of or datetime.now(timezone.utc).isoformat(timespec="seconds")
    if rows is None:
        rows = _triaged_rows(home=home, all_homes=all_homes, config=config)
    rows = list(rows)
    if sources is None:
        since = since if since is not None else relations_settings(path=config).since
        forest = lineage(
            home=home,
            all_homes=all_homes,
            config=config,
            lineage_path=lineage_path,
            sessions_read=rows,
            sources=[lambda: _from_records(lineage_path=lineage_path)],
        )
        events = eventlog.read(
            since=since or None, events=("message", "intent"), events_path=events_path
        )
        from crowsnest.edits import changed_elsewhere
        from crowsnest.lineage import spawn_records
        from crowsnest.messages import native_messages

        locate = _transcript_locator(home=home, all_homes=all_homes, config=config)
        start = eventlog.since_of(since).isoformat() if since else ""
        native = native_messages(rows, locate=locate, since=start)
        # another machine's folders cannot be told to be a repository's from here
        far = {h.name for h in homes(path=config) if h.remote} if all_homes else set()
        changed = changed_elsewhere(
            rows,
            locate=lambda row: None if (row.get("home") or "") in far else locate(row),
            since=start,
        )
        sources = _relations.dflt_sources(
            lineage=forest,
            events=[*events, *native],
            spawns=spawn_records(lineage_path=lineage_path),
            changed=changed,
        )
    sources = [*sources, *extra_sources]
    return _relations.relations(
        rows,
        sources=sources,
        rules=_relations.DFLT_RULES if rules is None else rules,
        interest=interest,
        as_of=as_of,
    )


def _triaged_rows(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
) -> list[dict]:
    """The live sessions as the report's rows, triaged: what the relations document is
    made from when no rows are handed to it."""
    ctx = dflt_row_context(config=config) if row_context is None else row_context
    found = sessions(home=home, all_homes=all_homes, config=config)
    return list(
        ctx.rows(
            found,
            home_dir=_home_to_pin(home=home, all_homes=all_homes, config=config),
            pages=ctx.pages({s.label for s in found}),
            triage=True,
        )
    )


def _spoke_at(row: Mapping) -> str:
    """When the session said what its row asks, when that is known as an instant: the
    time a hiding label is measured against (:func:`crowsnest.labels.effective`).

    Only a time taken from the words themselves or from the session entering its status
    counts. A ledger's last write is an upper bound that moves at every turn of the
    session, whatever it says: read as "spoke again" it would bring every archived ask
    back after any turn.

    >>> _spoke_at({"verdict": {"said_at": "2026-01-01T10:00:00Z", "said_at_basis": "transcript"}})
    '2026-01-01T10:00:00Z'
    >>> _spoke_at({"verdict": {"said_at": "2026-01-01T10:00:00Z", "said_at_basis": "ledger written"}})
    ''
    """
    from crowsnest import said as _said

    verdict = row.get("verdict")
    if not isinstance(verdict, Mapping):
        return ""
    if verdict.get("said_at_basis") not in (_said.TRANSCRIPT, _said.REGISTRY):
        return ""
    return str(verdict.get("said_at") or "")


def _relations_action_lines(
    *,
    row_context: RowContext | None = None,
    config: str | Path | None = None,
    store: Mapping[str, dict] | None = None,
):
    """The relations reader of the action lines the report has made
    (:func:`crowsnest.relations.from_action_lines`), ``None`` when there are none."""
    from crowsnest.relations import from_action_lines

    line_of = _action_line_of(row_context=row_context, config=config, store=store)
    return None if line_of is None else from_action_lines(line_of)


def _action_line_of(
    *,
    row_context: RowContext | None = None,
    config: str | Path | None = None,
    store: Mapping[str, dict] | None = None,
) -> Callable[[Mapping], str] | None:
    """``line_of(row)``, the action line the report has made for what a row asks now, or
    ``""``; ``None`` when it has made none at all."""
    from crowsnest import actions as _actions

    store = _actions.dflt_store() if store is None else store
    if not len(store):
        return None
    ctx = dflt_row_context(config=config) if row_context is None else row_context

    def line_of(row: Mapping) -> str:
        try:
            made = _actions.line_for(row, item=ctx.item, rev=ctx.rev, store=store)
        except (KeyError, TypeError, ValueError):
            return ""
        return str((made or {}).get("line") or "")

    return line_of


def _ask_marks(
    rows: Sequence[Mapping],
    *,
    row_context: RowContext | None = None,
    config: str | Path | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict[str, dict]:
    """By session node id, what labelling that session's ask needs: its item id and
    revision in the owner's record, and the labels it holds now (:mod:`crowsnest.labels`).

    The item is the session's (an ask has no identity of its own) and the revision is what
    the session says now, so a label that hides an ask lapses when the session asks
    something else; ``said`` is when it said it, so one that asks the same words again
    is back too.
    """
    from crowsnest import labels as _labels
    from crowsnest.relations import _session_id_of

    ctx = dflt_row_context(config=config) if row_context is None else row_context
    marks: dict[str, dict] = {}
    for row in rows:
        if not row.get("session_id"):
            continue
        try:
            marks[_session_id_of(row)] = {
                "item": ctx.item(row),
                "rev": ctx.rev(row),
                "said": _spoke_at(row),
            }
        except (KeyError, TypeError, ValueError):
            continue
    held = _labels.of_items([m["item"] for m in marks.values()], store=store)
    for mark in marks.values():
        entry = held.get(mark["item"])
        if entry:  # also when every label was taken off: the page must know when
            mark["ids"] = _labels.effective(entry, rev=mark["rev"], said_at=mark["said"])
            mark["at"] = entry.get("at") or ""
    return marks


#: The command that prints one inbox item by its id (:func:`item`): what a row's
#: *Copy reference* on the relations page ends with.
ITEM_COMMAND = "crowsnest item"


#: What :func:`find` looks through, in the order a surface names them.
FIND_KINDS = ("approval", "ask", "answer", "session")

#: What it looks through when not told: all but the answers, which means reading what the
#: owner asked and was told in every session, and takes seconds.
DFLT_FIND_KINDS = ("approval", "ask", "session")


def find(
    query: str,
    *,
    kinds: Iterable[str] = DFLT_FIND_KINDS,
    limit: int | None = None,
    config: str | Path | None = None,
    records: Iterable[Mapping] | None = None,
) -> dict:
    """The sessions, asks and approvals (and, when ``kinds`` names them, the answers) that
    match ``query``, best first (:mod:`crowsnest.find`, #332): what the page's search box does, without a page.

    ``{"query", "count", "found": [record, ...]}``, each a record of
    :mod:`crowsnest.records` (``link`` opens it on the page). ``kinds`` is any of
    :data:`FIND_KINDS`. ``records`` are looked through instead of this machine's.
    Raises ``ValueError`` for a kind there is not, or a query with nothing to match.
    """
    from crowsnest.find import find as _find
    from crowsnest.find import parse_query
    from crowsnest.records import records as _records

    kinds = tuple(kinds)
    unknown = sorted(set(kinds) - set(FIND_KINDS))
    if unknown:
        raise ValueError(f"no kind {', '.join(unknown)}: one of {', '.join(FIND_KINDS)}")
    words, since, _ = parse_query(query)
    if not words and since is None:
        raise ValueError("nothing to look for: a word, a name, an id's start, or 2h, 3d")
    rows = _records(kinds=kinds, config=config) if records is None else records
    found = _find(query, rows)
    return {"query": query, "count": len(found), "found": found[:limit]}


def item(
    item_id: str,
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    rows: Sequence[Mapping] | None = None,
    asked: Sequence[Mapping] | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """One inbox item by its id: a question the owner asked with its answer, or a session
    and what it asks.

    ``item_id`` is the id a row of the relations page copies as its reference (the item id
    of the owner's record, or its first eight characters or more). Every home is searched
    unless ``home`` names one. The result says its ``kind`` (``answer`` or ``ask``), the
    session, the full text, when, where to open it, and the ``labels`` it holds. Raises
    ``KeyError`` when no item has that id, ``ValueError`` when several start with it.

    ``rows`` (the sessions with their triage verdicts) and ``asked`` (the owner's questions)
    are read from the machine when not given; ``store`` is the owner's record.

    The result is the owner's private content, as the sessions said it: for the owner's
    terminal or an agent working for them, never for an issue, a pull request or a commit.
    """
    from crowsnest import labels as _labels
    from crowsnest.report import question_marks

    wanted = str(item_id).strip().lower()
    if len(wanted) < 8:
        raise ValueError("an item id, or at least its first eight characters")
    everywhere = home is None
    ctx = dflt_row_context(config=config)
    found: dict[str, dict] = {}

    def matches(candidate: str) -> bool:
        return bool(candidate) and (candidate == wanted or candidate.startswith(wanted))

    if asked is None:
        data = roster(home=home, all_homes=everywhere, config=config)
        asked = questions_rows(
            data["sessions"], home=home, all_homes=everywhere, config=config
        )
    if rows is None:
        rows = _triaged_rows(home=home, all_homes=everywhere, config=config)
    marks = question_marks(asked, row_context=ctx, store=store)
    for row, mark in zip(asked, marks):
        if matches(str(mark.get("item") or "")):
            found[mark["item"]] = {
                "kind": "answer",
                "item": mark["item"],
                "rev": mark.get("rev") or "",
                "session": row.get("label") or "",
                "session_id": row.get("session_id") or "",
                "question": row.get("question") or "",
                "answer": row.get("answer") or "",
                "state": row.get("state") or "",
                "asked_at": row.get("asked_at") or "",
                "answered_at": row.get("answered_at") or "",
                "url": row.get("answered_url") or row.get("session_url") or "",
            }
    for row in rows:
        try:
            candidate = ctx.item(row)
        except (KeyError, TypeError, ValueError):
            continue
        # What a session asks is in its triage verdict, as the page reads it.
        verdict = row.get("verdict")
        verdict = verdict if isinstance(verdict, Mapping) else {}
        waits = verdict.get("group") == "needs_you"
        if matches(candidate) and candidate not in found:
            found[candidate] = {
                "kind": "ask",
                "item": candidate,
                "rev": ctx.rev(row),
                "session": row.get("label") or "",
                "session_id": row.get("session_id") or "",
                "ask": str(verdict.get("reason") or "") if waits else "",
                "why": str(verdict.get("why") or ""),
                "status": str(verdict.get("group") or row.get("status") or ""),
                "said_at": str(verdict.get("said_at") or row.get("said_at") or ""),
                "spoke_at": _spoke_at(row),
                "cwd": row.get("cwd") or "",
                "url": row.get("session_url") or "",
            }
    if not found:
        raise KeyError(
            f"no inbox item has the id {item_id!r}: questions older than two weeks and "
            "sessions that have exited are no longer listed"
        )
    if len(found) > 1:
        raise ValueError(
            f"{len(found)} items start with {item_id!r}: give more of the id "
            f"({', '.join(sorted(found))})"
        )
    (one,) = found.values()
    entry = _labels.of_items([one["item"]], store=store).get(one["item"])
    said = one.pop("spoke_at", "") or one.get("answered_at") or ""
    one["labels"] = (
        _labels.effective(entry, rev=one["rev"], said_at=said) if entry else []
    )
    return one


#: The pause a scheduler leaves between two publish runs, in seconds: what is added to a
#: run's own length to say how often a snapshot arrives. A minute is the schedule the
#: README sets up.  # seam candidate: a [publish] interval key, if schedules ever differ
SCHEDULE_PAUSE = 60.0


def _snapshot_period() -> float | None:
    """How many seconds usually pass between two published snapshots, from the last run's
    record; ``None`` when nothing has published from this machine."""
    from crowsnest import publish as _publish
    from crowsnest.paths import data_dir

    found = _publish.state(data_dir() / "publish")
    return found["seconds"] + SCHEDULE_PAUSE if found.get("known") else None


def _machine_name() -> str:
    """This machine's name on a page several machines share, as the ledger mirror has it."""
    from crowsnest.ledger import safe_name
    from crowsnest.ledger_mirror import machine_name

    return safe_name(machine_name())


def inbox_snapshot(
    *,
    rows: Sequence[Mapping] | None = None,
    questions: Sequence[Mapping] | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    as_of: str | None = None,
    store: MutableMapping[str, Any] | None = None,
    action_store: Mapping[str, dict] | None = None,
    row_context: RowContext | None = None,
) -> dict:
    """What this machine's inbox holds, for another machine's page to list with its own
    (:func:`crowsnest.inboxes.snapshot`; the arguments are :func:`relations_page`'s).

    Only this machine's own sessions are in it: a synced copy of another's
    (``remote = true``) is that machine's to send. ``questions`` left out means the
    snapshot says it did not read them, and the page counts none for it.
    """
    from crowsnest import inboxes as _inboxes
    from crowsnest import labels as _labels
    from crowsnest.config import relations_settings
    from crowsnest.relations_page import inbox_answers

    if rows is None:
        rows = _triaged_rows(
            home=home, all_homes=all_homes, config=config, row_context=row_context
        )
    far = {h.name for h in homes(path=config) if h.remote}
    rows = [r for r in rows if str(r.get("home") or "") not in far]
    answers = counts = None
    if questions is not None:
        questions = [q for q in questions if str(q.get("home") or "") not in far]
        held = _labels.of_items(
            (str(q.get("item") or "") for q in questions), store=store
        )
        answers = inbox_answers(questions, labels=held)
        counts = _inboxes.counted_in(questions, labels=held)
    return _inboxes.snapshot(
        rows,
        machine=relations_settings(path=config).machine or _machine_name(),
        made_at=as_of or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        every=_snapshot_period(),
        answers=answers,
        answered_in=counts,
        marks=_ask_marks(rows, row_context=row_context, config=config, store=store),
        line_of=_action_line_of(
            row_context=row_context, config=config, store=action_store
        ),
    )


def _share_inbox(to: str, *, folder: Path, machine: str, **given) -> dict:
    """Send this machine's inbox to ``to`` (``[relations] share``), keeping a copy in
    ``folder``. A failure is a result, never an exception: the page beside it stays
    delivered, and the other machine's page says this one has gone quiet."""
    from crowsnest import inboxes as _inboxes
    from crowsnest import publish as _publish

    try:
        dest = _inbox_destination(to, machine=machine)
        made = inbox_snapshot(**given)
        kept = _inboxes.write(made, folder / "inbox.json")
        sent = _publish.dflt_publisher(dest)(kept, dest)
    except Exception as exc:  # noqa: BLE001 -- see above
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"to": sent, "bytes": kept.stat().st_size, "asks": len(made["asks"])}


def _inbox_destination(to: str, *, machine: str) -> str:
    """The file this machine's inbox goes to: ``to`` itself when it names a ``.json``
    file, else ``<machine>.json`` in the folder it names.

    >>> _inbox_destination("me@box:/srv/inboxes/", machine="laptop")
    'me@box:/srv/inboxes/laptop.json'
    >>> _inbox_destination("~/inboxes/{machine}.json", machine="laptop")
    '~/inboxes/laptop.json'
    """
    dest = to.strip().replace("{machine}", machine)
    if dest.startswith("-"):
        raise ValueError(f"[relations] share {to!r} is not a folder or a file")
    return (
        dest if dest.endswith(".json") else dest.rstrip("/" + os.sep) + f"/{machine}.json"
    )


def relations_page(
    *,
    rows: Sequence[Mapping] | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    entry: str | None = None,
    nav=None,
    title: str | None = None,
    as_of: str | None = None,
    questions: Sequence[Mapping] | None = None,
    console=None,
    store: MutableMapping[str, Any] | None = None,
    action_store: Mapping[str, dict] | None = None,
    row_context: RowContext | None = None,
    inboxes: Sequence[Mapping] | None = None,
    logs: str | None = None,
    **read,
) -> dict:
    """The relations document as one self-contained page: ``{"html", "made_at", "counts"}``.

    :func:`relations`, drawn by :func:`crowsnest.relations_page.render_relations_page`:
    an inbox of what waits on the owner, a map of the nodes and links, and a board of
    places, opening on ``entry``. ``entry``, ``nav`` (links to the owner's other pages)
    and ``title`` default to the config file's ``[relations]`` table. ``read`` goes to
    :func:`relations` (``since``, ``sources``, ``rules``, ``interest``).

    ``questions`` are the owner's questions with what their record says of each, as
    :func:`report` returns them under ``"questions"``; the inbox lists the unread ones as
    answers. Without them the inbox shows what the sessions ask and nothing else: reading
    every transcript for the questions is the report's work, not this page's.

    ``console`` is the page's console store (its base address, or a
    :class:`crowsnest.report.ConsoleStore`): with it the page has its Approvals place,
    which reads the store while the page is open. :func:`publish` passes the one the
    report beside it uses.

    Every inbox row can be labelled (archived, saved, given a label of the owner's own:
    :mod:`crowsnest.labels`). The labels are read from the owner's record and drawn into
    the page; with ``console`` a label set on the page is written back to that record.
    ``store`` is that record (the attention store), the machine's own by default.
    ``row_context`` says which item and revision each row is there
    (:class:`crowsnest.rows.RowContext`; the config file's by default): give the one the
    report beside this page was made with, or the two name the same ask differently.

    An ask's row leads with the generated "what you must do" line when the report has made
    one for what the session asks now (``action_store``, the machine's own by default);
    this page never makes one. The details show the session's own words, whole.

    ``inboxes`` are the other machines' inboxes (:func:`crowsnest.inboxes.read`), whose
    asks and answers the page lists with its own, each row naming its machine. By default
    they are read from the folder ``[relations] inboxes`` names, and there are none when
    it names none.

    ``logs`` is where the page loads each session's log from, ``[relations] logs_href``
    by default; ``""`` for a page whose site does not serve them.
    """
    from crowsnest import inboxes as _inboxes
    from crowsnest import labels as _labels
    from crowsnest.config import relations_settings
    from crowsnest.relations import _session_id_of
    from crowsnest.relations_page import inbox_answers, render_relations_page

    settings = relations_settings(path=config)
    if rows is None:
        rows = _triaged_rows(
            home=home, all_homes=all_homes, config=config, row_context=row_context
        )
    rows = list(rows)
    me = settings.machine or _machine_name()
    if inboxes is None:
        inboxes = _inboxes.read(settings.inboxes, me=me) if settings.inboxes else []
    machine_of: dict[str, str] = {}
    copied: list[Mapping] = []
    far = {h.name for h in homes(path=config) if h.remote}
    if inboxes:
        as_of = as_of or datetime.now(timezone.utc).isoformat(timespec="seconds")
        ours = _ask_marks(rows, row_context=row_context, config=config, store={})
        items = {mark["item"]: key for key, mark in ours.items()}
        for each in questions or ():
            if each.get("item"):
                items[str(each["item"])] = _session_id_of(each)
        said = _inboxes.spoken_for(
            rows, inboxes, far=far, as_of=as_of, questions=questions or (), items=items
        )
        rows, inboxes, copied = said.rows, said.found, said.copied
        machine_of = said.machine_of
        questions = said.questions if questions is not None else None
        theirs = _inboxes.elements(inboxes, me=me, machine_of=machine_of)
        read["extra_sources"] = (*read.get("extra_sources", ()), theirs)
    lines = _relations_action_lines(
        row_context=row_context, config=config, store=action_store
    )
    if lines is not None:
        read["extra_sources"] = (*read.get("extra_sources", ()), lines)
    doc = relations(
        rows=rows, home=home, all_homes=all_homes, config=config, as_of=as_of, **read
    )
    answers = None
    if questions is not None:
        held = _labels.of_items(
            (str(q.get("item") or "") for q in (*questions, *copied)), store=store
        )
        answers = inbox_answers(questions, labels=held)
        if inboxes:
            answers = _inboxes.merged_answers(
                answers,
                inboxes,
                me=me,
                machine_of=machine_of,
                copied=inbox_answers(copied, labels=held, shown=0)["rows"],
                store=store,
            )
    marks = _ask_marks(rows, row_context=row_context, config=config, store=store)
    if inboxes:
        marks = _inboxes.merged_marks(marks, inboxes, store=store)
    html = render_relations_page(
        doc,
        title=settings.title if title is None else title,
        entry=settings.entry if entry is None else entry,
        nav=settings.nav if nav is None else nav,
        every=_snapshot_period(),
        answers=answers,
        questions_href=settings.questions_page,
        console=console,
        asks=marks,
        reference=ITEM_COMMAND,
        pile=settings.pile,
        pile_app=settings.pile_app,
        logs=settings.logs_href if logs is None else logs,
        machine=me,
        machines=_inboxes.notices(inboxes),
        copied_asks=[] if inboxes else _copied_asks(rows, far),
    )
    return {
        "html": html,
        "made_at": doc["graph"]["as_of"],
        "counts": doc["graph"]["counts"],
    }


def _copied_asks(rows: Iterable[Mapping], far: Collection[str]) -> list[str]:
    """The node ids of the waiting sessions whose home is a synced copy (``far``)."""
    from crowsnest.relations import _session_id_of

    return [
        _session_id_of(row)
        for row in rows
        if row.get("home") in far
        and (
            row.get("status") == "waiting"
            or (row.get("verdict") or {}).get("group") == "needs_you"
        )
    ]


def backfill_lineage(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    lineage_path: str | Path | None = None,
    events_path: str | Path | None = None,
    ledger_dir: str | Path | None = None,
    write: bool = True,
) -> dict:
    """Recover parentage from transcripts, once, and write it into the lineage log.

    Every ``crowsnest spawn <name>`` a session ever *ran* is still in that session's
    transcript, which is enough to give a machine that has been running for weeks a graph
    on the first report instead of an empty one. It is inference -- the command may have
    failed -- so every edge is written marked ``inferred`` and is drawn as a guess, never
    as a record.

    Three guards keep it honest. The command must be the head of a shell segment, so a
    ``grep`` for the phrase or a commit message about it is not a spawn. A name is only
    taken when something else on the machine also knows it -- a live session, a ledger, or
    a name either log has used. And a child that already has a *recorded* edge is left
    alone: the backfill may fill gaps, never overwrite what was witnessed.

    ``write=False`` writes nothing, and the ``graph`` it returns then includes the edges it
    would have added -- a dry run whose picture did not show them would be answering a
    different question from the one that was asked. Returns
    ``{"found", "added", "skipped", "edges", "graph"}``.
    """
    from crowsnest.lineage import (
        append_edge as _append_edge,
    )
    from crowsnest.lineage import (
        from_records as _from_records,
    )
    from crowsnest.lineage import (
        from_transcripts as _from_transcripts,
    )
    from crowsnest.lineage import (
        names_by_session_id as _names_by_id,
    )

    live = {s.label for s in sessions(home=home, all_homes=all_homes, config=config)}
    by_id = _names_by_id(events_path=events_path, lineage_path=lineage_path)
    known = live | set(by_id.values()) | _ledger_names(ledger_dir)
    recorded = {e.child for e in _from_records(lineage_path=lineage_path)}
    found = _from_transcripts(home=home, known=known)
    added, pending, skipped = [], [], []
    for edge in found:
        parent = by_id.get(edge.parent_session_id, "")
        if not parent or parent == edge.child or edge.child in recorded:
            skipped.append(edge.as_dict())
            continue
        recorded.add(edge.child)
        named = replace(edge, parent=parent)
        if write:
            _append_edge(named, lineage_path=lineage_path)
        else:
            pending.append(named)
        added.append(named.as_dict())
    return {
        "found": len(found),
        "added": len(added),
        "skipped": len(skipped),
        "edges": added,
        "graph": lineage(
            home=home,
            all_homes=all_homes,
            config=config,
            lineage_path=lineage_path,
            extra_edges=tuple(pending),
        ),
    }


def _ledger_names(ledger_dir: str | Path | None = None) -> set[str]:
    """Every name that has a ledger -- the machine's memory of sessions that have exited."""
    from crowsnest.ledger import list_ledgers

    try:
        return {str(row["name"]) for row in list_ledgers(ledger_dir=ledger_dir)}
    except OSError:
        return set()


def _attend(
    session: str,
    step,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Apply ``step(record, rev, seen_as)`` to ``session``'s attention record and store it.

    The row is the one :func:`report` shows for ``session``, built and hashed by
    ``row_context`` (:class:`crowsnest.rows.RowContext`; by default the config file's), so
    the record is pinned to the revision the page computes. ``seen_as`` is
    :func:`crowsnest.attention.seen_as_of` that row, for the steps that pin a revision to
    keep beside it (#73).
    """
    from crowsnest import attention as _attention

    ctx = dflt_row_context(config=config) if row_context is None else row_context
    row = ctx.row(session, home=home, all_homes=all_homes, config=config)
    item = ctx.item(row)
    rev = ctx.rev(row)
    # `watch.attention_wakes` rebuilds this row from the store alone, to say a `later`
    # item woke -- and an item id cannot be inverted back to a session id, so it is kept
    # here, in the one place every attention verb already writes.
    session_id = str(row.get("session_id") or "")
    ext = {"session_id": session_id} if session_id else None
    was = _attention.seen_as_of(row)
    return _attention.update(
        item, lambda record: step(record, rev, was), store=store, ext=ext
    )


# The attention verbs. Each takes a session reference the way `resolve` does, reads the
# row the report would show for it, and returns the stored document. `row_context` builds
# and hashes that row (`crowsnest.rows.RowContext`), so it must be the report's; by default
# both read it from the config file. `store` is where the record lives (default: one JSON
# file per item under the data directory).


def seen(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Mark ``session``'s item seen at its current revision: it dims until it changes."""
    from crowsnest.attention import seen as _seen

    return _attend(
        session,
        lambda record, rev, was: _seen(record, rev, seen_as=was),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def unseen(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Mark ``session``'s item unread: it shows as new again."""
    from crowsnest.attention import unseen as _unseen

    return _attend(
        session,
        lambda record, rev, was: _unseen(record),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def later(
    session: str,
    preset: str = "",
    *,
    until: str | datetime | None = None,
    plan: str = "",
    on_change: bool = True,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Put ``session``'s item off until a preset time, or until it changes, whichever first.

    ``preset`` is one of :data:`crowsnest.attention.PRESETS` -- ``1h``, ``evening``,
    ``tomorrow``, ``change`` -- with the hours from the config file's ``[attention]``
    table. ``plan`` is the optional one-line next step; ``on_change=False`` keeps it asleep
    through changes, which ``change`` (no time at all) refuses.

    ``until`` is an absolute wake time instead of a preset (an ISO 8601 time, or a
    ``datetime``; a naive one is local): for a caller that carries a tap made earlier, who
    computes the time itself (#183). It is stored as given; one already past is due at
    once. Give a preset or ``until``, not both.
    """
    from crowsnest.attention import later as _later
    from crowsnest.attention import later_until
    from crowsnest.config import attention_settings

    if until is not None and preset:
        raise ValueError("give a preset or until, not both")
    if until is None and not preset:
        raise ValueError("give a preset (1h, evening, tomorrow, change) or until")
    if until is not None:
        if isinstance(until, str):
            try:
                until = datetime.fromisoformat(until.strip().replace("Z", "+00:00"))
            except ValueError:
                raise ValueError(f"until is not an ISO 8601 time: {until!r}") from None
        until = until if until.tzinfo else until.astimezone()
    else:
        until = later_until(preset, config=attention_settings(path=config))
    return _attend(
        session,
        lambda record, rev, was: _later(
            record, rev, until=until, on_change=on_change, plan=plan, seen_as=was
        ),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def done(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Mark ``session``'s item handled: hidden until what it asks for changes."""
    from crowsnest.attention import done as _done

    return _attend(
        session,
        lambda record, rev, was: _done(record, rev, seen_as=was),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def note(
    session: str,
    text: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Set the note on ``session``'s item; empty text removes it. Nothing reads a note as an
    instruction."""
    from crowsnest.attention import note as _note

    return _attend(
        session,
        lambda record, rev, was: _note(record, text),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def undo(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    row_context: RowContext | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Restore ``session``'s attention record to before its last change. One level deep;
    raises ``ValueError`` when there is nothing to undo."""
    from crowsnest.attention import undo as _undo

    return _attend(
        session,
        lambda record, rev, was: _undo(record),
        home=home,
        all_homes=all_homes,
        config=config,
        row_context=row_context,
        store=store,
    )


def attention_export(
    *, since: str | None = None, store: MutableMapping[str, Any] | None = None
) -> list[dict]:
    """Every attention record as its document, oldest change first; ``since`` (an ISO time
    or date) keeps only those changed after it. The shape :func:`attention_import` reads.
    """
    from crowsnest.attention import export_docs

    return export_docs(since=since, store=store)


def attention_import(
    docs: list[dict], *, store: MutableMapping[str, Any] | None = None
) -> dict:
    """Take attention documents into the store, last write winning by ``updated_at``.

    All are checked before any is written. Returns ``{"written", "kept", "total"}``.
    """
    from crowsnest.attention import import_docs

    return import_docs(docs, store=store)


def live(
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    activity: bool = True,
    as_of: str | None = None,
) -> dict:
    """What every live session is doing now, as the page's ``live/roster`` document.

    :func:`crowsnest.live.live_roster`: per session its ``address``, ``status``, ``since``,
    ``waiting_for`` and at most one call ``in_flight``, plus ``as_of``, every string
    already through the page's sanitiser. The courier writes it once per tick, and the page
    paints a status chip per row from it (crowsnest#58).

    Cheaper than :func:`roster`, because it runs every tick: no links, no ledgers, no
    ``git``, and a transcript tail is read only for a session that can have a call in
    flight (waiting, busy, or in a shell). ``activity=False`` reads no tail at all, and
    every ``in_flight`` is empty. ``as_of`` defaults to now, taken before the registry is
    read, so the document never claims to be fresher than what it holds.
    """
    from crowsnest.live import live_roster, reads_in_flight

    as_of = as_of or datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows = []
    for s in sessions(home=home, all_homes=all_homes, config=config):
        row = s.as_dict()
        if activity and reads_in_flight(s.status):
            act = read_activity(s.transcript, session_id=s.session_id, recent=1)
            row["activity"] = {"in_flight": list(act.in_flight)}
        rows.append(row)
    return live_roster(rows, as_of=as_of)


def recap(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    digests_store: MutableMapping[str, Any] | None = None,
    text_limit: int | None = None,
) -> dict:
    """Five lines about one live session, read from disk: the answer to a ``recap`` intent.

    :func:`crowsnest.live.recap_lines` over its registry record, the tail of its transcript
    and openloops' digest (``digests_store`` is :func:`brief`'s seam). It sends the session
    nothing and costs it no turn, which is the difference from an ``ask``. Every line is
    already through the page's sanitiser, because the watcher writes them into the page's
    ``db``. Raises ``KeyError`` when no live session matches, as :func:`resolve` does.

    ``text_limit`` is how long one line may be: the page's
    :data:`crowsnest.live.RECAP_TEXT_LIMIT` by default (the ``db`` anyone with the page
    can read); a reader the owner alone sees, such as the claude.ai connector, may ask for
    more, and a clipped line still ends on a whole sentence.

    Returns ``{"session", "lines", "made_at"}``, ``session`` being its sanitised address.
    """
    from crowsnest.lineage import address
    from crowsnest.live import RECAP_TEXT_LIMIT, publishable, recap_lines

    if text_limit is not None and text_limit < 1:
        raise ValueError(
            f"text_limit is a positive number of characters, not {text_limit}"
        )

    made_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    s = resolve(session, home=home, all_homes=all_homes, config=config)
    act = read_activity(s.transcript, session_id=s.session_id, recent=1)
    try:
        digest = _openloops_digest(s.session_id, digests_store=digests_store)
    except KeyError:
        digest = None
    record = s.as_dict()
    return {
        "session": publishable(address(record)),
        "lines": recap_lines(
            record, act.as_dict(), digest, text_limit=text_limit or RECAP_TEXT_LIMIT
        ),
        "made_at": made_at,
    }


#: How much :func:`turns` gives of one text of a turn, and of all of them: with many, less
#: of each, from its start, but none is left out: the answer a caller looks for may be any.
#: ``reply`` is always whole.
TURN_TEXT_CHARS = 2000
TURN_TEXTS_CHARS = 20_000
TURN_TEXT_LEAST = 200


def _bounded_texts(texts: Sequence[str]) -> list[str]:
    """``texts`` as :func:`turns` gives them, a cut one ending in ``…``.

    >>> [len(t) for t in _bounded_texts(["short", "x" * 3000])]
    [5, 2000]
    >>> {len(t) for t in _bounded_texts(["x" * 3000] * 40)}
    {500}
    """
    each = TURN_TEXTS_CHARS // max(len(texts), 1)
    each = min(TURN_TEXT_CHARS, max(TURN_TEXT_LEAST, each))
    return [t if len(t) <= each else t[: each - 1] + "…" for t in texts]


def turns(
    session: str,
    *,
    last: int = 5,
    before: int | None = None,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
) -> dict:
    """The last ``last`` turns of a session, oldest first; ``before=N`` pages back from turn N.

    Each turn's ``reply`` is its last text, whole; ``texts`` is every text of the turn, in
    order, a long one cut to its start (:data:`TURN_TEXT_CHARS`, less when there are many).
    """
    s = resolve(session, home=home, all_homes=all_homes, config=config)
    found = read_turns(s.transcript, last=last, before=before)
    return {
        "session": s.as_dict(),
        "turns": [{**t.as_dict(), "texts": _bounded_texts(t.texts)} for t in found],
    }


def brief(
    session: str,
    *,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    digests_store: MutableMapping[str, Any] | None = None,
) -> dict:
    """openloops' digest for one live session: what it has been doing, dated, in its words.

    A digest is written by openloops when a session's turn ends, so this answers "what has
    this session been up to" without reading a transcript at all, and without spending a
    turn of that session's context. It is a lookup, not a second reader: the digest's
    content is openloops' business, and ``digests_store`` is the seam it reads from.

    ``digest`` is ``None`` when openloops has not digested this session yet -- a normal
    state for a session started minutes ago -- and ``why`` says so.
    """
    s = resolve(session, home=home, all_homes=all_homes, config=config)
    try:
        digest = _openloops_digest(s.session_id, digests_store=digests_store)
    except KeyError as exc:
        why = exc.args[0] if exc.args else str(exc)
        return {"session": s.as_dict(), "digest": None, "why": why}
    return {"session": s.as_dict(), "digest": digest, "why": ""}


# --------------------------------------------------------------------------------------
# The guard: memory, the reaper and the lookout's restart (#171)

#: What a resumed session is told first: it was restarted, so whatever it was watching
#: (a Monitor on `crowsnest watch`, a subscription) died with the process.
DFLT_RESUME_PROMPT = (
    "You were restarted (your process had exited, probably killed). Anything you were "
    "watching died with it: re-arm your watchers, then carry on."
)


DFLT_REWATCH_TEXT = (
    "Your `crowsnest watch` is not running, so intents and page buttons reach you only "
    "when you look. Start `crowsnest watch --once --kinds loud` in the background (no "
    "`--kinds` where the config's `[watch]` sets its own), then carry on. If you were told "
    "not to (or cannot), do not answer at length: run `crowsnest rewatch-decline {name} "
    '--reason "<why>"` and the watchdog stops asking until your watch state changes.'
)
#: Nudges per incident: a watch that stays off is said once, and again only when its state
#: changed in between. With more, the gap doubles from ``min_minutes`` up to
#: ``MAX_NUDGE_GAP_MIN`` (#629).
DFLT_MAX_NUDGES = 1
MAX_NUDGE_GAP_MIN = 12 * 60.0
#: How long after the first nudge the owner is told, at the earliest: a lookout can be in the
#: middle of a long turn.
DFLT_OWNER_MINUTES = 7.5 * 60
_WATCH_COMMAND = re.compile(r"(?:^|[\s/])(?:crowsnest|cw)(?:\s+\S+)*?\s+watch(?:\s|$)")


def watcher_pids(
    session_pid: int, *, table: Sequence[tuple[int, int, str]] | None = None
) -> list[int]:
    """Pids of ``crowsnest watch`` processes below ``session_pid`` in the process tree.

    A lookout runs its watch in the background, so the watcher is a descendant of the
    session's pid. ``table`` is the seam: ``(pid, ppid, command)`` rows, by default
    :func:`crowsnest.lineage._process_table`; empty when the table cannot be read.
    """
    from crowsnest.lineage import _process_table

    rows = _process_table() if table is None else table
    parent_of = {pid: ppid for pid, ppid, _ in rows}
    found = []
    for pid, _, command in rows:
        if not _WATCH_COMMAND.search(command):
            continue
        seen, cur = set(), pid
        while cur in parent_of and cur not in seen:
            seen.add(cur)
            cur = parent_of[cur]
            if cur == session_pid:
                found.append(pid)
                break
    return found


def _watch_last_ran(session: LiveSession) -> float:
    from crowsnest.watch import last_ran

    return last_ran(session)


def _rewatch_entry(raw: Any) -> dict:
    """One name's nudge record; the old format was just the last wake time (#177)."""
    if isinstance(raw, dict):
        return dict(raw)
    try:
        return {"last": float(raw), "count": 0}  # perhaps of an incident long over
    except (TypeError, ValueError):
        return {}


def _rewatch_state(path: Path) -> dict:
    import json

    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _rewatch_save(path: Path, state: dict) -> None:
    import json
    import os

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}")
        tmp.write_text(json.dumps(state))
        os.replace(tmp, path)  # atomic: a reader never sees half a file
    except OSError:
        pass


def _rewatch_update(path: Path, name: str, change: Callable[[dict], dict]) -> None:
    """Read the file afresh, change one name's entry, write it back (no stale copy)."""
    state = _rewatch_state(path)
    state[name] = change(_rewatch_entry(state.get(name)))
    _rewatch_save(path, state)


def _num(value: Any, kind: Callable[[Any], Any]) -> Any:
    try:
        return kind(value)
    except (TypeError, ValueError):
        return kind(0)


def rewatch(
    name: str,
    *,
    text: str = DFLT_REWATCH_TEXT,
    min_minutes: float = 30.0,
    max_nudges: int = DFLT_MAX_NUDGES,
    max_minutes: float = MAX_NUDGE_GAP_MIN,
    owner_minutes: float = DFLT_OWNER_MINUTES,
    home: str | Path | None = None,
    config: str | Path | None = None,
    table: Sequence[tuple[int, int, str]] | None = None,
    deliver: Callable[..., Any] | None = None,
    notify: Callable[[str, str], bool] | None = None,
    now: float | None = None,
    state_path: str | Path | None = None,
    events_path: str | Path | None = None,
    last_ran: Callable[[LiveSession], float] | None = None,
) -> dict:
    """For a watchdog: wake the lookout ``name`` when nothing runs its ``crowsnest watch``.

    ``{"action": ...}`` is ``"absent"`` (no live session of that name: :func:`revive`'s
    business), ``"watching"`` (and any nudge record is cleared once the watch lasts, see
    below), ``"unknown"`` (the
    process table could not be read: never a reason to wake anyone), ``"busy"`` (it is
    working or waiting on its human; the next tick asks again), ``"waited"`` (inside the
    backoff gap, or before the owner is told), ``"declined"`` (the lookout ran
    :func:`rewatch_decline`), ``"gave_up"`` (no watch was seen after ``max_nudges``; the owner
    is told once through ``notify``, default ``[guard] notify``, ``owner_minutes`` after the
    first nudge at the earliest, and nobody is woken again) or ``"woken"`` (``text`` was sent
    through :func:`tell`; a refusal comes back as ``"refused"`` with the ``reason``).

    An incident, a watch that is off and stays off, gets one nudge (``max_nudges``). The gap
    after the k-th is ``min_minutes * 2**(k-1)``, capped at ``max_minutes``
    (#629: a lookout that cannot restart its watch was nudged every 30 minutes for days).
    The incident is over when the session's pid changes (a restart), or when the watch lasts:
    ticks at least ``min_minutes`` apart saw a watcher, with no nudge in between (#833). A
    shorter sighting ends a decline or a give-up: the owner's time then runs from it, and
    the count and the gap go on. Nor is the owner told while a watch was seen less than
    ``min_minutes`` ago, or was seen and the lookout is busy: a ``watch --once`` that
    printed ends, and is started again when its lookout has read it.

    A watch that ran since the last nudge or decline, but did not last, ends the decline and
    allows one more nudge until the owner's time has come, and the owner is told all the
    same; the gap goes on growing: a watch that dies after each nudge gives a few messages
    and one push. That it ran is known from a tick that saw it, or, as a ``watch --once``
    can start and end between two ticks, from ``last_ran`` (by default
    :func:`crowsnest.watch.last_ran`). ``state_path`` holds
    the record per name, in
    ``data_dir()/rewatch.json`` by default (#177); ``{name}`` in ``text`` is the name.
    """
    import time

    from crowsnest import switchboard
    from crowsnest.paths import data_dir

    try:
        target = resolve(name, home=home, config=config, exact=True)
    except KeyError:
        return {"action": "absent", "name": name}
    rows = _process_table_rows(table)
    if not rows:
        return {"action": "unknown", "name": name, "pid": target.pid}
    path = Path(state_path) if state_path else data_dir() / "rewatch.json"
    state = _rewatch_state(path)
    pids = watcher_pids(target.pid, table=rows)
    when = time.time() if now is None else now
    entry = stored = _rewatch_entry(state.get(name))
    if entry.get("pid") not in (None, target.pid):  # restarted: a fresh start
        entry = {}
    last = _num(entry.get("last"), float)
    said = max(last, _num(entry.get("declined_at"), float))
    if pids:
        # when a tick first saw one since the last nudge or decline, which drop it; a time
        # to come is a clock that was set back
        seen = min(_num(entry.get("seen", when), float), when)
        if when - seen >= min_minutes * 60 or not entry:  # forget every nudge and decline
            if name in state:
                del state[name]
                _rewatch_save(path, state)
        elif entry.get("seen") != seen:
            again = entry.get("escalated") or entry.get("declined") is not None
            over = ("declined", "declined_at", "escalated") if again else ()
            _rewatch_update(
                path,
                name,
                lambda e: {
                    **{key: value for key, value in e.items() if key not in over},
                    **({"first": when} if again else {}),
                    "seen": seen,
                },
            )
        return {"action": "watching", "name": name, "pid": target.pid, "watchers": pids}
    ran = "seen" in entry or (
        bool(said) and said < (last_ran or _watch_last_ran)(target) <= when
    )
    if entry.get("declined") is not None and not ran:
        return {
            "action": "declined",
            "name": name,
            "pid": target.pid,
            "reason": entry["declined"],
        }
    count = _num(entry.get("count"), int)
    first = _num(entry.get("first"), float) or last
    gap = min(min_minutes * 2 ** max(count - 1, 0), max_minutes) * 60
    waiting = entry.get("last") is not None and when - last < gap
    taken = target.status not in switchboard.TAKES  # not idle, nor in a background task
    # it may only have ended to be read, and be started again: nothing to tell the owner yet
    between = "seen" in entry and (
        taken or 0 <= when - _num(entry["seen"], float) < min_minutes * 60
    )
    if count >= max(max_nudges, 1):
        # the last nudge gets its full gap to be answered first
        due = not (waiting or between) and when - first >= owner_minutes * 60
        if due or entry.get("escalated"):
            if not entry.get("escalated"):
                push = notify or _rewatch_notifier(config)
                body = (
                    f"No `crowsnest watch` of {name}'s was seen to stay up after {count} "
                    f"nudge{'s' * (count != 1)}; the watchdog has stopped nudging. Intents "
                    "reach it only when someone looks. Restart its watch, or run "
                    "`crowsnest rewatch-decline`."
                )
                if push("crowsnest: lookout not watching", body):
                    _rewatch_update(path, name, lambda e: {**e, "escalated": True})
            return {
                "action": "gave_up",
                "name": name,
                "pid": target.pid,
                "nudges": count,
            }
        if not ran:
            return {"action": "waited", "name": name, "pid": target.pid}
    if taken:
        return {"action": "busy", "name": name, "pid": target.pid}
    if waiting:
        return {"action": "waited", "name": name, "pid": target.pid}
    try:
        tell(
            name,
            text.replace("{name}", name),
            sender="watchdog",
            home=home,
            config=config,
            deliver=deliver,
            events_path=events_path,
        )
    except (switchboard.Refused, OSError) as e:
        return {"action": "refused", "name": name, "pid": target.pid, "reason": str(e)}
    # re-read: the lookout may have declined while the message was being delivered
    _rewatch_update(
        path,
        name,
        lambda e: (
            e
            if e.get("declined") is not None and e != stored  # not the one just ended
            else {
                "first": first if count else when,
                "last": when,
                "count": count + 1,
                "pid": target.pid,
            }
        ),
    )
    return {"action": "woken", "name": name, "pid": target.pid, "nudges": count + 1}


def _rewatch_notifier(config) -> Callable[[str, str], bool]:
    from crowsnest import guard
    from crowsnest.config import guard_settings

    def push(title: str, body: str) -> bool:
        try:
            url = guard_settings(path=config).notify
        except ValueError:
            return False
        return guard.notify(url, title, body, priority="high")

    return push


def rewatch_decline(
    name: str,
    reason: str,
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    state_path: str | Path | None = None,
    now: float | None = None,
) -> dict:
    """The lookout's answer to a nudge: "I will not restart my watch, because ``reason``".

    Silences :func:`rewatch` for ``name`` until its watch state changes (a watcher runs
    again, or the session restarts) (#629). ``reason`` is required, so a decline is never
    a reflex, and is returned by every later ``rewatch`` as ``"declined"``.
    """
    import time

    from crowsnest.paths import data_dir

    if not reason.strip():
        raise ValueError("a decline needs a reason")
    target = resolve(name, home=home, config=config, exact=True)
    path = Path(state_path) if state_path else data_dir() / "rewatch.json"
    why = reason.strip()
    _rewatch_update(
        path,
        name,
        lambda e: {
            **{key: value for key, value in e.items() if key != "seen"},
            "declined": why,
            "declined_at": time.time() if now is None else now,
            "pid": target.pid,
        },
    )
    return {"action": "declined", "name": name, "pid": target.pid, "reason": why}


def _process_table_rows(table):
    from crowsnest.lineage import _process_table

    return list(_process_table() if table is None else table)


def guard_tick(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    nice: int = 0,
    lock: str | Path | None = None,
) -> dict:
    """The OOM pass, then the reaper in the mode ``[guard] reap`` names (report by default).
    ``nice`` lowers the resource check's close pass that many steps (for good: only a
    one-shot process should ask).

    One tick at a time (#638): while another holds ``lock`` (default
    ``data_dir()/guard/tick.lock``), this one does nothing and answers ``{"skipped":
    why, "at": ...}``, so a slow tick under load is never joined by the next one."""
    import time as _time

    from crowsnest import guard
    from crowsnest.locks import held
    from crowsnest.paths import data_dir

    where = data_dir() / "guard" / "tick.lock" if lock is None else Path(lock)
    with held(where) as mine:
        if not mine:
            return {
                "skipped": "another guard tick is still running",
                "at": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
            }
        return guard.tick(home=home, config=config, nice=nice)


#: The guard page's file name in a destination that is a folder.
GUARD_PAGE_NAME = "guard.html"


def guard_history(
    *,
    since: float | str | None = "1d",
    host: str | None = None,
    root: str | Path | None = None,
    now: float | None = None,
) -> dict:
    """The guard's metrics history (:mod:`crowsnest.history`): one line per resource
    tick, kept by ``guard tick`` with ``[guard] resources = true`` (and ``history`` left
    on), for capacity planning.

    ``since`` is epoch seconds, or how far back as text (``"90m"``, ``"24h"``, ``"7d"``),
    or ``None`` for all of it; ``host`` keeps one machine's lines (a synced copy of
    another machine's history sits beside this one's). Returns ``{rows, hosts, root,
    since}``, ``rows`` oldest first within each host.
    """
    from crowsnest import history
    from crowsnest.config import duration

    now = time.time() if now is None else now
    start = (
        None
        if since is None or since == ""
        else float(since)
        if isinstance(since, (int, float)) and not isinstance(since, bool)
        else now - duration(since, key="since").total_seconds()
    )
    base = history.history_root(root)
    got = list(history.rows(base, since=start, host=host))
    return {
        "rows": got,
        "hosts": sorted({str(r.get("host")) for r in got}),
        "root": str(base),
        "since": start,
    }


def triage_share(
    *,
    since: float | str | None = "7d",
    host: str | None = None,
    root: str | Path | None = None,
    now: float | None = None,
) -> dict:
    """The unclassified share over a window (#599): per day and host, how many of the
    live sessions had not said where they stand, from the ``triage`` counts the guard's
    history lines carry (``guard tick`` with ``[guard] resources = true``). Returns
    ``{days, root, since}``; see :func:`crowsnest.history.triage_share`."""
    from crowsnest import history

    got = guard_history(since=since, host=host, root=root, now=now)
    return {
        "days": history.triage_share(got["rows"]),
        "root": got["root"],
        "since": got["since"],
    }


def guard_report(
    *,
    to: str = "",
    fresh: bool = True,
    home: str | Path | None = None,
    config: str | Path | None = None,
    publisher: Callable[..., Any] | None = None,
    read: Callable[..., dict] | None = None,
) -> dict:
    """The resource guard's page (#381): the figures, the sessions and processes by memory
    and CPU, what the guard closed and what it proposes.

    It renders the resource check's last state (``data_dir()/guard/resources.json``, kept
    by ``guard tick`` with ``[guard] resources = true``) with, when ``fresh``, a new
    reading of the figures (about a second: one ``ps``, the disk, the bin), never a close
    pass or a push. The page is written to ``data_dir()/guard/report.html``; ``to`` (a
    path or ``host:path``) also sends it there, through ``publisher`` (default
    :func:`crowsnest.publish.dflt_publisher`). The page names sessions: send it only
    where you alone can read it. Returns ``{path, to, crossed, proposal}``.
    """
    import functools as _functools
    import json as _json
    import time as _time

    from crowsnest import guard as _guard
    from crowsnest import publish as _publish
    from crowsnest import resources as _resources
    from crowsnest.config import guard_settings
    from crowsnest.paths import data_dir

    settings = guard_settings(path=config)
    folder = data_dir() / "guard"
    try:
        state = _json.loads((folder / _guard.RESOURCES_STATE).read_text())
    except (OSError, ValueError):
        state = {}
    if fresh or not state.get("reading"):
        sessions = _guard._local_sessions(
            home=home, config=config, is_alive=_guard.claude_alive
        )
        read = read or _functools.partial(_resources.reading, config=config)
        got = read(sessions=sessions, settings=settings)
        state = {
            **state,
            "reading": got,
            "crossed": _resources.crossed(got, settings),
            "at": _time.time(),
        }
    page = folder / _guard.RESOURCES_PAGE
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(_resources.render(state, host=_guard.host_label()), encoding="utf-8")
    sent = ""
    if to:
        # A folder gets the guard's own file name, never the report's index.html.
        to = _beside_destination(to, [], GUARD_PAGE_NAME)
        sent = (publisher or _publish.dflt_publisher(to))(page, to)
    return {
        "path": str(page),
        "to": sent,
        "crossed": state.get("crossed") or {},
        "proposal": state.get("proposal") or {},
    }


def reap(
    *,
    apply: bool = False,
    home: str | Path | None = None,
    config: str | Path | None = None,
    why: str = "",
    peek: Callable[..., Any] | None = None,
    all_homes: bool = False,
) -> dict:
    """Which sessions the reaper would close, and why every other one is kept.

    Without ``home``, run by a session it covers that session's own home, and
    ``all_homes`` every local home; run from a shell or a timer, every local home
    (:func:`crowsnest.guard.sweep_home`, #181). The answer's ``scope`` says which.

    ``peek`` (#381): the pane reader for the unsent-prompt check, ``(session) -> pane text |
    None``, default this machine's tmux; another host's pane reader goes here.

    ``apply=True`` closes them (at most ``[guard] max_closes``), each re-verified first,
    with SIGTERM; the default only reports. ``why`` names what started the run and is
    logged with each close. See :mod:`crowsnest.guard` for the checks.
    """
    from crowsnest import guard

    home, scope = guard.sweep_home(home, all_homes=all_homes)
    acting = guard.managers_elsewhere(home, config=config)
    out = guard.reap(
        apply=apply,
        home=home,
        config=config,
        why=why,
        peek=peek,
        # memory is short now: close what is known to be finished, without a second try
        again_timeout=None if why == "memory" else guard.NAMED_TIMEOUT_S,
    )
    return {**out, "scope": scope, **({"managers": acting} if acting else {})}


def reaped(*, hours: float = 24.0) -> dict:
    """What the reaper and named closes closed in the last ``hours``, with resume lines:
    ``{since, closed, not_closed}``. See :func:`crowsnest.guard.reaped`."""
    from crowsnest import guard

    return guard.reaped(hours=hours)


def after_close(
    *,
    tell_them: bool = False,
    config: str | Path | None = None,
    sessions: Iterable[LiveSession] | None = None,
    fetch: Callable[..., Any] | None = None,
    ref_store: MutableMapping[str, dict] | None = None,
    **seams,
) -> dict:
    """What this machine's sessions wait on, and which of it has closed (#215):
    :func:`crowsnest.afterclose.tick`'s ``{"waiting", "due"}``, its ``briefs`` of sessions
    that ended when there are any, and the ``refresh`` before it.

    Only ``tell_them`` tells the idle sessions, and remembers what was seen open. The states
    come from the refstate store, after asking GitHub again about the repositories named
    (:func:`crowsnest.refstate.refresh`: each at most every half hour, a few per call;
    ``fetch`` lists one). ``sessions`` defaults to every live session of the local homes;
    ``seams`` go to the tick.
    """
    from crowsnest import afterclose, guard, refstate
    from crowsnest.paths import data_dir

    given = None if sessions is None else list(sessions)

    def listed() -> list[LiveSession]:
        if given is not None:
            return given
        return guard._local_sessions(
            home=None, config=config, is_alive=guard.claude_alive
        )

    named = {k: seams[k] for k in ("ledger_of", "repo_of") if k in seams}
    store = refstate.dflt_store() if ref_store is None else ref_store
    now = {"now": seams["now"]} if "now" in seams else {}
    waits = seams.get("store")
    waits = afterclose.dflt_store() if waits is None else waits
    living = listed()
    gone = afterclose.ended(waits, live=living, **now)
    named["repo_of"] = afterclose.repo_then(waits, named.get("repo_of", afterclose._repo))
    refreshed = refstate.refresh(
        afterclose.repos_named([*living, *gone], **named),
        store=store,
        fetch=fetch,
        wait_after_failure=True,
    )
    seams.setdefault("ref_state", lambda url: refstate.state_of(url, store=store))
    lock = data_dir() / "after-close" / ".lock"
    # two ticks at once would tell twice; one that only looks leaves no file behind
    with guard._held(lock) if tell_them else contextlib.nullcontext():
        # listed again: asking GitHub takes long enough for an idle session to start work
        found = afterclose.tick(listed(), tell_them=tell_them, **seams)
    return {**found, "refresh": refreshed}


def after_comment(
    *,
    tell_them: bool = False,
    config: str | Path | None = None,
    sessions: Callable[[], Iterable[LiveSession]] | None = None,
    **seams,
) -> dict:
    """Which of this machine's sessions wait for an answer on an issue somebody commented on
    since (#628): :func:`crowsnest.aftercomment.tick`'s ``{"waiting", "due", "failed"}``.

    Only ``tell_them`` tells the idle sessions, and remembers it. GitHub is asked twice per
    repository named, for comments and for reviews. ``sessions`` lists every live session of the local homes by default;
    ``seams`` go to the tick.
    """
    from crowsnest import aftercomment, guard
    from crowsnest.paths import data_dir

    def listed() -> list[LiveSession]:
        return guard._local_sessions(
            home=None, config=config, is_alive=guard.claude_alive
        )

    lock = data_dir() / "after-comment" / ".lock"
    # two ticks at once would tell twice; one that only looks leaves no file behind
    with guard._held(lock) if tell_them else contextlib.nullcontext():
        return aftercomment.tick(sessions or listed, tell_them=tell_them, **seams)


def recent(
    query: str = "",
    *,
    days: float | None = None,
    limit: int | None = None,
    config: str | Path | None = None,
    store: Mapping[str, dict] | None = None,
) -> dict:
    """The sessions closed within ``days`` (else ``[guard] recent_days``, else 30), newest
    first, or ranked by how many of ``query``'s words each holds (#514): ``{days, query,
    sessions}``. Each carries its resume line and claude.ai link. See
    :mod:`crowsnest.recent`.
    """
    from crowsnest import recent as _recent
    from crowsnest.config import guard_settings

    window = (
        days
        if days is not None
        else (guard_settings(path=config).recent_days or _recent.DFLT_DAYS)
    )
    return {
        "days": window,
        "query": query,
        "words": bool(_recent.words(query)),
        "sessions": _recent.find(query, days=window, limit=limit, store=store),
    }


def close(
    names: Iterable[str],
    *,
    apply: bool = True,
    archivable: bool = False,
    home: str | Path | None = None,
    config: str | Path | None = None,
    with_children: bool = False,
    peek: Callable[..., Any] | None = None,
    include_shell: bool = False,
    all_homes: bool = False,
    verified: str = "",
) -> dict:
    """Close the named sessions (whole name or id), each through the reaper's checks.

    ``verified`` (#644): the operator's reason that the one named session is finished;
    the unlanded check is skipped for it and the reason is logged with the close.

    The home it looks in is :func:`reap`'s (``scope`` in the answer, #181): a session
    closing by name sees its own home's sessions unless ``all_homes``.

    ``peek`` (#381): the pane reader, as for :func:`reap`; the default closer's re-read
    uses it too.

    ``with_children=True`` (#381) first closes their live children through the same checks
    (:func:`crowsnest.guard.close`); off by default.

    Naming a session stands in for the reaper's idle-age and ledger checks; a protected
    session, one at work, a parent of a live session or one with unlanded work is kept.
    ``apply=False`` only plans. ``archivable=True`` closes only sessions whose "can be
    archived" claim still holds now. ``include_shell=True`` (#532) also closes a named
    session running a command whose ledger says it is done. See :func:`crowsnest.guard.close`.
    """
    from crowsnest import guard

    home, scope = guard.sweep_home(home, all_homes=all_homes)
    acting = guard.managers_elsewhere(home, config=config)
    out = guard.close(
        list(names),
        apply=apply,
        archivable=archivable,
        home=home,
        config=config,
        with_children=with_children,
        peek=peek,
        include_shell=include_shell,
        verified=verified,
    )
    if out.get("unknown") and scope.startswith("your own home"):
        out["unknown"] = {
            name: f"{why} in your own home (--all-homes looks in every home)"
            for name, why in out["unknown"].items()
        }
    return {**out, "scope": scope, **({"managers": acting} if acting else {})}


def archivable(
    evidence: str = "",
    *,
    recorded: str | Iterable[str] = "",
    ledger_dir: str | Path | None = None,
    store: MutableMapping[str, Any] | None = None,
    session: Mapping | None = None,
    gh_claims_store: MutableMapping[str, Any] | None = None,
    gh: Callable[..., Any] | None = None,
) -> dict:
    """Say that the session running this can be archived (#303).

    Writes its ledger's ``state`` as ``done — <evidence>`` and records the claim by
    session id (:mod:`crowsnest.claims`). Say it when every PR it opened is merged or
    held with a ``Held:`` line, nothing of its own is uncommitted, and nothing is owed.
    The closing check verifies it: the roster marks the session archivable, and
    ``close --finished`` lists it, only when that check finds nothing to keep.

    The ledger is the one the Stop hook writes, named after the session's label
    (``ledger_dir`` is for tests). Raises ``ValueError`` outside a session, and when the
    evidence takes the claim back ("not merged yet"), which triage would read as
    unfinished.

    ``recorded`` names what is still open and is not this session's to finish: the issues
    that hold a question for the person, the PR held with its ``Held:`` line (#826). Each
    is a whole reference, checked for its form only, and written after the evidence as
    ``[recorded: owner/repo#N]``. The evidence itself is read as strictly as without it.

    The answer has ``asks`` when the ledger, read whole, still asks the person something:
    triage then says ``needs_you``, not done, and the closing check keeps the session.

    It also releases every claim on GitHub the session still holds (:func:`release`,
    ADR 0002), listed under ``released`` when there were any.
    """
    from crowsnest import claims
    from crowsnest.ledger import ledger_path, read_ledger, update_ledger
    from crowsnest.lineage import current_session
    from crowsnest.triage import _state_and_obstacle, ledger_asks

    me = dict(current_session() if session is None else session)
    if not me.get("session_id"):
        raise ValueError("run it from inside the session that can be archived")
    label = str(me.get("name") or me["session_id"][:8])
    state = claims.state_for(evidence, recorded)
    found, obstacle = _state_and_obstacle(state)
    if not found or obstacle:
        why = f" (it says {obstacle!r})" if obstacle else ""
        raise ValueError(
            f"{state!r} reads as unfinished{why}; say what remains in the ledger's "
            "state with `working — ...` instead. If it only waits in an issue or a held "
            "PR, say here what you finished and name that one with --recorded owner/repo#N"
        )
    from crowsnest.ledger import ledger_dir as dflt_ledger_dir

    folder = dflt_ledger_dir(ledger_dir)
    update_ledger(label, ledger_dir=folder, state=state, restamp=True)
    path = ledger_path(label, ledger_dir=folder).resolve()
    doc = claims.record({**me, "name": label}, ledger=path, state=state, store=store)
    if asks := ledger_asks(read_ledger(label, ledger_dir=folder)):
        doc = {**doc, "asks": asks}
    # A finished session lets go of the issues it claimed (ADR 0002). Best effort and
    # bounded: the ledger and the archivable record above are already written.
    from crowsnest import ghclaims

    try:
        who = _claimer(None if session is None else {**me, "name": label})
        released = ghclaims.release_all(
            {**who, "name": label},
            gh=gh or ghclaims.gh_api,
            store=gh_claims_store,
            resolver=_claim_resolver(None),
        )
    except Exception as exc:  # noqa: BLE001 -- reported, never raised
        released = [{"target": "", "error": f"{type(exc).__name__}: {exc}"}]
    return {**doc, "released": released} if released else doc


def finished(
    *,
    idle_hours: float | None = None,
    home: str | Path | None = None,
    config: str | Path | None = None,
    progress: Callable[..., Any] | None = None,
    peek: Callable[..., Any] | None = None,
    all_homes: bool = False,
) -> dict:
    """Which sessions look finished (ledger says done), which to review (it says nothing)
    and which ask the person something in their last message (kept), with the ``crowsnest
    close`` line for the finished. Closes nothing.

    The home it covers is :func:`reap`'s (``scope`` in the answer, #181).

    ``peek`` (#381): the pane reader, as for :func:`reap`.

    Each listed session's ``plan`` row has ``closeout``: what it may still have to do
    (:mod:`crowsnest.closeout`, ``[closeout]``), shown and never decided by.

    See :func:`crowsnest.guard.finished`.
    """
    from crowsnest import closeout, guard

    derived = guard.derived_store()  # a proposal: `close` checks afresh (#808)
    home, scope = guard.sweep_home(home, all_homes=all_homes)
    out = guard.finished(
        idle_hours=idle_hours,
        home=home,
        config=config,
        progress=progress,
        peek=peek,
        derived=derived,
        closeout=closeout.configured(config=config, derived=derived),
    )
    acting = guard.managers_elsewhere(home, config=config)
    # its close lines carry the same scope (#181)
    return {**out, "scope": scope, **({"managers": acting} if acting else {})}


def _url_of(
    pid: int, *, home: str | Path | None, wait: float = 20.0, step: float = 1.0
) -> str:
    """The Remote Control link of the session running as ``pid``; it can register a
    moment after the session does, so this waits up to ``wait`` seconds for it."""
    import time

    deadline = time.monotonic() + wait
    while True:
        for s in live_sessions(home=home):
            if s.pid == pid and s.session_url:
                return s.session_url
        if time.monotonic() >= deadline:
            return ""
        time.sleep(step)


def _no_gate(name, **_):
    """A restart replaces a session that died; it never adds one, so it is never refused."""


def _close_stuck(name: str) -> None:
    """End a tmux session left by a start that never registered, so the next can begin."""
    import shutil

    from crowsnest.spawn import tmux_exact

    if shutil.which("tmux"):
        subprocess.run(
            ["tmux", "kill-session", "-t", tmux_exact(name)],
            capture_output=True,
            check=False,
        )


#: How long ``revive`` and ``revive_killed`` watch a resumed process by default (#347):
#: ``0``, not at all. The one place a later default is set.
DFLT_CONFIRM_S = 0.0
#: The longest watch ``confirm`` may ask for: a watchdog must never block for long.
MAX_CONFIRM_S = 120.0
#: How often a resumed process is looked at while ``confirm`` lasts (#347).
CONFIRM_POLL_S = 0.5


def check_confirm(confirm) -> float:
    """``confirm`` as seconds, or ``ValueError`` unless it is a finite number from 0 to
    :data:`MAX_CONFIRM_S`.

    >>> check_confirm(5)
    5.0
    >>> check_confirm(float('nan'))
    Traceback (most recent call last):
    ...
    ValueError: confirm is seconds, 0 (off) to 120, not nan
    """
    import math

    ok = (
        isinstance(confirm, (int, float))
        and not isinstance(confirm, bool)
        and math.isfinite(confirm)
        and 0 <= confirm <= MAX_CONFIRM_S
    )
    if not ok:
        raise ValueError(
            f"confirm is seconds, 0 (off) to {MAX_CONFIRM_S:g}, not {confirm!r}"
        )
    return float(confirm)


def resumed_alive(pid: int) -> bool:
    """Whether a resumed ``pid`` still runs: a child of this process that exited is
    reaped and counts as gone (a zombie answers signal 0 as if alive), then
    :func:`crowsnest.guard.claude_alive`."""
    from crowsnest import guard

    if hasattr(os, "WNOHANG"):
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except OSError:  # not our child (tmux's, an iTerm tab's): ask the system
            pass
        else:
            if done == pid:
                return False
    return guard.claude_alive(pid)


def _held(
    pid: int,
    *,
    confirm: float,
    alive: Callable[[int], bool],
    poll: float = CONFIRM_POLL_S,
) -> bool:
    """Whether ``pid`` is still running after ``confirm`` seconds, looked at every
    ``poll`` (and at the start and the end). ``confirm`` 0 or less: not looked at.

    >>> _held(1, confirm=0, alive=lambda pid: False)
    True
    >>> _held(1, confirm=0.01, alive=lambda pid: False)
    False
    """
    import time

    if confirm <= 0:
        return True
    end = time.monotonic() + confirm
    while True:
        if not alive(pid):
            return False
        left = end - time.monotonic()
        if left <= 0:
            return True
        time.sleep(min(poll, left))


def _resume_confirmed(
    start: Callable[[], dict],
    *,
    confirm: float,
    alive: Callable[[int], bool],
    reset: Callable[[], None] = lambda: None,
    registered: Callable[[int], bool] = lambda pid: False,
) -> dict:
    """``start()`` (a resume), and with ``confirm`` above 0, its pid watched that long
    (#347): one that exits is started once more (after ``reset``, which clears what the
    dead one left), unless the registry still lists it live (``registered(pid)``: never
    a second process on one session); one that exits again, or whose second start
    is refused, is returned with pid 0, ``unheld`` and ``how`` saying so. A resume that
    held on its second try says which pid exited first (``retried``). A refusal by the
    spawn gate (``SpawnRefused``) still raises, as on the first start.
    """
    from crowsnest.guard import SpawnRefused

    started = start()
    first = started.get("pid") or 0
    if not first or _held(first, confirm=confirm, alive=alive):
        return started
    if registered(first):  # the registry still has it: the check misread, never two
        return started
    reset()
    try:
        again = start()
    except SpawnRefused:
        raise
    except ValueError as exc:
        return {
            **started,
            "pid": 0,
            "unheld": True,
            "how": f"the resumed process (pid {first}) exited within {confirm:g}s, "
            f"and a second try was refused: {exc}",
        }
    second = again.get("pid") or 0
    if second and _held(second, confirm=confirm, alive=alive):
        return {**again, "retried": first}
    then = f", then pid {second}" if second else ", and a second try did not start"
    return {
        **again,
        "pid": 0,
        "unheld": True,
        "how": f"the resumed process (pid {first}{then}) exited within {confirm:g}s",
    }


def _session_registered(session_id: str, home, pid: int) -> bool:
    """Whether the registry lists ``session_id``, or the process ``pid``, as a live
    session in ``home`` (a resume may register under an id of its own)."""
    import importlib

    spawn_module = importlib.import_module("crowsnest.spawn")  # the module, not spawn()
    return any(
        s.session_id == session_id or s.pid == pid
        for s in spawn_module.live_sessions(home=home)
    )


def _settings_of(started: dict) -> dict:
    """The model and effort a spawn passed, and where each came from (spawn's own words)."""
    keys = ("model", "effort", "model_source", "effort_source")
    return {k: started.get(k, "") for k in keys}


def revive(
    name: str,
    *,
    cwd: str,
    prompt: str | Callable[[], str] = "",
    model: str | None = None,
    effort: str = "",
    resume_within_hours: float = 168.0,
    resume_prompt: str = DFLT_RESUME_PROMPT,
    home: str | Path | None = None,
    config: str | Path | None = None,
    spawner: Callable[..., Any] | None = None,
    confirm: float = DFLT_CONFIRM_S,
    alive: Callable[[int], bool] | None = None,
    trust: bool = False,
) -> dict:
    """Make sure a session named ``name`` runs -- the one it was, when that is possible.

    For a watchdog. Already live: nothing is done. Otherwise the last session that went by
    the name (:func:`crowsnest.guard.last_session`), and that is not running under any
    other name, is resumed in its own folder when its transcript changed within
    ``resume_within_hours``. That keeps its Remote Control link -- a phone still open on
    it reconnects instead of facing a dead link -- and it is sent ``resume_prompt``. With
    nothing to resume, or a resume that never registers (its tmux session is then
    closed), a fresh session starts in ``cwd`` with ``prompt``; its new link is pushed to
    ``[guard] notify``. A restart is never refused by the memory gate: it replaces a
    session, it does not add one.

    A machine runs one session of a name. With ``home``, a session of that name in
    another of its accounts is not this one: nothing is started, and the answer is
    ``elsewhere`` with ``how`` naming the account (#788).

    ``confirm`` (seconds, :data:`DFLT_CONFIRM_S` = off, at most :data:`MAX_CONFIRM_S`)
    watches a resumed pid that long (``alive``, default :func:`resumed_alive`): one that
    exits is resumed once more, and one that exits again is ``failed`` with ``how``,
    nothing fresh started, so the link is kept for the next try (#347). ``retried``
    names the pid that exited first. ``trust`` accepts the folder's trust dialog for
    Claude Code, as ``spawn --trust`` does: a session that ran in a worktree under bypass
    permissions never recorded it, and its resume is refused without it (#347).

    Returns ``{"action": "alive"|"resumed"|"fresh"|"failed"|"elsewhere", "name", "pid",
    "session_id", "session_url", "same_link"}``, with ``retried`` for a resume that held
    on its second try and ``how`` for a failure or an ``elsewhere`` (whose ``pid`` is 0
    and ``session_id`` empty: they would be another account's).
    """
    import time

    from crowsnest import guard
    from crowsnest.config import guard_settings
    from crowsnest.spawn import spawn as _spawn_session

    confirm = check_confirm(confirm)

    # `--home iq` names a [[homes]] entry; read as a path it was `./iq`, a blank account.
    home = guard.scoped_home(home, config=config) if home else home
    live = guard._local_sessions(home=home, config=config, is_alive=guard.claude_alive)
    here, elsewhere = guard.running_as(name, home=home, config=config)
    if here:
        return {
            "action": "alive",
            "name": name,
            "pid": here.pid,
            "session_id": here.session_id,
            "session_url": here.session_url,
            "same_link": True,
        }
    if elsewhere:
        from crowsnest.keep import runs_elsewhere

        return {
            "action": "elsewhere",
            "name": name,
            "pid": 0,
            "session_id": "",
            "session_url": "",
            "same_link": False,
            "how": runs_elsewhere(name, elsewhere.home),
        }
    try:
        push = guard_settings(path=config).notify
    except ValueError:
        push = ""  # a broken [guard] table must not stop the lookout coming back
    common = {
        "model": model,
        "effort": effort,
        "home": home,
        "config": config,
        "spawner": spawner,
        "gate": _no_gate,
        "trust": trust,
    }
    last = guard.last_session(name, home=home)
    running = {s.session_id: s for s in live}
    if last and last["session_id"] in running:
        # Alive under another name, or none: starting another would make two lookouts.
        s = running[last["session_id"]]
        return {
            "action": "alive",
            "name": name,
            "pid": s.pid,
            "session_id": s.session_id,
            "session_url": s.session_url,
            "same_link": True,
        }
    if last and time.time() - last["active_at"] <= resume_within_hours * 3600:
        where = last["cwd"] if last.get("cwd") and Path(last["cwd"]).is_dir() else cwd
        started = _resume_confirmed(
            lambda: _spawn_session(
                name, cwd=where, resume=last["session_id"], prompt=resume_prompt, **common
            ),
            confirm=confirm,
            alive=alive or resumed_alive,
            reset=lambda: None if spawner is not None else _close_stuck(name),
            registered=lambda pid: _session_registered(last["session_id"], home, pid),
        )
        if started.get("unheld"):  # it came up and went twice: keep its link, say why
            if spawner is None:
                _close_stuck(name)
            return {
                "action": "failed",
                "name": name,
                "pid": 0,
                "session_id": last["session_id"],
                "session_url": "",
                "same_link": False,
                "how": started["how"],
            }
        if started["pid"]:
            url = _url_of(started["pid"], home=home)
            same = guard.same_link(url, last.get("bridge_session_id", ""))
            if url and not same:
                guard.notify(push, f"{name} is back on a new link", url)
            return {
                "action": "resumed",
                "name": name,
                "pid": started["pid"],
                "session_id": started["session_id"],
                "session_url": url,
                "same_link": same,
                **_settings_of(started),
                **({"retried": started["retried"]} if started.get("retried") else {}),
            }
        if spawner is None:
            _close_stuck(name)
    # A fresh start (the last session too old to resume, or none) is still *that* session's
    # successor: it takes the model and effort the last one ran on, never the default.
    fresh = dict(common)
    inherited = ""
    if last:
        from crowsnest.spawn import original_record, recorded_memory_max

        was = original_record(last["session_id"], cwd=last.get("cwd") or cwd, home=home)
        kept = recorded_memory_max(last["session_id"], name=name)
        if kept and spawner is None:  # a caller's own spawner takes no limit
            fresh["memory_max"] = str(kept)  # a restart never lifts the limit (#723)
        if was["source"]:
            inherited = f"last session {last['session_id'][:8]}, {was['source']}"
            if fresh["model"] is None:
                fresh["model"] = was["model"]
            fresh["effort"] = fresh["effort"] or was["effort"]
    brief = prompt() if callable(prompt) else prompt
    started = _spawn_session(name, cwd=cwd, prompt=brief, **fresh)
    if inherited:
        if started.get("model") and common["model"] is None:
            started["model_source"] = inherited
        if started.get("effort") and not common["effort"]:
            started["effort_source"] = inherited
    if not started["pid"]:
        return {
            "action": "failed",
            "name": name,
            "pid": 0,
            "session_id": "",
            "session_url": "",
            "same_link": False,
            "how": started["how"],
        }
    url = _url_of(started["pid"], home=home)
    guard.notify(
        push, f"{name} restarted on a new link", url or "(no Remote Control link)"
    )
    return {
        "action": "fresh",
        "name": name,
        "pid": started["pid"],
        "session_id": started["session_id"],
        "session_url": url,
        "same_link": False,
        **_settings_of(started),
    }


#: How long ``keep`` watches a restarted session before counting it started (#561).
DFLT_KEEP_CONFIRM_S = 15.0


def keep(
    name: str,
    *,
    cwd: str = "",
    prompt: str = "",
    model: str | None = None,
    home: str | Path | None = None,
    config: str | Path | None = None,
    store: Any = None,
    rewatch_too: bool = False,
    off: bool = False,
    on: bool = False,
    reset: bool = False,
    now: Any = None,
    live: Callable[[str], Any] | None = None,
    restart: Callable[[str], dict] | None = None,
    notify: Callable[[str, str], Any] | None = None,
    set_aside: Callable[[str], str] | None = None,
    login: Callable[[], dict] | None = None,
) -> dict:
    """Keep the session ``name`` running here: one supervisor tick (:mod:`crowsnest.keep`).

    For a scheduler, every minute or few. Live (in the registry, its pid a running
    ``claude``): nothing is done, and with ``rewatch_too`` :func:`rewatch` makes sure its
    watch runs. Not live: :func:`revive` brings it back (resume first, so its link is
    kept; else a fresh one in ``cwd`` with ``prompt``), with backoff between tries, a
    push after a few, and a stop after more (``reset`` starts again). With ``home``, one
    of that name in another account of this machine is ``elsewhere``: nothing is started,
    no try is counted, and one push says so. ``off`` stops
    keeping it (closed on purpose), ``on`` starts again. Returns the kept document with
    ``action``; ``rewatch`` holds :func:`rewatch`'s answer when asked.

    What is not given is read from ``[keep.NAME]`` in the config file
    (:func:`crowsnest.config.keep_settings`), so a scheduler's line can be ``crowsnest
    keep NAME`` alone.

    ``live``, ``restart``, ``notify``, ``set_aside`` and ``login`` are
    :func:`crowsnest.keep.tick`'s seams; their defaults read this machine's registry, call
    :func:`revive`, push to ``[guard] notify``, rename a leftover tmux pane aside and ask
    ``claude auth status`` (with a ``restart`` of the caller's own: nothing is asked).
    """
    from crowsnest import guard
    from crowsnest import keep as _keep
    from crowsnest.config import guard_settings

    if sum((off, on, reset)) > 1:
        raise ValueError("give at most one of off, on, reset")
    store = _keep.dflt_store() if store is None else store
    if off or on or reset:
        doc = _keep.switch(name, on=not off, store=store, now=now)
        return {**doc, "action": "off" if off else "reset" if reset else "on"}
    from crowsnest.config import KeepSettings, keep_settings, names_kept
    from crowsnest.locks import held

    def push(title: str, body: str) -> bool:
        try:
            url = guard_settings(path=config).notify
        except ValueError:
            return False
        return guard.notify(url, title, body, priority="high")

    def cannot(why: str) -> None:
        # a file that cannot be read at all names no address to push to either
        if not _keep.NAME.match(name or ""):
            return
        with held(_keep.keep_dir() / f".{name}.lock") as mine:
            if mine:
                _keep.cannot(
                    name,
                    why,
                    notify=notify or push,
                    meant=name in names_kept(path=config),
                    store=store,
                    now=now,
                )

    try:
        said = keep_settings(name, path=config)
    except ValueError as exc:
        if not cwd:
            cannot(str(exc))
            raise
        said = KeepSettings()  # a mistake in the file never stops a keeper told enough
    cwd = os.path.expanduser(cwd or said.cwd)
    model, home = model or said.model or None, home or said.home or None
    rewatch_too = rewatch_too or said.rewatch
    if not prompt and said.prompt_file:
        # Read only by a fresh start: a missing brief never stops a resume, and is a
        # failed try, which is pushed.
        brief = Path(said.prompt_file).expanduser()

        def prompt() -> str:
            return brief.read_text(encoding="utf-8")

    if restart is None and not cwd:
        # A fresh start (nothing to resume) in the home folder, with no brief, would be a
        # blank session under the kept name, which the keeper then reports as running.
        why = (
            "keep needs cwd: the folder a fresh start of it would run in (--cwd, or cwd "
            f"in [keep.{name}] in the config file)"
        )
        cannot(why)
        raise ValueError(why)
    if login is None and restart is None:
        from crowsnest.login import login_status

        def login() -> dict:
            return login_status(home=home, config=config)

    home = guard.scoped_home(home, config=config) if home else home

    def live_now(n: str):
        return guard.running_as(n, home=home, config=config)[0]

    def elsewhere(n: str) -> str:
        found = guard.running_as(n, home=home, config=config)[1]
        return _keep.runs_elsewhere(n, found.home) if found else ""

    with held(_keep.keep_dir() / f".{name}.lock") as mine:
        if not mine:
            # Another tick is still restarting it (a revive can take a minute and more).
            return {"name": name, "action": "busy", "why": "another keep tick runs"}
        out = _keep_tick(
            name,
            live,
            live_now,
            restart,
            notify,
            push,
            set_aside,
            store,
            now,
            elsewhere=None if live else elsewhere,
            login=login,
            cwd=cwd,
            prompt=prompt,
            model=model,
            home=home,
            config=config,
        )
    if rewatch_too and out["action"] == "alive":
        out["rewatch"] = rewatch(name, home=home, config=config)
    return out


def _keep_tick(
    name,
    live,
    live_now,
    restart,
    notify,
    push,
    set_aside,
    store,
    now,
    *,
    elsewhere,
    login,
    cwd,
    prompt,
    model,
    home,
    config,
) -> dict:
    from crowsnest import keep as _keep

    return _keep.tick(
        name,
        live=live or live_now,
        restart=restart
        or (
            lambda n: revive(
                n,
                cwd=cwd,
                prompt=prompt,
                model=model,
                home=home,
                config=config,
                confirm=DFLT_KEEP_CONFIRM_S,
            )
        ),
        notify=notify or push,
        set_aside=set_aside or _keep.set_aside_pane,
        elsewhere=elsewhere,
        login=login,
        store=store,
        now=now,
    )


def kept_down(*, store: Any = None) -> list[dict]:
    """Every kept session that is not running, each with its ``line`` (:mod:`crowsnest.keep`)."""
    from crowsnest import keep as _keep

    return [{**d, "line": _keep.line(d)} for d in _keep.down(store)]


#: What a reboot interrupts: a session that was working, waiting on the person, or running
#: a shell command. An ``idle`` one had nothing in flight and is left unless asked for.
UNFINISHED = ("busy", "waiting", "shell")


def killed_sessions(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    statuses: Sequence[str] = UNFINISHED,
    is_alive: Callable[..., Any] | None = None,
    from_events: bool = True,
    events_path: str | Path | None = None,
    events_since: str = "3d",
    armed: bool = False,
    armed_of: Callable[[str | Path], list[dict]] | None = None,
) -> list[dict]:
    """The sessions a kill (a reboot, an OOM) left behind: a registry record whose process
    is gone, in a status of ``statuses``, that is not running again under its session id or
    its name. One per session id, newest first.

    A reboot leaves no dead records (by the time anyone looks, the registry holds only the
    new sessions), so with ``from_events`` the event log is read too (#347): the registry
    sweep's batch of ``exited`` lines (:func:`crowsnest.eventlog.killed_by_batch`, needs
    ``[courier] record_registry``) within ``events_since``, each resumable when its
    transcript is still in one of the homes. Such an entry has ``source: "events"``.

    Each is ``{session_id, name, cwd, status, home, status_since, model, effort,
    model_source}``: the model and effort it last ran on, read from its transcript
    (:func:`crowsnest.spawn.original_record`). ``home`` narrows to one account, as in
    :func:`crowsnest.guard.reap`; else every local home. Read-only.

    With ``armed``, an ``idle`` session (when ``statuses`` leaves idle out) counts too
    if its transcript ends with a watcher still armed (:func:`crowsnest.activity.armed_tasks`:
    a ``Monitor`` or a background task that never reported), since that watcher died
    with it (#347): a lookout running ``crowsnest watch``, a paced loop. Its entry adds
    ``armed``, ``[{tool, description}]``. Off (the default), the list is what it was, and
    on, it only adds to it. ``armed_of`` is that reading, ``(transcript) -> [{tool,
    description}]``, default :func:`_armed_of`: a record kept elsewhere (a hook's) can
    stand in for the transcript.
    """
    from crowsnest import guard
    from crowsnest.registry import live_sessions as _live
    from crowsnest.spawn import original_record

    alive = is_alive or guard.claude_alive
    one = guard.scoped_home(home, config=config)
    roots = [one if one is not None else guard.claude_home(home)]
    if one is None:
        try:
            roots += [h.path for h in configured_homes(path=config) if not h.remote]
        except ValueError:
            pass
    roots = list(dict.fromkeys(Path(r).expanduser().resolve() for r in roots))
    records: list[tuple[Path, object]] = []
    running_ids, running_names = set(), set()
    for root in roots:
        for s in _live(home=root, is_live=lambda s: True):
            if alive(s.pid):
                running_ids.add(s.session_id)
                if s.name:
                    running_names.add(s.name)
            else:
                records.append((root, s))
    reader = (armed_of or _armed_of) if armed else None
    watching = reader is not None and "idle" not in statuses
    out: dict[str, dict] = {}
    for root, s in sorted(records, key=lambda r: -r[1].status_since):
        if (
            not (s.status in statuses or (watching and s.status == "idle"))
            or assistant_marker(s.cwd) is not None  # its host opens its own
            or s.session_id in running_ids
            or s.session_id in out
            or (s.name and s.name in running_names)
        ):
            continue
        open_tasks: list[dict] = []
        if s.status not in statuses:  # idle: only with a watcher armed (read last)
            if armed_of is None:  # the default reader also knows when this process began
                open_tasks = (
                    _armed_of(s.transcript, since=s.started_at) if s.transcript else []
                )
            else:
                open_tasks = reader(s.transcript) if s.transcript else []
            if not open_tasks:
                continue
        was = original_record(s.session_id, cwd=s.cwd, home=root)
        out[s.session_id] = {
            "session_id": s.session_id,
            "name": s.label,
            "cwd": s.cwd,
            "status": s.status,
            "home": str(root),
            "status_since": s.status_since,
            "model": was["model"],
            "effort": was["effort"],
            "model_source": was["source"],
            **({"armed": open_tasks} if open_tasks else {}),
        }
    if from_events:
        passes = [(tuple(statuses), None)]
        if watching:  # a pass of its own, so it only adds to the default's list
            passes.append((("idle",), reader))
        for wanted, armed_reader in passes:
            for k in _killed_from_events(
                roots,
                wanted,
                events_path,
                events_since,
                running_ids,
                running_names,
                armed_of=armed_reader,
            ):
                if k["session_id"] not in out:
                    out[k["session_id"]] = k
    return list(out.values())


def _transcript_cwd(path: Path) -> str:
    """The ``cwd`` a transcript's first records name, ``''`` when it names none."""
    try:
        with open(path, "rb") as f:
            for _ in range(40):
                line = f.readline()
                if not line:
                    break
                if b'"cwd"' in line:
                    try:
                        found = json.loads(line).get("cwd")
                    except ValueError:
                        continue
                    if isinstance(found, str) and found:
                        return found
    except OSError:
        pass
    return ""


#: How far back ``reaped.jsonl`` is read to tell a deliberate close from a kill.
KILLED_REAPED_HOURS = 24.0 * 30


def _epoch_of(text) -> float:
    from crowsnest import eventlog

    at = eventlog.since_of(text) if text else None
    return at.timestamp() if at else 0.0


def _event_epoch(event) -> float | None:
    from crowsnest import eventlog

    at = eventlog._at(event)
    return at.timestamp() if at else None


def _armed_of(transcript: str | Path | None, *, since: float | None = None) -> list[dict]:
    """The watchers a dead session's transcript left armed, as an entry shows them; with
    ``since``, only those launched at or after it (the process's start, #477)."""
    from crowsnest.activity import armed_tasks

    if not transcript:
        return []
    return [
        {"tool": t["tool"], "description": t["description"]}
        for t in armed_tasks(transcript, since=since)
    ]


def _killed_from_events(
    roots,
    statuses,
    events_path,
    since,
    running_ids,
    running_names,
    *,
    armed_of: Callable[[str | Path], list[dict]] | None = None,
) -> list[dict]:
    """:func:`killed_sessions`' second source: the event log's batch of registry exits (#347).

    The log has a name and an id but no directory, so each is placed by its transcript,
    searched for in every root; one with no transcript left cannot be resumed and is left
    out, as is one running again under its id or name. With ``armed_of``, a session counts
    only when it finds a watcher still armed (for the idle pass, :func:`killed_sessions`).
    """
    from crowsnest import eventlog, guard
    from crowsnest.registry import transcript_path
    from crowsnest.spawn import original_record

    try:
        records = list(eventlog.read(since=since, events_path=events_path))
    except (OSError, ValueError):
        return []
    # What the reaper or `crowsnest close` ended on purpose is no kill, however many it
    # ended at once: they leave no later event line, only a line in reaped.jsonl (#398).
    reaped = guard.reaped(hours=KILLED_REAPED_HOURS)
    ended: dict[str, list[float]] = {}
    for e in (*reaped["closed"], *reaped["not_closed"]):
        if str(e.get("result") or "").startswith(("closed", "signalled")):
            at = guard._epoch(str(e.get("at") or ""))
            ended.setdefault(str(e.get("session_id")), []).append(at)
    # a close before the log's window cannot be told from a resume it hides: not counted
    floor = _epoch_of(since)
    found = []
    for k in eventlog.killed_by_batch(records, statuses=statuses):
        if k["session_id"] in running_ids or (k["name"] and k["name"] in running_names):
            continue
        exit_at = eventlog._at(k)
        exit_at = exit_at.timestamp() if exit_at else 0.0
        # An exit is the close's when it follows it with no line of that session between
        # (however late the sweep wrote it); a session closed, resumed and killed later
        # wrote lines after the close, so that exit is a kill (#420).
        mine = [
            at for e in records if e.get("session_id") == k["session_id"]
            if (at := _event_epoch(e)) is not None
        ]  # fmt: skip
        if any(
            floor <= t <= exit_at and not any(t < at < exit_at for at in mine)
            for t in ended.get(k["session_id"], ())
        ):
            continue
        for root in roots:
            path = transcript_path("", k["session_id"], home=root)
            cwd = _transcript_cwd(path) if path.is_file() else ""
            if cwd and assistant_marker(cwd) is None:
                open_tasks = armed_of(path) if armed_of is not None else []
                if armed_of is not None and not open_tasks:
                    break  # it died with nothing armed: not this pass's
                was = original_record(k["session_id"], cwd=cwd, home=root)
                at = eventlog._at(k)
                found.append(
                    {
                        "session_id": k["session_id"],
                        "name": k["name"] or k["session_id"][:8],
                        "cwd": cwd,
                        "status": k["status"],
                        "home": str(root),
                        "status_since": at.timestamp() if at else 0.0,
                        "model": was["model"],
                        "effort": was["effort"],
                        "model_source": was["source"],
                        "source": "events",
                        **({"armed": open_tasks} if open_tasks else {}),
                    }
                )
                break
    return found


def revive_killed(
    *,
    home: str | Path | None = None,
    config: str | Path | None = None,
    statuses: Sequence[str] = UNFINISHED,
    dry_run: bool = False,
    model: str | None = None,
    effort: str = "",
    resume_prompt: str = DFLT_RESUME_PROMPT,
    spawner: Callable[..., Any] | None = None,
    is_alive: Callable[..., Any] | None = None,
    armed: bool = False,
    armed_of: Callable[[str | Path], list[dict]] | None = None,
    confirm: float = DFLT_CONFIRM_S,
    alive: Callable[[int], bool] | None = None,
    trust: bool = False,
) -> dict:
    """Resume every unfinished session a reboot killed, each on its own model and effort.

    ``{"before": [...], "started": [...], "failed": [...], "refused": [...],
    "after": [...]}``: the list :func:`killed_sessions` gives, what each resume
    started (with the model and effort passed and where they were read from), and the
    list again afterwards. ``dry_run`` only lists. ``model``/``effort`` override every
    session's own, as on ``crowsnest revive``. Sessions are resumed one at a time through
    the spawn gate, so a machine that cannot hold them all stops at the cap: the rest are
    ``refused`` and a second run takes them. ``armed`` (with ``armed_of``) also takes an
    idle session that died with a watcher armed (:func:`killed_sessions`). ``confirm``
    and ``alive`` watch each resumed pid, as :func:`revive` does: a resume that does not
    hold on its second try is ``failed``, saying so. ``trust`` is passed to each resume,
    as on :func:`revive`.
    """
    from crowsnest.guard import SpawnRefused
    from crowsnest.spawn import spawn as _spawn_session

    confirm = check_confirm(confirm)
    found = killed_sessions(
        home=home,
        config=config,
        statuses=statuses,
        is_alive=is_alive,
        armed=armed,
        armed_of=armed_of,
    )
    out = {"before": found, "started": [], "failed": [], "refused": [], "after": []}
    if dry_run:
        return out
    stop = False
    for k in found:
        if stop:
            out["refused"].append({"name": k["name"], "why": "after the gate refused"})
            continue
        try:
            started = _resume_confirmed(
                lambda k=k: _spawn_session(
                    k["name"],
                    cwd=k["cwd"],
                    resume=k["session_id"],
                    prompt=resume_prompt,
                    model=model,
                    effort=effort,
                    home=k["home"],
                    config=config,
                    spawner=spawner,
                    trust=trust,
                ),
                confirm=confirm,
                alive=alive or resumed_alive,
                reset=lambda k=k: (
                    None if spawner is not None else _close_stuck(k["name"])
                ),
                registered=lambda pid, k=k: _session_registered(
                    k["session_id"], k["home"], pid
                ),
            )
        except SpawnRefused as e:
            out["refused"].append({"name": k["name"], "why": str(e)})
            stop = True
            continue
        row = {"name": k["name"], "session_id": k["session_id"], **_settings_of(started)}
        if started.get("retried"):
            row["retried"] = started["retried"]
        (out["started"] if started["pid"] else out["failed"]).append(
            {**row, "pid": started["pid"], "how": started.get("how", "")}
        )
    out["after"] = killed_sessions(
        home=home,
        config=config,
        statuses=statuses,
        is_alive=is_alive,
        armed=armed,
        armed_of=armed_of,
    )
    return out


def guard_schedule(
    *,
    every: str = "",
    confirmed_by: str = "",
    replace: bool = False,
    dry_run: bool = False,
    scheduler=None,
    config: str | Path | None = None,
) -> dict:
    """Have whenthen run ``crowsnest guard tick`` on a timer, where no systemd timer does
    (#381; :func:`crowsnest.guard.schedule_tick`). A real job needs ``confirmed_by``."""
    from crowsnest import guard as _guard

    return _guard.schedule_tick(
        every=every or _guard.GUARD_EVERY,
        confirmed_by=confirmed_by,
        replace=replace,
        dry_run=dry_run,
        scheduler=scheduler,
        config=config,
    )


def guard_units(*, to: str = "", force: bool = False, running=None) -> dict:
    """The systemd units that run the guard, rendered for this machine; written to ``to``
    (a directory, e.g. ``/etc/systemd/system``) when given.

    When whenthen already runs the guard here (:func:`crowsnest.guard.whenthen_guard_job`,
    or the ``running`` seam, ``() -> "running" | "paused" | ""``), enabling the timer too
    would make two runners, each pushing every alert (#552): ``warnings`` says so, and
    writing (``to``) is refused unless ``force``. A paused job only warns. Run as root through ``sudo``, this reads root's whenthen store, not the
    user's who ran ``guard schedule``.
    """
    from crowsnest import guard

    held = (running or guard.whenthen_guard_job)()
    job = guard.GUARD_JOB
    warnings = {
        "running": [
            (
                f"whenthen already runs the guard here (job {job!r}): `whenthen rm "
                f"{job}` before enabling crowsnest-guard.timer, or keep that job and "
                "skip the timer"
            )
        ],
        "paused": [
            (
                f"whenthen holds a paused guard job here ({job!r}): resuming it "
                f"beside crowsnest-guard.timer would make two runners; "
                f"`whenthen rm {job}`"
            )
        ],
    }.get(held, [])
    if held == "running" and to and not force:
        raise ValueError(warnings[0] + " (--force writes the units anyway)")
    rendered = guard.units()
    written = []
    if to:
        for unit, text in rendered.items():
            path = Path(to).expanduser() / unit
            path.write_text(text)
            written.append(str(path))
    return {"units": rendered, "written": written, "warnings": warnings}


def canary(
    session: str,
    *,
    profile: str,
    host: str = "",
    wait: float | None = None,
    notify: str | None = None,
    config: str | Path | None = None,
    runner: tuple[Callable[..., Any], Callable[..., Any]] | None = None,
    cases: Sequence[str] = (),
    key_file: str = "",
    dest: str = "",
    ended: str = "",
    tell_lookout: bool = True,
    teller: Callable[..., Any] | None = None,
    identity: str = "",
    known_hosts: str = "",
    forced_gate: bool = False,
) -> dict:
    """Send one canary message to ``session`` through ``hatchway gate`` (``profile``, on
    ``host`` over ssh) and follow it to its answer (:func:`crowsnest.canary.run_canary`).

    ``identity`` and ``known_hosts`` are the ssh key and known-hosts file to reach ``host``
    with; ``forced_gate``: that key's forced command on ``host`` is the gate (a connector's
    key), so each request goes alone and the gate's own agent and profile apply
    (:func:`crowsnest.canary.gate_runner`).

    With ``cases`` (names of :data:`crowsnest.canary.CASES`), one message per case instead,
    each checked for where it landed and under which note, and the record holds ``cases``
    (each case's record), ``yeses`` (the second yeses the signed cases cost: 0 is the
    owner's rule) and ``ok`` when every case passed. The signed cases need ``key_file``,
    the private key the connector signs with (``dest``: its mark destination), read only
    when it is the running user's own and no one else's; the ``ended`` case needs the name
    of a session that ended. ``runner`` replaces the gate: ``(send, status)``, or
    ``(send, status, unsigned)`` for the ``unmarked`` case.

    A failure is pushed to ``notify`` (an ntfy-style URL or ``keychain:SERVICE``; default
    the courier's ``approve_notify``, else ``[guard] notify``): title "Canary failed:
    STAGE", and, with ``tell_lookout``, told to the first live session the courier's
    ``[courier] watcher`` names (``teller``, default :func:`tell`), so the lookout hears of
    it before the owner meets it. A pass, or ``busy`` (the per-hour limit used up), sends
    nothing. Returns the canary's record, plus ``pushed`` and ``told``.
    """
    from crowsnest import canary as _canary
    from crowsnest import guard as _guard
    from crowsnest.config import courier_settings, guard_settings

    kept = _canary.DFLT_WAIT if wait is None else wait
    reach = {
        "ssh": _canary.ssh_command(identity=identity, known_hosts=known_hosts),
        "forced": forced_gate,
    }
    if cases:
        private = _canary.read_private(key_file) if key_file else ""
        if runner is not None:
            send, status, *rest = runner
            unsigned = rest[0] if rest else None
        else:
            send, status = _canary.gate_runner(
                host=host, profile=profile, private=private, dest=dest, **reach
            )
            unsigned = _canary.gate_runner(host=host, profile=profile, **reach)[0]
        signed = [n for n in cases if n in _canary.CASES and _canary.CASES[n].signed]
        if signed and not private and runner is None:
            raise ValueError(
                "a signed canary case needs --key-file, the key the connector signs "
                "with: run it where that key is, as its owner"
            )
        records = _canary.run_cases(
            cases,
            session=session,
            send=send,
            unsigned=unsigned,
            status=status,
            ended=ended,
            wait=kept,
        )
        failed = [r for r in records if not r["ok"]]
        real = [r for r in failed if r["stage"] != "busy"]  # busy checked nothing
        first = (real or failed or [{}])[0]
        got = {
            "ok": not failed,
            "stage": first.get("stage", "done"),
            "detail": f"{first['case']}: {first['detail']}" if failed else "",
            "intent": first.get("intent", ""),
            "word": "",
            "cases": records,
            "yeses": sum(r["yeses"] for r in records if r["case"] != "unmarked"),
        }
    else:
        send, status = (
            runner or _canary.gate_runner(host=host, profile=profile, **reach)
        )[:2]
        got = _canary.run_canary(session, send=send, status=status, wait=kept)
    got["pushed"] = got["told"] = False
    if not got["ok"] and got["stage"] != "busy":
        named = notify
        courier = courier_settings(path=config)
        if named is None:
            named = courier.approve_notify or guard_settings(path=config).notify
        title = f"Canary failed: {got['stage']}"
        said = f"To {session}: {got['detail'] or 'no detail'}"
        if named:
            got["pushed"] = _guard.notify(
                _guard.notify_url(named), title, said, priority="high"
            )
        if tell_lookout:
            # the stage and the intent only: a detail can hold a session's own words
            got["told"] = _tell_watcher(
                courier.watcher,
                f"{title}, intent {got['intent'] or 'none'}. Its record: `crowsnest "
                "intent show` of that intent, or the run's `--json`. The message path is "
                "broken until a run passes.",
                teller=teller or tell,
                config=config,
            )
    return got


def _tell_watcher(
    names: Sequence[str], text: str, *, teller: Callable[..., Any], config
) -> str:
    """Tell the first of ``names`` that takes it; its name, or ``""`` when none did."""
    for name in names:
        try:
            teller(name, text, busy_ok=True, sender="canary", config=config)
        except Exception as exc:  # noqa: BLE001 -- the next watcher, or the push alone
            from crowsnest.hook import log_failure

            log_failure(f"canary: could not tell {name!r}: {exc!r}")
            continue
        return name
    return ""


# --------------------------------------------------------------------------- integration modes


def dispatch_overlap(
    cwd: str = "",
    *,
    files: Sequence[str] = (),
    prompt: str = "",
    name: str = "",
    force: bool = False,
    fetch: bool | None = None,
    config: str | Path | None = None,
    **seams,
) -> dict:
    """What work about to be handed out in ``cwd`` overlaps in flight (#306), with advice.

    ``files`` the paths it will touch (globs allowed), ``prompt`` its brief (the files and
    PR URLs it names count too), ``name`` the session it goes to. Off when the config
    file's ``[dispatch_overlap] enabled`` is false, unless ``force`` (the explicit
    ``crowsnest overlap``). ``fetch`` defaults to the table's. A config file that cannot
    be read is a ``skipped`` reason, never an error: this is advice. ``seams`` reach
    :func:`crowsnest.overlap.check`.
    """
    from crowsnest import overlap as _overlap
    from crowsnest.config import dispatch_overlap_settings

    try:
        settings = dispatch_overlap_settings(path=config)
    except ValueError as exc:
        return {"advice": "", "items": [], "skipped": f"config not read: {exc}"}
    if not (settings.enabled or force):
        return {"advice": "", "items": [], "skipped": "off ([dispatch_overlap] enabled)"}
    seams.setdefault("budget", settings.budget)
    return _overlap.check(
        cwd or os.getcwd(),
        files=files,
        prompt=prompt,
        name=name,
        fetch=settings.fetch if fetch is None else fetch,
        **seams,
    )


def land(number: int | None = None, *, repo: str = "", cwd: str = "") -> dict:
    """Hand a ready PR to its repository's standing lander (#304).

    ``repo`` defaults to the ``origin`` of ``cwd`` (default: the working directory),
    ``number`` to the open PR of the branch checked out there. When the repository does
    not land through the lander, ``queued`` is false and ``why`` says to land it yourself.
    """
    from crowsnest import conflictwarn as _cw
    from crowsnest import lander as _lander

    where = cwd or os.getcwd()
    repo = repo or _cw._repo_spec_at(where)
    if not repo:
        raise ValueError("not in a GitHub checkout: pass --repo owner/name")
    if number is None:
        branch = _cw._branch_at(where)
        number = _cw.open_pr_of(repo, branch) if branch else None
        if number is None:
            raise ValueError(
                f"no open PR for the branch checked out in {where}: pass its number"
            )
    out = _lander.hand_off(int(number), repo)
    if out.get("queued"):
        # so `crowsnest queue` lists this lander though it never ran here (#674); a
        # record that cannot be written costs the hand-off nothing
        with contextlib.suppress(OSError):
            _lander.remember_hand_off(repo)
    return out


def lander_tick(
    repo: str = "", *, dry_run: bool = False, only: Sequence[int] = ()
) -> list[dict]:
    """One tick of the standing lander for ``repo``, or for every repository this
    machine's config says how to land. ``dry_run`` (with ``only``: these PRs, labelled
    or not) validates and reports what would land, and writes nothing to the forge."""
    from crowsnest import lander as _lander
    from crowsnest.config import lander_repos

    if only and not repo:
        raise ValueError("name the repository whose PRs these are")
    return [
        _lander.tick(r, dry_run=dry_run, only=only)
        for r in ([repo] if repo else lander_repos())
    ]


def lander_switch(repo: str, on: bool) -> dict:
    """Turn ``repo``'s lander on or off (off sends every queued change back)."""
    from crowsnest import lander as _lander

    return _lander.switch(repo, on)


#: How long ``crowsnest queue`` waits, in all, for the repositories' lander variables.
QUEUE_LOCATE_S = 30.0

#: The same for ``crowsnest triage``, which a person waits on and which only asks about a
#: lander this box cannot vouch for.
TRIAGE_LOCATE_S = 5.0


def _known_landers() -> list[str]:
    """The landers this box knows of without running them (#674): the repositories
    ``crowsnest land`` handed a change to from here, and ``[queue] landers``. A config
    it cannot read names only the hand-offs."""
    from crowsnest.config import queue_landers
    from crowsnest.lander import handed_repos

    found: set[str] = set()
    for source in (handed_repos, queue_landers):
        try:  # each on its own: one that cannot be read hides nothing of the other
            found.update(source())
        except (OSError, ValueError):
            pass
    return sorted(found)


def queue(
    name: str = "",
    *,
    locate: Callable[[str], Mapping] | bool | None = None,
    local_repos: Callable[[], Iterable[str]] | None = None,
    deadline_s: float = QUEUE_LOCATE_S,
    known_repos: Callable[[], Iterable[str]] | None = None,
) -> list[dict]:
    """Every lander's and cadence's status document (#201), each with ``stopped``.

    A lander's file here can outlive the lander: it moved to another box, or its tick
    was killed (#654, #655). So a lander status that reads as stopped, or whose
    repository has no ``[lander]`` table on this box, gets ``located``: where the
    repository's own variables say it runs (``locate``, default
    :func:`crowsnest.lander.located`; ``local_repos``, default
    :func:`crowsnest.config.lander_repos`). A ``[lander]`` repository with no status file
    at all is listed too, as stopped (``state: no status``). One its repository says is
    switched off, or run by another box, is not ``stopped``. So is a lander that never
    ran here but that this box knows of (``known_repos``, default
    :func:`_known_landers`: the repositories ``crowsnest land`` handed a change to from
    this box, and ``[queue] landers``), as ``state: not here`` (#674), ``stopped`` only
    when its repository says it is on and nothing ticks it: ``crowsnest
    queue`` and ``crowsnest land`` then agree on where it runs. A lander this box neither
    runs, handed off to nor lists is still not here: ``queue`` is not the authority on
    whether a repository has a lander; its ``CROWSNEST_LANDER`` variable is (``gh
    variable get CROWSNEST_LANDER -R owner/name``, which ``crowsnest land`` reads). The
    reads run side by side
    and are given ``deadline_s`` in all; one that fails or is late is ``located_error``,
    and the document is otherwise as it was. A ``gh`` call still running then is ended
    before this returns (up to :data:`crowsnest.lander.GROUP_GRACE_S` more for one that
    ignores SIGTERM; not on Windows, which has no process groups). A current lander of this box costs no forge
    call. ``locate=False`` reads nothing (``crowsnest queue --offline``).
    """
    import threading
    import time as _time

    from crowsnest.lander import queue_name
    from crowsnest.queues import file_name, read_all

    docs = read_all(name)
    if local_repos is None:
        from crowsnest.config import lander_repos as local_repos
    try:
        mine = {repo.lower(): repo for repo in local_repos()}
    except (OSError, ValueError):
        mine = {}  # an unreadable config: ask the repository about every lander
    listed = {str(d.get("repo")).lower() for d in docs if d.get("kind") == "lander"}
    files = {file_name(str(d.get("name"))) for d in docs if d.get("name")}
    try:
        known = {r.lower(): r for r in (known_repos or _known_landers)()}
    except (OSError, ValueError):
        known = {}  # an unreadable list names none: the rest is still listed
    docs += [
        {
            "name": queue_name(repo),
            "kind": "lander",
            "repo": repo,
            "state": "not here",
            "stopped": False,
        }
        for key, repo in sorted(known.items())
        if key not in listed
        and key not in mine
        and file_name(queue_name(repo)) not in files
        and (not name or file_name(queue_name(repo)) == file_name(name))
    ]
    docs += [
        {
            "name": queue_name(repo),
            "kind": "lander",
            "repo": repo,
            "state": "no status",
            "stopped": True,
        }
        for key, repo in sorted(mine.items())
        if key not in listed
        and file_name(queue_name(repo)) not in files
        and (not name or file_name(queue_name(repo)) == file_name(name))
    ]
    docs.sort(key=lambda d: str(d.get("name")))
    if locate is False:
        return docs
    asked = [
        d
        for d in docs
        if d.get("kind") == "lander"
        and d.get("repo")
        and (d.get("stopped") or str(d["repo"]).lower() not in mine)
    ]
    if not asked:
        return docs
    ends = _time.monotonic() + deadline_s
    groups = None
    if locate is None:
        from crowsnest.lander import GhForge, Groups, LanderError, located, run_in_group

        # the gh calls still running at the deadline are ended before this returns
        # (#664): a daemon thread is frozen at exit before its own timeout ends its call
        groups = Groups()

        def forge_run(argv, **kwargs):
            left = ends - _time.monotonic()
            if left <= 0:
                raise LanderError("past the deadline: not started")
            return run_in_group(argv, timeout=left, groups=groups, **kwargs)

        def locate(repo: str) -> Mapping:
            return located(repo, forge=GhForge(repo, run=forge_run))

    # Daemon threads: a read that outlives the deadline (a hung gh call) never holds the
    # process at exit, as a thread pool's workers would.
    answers: dict[int, tuple[str, object]] = {}

    def read(index: int, repo: str) -> None:
        try:
            answers[index] = ("ok", dict(locate(repo)))
        except Exception as exc:  # noqa: BLE001 -- one repository must not hide the rest
            answers[index] = ("error", " ".join(str(exc).split())[:300])

    threads = [
        threading.Thread(target=read, args=(i, d["repo"]), daemon=True)
        for i, d in enumerate(asked)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, ends - _time.monotonic()))
    late = {i for i, thread in enumerate(threads) if thread.is_alive()}
    if groups is not None:
        from crowsnest.lander import end_groups

        end_groups(groups.close())
    for index, doc in enumerate(asked):
        kind, value = (
            ("late", None) if index in late else answers.get(index, ("late", None))
        )
        if kind == "ok":
            doc["located"] = value
            where = value.get("where")
            # `--json` readers act on `stopped` (#674's review). A lander this box only
            # knows of is stopped when nothing ticks it though it is on; one switched off
            # or run by another box is not, whatever file it left here (#683)
            if doc.get("state") == "not here":
                doc["stopped"] = where == "absent"
            elif where in ("off", "elsewhere"):
                doc["stopped"] = False
        elif kind == "error":
            doc["located_error"] = value
        else:
            doc["located_error"] = f"not read within {deadline_s:g} s"
    return docs


def stopped_landers(*, deadline_s: float = TRIAGE_LOCATE_S, **given) -> dict:
    """The landers of :func:`queue` that are switched on and that no box ticks
    (``stopped``), by the heartbeat on their repository, as ``crowsnest land`` reads it:
    what was handed to one waits for as long as that lasts (#655). A job paused here says
    nothing by itself, since the lander may have moved or be off on purpose: one whose
    repository could not be read in ``deadline_s`` is in ``unread``, with its
    ``located_error``. ``given`` goes to :func:`queue`."""
    found: dict[str, list[dict]] = {"stopped": [], "unread": []}
    for doc in queue(deadline_s=deadline_s, **given):
        if doc.get("kind") != "lander" or not doc.get("stopped"):
            continue
        if (doc.get("located") or {}).get("where") == "absent":
            found["stopped"].append(doc)
        elif doc.get("located_error") and doc.get("state") != "off":
            found["unread"].append(doc)
    return found


def cadence_request(name: str, items: Sequence[str]) -> dict:
    """Ask cadence ``name`` (a deploy, say) to run for ``items`` at its next window."""
    from crowsnest import cadence as _cadence

    return _cadence.request(name, items)


def cadence_tick(name: str, *, now_please: bool = False) -> dict:
    """Run cadence ``name`` if it is due (``now_please``: now, whatever the window)."""
    from crowsnest import cadence as _cadence

    return _cadence.tick(name, now_please=now_please)


def cadence_switch(name: str, on: bool) -> dict:
    """Switch cadence ``name`` on or off."""
    from crowsnest import cadence as _cadence

    return _cadence.switch(name, on)


# --------------------------------------------------------------------------------------
# Scheduled sessions (#225): a named session started on a calendar, by whenthen


def schedule_add(
    name: str,
    *,
    cwd: str,
    prompt: str,
    every: str = "",
    cron: str = "",
    model: str | None = None,
    effort: str = "",
    add_dirs: str = "",
    home: str | Path | None = None,
    profile: str = "",
    permission_mode: str | None = None,
    confirmed_by: str = "",
    max_live: int = 0,
    close_finished: bool = False,
    for_app: str = "",
    owner_asked: str = "",
    memory_max: str | None = None,
    replace: bool = False,
    dry_run: bool = False,
    config: str | Path | None = None,
    scheduler: Callable[..., Any] | None = None,
) -> dict:
    """Have whenthen start session ``name`` in ``cwd`` on a calendar (:mod:`crowsnest.schedule`).

    What a scheduled run cannot inherit is decided here and written into its command:
    the account (``home``/``profile``/``$CROWSNEST_PROFILE`` as ``spawn`` reads them,
    else this process's) and the permission mode (``permission_mode``, else
    :func:`crowsnest.spawn.pick_permission_mode` here and now). ``cwd`` and each of
    ``add_dirs`` are made absolute; ``cwd`` and every add-dir must be trusted by the
    account, or every run would stop at the trust dialog, and the permission mode must work
    in a run's bare environment (a bypass as root needs ``root_bypass_ok``), else ``add``
    refuses. On a machine that serves apps, ``for_app`` or ``owner_asked`` must say why
    its runs belong there (:func:`crowsnest.guard.app_server_gate`, asked now, and again
    by each run's ``spawn``), else ``add`` refuses. ``memory_max`` is each run's hard
    memory limit (``""``: none, whatever the config file says; ``None``: what it says),
    and must hold on this machine, or every run would fail.
    """
    from crowsnest import schedule
    from crowsnest.account import account_home
    from crowsnest.guard import app_server_gate
    from crowsnest.memlimit import checked_scope, parse_size
    from crowsnest.spawn import pick_permission_mode, trusted
    from crowsnest.standing import lasting_program

    folder = Path(cwd).expanduser()
    if not folder.is_dir():
        raise ValueError(f"--cwd {cwd} is not a directory")
    app_server_gate(name, for_app=for_app, owner_asked=owner_asked, config=config)
    where = Path(
        claude_home(account_home(home=home, profile=profile, config=config))
    ).expanduser()
    if trusted(folder, home=where) is False:
        raise ValueError(
            f"{folder} is not a trusted folder for {where}: start one session there first "
            "(`crowsnest spawn ... --trust`), or every run would wait at the trust dialog"
        )
    folders = [
        Path(d.strip()).expanduser().resolve() for d in add_dirs.split(",") if d.strip()
    ]
    for extra in folders:
        # spawn refuses an untrusted add-dir, so every run would fail (#405)
        if not extra.is_dir():
            raise ValueError(f"--add-dirs {extra} is not a folder")
        if trusted(extra, home=where) is False:
            raise ValueError(
                f"--add-dirs {extra} is not a trusted folder for {where}: start one "
                "session there first (`crowsnest spawn ... --trust`)"
            )
    if limit := parse_size(memory_max or ""):
        checked_scope(limit, environ={})  # as a run finds it: whenthen hands on neither
    dirs = ",".join(map(str, folders))
    mode = pick_permission_mode(permission_mode, config=config)
    # whenthen hands a run only HOME, PATH and a few locale variables: no IS_SANDBOX, no
    # session. A mode that only works in this environment would fail every run, so judge
    # it in the run's: no variables, and the config file a run finds from HOME alone (the
    # adder's CROWSNEST_CONFIG / XDG_CONFIG_HOME / config= do not reach it) (#405).
    run_config = Path.home() / ".config" / "crowsnest" / "config.toml"
    pick_permission_mode(mode, environ={}, config=run_config)
    return schedule.add(
        name,
        cwd=str(folder.resolve()),
        prompt=prompt,
        every=every,
        cron=cron,
        home=str(where.resolve()),
        permission_mode=mode,
        model=model,
        effort=effort,
        add_dirs=dirs,
        confirmed_by=confirmed_by,
        max_live=max_live,
        close_finished=close_finished,
        for_app=for_app,
        owner_asked=owner_asked,
        memory_max=memory_max,
        replace=replace,
        dry_run=dry_run,
        scheduler=scheduler,
        binary=lasting_program(),
    )


def schedule_ls(
    *, scheduler: Callable[..., Any] | None = None, config: str | Path | None = None
) -> list[dict]:
    """Every scheduled session on this machine, with the session its last run started and
    the open runs in the home it runs in."""
    from crowsnest import schedule
    from crowsnest.lineage import spawn_records

    return schedule.schedules(
        scheduler=scheduler,
        sessions_of=lambda home: sessions(home=home),
        spawned=spawn_records(),
    )


def schedule_rm(name: str, *, scheduler: Callable[..., Any] | None = None) -> dict:
    """Stop schedule ``name`` (or its whenthen job, ``schedule-NAME``)."""
    from crowsnest import schedule

    return schedule.remove(name, scheduler=scheduler)


# --------------------------------------------------------------------------------------
# Standing watches (#245): a session's recurring prompt, kept by whenthen


def standing_add(
    session: str,
    text: str,
    *,
    every: str,
    label: str = "",
    replace: bool = False,
    dry_run: bool = False,
    home: str | Path | None = None,
    all_homes: bool = False,
    config: str | Path | None = None,
    scheduler: Callable[..., Any] | None = None,
) -> dict:
    """Keep a standing watch: whenthen tells ``session`` ``text`` every ``every``.

    The session must be live now and is named whole (:func:`resolve` with ``exact``), so
    a typo fails here rather than at every tick. Its home is pinned into the tick (a
    scheduled run has no ``CLAUDE_CONFIG_DIR``); the watch follows its name afterwards
    (:mod:`crowsnest.standing`).
    """
    from crowsnest import standing
    from crowsnest.config import homes as _homes

    target = resolve(session, home=home, all_homes=all_homes, config=config, exact=True)
    if target.home:  # read through `all_homes`: the record names its home
        where = next(h.path for h in _homes(path=config) if h.name == target.home)
    else:
        where = home
    return standing.add(
        target.label,
        text,
        every=every,
        label=label,
        home=str(Path(claude_home(where)).expanduser().resolve()),
        replace=replace,
        dry_run=dry_run,
        scheduler=scheduler,
        binary=standing.lasting_program(),
    )


def standing_ls(
    *, session: str | None = None, scheduler: Callable[..., Any] | None = None
) -> list[dict]:
    """Every standing watch on this machine, overdue first (:func:`crowsnest.standing.watches`)."""
    from crowsnest import standing

    return standing.watches(session=session, scheduler=scheduler)


def standing_rm(name: str, *, scheduler: Callable[..., Any] | None = None) -> dict:
    """Stop the standing watch ``name`` (a whenthen job name, as ``standing ls`` lists)."""
    from crowsnest import standing

    return standing.remove(name, scheduler=scheduler)


# --------------------------------------------------------------------------------------
# Claims on GitHub (ADR 0002): which session is working on which issue


def _claimer(session: Mapping | None = None, *, config: str | Path | None = None) -> dict:
    """The session running this, as a claim names it: id, name, account, link, and the
    Claude home and working directory its resolver card offers to resume it in."""
    from crowsnest.config import homes as _homes
    from crowsnest.lineage import current_session
    from crowsnest.registry import claude_home

    if session is not None:
        return dict(session)
    me = dict(current_session())
    if not me.get("session_id"):
        return me
    here = claude_home().resolve()
    account = ""
    for home in _homes(path=config):
        if Path(home.path).expanduser().resolve() == here:
            account = home.account or home.name
    try:
        found = next(
            (s for s in live_sessions() if s.session_id == me["session_id"]), None
        )
    except OSError:
        found = None
    bridge = os.environ.get("CLAUDE_CODE_BRIDGE_SESSION_ID", "") or (
        found.bridge_session_id if found else ""
    )
    from crowsnest.questions import bridge_url

    return {
        **me,
        "account": account,
        "link": bridge_url(bridge) if bridge else "",
        "home": str(here),
        "cwd": found.cwd if found else "",
    }


def _claim_resolver(config: str | Path | None) -> str:
    """``[gh_claims] resolver`` for the paths that end claims (release, archivable): a
    config that cannot be read costs the comment its link, never the release."""
    from crowsnest.config import gh_claims_settings

    try:
        return gh_claims_settings(path=config).resolver
    except (OSError, ValueError) as exc:
        warnings.warn(f"claims: no resolver link ({exc})", stacklevel=2)
        return ""


def claim(
    target: str,
    *,
    take_over: bool = False,
    hours: float | None = None,
    session: Mapping | None = None,
    config: str | Path | None = None,
    gh: Callable[..., Any] | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> dict:
    """Claim an issue or PR for the session running this (ADR 0002).

    Refuses (``ghclaims.ClaimHeld``) when another session holds it, or its status says
    someone has it and no claim says who. Renews a claim this session already holds.
    Posted only on repositories ``[gh_claims] repos`` allows; elsewhere kept locally.
    """
    from crowsnest import ghclaims
    from crowsnest.config import gh_claims_settings

    settings = gh_claims_settings(path=config)
    me = _claimer(session, config=config)
    return ghclaims.claim(
        target,
        me,
        repos=settings.repos,
        never=settings.never,
        hours=settings.hours if hours is None else hours,
        take_over=take_over,
        resolver=settings.resolver,
        gh=gh or ghclaims.gh_api,
        store=store,
    )


def release(
    target: str = "",
    *,
    session: Mapping | None = None,
    config: str | Path | None = None,
    gh: Callable[..., Any] | None = None,
    store: MutableMapping[str, Any] | None = None,
) -> list[dict]:
    """Release this session's claim on ``target``, or, with none, every claim it holds."""
    from crowsnest import ghclaims

    me = _claimer(session, config=config)
    if not me.get("session_id"):
        raise ValueError("run it from inside the session that holds the claim")
    gh = gh or ghclaims.gh_api
    resolver = _claim_resolver(config)
    if target:
        return [ghclaims.release(target, me, gh=gh, store=store, resolver=resolver)]
    return ghclaims.release_all(me, gh=gh, store=store, resolver=resolver)


def claims_tick(
    *,
    config: str | Path | None = None,
    gh: Callable[..., Any] | None = None,
    store: MutableMapping[str, Any] | None = None,
    alive: Iterable[str] | None = None,
    refresh: bool = False,
) -> dict:
    """What a timer runs (ADR 0002): renew the claims of this machine's live sessions
    before they lapse, and release those of sessions that ended. ``alive`` is the live
    session ids, read from every local home's registry when not given. ``refresh``
    renews every live claim now, which rewrites its comment in the current format (a
    resolver link added to the config file reaches the comments already posted)."""
    from crowsnest import ghclaims
    from crowsnest.config import gh_claims_settings
    from crowsnest.registry import is_local

    settings = gh_claims_settings(path=config)
    if alive is None:
        alive = {
            s.session_id
            for s in sessions(all_homes=True, config=config)
            if is_local(s.pid_domain)
        }
    return ghclaims.tick(
        alive,
        renew_within=settings.hours if refresh else settings.hours / 2,
        hours=settings.hours,
        repos=settings.repos,
        never=settings.never,
        resolver=settings.resolver,
        gh=gh or ghclaims.gh_api,
        store=store,
    )


def claims(
    target: str = "",
    *,
    mine: bool = False,
    recover_id: str = "",
    gh: Callable[..., Any] | None = None,
    store: MutableMapping[str, Any] | None = None,
    config: str | Path | None = None,
) -> dict:
    """Who holds what. With ``target``: GitHub's view of that issue (one read). With
    ``recover_id``: the transcript and claude.ai link of the session a public claim
    names, if one of this machine's homes has it. Otherwise this machine's own record,
    which nothing fetched: every session's claims, live first (``mine``: this one's)."""
    from crowsnest import ghclaims
    from crowsnest.config import homes as _homes

    if recover_id:
        return ghclaims.recover(recover_id, homes=[h.path for h in _homes(path=config)])
    if target:
        return ghclaims.claims_on(target, gh=gh or ghclaims.gh_api)
    found = ghclaims.local_claims(store)
    if mine:
        me = _claimer(config=config)
        found = [c for c in found if c["session_id"] == me.get("session_id")]
    found.sort(key=lambda c: not c["live"])
    return {"claims": found}


# --------------------------------------------------------------------------------------
# Cross-repository change sets (#314)


def changeset_show(
    ref: str, *, read: Callable[..., Any] | None = None, dependents=None, owners=None
) -> dict:
    """The set of changes reachable from ``ref`` (a PR URL or ``owner/name#N``) through
    ``Depends-On`` lines both ways, its landing order and its errors
    (:mod:`crowsnest.changeset`). ``ValueError`` for a ``ref`` that names no change."""
    from crowsnest import changeset

    return changeset.collect(
        ref, **_given(read=read, dependents=dependents, owners=owners)
    ).to_jdict()


def changeset_validate(
    ref: str,
    *,
    again: bool = False,
    read: Callable[..., Any] | None = None,
    dependents=None,
    owners=None,
    store: MutableMapping[str, Any] | None = None,
    run: Callable[..., Any] | None = None,
    gate_of: Callable[..., Any] | None = None,
    workspace=None,
    clone_url: Callable[..., Any] | None = None,
    head_of: Callable[..., Any] | None = None,
) -> dict:
    """Install every tree of ``ref``'s set into one environment, run each consumer's
    gate, and keep the verdict per plan (:mod:`crowsnest.changeset`)."""
    from crowsnest import changeset

    found = changeset.collect(
        ref, **_given(read=read, dependents=dependents, owners=owners)
    )
    out = changeset.validated(
        found,
        store=store,
        again=again,
        **_given(
            run=run,
            gate_of=gate_of,
            workspace=workspace,
            clone_url=clone_url,
            head_of=head_of,
        ),
    )
    return {**out, "set": found.to_jdict()}


def _given(**kw) -> dict:
    """The keyword arguments a caller gave: ``None`` leaves the callee's default."""
    return {k: v for k, v in kw.items() if v is not None}
