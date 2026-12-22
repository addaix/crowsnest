"""Which repositories a session changes besides the one it was started in (#387).

A session's working folder says where it began. One started in a folder that holds many
repositories, or in a shared checkout and working in a worktree elsewhere, changes others,
and nothing on the roster says so. Its transcript does: the result of every edit names the
file, and a commit is a shell command that runs somewhere (:meth:`crowsnest.ownwork.Command
.part_cwds` reads where). :func:`repos_changed` gives those repositories, each with the last
time.

Read as :mod:`crowsnest.increments` reads: a transcript once, then what was appended to it.
Kept under ``<data dir>/edits/``: repository addresses and times, never a file's name, a
command or a word. A folder is looked up when its line is first read, so a worktree
removed since still counts; one already gone by then does not. A file changed by a shell
command and never committed is not seen.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

from crowsnest.increments import facts_of, instant

#: The version of what is kept. Bump it with :func:`_taken`: every transcript is read again.
CACHE_VERSION = 1

#: What a line must hold to be decoded: an edit's result, or a call that commits.
_MARKS = (b'"structuredPatch"', b"commit")

#: What may stand before a command of a line and change nothing about where it runs.
_LEAD = r"(?:[\s({]|(?:then|do|else|env)\s|\w+=\S*\s)*"

#: A command that makes a commit, and the ``-C`` folder it makes it in. Each option can be
#: read in one way only, so a line of many options is not tried in every combination.
_COMMITS = re.compile(
    _LEAD + r"git(?:\s+(?:-C\s+(?P<folder>\"[^\"]*\"|'[^']*'|[^\s\"'-]\S*)|-c\s+[^\s-]\S*"
    r"|(?!-[Cc]\s)--?\w[\w-]*(?:=\S+)?))*"
    r"\s+commit(?![\w-])(?!.*\s--(?:dry-run|help)\b)",
    re.DOTALL,
)

#: A command that moves the shell, and where to.
_MOVES = re.compile(_LEAD + r"(?:cd|pushd)\s+(?P<to>\"[^\"]*\"|'[^']*'|[^\s\"']+)")

#: The longest command looked into, the longest path a folder may have, and how many times
#: a command may move. Past any of them it is no command a person or an agent wrote, and reading it would cost more than it tells.
_LONGEST_COMMAND = 100_000
_LONGEST_PATH = 4096
_MOST_MOVES = 100

#: The kind of fact kept: ``{repository url: last time}``.
_KIND = "changed"


def dflt_cache_dir() -> Path:
    """``<data dir>/edits``: one JSON file per transcript read."""
    from crowsnest.paths import data_dir

    return data_dir() / "edits"


def folders_in(record: Mapping) -> set[str]:
    """The folders one transcript record changes something in: a finished edit's, and
    those a ``git commit`` runs in.

    >>> folders_in({"toolUseResult": {"filePath": "/w/lib/a.py", "structuredPatch": []}})
    {'/w/lib'}
    >>> folders_in({"toolUseResult": {"file": {"filePath": "/w/lib/a.py"}}})
    set()
    >>> call = {"type": "tool_use", "input": {"command": "cd /w/app && git commit -m x"}}
    >>> [Path(f).name for f in folders_in({"cwd": "/w", "message": {"content": [call]}})]
    ['app']
    """
    done = record.get("toolUseResult")
    if isinstance(done, Mapping) and "structuredPatch" in done:
        path = done.get("filePath")
        return {os.path.dirname(path)} if isinstance(path, str) and path else set()
    message = record.get("message")
    content = message.get("content") if isinstance(message, Mapping) else None
    cwd = record.get("cwd") if isinstance(record.get("cwd"), str) else ""
    found = set()
    for call in content if isinstance(content, list) else ():
        given = call.get("input") if isinstance(call, Mapping) else None
        said = given.get("command") if isinstance(given, Mapping) else None
        if isinstance(said, str) and "commit" in said:
            found |= _committed_in(said, cwd)
    return found - {""}


def _committed_in(said: str, cwd: str) -> set[str]:
    """The folders a shell command makes commits in. A folder that only the shell knows
    (``cd "$W"``) is not guessed: a commit made there is left out.

    >>> [Path(f).name for f in _committed_in("cd /w/app && git add -A\\ngit commit -m x", "/w")]
    ['app']
    >>> _committed_in('cd "$W" && git commit -m x', "/w")
    set()
    """
    from crowsnest.ownwork import Command, split_parts, without_heredocs

    if len(said) > _LONGEST_COMMAND:
        return set()
    command, here, found, moves = Command(said, cwd), cwd, set(), 0
    # split as one text, not line by line: a quoted message may hold lines of its own
    for part in split_parts(without_heredocs(said)):
        if moved := _MOVES.match(part):
            moves += 1
            if moves > _MOST_MOVES:
                break
            here = command._resolve(moved["to"].strip("\"'"), here) or ""
        elif made := _COMMITS.match(part):
            named = (made["folder"] or "").strip("\"'")
            found.add((command._resolve(named, here) or "") if named else here)
    return found - {""}


def repo_at(folder: str) -> str:
    """The GitHub address of the repository ``folder`` is in, or ``""``: owner and name
    alone, whatever else its remote's address holds. The folder may be gone while the
    checkout is still there."""
    from crowsnest.guard import is_app_data
    from crowsnest.links import github_ref
    from crowsnest.tools import repo_url

    if len(folder) > _LONGEST_PATH or not os.path.isabs(folder) or is_app_data(folder):
        return ""
    for at in (Path(folder), *Path(folder).parents):
        # `os.path.exists` answers no, where `Path.exists` raises for a name too long
        if os.path.exists(at / ".git"):
            kind, owner, name, _ = github_ref(repo_url(str(at)))
            return f"https://github.com/{owner}/{name}" if kind == "repo" else ""
    return ""


def repos_changed(
    transcripts: Iterable[Path],
    *,
    cache_dir: Path | None = None,
    repo_of: Callable[[str], str] = repo_at,
) -> dict[str, str]:
    """``{repository url: last time}`` over a session's transcripts (its own and its
    subagents'). One that cannot be read is passed over."""

    def taken(record: Mapping):
        at = instant(record.get("timestamp"))
        for folder in folders_in(record):
            if url := repo_of(folder):
                yield _KIND, url, at

    out: dict[str, str] = {}
    for path in transcripts:
        try:
            facts = facts_of(
                Path(path),
                cache_dir=dflt_cache_dir() if cache_dir is None else cache_dir,
                version=CACHE_VERSION,
                kinds=(_KIND,),
                marks=_MARKS,
                take=taken,
                merge=lambda old, new: max(old or "", new),
            )
        except OSError:
            continue
        for url, at in facts[_KIND].items():
            out[url] = max(out.get(url, ""), at)
    return out


def changed_elsewhere(
    rows: Sequence[Mapping],
    *,
    locate: Callable[[Mapping], Path | None],
    since: str = "",
    **reading,
) -> dict[str, dict[str, str]]:
    """``{session id: {repository url: last time}}``: what each session of ``rows``
    changed since ``since`` (ISO) in repositories other than its folder's own.

    ``locate(row)`` is where a session's transcript is; ``None`` for one whose folders are
    not on this machine, since only here can a folder be told to be a repository's.
    ``reading`` goes to :func:`repos_changed`.
    """
    from crowsnest.guard import _transcripts
    from crowsnest.links import github_ref

    def named(url) -> tuple[str, str]:
        _, owner, name, _ = github_ref(str(url or ""))
        return owner.lower(), name.lower()

    since, out = instant(since), {}
    for row in rows:
        sid = str(row.get("session_id") or "")
        path = locate(row) if sid else None
        if path is None:
            continue
        own = named(row.get("repo_url"))
        found = {
            url: at
            for url, at in repos_changed(_transcripts(Path(path)), **reading).items()
            if named(url) != own and at >= since
        }
        if found:
            out[sid] = found
    return out
