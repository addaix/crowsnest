"""Overlap check at dispatch: before work is handed out, say what in flight it will run into (#306).

The early conflict warning (:mod:`crowsnest.conflictwarn`, #305) answers when a change
opens as a PR. By then the work is written. This mode asks the same question one step
earlier, when a session is given the work, and puts one piece of advice on the dispatch
line.

What the work will touch (``touches=``, ordered readers ``(prompt, ctx) -> paths``)
    The ``--touches`` list (globs allowed) always; then :func:`from_brief`: the tracked
    paths the brief names (repo-relative, ``$PP/...`` or absolute into a checkout of the
    repository, a GitHub ``blob`` URL, or a file name only one tracked file has), except
    routing documents (:data:`ROUTING`), which a brief names to be *read*. An open change
    the brief links to by URL is a dependency, whatever its files.
What is in flight (``sources=``, ordered readers ``(ctx) -> items``)
    :func:`from_open_changes`: the repository's open changes, through mergeset's
    :func:`~mergeset.collide.open_changes` and :func:`~mergeset.collide.declared_overlaps`
    (the oracle for work not yet written); a live session whose checkout is on a change's
    branch is listed as its owner. :func:`from_checkouts`: what each live checkout of the
    repository changes (its branch against the default branch, and its working tree),
    once per checkout however many sessions share it. :func:`from_ledgers`: each live
    session's ``files touched`` field (:func:`crowsnest.ledger.files_touched`). The
    session that asks is never compared, nor the one being started.
The advice (:func:`advise`)
    Nothing overlaps: nothing. One open change: ``stack on <branch>`` (a fork's change:
    ``wait for #N``). One session or checkout: ``wait for <it>``. More than one:
    ``batch with <a>, <b>``, a set to land together (mergeset decides how).
The switch
    ``[dispatch_overlap]`` in the config file (:class:`crowsnest.config.DispatchOverlapSettings`):
    on by default, no fetch on ``spawn``. It is advice: :func:`check` never raises, never
    stops a spawn, and gives up at ``budget`` seconds. A brief that names no file costs
    nothing.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from crowsnest.conflictwarn import CALL_TIMEOUT, _branch_at, _repo_spec_at
from crowsnest.registry import LiveSession

#: The advice's three forms; the empty string is the fourth: nothing overlaps.
STACK, WAIT, BATCH = "stack on", "wait for", "batch with"

#: Why an item is on the list.
SHARES = "shares files"
NAMED = "named in the brief"

#: Seconds the whole check may take before the dispatch line says it ran out of time.
BUDGET = 20.0

#: File names a brief names to be read, not edited: never taken from the brief's prose
#: (``--touches`` still declares them).
ROUTING = ("CLAUDE.md", "AGENTS.md", "SKILL.md", "README*", "CHANGELOG*")

#: Path-like tokens in a brief: something with a slash, or a name with an extension.
_TOKEN = re.compile(r"[\w.@+$~-]*(?:/[\w.@+$~-]+)+|[\w@+-][\w.@+-]*\.[A-Za-z]\w{0,9}")
#: Characters a path in prose is wrapped in (``_LEAD``) or followed by (``_TRAIL``).
_LEAD = "`'\"([{<*"
_TRAIL = "`'\")]}>,;:.!?*"
_LINE = re.compile(r":\d+(?::\d+)?$")
_REPO_PART = re.compile(r"[\w.-]+(?:/[\w.-]+)?")


# --------------------------------------------------------------------------- paths


def glob_match(path: str, pattern: str) -> bool:
    """Whether ``path`` matches ``pattern``, one segment at a time: ``*`` and ``?`` stay
    inside a segment, ``**`` crosses them.

    >>> glob_match('pkg/a.py', 'pkg/*.py'), glob_match('pkg/deep/a.py', 'pkg/*.py')
    (True, False)
    >>> glob_match('pkg/deep/a.py', 'pkg/**/*.py'), glob_match('pkg/a.py', 'pkg/**/*.py')
    (True, True)
    >>> glob_match('a.py', 'a.py'), glob_match('docs/x', '**')
    (True, True)
    """
    if path == pattern:
        return True
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.fullmatch("".join(out), path) is not None


def _is_glob(pattern: str) -> bool:
    return any(c in pattern for c in "*?")


def expand(patterns: Iterable[str], tracked: Iterable[str]) -> list[str]:
    """``patterns`` with each glob replaced by the tracked files it matches; a plain path
    is kept as it is (a file the work will create is not tracked yet).

    >>> expand(['pkg/*.py', './new.py'], ['pkg/a.py', 'pkg/b.py', 'pkg/x/c.py', 'c.py'])
    ['pkg/a.py', 'pkg/b.py', 'new.py']
    """
    tracked = list(tracked)
    out: dict[str, None] = {}
    for pattern in patterns:
        pattern = pattern.strip().removeprefix("./")
        if not pattern:
            continue
        if _is_glob(pattern):
            out.update(dict.fromkeys(p for p in tracked if glob_match(p, pattern)))
        else:
            out[pattern] = None
    return list(out)


def shared(wanted: Iterable[str], theirs: Iterable[str]) -> list[str]:
    """The paths of ``wanted`` that ``theirs`` touches; ``theirs`` may hold globs.

    >>> shared(['a/x.py', 'a/b/y.py', 'c.py'], ['a/*.py', 'c.py'])
    ['a/x.py', 'c.py']
    """
    theirs = list(theirs)
    return [w for w in wanted if any(glob_match(w, t) for t in theirs)]


def tracked_tail(token: str, tracked: Iterable[str], markers: Iterable[str]) -> str:
    """The tracked path ``token`` ends with, when what comes before it names the
    repository (one of ``markers``, its name or its checkout's folder); else ``''``.

    This reads ``$PP/t/repo/pkg/a.py``, an absolute path into any checkout of the
    repository (a worktree's or the main one), and ``github.com/o/repo/blob/main/pkg/a.py``.

    >>> tracked_tail('$PP/t/widget/pkg/a.py', ['pkg/a.py'], ['widget'])
    'pkg/a.py'
    >>> tracked_tail('/elsewhere/pkg/a.py', ['pkg/a.py'], ['widget'])
    ''
    """
    paths = set(tracked)
    markers = {m for m in markers if m}
    parts = token.split("/")
    for i in range(1, len(parts)):
        tail = "/".join(parts[i:])
        if tail in paths and markers & set(parts[:i]):
            return tail
    return ""


def files_named(
    text: str,
    tracked: Iterable[str],
    *,
    markers: Iterable[str] = (),
    skip: Iterable[str] = ROUTING,
) -> list[str]:
    """The tracked files ``text`` names, in the order it names them.

    A token counts when it is a tracked path (repo-relative, ``./``-led, with a ``:line``
    after it, or under a prefix that names the repository: :func:`tracked_tail`), or a
    bare file name that exactly one tracked file has. A name two files share says nothing
    about which. A file whose name matches ``skip`` is left out.

    >>> tracked = ['pkg/lander.py', 'pkg/cadence.py', 'a/util.py', 'b/util.py',
    ...            'docs/guide.md', 'README.md', '.claude/CLAUDE.md']
    >>> files_named('Edit `pkg/lander.py:120`, not cadence.py or util.py; see ./docs/guide.md.', tracked)
    ['pkg/lander.py', 'pkg/cadence.py', 'docs/guide.md']
    >>> files_named('Read .claude/CLAUDE.md and README.md, then $PP/t/r/pkg/lander.py', tracked, markers=['r'])
    ['pkg/lander.py']
    """
    paths = set(tracked)
    by_name: dict[str, list[str]] = {}
    for path in paths:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    markers = list(markers)
    skip = list(skip)
    found: dict[str, None] = {}
    for token in _TOKEN.findall(text or ""):
        token = _LINE.sub("", token.lstrip(_LEAD).rstrip(_TRAIL)).rstrip(_TRAIL)
        token = token.removeprefix("./")
        if token in paths:
            path = token
        elif "/" in token:
            path = tracked_tail(token, paths, markers)
        else:
            path = by_name[token][0] if len(by_name.get(token, ())) == 1 else ""
        name = path.rsplit("/", 1)[-1]
        if path and not any(glob_match(name, s) for s in skip):
            found[path] = None
    return list(found)


def ledger_path(row: str, repo_spec: str) -> tuple[bool, str]:
    """One ``files touched`` row as ``(names a repository, path in this one or '')``.

    ``repo:path`` and ``owner/name:path`` name a repository; a ``:line`` after the path
    and a ``./`` before it are not part of it.

    >>> [ledger_path(r, 'acme/widget') for r in
    ...  ['a.py', 'pkg/a.py:120', './a.py', 'widget:b.py', 'acme/widget:c.py', 'other:d.py']]
    [(False, 'a.py'), (False, 'pkg/a.py'), (False, 'a.py'), (True, 'b.py'), (True, 'c.py'), (True, '')]
    """
    path = _LINE.sub("", row.strip()).removeprefix("./")
    left, sep, rest = path.partition(":")
    if not sep or not _REPO_PART.fullmatch(left):
        return False, path
    spec = repo_spec.lower()
    here = left.lower() in (spec, spec.split("/", 1)[-1])
    return True, rest.removeprefix("./") if here else ""


# --------------------------------------------------------------------------- git


def _run(argv: Sequence[str], cwd: str | None = None) -> str:
    try:
        done = subprocess.run(
            list(argv),
            cwd=cwd or None,
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def repo_root(directory: str) -> str:
    """The top of the git checkout ``directory`` is in, or ``''``."""
    return _run(["git", "-C", directory, "rev-parse", "--show-toplevel"]).strip()


def tracked_files(root: str) -> list[str]:
    """The files git tracks in the checkout at ``root``."""
    return [line for line in _run(["git", "-C", root, "ls-files"]).splitlines() if line]


def _default_base(cwd: str) -> str:
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        if _run(["git", "-C", cwd, "rev-parse", "--verify", "--quiet", ref]).strip():
            return ref
    return ""


def session_changed_files(cwd: str) -> list[str]:
    """What a checkout changes: its branch against the default branch, and every
    uncommitted path (new files in new folders one by one), relative to its top."""
    paths: dict[str, None] = {}
    base = _default_base(cwd)
    if base:
        diff = _run(["git", "-C", cwd, "diff", "--name-only", f"{base}...HEAD"])
        paths.update(dict.fromkeys(diff.splitlines()))
    status = _run(
        [
            "git",
            "-C",
            cwd,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--no-renames",
        ]
    )
    for entry in status.split("\0"):
        if len(entry) > 3:
            paths[entry[3:]] = None
    return [p for p in paths if p]


# --------------------------------------------------------------------------- context


@dataclass
class Context:
    """What one check knows: the repository, the work's files, and the live sessions."""

    root: str
    repo_spec: str
    tracked: tuple
    wanted: tuple = ()
    named: tuple = ()
    fetch: bool = False
    #: The live sessions compared: neither the one asking nor the one being started.
    sessions: tuple = ()
    #: cwd -> (repo spec, branch), read once per directory.
    checkouts: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)

    @property
    def repo_name(self) -> str:
        """The repository's name without its owner."""
        return self.repo_spec.split("/", 1)[-1]

    @property
    def markers(self) -> tuple:
        """The words a brief uses for this repository: its name and its folder's name."""
        return (self.repo_name, os.path.basename(self.root))

    def here(self, session: LiveSession) -> bool:
        """Whether ``session`` works in a checkout of this repository."""
        spec, _ = self.checkouts.get(session.cwd, ("", ""))
        return spec == self.repo_spec.lower()

    def branch(self, session: LiveSession) -> str:
        """The branch ``session``'s checkout is on, or ``""``."""
        return self.checkouts.get(session.cwd, ("", ""))[1]


# --------------------------------------------------------------------------- touches


def from_brief(prompt: str, ctx: Context) -> list[str]:
    """The tracked files the brief names (:func:`files_named`)."""
    return files_named(prompt, ctx.tracked, markers=ctx.markers)


#: The default ``touches=``: what the work touches, besides ``--touches``.
DFLT_TOUCHES = (from_brief,)


# --------------------------------------------------------------------------- sources


def _open_changes(repo_spec: str, root: str, *, fetch: bool):
    from mergeset.base import CapabilityError
    from mergeset.collide import open_changes

    try:
        return open_changes(repo_spec, repo=root, fetch=fetch, timeout=CALL_TIMEOUT)
    except CapabilityError:
        if not fetch:
            raise
        # The fetch failed (offline, a locked ref): compare the heads already here.
        return open_changes(repo_spec, repo=root, fetch=False, timeout=CALL_TIMEOUT)


def _overlaps_of(root: str, files: Sequence[str], changes):
    from mergeset.collide import declared_overlaps

    return declared_overlaps(root, files, changes)


def from_open_changes(
    ctx: Context,
    *,
    changes_of: Callable[..., list] = _open_changes,
    overlaps_of: Callable[..., Sequence] = _overlaps_of,
) -> list[dict]:
    """The open changes that share files with the work, or that the brief links to; each
    with the live sessions whose checkout is on its branch."""
    try:
        changes = list(changes_of(ctx.repo_spec, ctx.root, fetch=ctx.fetch))
    except Exception as exc:  # noqa: BLE001 -- gh missing, offline, mergeset absent
        ctx.notes.append(f"open changes not read: {exc}")
        return []
    found = (
        {c.other: c for c in overlaps_of(ctx.root, list(ctx.wanted), changes)}
        if ctx.wanted
        else {}
    )
    items = []
    for change in changes:
        meta = dict(change.meta)
        hit = found.get(change.id)
        if not hit and meta.get("number") not in ctx.named:
            continue
        branch = meta.get("head_ref") or ""
        fork = bool(meta.get("cross_repository")) or not branch
        fork = fork or branch == meta.get("base_ref")
        items.append(
            {
                "kind": "change",
                "label": f"#{meta.get('number')}" if fork else branch,
                "fork": fork,
                "branch": branch,
                "why": SHARES if hit else NAMED,
                "shared": list(hit.shared) if hit else [],
                "number": meta.get("number"),
                "url": meta.get("url"),
                "sessions": (
                    []
                    if fork
                    else [
                        s.label
                        for s in ctx.sessions
                        if ctx.here(s) and ctx.branch(s) == branch
                    ]
                ),
            }
        )
    return items


def from_checkouts(
    ctx: Context, *, session_files: Callable[[str], list[str]] = session_changed_files
) -> list[dict]:
    """Each live checkout of the repository that changes the work's files, once however
    many sessions share it: its branch against the default branch, and its working tree."""
    by_cwd: dict[str, list[LiveSession]] = {}
    for session in ctx.sessions:
        if ctx.here(session):
            by_cwd.setdefault(session.cwd, []).append(session)
    items = []
    for cwd, sessions in by_cwd.items():
        try:
            common = shared(ctx.wanted, session_files(cwd))
        except Exception:  # noqa: BLE001 -- one unreadable checkout is a note
            ctx.notes.append(f"{cwd}: checkout not read")
            continue
        if not common:
            continue
        labels = [s.label for s in sessions]
        items.append(
            {
                "kind": "session",
                "label": labels[0]
                if len(labels) == 1
                else f"the checkout {os.path.basename(cwd)} ({', '.join(labels)})",
                "sessions": labels,
                "branch": ctx.branch(sessions[0]),
                "why": SHARES,
                "shared": common,
            }
        )
    return items


def _ledger_field(name: str) -> str:
    from crowsnest.ledger import read_ledger

    return read_ledger(name)["fields"]["files_touched"]


def from_ledgers(
    ctx: Context, *, ledger_of: Callable[[str], str] = _ledger_field
) -> list[dict]:
    """Each live session whose ledger says it touches the work's files. A plain row counts
    for a session in a checkout of this repository; ``repo:path`` from any checkout."""
    from crowsnest.ledger import files_touched

    items = []
    for session in ctx.sessions:
        if not session.name:
            continue
        try:
            rows = files_touched(ledger_of(session.name))
        except Exception:  # noqa: BLE001 -- one unreadable ledger is a note
            ctx.notes.append(f"{session.label}: ledger not read")
            continue
        theirs = []
        for row in rows:
            named, path = ledger_path(row["path"], ctx.repo_spec)
            if path and (named or ctx.here(session)):
                theirs.append(
                    path
                    if path in ctx.tracked or _is_glob(path)
                    else tracked_tail(path, ctx.tracked, ctx.markers) or path
                )
        common = shared(ctx.wanted, theirs)
        if common:
            items.append(
                {
                    "kind": "session",
                    "label": session.label,
                    "sessions": [session.label],
                    "branch": ctx.branch(session),
                    "why": SHARES,
                    "shared": common,
                }
            )
    return items


#: The default ``sources=``: what is in flight, read in this order.
DFLT_SOURCES = (from_open_changes, from_checkouts, from_ledgers)


def join(items: Iterable[Mapping]) -> list[dict]:
    """One item per thing in flight: a session item whose sessions all own one change on
    the list goes into that change; two items with one label become one.

    >>> join([{'kind': 'change', 'label': 'x', 'sessions': ['a'], 'shared': ['p']},
    ...       {'kind': 'session', 'label': 'a', 'sessions': ['a'], 'shared': ['q']},
    ...       {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['p']},
    ...       {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['q']}])
    [{'kind': 'change', 'label': 'x', 'sessions': ['a'], 'shared': ['p', 'q']}, {'kind': 'session', 'label': 'b', 'sessions': ['b'], 'shared': ['p', 'q']}]
    """
    out: list[dict] = []
    by_label: dict[str, dict] = {}
    owner: dict[str, dict] = {}
    for item in items:
        item = dict(item)
        target = by_label.get(item["label"])
        if target is None and item["kind"] == "session":
            sessions = item.get("sessions") or ()
            owners = {id(owner[s]) for s in sessions if s in owner}
            if sessions and len(owners) == 1 and all(s in owner for s in sessions):
                target = owner[sessions[0]]
        if target is not None:
            target["shared"] = list(dict.fromkeys([*target["shared"], *item["shared"]]))
            continue
        out.append(item)
        by_label[item["label"]] = item
        if item["kind"] == "change":
            for session in item.get("sessions", ()):
                owner[session] = item
    return out


# --------------------------------------------------------------------------- advice


def advise(items: Sequence[Mapping]) -> str:
    """The dispatch line's advice for the overlapping ``items`` (see the module).

    >>> advise([])
    ''
    >>> advise([{'kind': 'change', 'label': 'feat-x'}])
    'stack on feat-x'
    >>> advise([{'kind': 'change', 'label': '#4', 'fork': True}])
    'wait for #4'
    >>> advise([{'kind': 'session', 'label': 'parser'}])
    'wait for parser'
    >>> advise([{'kind': 'change', 'label': 'feat-x'}, {'kind': 'session', 'label': 'parser'}])
    'batch with feat-x, parser'
    """
    if not items:
        return ""
    if len(items) > 1:
        return f"{BATCH} {', '.join(i['label'] for i in items)}"
    item = items[0]
    stacks = item["kind"] == "change" and not item.get("fork")
    return f"{STACK if stacks else WAIT} {item['label']}"


def _caller() -> dict:
    from crowsnest.lineage import current_session

    return current_session()


def _live_sessions() -> list[LiveSession]:
    from crowsnest.guard import _local_sessions
    from crowsnest.registry import pid_alive

    return _local_sessions(home=None, config=None, is_alive=pid_alive)


def _pr_numbers_named(text: str, repo_spec: str) -> list[int]:
    """The PRs of ``repo_spec`` that ``text`` links to by URL.

    >>> _pr_numbers_named('after https://github.com/o/r/pull/12 and o/x/pull/3', 'o/r')
    [12]
    """
    pattern = re.compile(
        r"github\.com/" + re.escape(repo_spec) + r"/pull/(\d+)", re.IGNORECASE
    )
    return list(dict.fromkeys(int(n) for n in pattern.findall(text or "")))


def check(
    cwd: str,
    *,
    files: Iterable[str] = (),
    prompt: str = "",
    name: str = "",
    fetch: bool = False,
    budget: float = BUDGET,
    touches: Sequence[Callable[[str, Context], Iterable[str]]] = DFLT_TOUCHES,
    sources: Sequence[Callable[[Context], Iterable[Mapping]]] = DFLT_SOURCES,
    sessions: Iterable[LiveSession] | None = None,
    caller: Mapping | None = None,
    repo_of: Callable[[str], str] = _repo_spec_at,
    branch_of: Callable[[str], str] = _branch_at,
    root_of: Callable[[str], str] = repo_root,
    tracked_of: Callable[[str], list[str]] = tracked_files,
) -> dict:
    """What the work to be dispatched in ``cwd`` overlaps; JSON-able, never raises.

    ``files`` are declared paths (``--touches``, globs allowed), ``prompt`` the brief,
    ``name`` the session to be started; ``caller`` (default: the session running this,
    :func:`crowsnest.lineage.current_session`) is not compared either. ``touches`` and
    ``sources`` are the ordered readers the module describes. Past ``budget`` seconds the
    check is abandoned (its thread runs on as a daemon) and ``skipped`` says so.

    The result: ``advice`` (:func:`advise`), ``items`` (each with ``kind``, ``label``,
    ``why``, ``shared``, ``sessions``; a change's ``number``/``url``/``fork``),
    ``files`` (what was compared), ``skipped`` (why nothing was) and ``notes`` (what could
    not be read).
    """
    result: dict = {
        "repo": "",
        "files": [],
        "advice": "",
        "items": [],
        "skipped": "",
        "notes": [],
    }

    def run():
        try:
            _check(
                result,
                cwd,
                files=files,
                prompt=prompt,
                name=name,
                fetch=fetch,
                touches=touches,
                sources=sources,
                sessions=sessions,
                caller=caller,
                repo_of=repo_of,
                branch_of=branch_of,
                root_of=root_of,
                tracked_of=tracked_of,
            )
        except Exception as exc:  # noqa: BLE001 -- advice must never stop a dispatch
            result.update(advice="", items=[], skipped=f"check failed: {exc}")

    worker = threading.Thread(target=run, name="crowsnest-overlap", daemon=True)
    worker.start()
    worker.join(budget)
    if worker.is_alive():
        return {
            **result,
            "advice": "",
            "items": [],
            "skipped": f"out of time ({budget:.0f}s)",
        }
    return result


def _check(
    result,
    cwd,
    *,
    files,
    prompt,
    name,
    fetch,
    touches,
    sources,
    sessions,
    caller,
    repo_of,
    branch_of,
    root_of,
    tracked_of,
):
    root = root_of(cwd) if cwd else ""
    if not root:
        result["skipped"] = "not a git checkout"
        return
    repo_spec = repo_of(root)
    if not repo_spec:
        result["skipped"] = "no GitHub origin"
        return
    result["repo"] = repo_spec
    ctx = Context(root=root, repo_spec=repo_spec, tracked=tuple(tracked_of(root)))
    wanted = list(files)
    for reader in touches:
        wanted += list(reader(prompt, ctx))
    ctx.wanted = tuple(expand(wanted, ctx.tracked))
    ctx.named = tuple(_pr_numbers_named(prompt, repo_spec))
    result["files"] = list(ctx.wanted)
    if not ctx.wanted and not ctx.named:
        result["skipped"] = "the brief names no file"
        return

    me = _caller() if caller is None else caller
    left_out_ids = {me.get("session_id")} - {"", None}
    left_out_names = {name, me.get("name")} - {"", None}
    ctx.fetch = fetch
    ctx.notes = result["notes"]
    ctx.sessions = tuple(
        s
        for s in (_live_sessions() if sessions is None else sessions)
        if s.session_id not in left_out_ids and s.name not in left_out_names
    )
    for session in ctx.sessions:
        if session.cwd and session.cwd not in ctx.checkouts:
            spec = repo_of(session.cwd).lower()
            ctx.checkouts[session.cwd] = (
                spec,
                branch_of(session.cwd) if spec == repo_spec.lower() else "",
            )
    found: list[Mapping] = []
    for source in sources:
        found += list(source(ctx))
    result["items"] = join(found)
    result["advice"] = advise(result["items"])


def line(result: Mapping) -> str:
    """The dispatch line's text for ``result``: ``''`` when there is nothing to say.

    >>> line({'advice': 'stack on feat-x', 'items': [{'kind': 'change', 'label': 'feat-x',
    ...     'why': 'shares files', 'shared': ['a.py'], 'number': 3, 'sessions': ['w1']}]})
    'overlap: stack on feat-x  (#3 feat-x, worked by w1: a.py)'
    """
    if not result.get("advice"):
        return ""
    parts = []
    for item in result.get("items", ()):
        head = item["label"]
        if item.get("number") and not item.get("fork"):
            head = f"#{item['number']} {head}"
        if item["kind"] == "change" and item.get("sessions"):
            head += f", worked by {', '.join(item['sessions'])}"
        what = ", ".join(item.get("shared") or ()) or item.get("why", "")
        parts.append(f"{head}: {what}")
    return f"overlap: {result['advice']}  ({'; '.join(parts)})"
