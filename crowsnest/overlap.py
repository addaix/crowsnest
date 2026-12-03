"""Overlap check at dispatch: before work is handed out, say what in flight it will run into (#306).

The early conflict warning (:mod:`crowsnest.conflictwarn`, #305) answers when a change
opens as a PR. By then the work is written. This mode asks the same question one step
earlier, when a session is given the work: the files the brief names (and those
``--touches`` declares) are compared with the work already in flight, and the dispatch
line carries one piece of advice.

What is in flight
    The repository's open changes (mergeset's :func:`~mergeset.collide.open_changes` and
    :func:`~mergeset.collide.declared_overlaps`, the oracle for work not yet written),
    and the live sessions: the files their branch and working tree change, for a session
    whose checkout is of this repository, and the ``files touched`` field of every live
    session's ledger (:func:`crowsnest.ledger.files_touched`). A session on the branch of
    an open change is that change's owner, not a second item.
What the work will touch
    Paths the brief names that the repository has (a repo-relative path, or a file name
    that only one tracked file has), the ``--touches`` list (globs allowed), and open
    changes the brief links to by URL: a named change is a dependency, whatever its files.
The advice (:func:`advise`)
    Nothing in flight overlaps: nothing. One open change: ``stack on <branch>``. One
    session with no change open yet: ``wait for <session>``. More than one:
    ``batch with <a>, <b>``, a set to land together (mergeset decides how).
The switch
    ``[dispatch_overlap] enabled`` in the config file (on by default:
    :class:`crowsnest.config.DispatchOverlapSettings`). A brief that names no file costs
    nothing. It is advice: :func:`check` never raises and never stops a spawn.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence

from crowsnest.conflictwarn import CALL_TIMEOUT, _branch_at, _repo_spec_at
from crowsnest.registry import LiveSession

#: The advice's three forms; the empty string is the fourth: nothing overlaps.
STACK, WAIT, BATCH = "stack on", "wait for", "batch with"

#: Why an item is on the list.
SHARES = "shares files"
NAMED = "named in the brief"

#: Path-like tokens in a brief: something with a slash, or a name with an extension.
_TOKEN = re.compile(r"[\w.@+-]*(?:/[\w.@+-]+)+|[\w@+-][\w.@+-]*\.[A-Za-z]\w{0,9}")

#: Characters a path in prose is wrapped in (``_LEAD``) or followed by (``_TRAIL``).
_LEAD = "`'\"([{<*"
_TRAIL = "`'\")]}>,;:.!?*"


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


def files_named(text: str, tracked: Iterable[str], *, root: str = "") -> list[str]:
    """The tracked files ``text`` names, in the order it names them.

    A token counts when it is a tracked path (repo-relative, ``./``-led, absolute under
    ``root``, or with a ``:line`` after it), or a bare file name that exactly one tracked
    file has. A name two files share says nothing about which.

    >>> tracked = ['pkg/lander.py', 'pkg/cadence.py', 'a/util.py', 'b/util.py', 'README.md']
    >>> files_named('Edit `pkg/lander.py:120`, not cadence.py or util.py; see ./README.md.', tracked)
    ['pkg/lander.py', 'pkg/cadence.py', 'README.md']
    >>> files_named('see /src/r/pkg/lander.py', tracked, root='/src/r')
    ['pkg/lander.py']
    """
    paths = set(tracked)
    by_name: dict[str, list[str]] = {}
    for path in paths:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)
    prefix = root.rstrip("/") + "/" if root else ""
    found: dict[str, None] = {}
    for token in _TOKEN.findall(text or ""):
        token = token.lstrip(_LEAD).rstrip(_TRAIL)
        token = re.sub(r":\d+(?::\d+)?$", "", token).rstrip(_TRAIL)
        if prefix and token.startswith(prefix):
            token = token[len(prefix) :]
        token = token.removeprefix("./")
        if token in paths:
            found[token] = None
        elif "/" not in token and len(by_name.get(token, ())) == 1:
            found[by_name[token][0]] = None
    return list(found)


def expand(patterns: Iterable[str], tracked: Iterable[str]) -> list[str]:
    """``patterns`` with each glob replaced by the tracked files it matches; a plain path
    is kept as it is (a file the work will create is not tracked yet).

    >>> expand(['pkg/*.py', 'new.py'], ['pkg/a.py', 'pkg/b.py', 'c.py'])
    ['pkg/a.py', 'pkg/b.py', 'new.py']
    """
    tracked = list(tracked)
    out: dict[str, None] = {}
    for pattern in patterns:
        pattern = pattern.strip().removeprefix("./")
        if not pattern:
            continue
        if any(c in pattern for c in "*?["):
            out.update(dict.fromkeys(fnmatch.filter(tracked, pattern)))
        else:
            out[pattern] = None
    return list(out)


def shared(wanted: Iterable[str], theirs: Iterable[str]) -> list[str]:
    """The paths of ``wanted`` that ``theirs`` touches; ``theirs`` may hold globs.

    >>> shared(['a/x.py', 'b.py', 'c.py'], ['a/*.py', 'c.py'])
    ['a/x.py', 'c.py']
    """
    theirs = list(theirs)
    return [w for w in wanted if any(w == t or fnmatch.fnmatchcase(w, t) for t in theirs)]


def ledger_paths(value: str, repo_name: str, *, own: bool = True) -> list[str]:
    """The paths in a ``files touched`` field that are in the repository ``repo_name``.

    A ``repo:path`` row counts only for that repository. A plain row is in the session's
    own repository: it counts when ``own`` (the session's checkout is of this one).

    >>> field = '- a.py\\n- crowsnest:b.py  [also: x]\\n- other:c.py'
    >>> ledger_paths(field, 'crowsnest'), ledger_paths(field, 'crowsnest', own=False)
    (['a.py', 'b.py'], ['b.py'])
    """
    from crowsnest.ledger import files_touched

    out = []
    for row in files_touched(value):
        repo, sep, rest = row["path"].partition(":")
        if not sep:
            if own:
                out.append(row["path"])
        elif repo == repo_name:
            out.append(rest)
    return out


def session_changed_files(cwd: str) -> list[str]:
    """What a session's checkout changes: its branch against the default branch, and its
    uncommitted paths (relative to the checkout's top)."""
    base = _run(["git", "-C", cwd, "rev-parse", "--abbrev-ref", "origin/HEAD"]).strip()
    paths: dict[str, None] = {}
    if base:
        diff = _run(["git", "-C", cwd, "diff", "--name-only", f"{base}...HEAD"])
        paths.update(dict.fromkeys(diff.splitlines()))
    status = _run(["git", "-C", cwd, "status", "--porcelain", "--no-renames"])
    for line in status.splitlines():
        if len(line) > 3:
            paths[line[3:].strip().strip('"')] = None
    return [p for p in paths if p]


def _open_changes(repo_spec: str, root: str, *, fetch: bool):
    from mergeset.collide import open_changes

    return open_changes(repo_spec, repo=root, fetch=fetch, timeout=CALL_TIMEOUT)


def _overlaps_of(root: str, files: Sequence[str], changes):
    from mergeset.collide import declared_overlaps

    return declared_overlaps(root, files, changes)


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


def advise(items: Sequence[Mapping]) -> str:
    """The dispatch line's advice for the overlapping ``items`` (see the module).

    >>> advise([])
    ''
    >>> advise([{'kind': 'change', 'label': 'feat-x'}])
    'stack on feat-x'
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
    return f"{STACK if item['kind'] == 'change' else WAIT} {item['label']}"


def check(
    cwd: str,
    *,
    files: Iterable[str] = (),
    prompt: str = "",
    name: str = "",
    fetch: bool = True,
    sessions: Iterable[LiveSession] | None = None,
    changes_of: Callable[..., list] = _open_changes,
    overlaps_of: Callable[..., Sequence] = _overlaps_of,
    session_files: Callable[[str], list[str]] = session_changed_files,
    ledger_of: Callable[[str], str] | None = None,
    repo_of: Callable[[str], str] = _repo_spec_at,
    branch_of: Callable[[str], str] = _branch_at,
    root_of: Callable[[str], str] = repo_root,
    tracked_of: Callable[[str], list[str]] = tracked_files,
) -> dict:
    """What the work to be dispatched in ``cwd`` overlaps; JSON-able, never raises.

    ``files`` are declared paths (``--touches``, globs allowed), ``prompt`` the brief,
    ``name`` the session to be started (left out of the sessions compared). The result:
    ``advice`` (see :func:`advise`), ``items`` (each with ``kind``, ``label``, ``why``,
    ``shared`` and, for a change, ``number``/``url``/``sessions``), ``files`` (what was
    compared), ``skipped`` (why nothing was compared) and ``notes`` (what could not be
    read).
    """
    result: dict = {
        "repo": "",
        "files": [],
        "advice": "",
        "items": [],
        "skipped": "",
        "notes": [],
    }
    try:
        return _check(
            result,
            cwd,
            files=files,
            prompt=prompt,
            name=name,
            fetch=fetch,
            sessions=sessions,
            changes_of=changes_of,
            overlaps_of=overlaps_of,
            session_files=session_files,
            ledger_of=ledger_of,
            repo_of=repo_of,
            branch_of=branch_of,
            root_of=root_of,
            tracked_of=tracked_of,
        )
    except Exception as exc:  # noqa: BLE001 -- advice must never stop a dispatch
        result["skipped"] = f"check failed: {exc}"
        return result


def _check(
    result,
    cwd,
    *,
    files,
    prompt,
    name,
    fetch,
    sessions,
    changes_of,
    overlaps_of,
    session_files,
    ledger_of,
    repo_of,
    branch_of,
    root_of,
    tracked_of,
):
    root = root_of(cwd) if cwd else ""
    if not root:
        result["skipped"] = "not a git checkout"
        return result
    repo_spec = repo_of(root)
    if not repo_spec:
        result["skipped"] = "no GitHub origin"
        return result
    result["repo"] = repo_spec
    repo_name = repo_spec.split("/", 1)[1]
    tracked = tracked_of(root)
    wanted = expand([*files, *files_named(prompt, tracked, root=root)], tracked)
    named = _pr_numbers_named(prompt, repo_spec)
    result["files"] = wanted
    if not wanted and not named:
        result["skipped"] = "the brief names no file"
        return result

    items: list[dict] = []
    by_branch: dict[str, dict] = {}
    try:
        changes = list(changes_of(repo_spec, root, fetch=fetch))
    except Exception as exc:  # noqa: BLE001 -- gh missing, offline, mergeset absent
        changes = []
        result["notes"].append(f"open changes not read: {exc}")
    found = {c.other: c for c in overlaps_of(root, wanted, changes)} if wanted else {}
    for change in changes:
        meta = dict(change.meta)
        hit = found.get(change.id)
        is_named = meta.get("number") in named
        if not hit and not is_named:
            continue
        branch = meta.get("head_ref") or change.id
        item = {
            "kind": "change",
            "label": branch,
            "why": SHARES if hit else NAMED,
            "shared": list(hit.shared) if hit else [],
            "number": meta.get("number"),
            "url": meta.get("url"),
            "sessions": [],
        }
        items.append(item)
        if not meta.get("cross_repository") and branch != meta.get("base_ref"):
            by_branch[branch] = item

    if ledger_of is None:
        from crowsnest.ledger import read_ledger

        def ledger_of(session_name):
            return read_ledger(session_name)["fields"]["files_touched"]

    live = list(_live_sessions() if sessions is None else sessions)
    repos: dict[str, tuple[str, str]] = {}
    for session in live:
        if name and session.name == name:
            continue
        here = False
        branch = ""
        if session.cwd:
            if session.cwd not in repos:
                spec = repo_of(session.cwd).lower()
                repos[session.cwd] = (
                    spec,
                    branch_of(session.cwd) if spec == repo_spec.lower() else "",
                )
            spec, branch = repos[session.cwd]
            here = spec == repo_spec.lower()
        if here and branch in by_branch:
            by_branch[branch]["sessions"].append(session.label)
            continue
        theirs: list[str] = []
        try:
            field = ledger_of(session.name) if session.name else ""
        except Exception:  # noqa: BLE001 -- one unreadable ledger is not the check
            field = ""
        if here:
            theirs += ledger_paths(field, repo_name)
            if wanted:
                try:
                    theirs += session_files(session.cwd)
                except Exception:  # noqa: BLE001
                    result["notes"].append(f"{session.label}: checkout not read")
        else:
            theirs += ledger_paths(field, repo_name, own=False)
        common = shared(wanted, theirs)
        if common:
            items.append(
                {
                    "kind": "session",
                    "label": session.label,
                    "why": SHARES,
                    "shared": common,
                    "branch": branch,
                }
            )
    result["items"] = items
    result["advice"] = advise(items)
    return result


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
        head = (
            f"#{item['number']} {item['label']}" if item.get("number") else item["label"]
        )
        if item.get("sessions"):
            head += f", worked by {', '.join(item['sessions'])}"
        what = ", ".join(item.get("shared") or ()) or item.get("why", "")
        parts.append(f"{head}: {what}")
    return f"overlap: {result['advice']}  ({'; '.join(parts)})"
