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

#: One command of a line that makes a commit, and the ``-C`` folder it makes it in.
_COMMITS = re.compile(
    r"[\s({]*(?:\w+=\S*\s+)*git"
    r"(?:\s+-C\s+(?P<folder>\"[^\"]*\"|'[^']*'|\S+)|\s+-c\s+\S+|\s+--?[\w-]+(?:=\S+)?)*"
    r"\s+commit\b"
)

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
    from crowsnest.ownwork import Command, without_heredocs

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
        if not isinstance(said, str) or "commit" not in said:
            continue
        command = Command(without_heredocs(said), cwd)
        for part, here in command.part_cwds():
            if made := _COMMITS.match(part):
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

    if not os.path.isabs(folder) or is_app_data(folder):
        return ""
    for at in (Path(folder), *Path(folder).parents):
        if (at / ".git").exists():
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

    since, out = instant(since), {}
    for row in rows:
        sid = str(row.get("session_id") or "")
        path = locate(row) if sid else None
        if path is None:
            continue
        own = str(row.get("repo_url") or "").lower()
        found = {
            url: at
            for url, at in repos_changed(_transcripts(Path(path)), **reading).items()
            if url.lower() != own and at >= since
        }
        if found:
            out[sid] = found
    return out
