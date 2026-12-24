"""What a session that looks finished may still have to do: shown, never acted on.

``crowsnest close --finished`` lists the sessions whose work is landed. Landed is not
always done. Two more things can be left, and each is named here with its next step:

* **issues**: an issue the session claimed (``crowsnest claim``), or cited as ``Closes
  #N`` in a pull request or a commit, that is still open and carries no label handing it
  to someone (``[closeout] handoff_labels``);
* **deploy**: a change to a file the session wrote that is on the default branch of an app
  and not in that app's last deploy, with no open ``needs-deploy`` issue.

**Nothing decides by them.** They are read after the sessions are sorted, no check of the
reaper asks for them, and no ``crowsnest close`` line changes with them. Nor is anything
fetched: an issue's state comes from :mod:`crowsnest.refstate`'s store, the default branch
is the one the checkout last fetched. What cannot be told is listed as ``unknown``, never
as done.

A deploy record is a JSON file, ``{"deployed_at": "...", "sources": {"app/NAME":
{"local_path": "...", "git_sha": "..."}}}``, one per deploy; ``[closeout]
deploy_records`` names the files (``*`` matches). An app no record names is not known to
be one, and says nothing.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping, MutableMapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from crowsnest.links import github_ref

if TYPE_CHECKING:
    from crowsnest.config import CloseoutSettings
    from crowsnest.ownwork import OwnWork
    from crowsnest.registry import LiveSession

__all__ = ["cited_issues", "deploy_steps", "deploys", "issue_steps", "looker"]

#: The words, in a label or a title, of an issue that hands a deploy to someone.
NEEDS_DEPLOY = "needs-deploy"

#: How long after a session's last act a commit can still be its work (a queue lands late).
LANDS_WITHIN_S = 24 * 3600.0

#: Bump when what :func:`_acts` keeps changes, so a kept answer is read again.
ACTS_VERSION = 1

#: A record's source is an app's when its name starts with this.
_APP = "app/"

#: The commands whose text a closing keyword counts in: they write a commit or a pull request.
_SAYS_CLOSES = re.compile(r"\bgit\b[^\n]*\bcommit\b|\bgh\s+(?:pr|api)\b")

#: GitHub's closing keywords, with the issue they name.
_CLOSES = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s+"
    r"(?:https://github\.com/([\w.-]+/[\w.-]+)/issues/|([\w.-]+/[\w.-]+)?#)(\d+)\b",
    re.IGNORECASE,
)

#: The repository a ``gh`` command names.
_REPO_FLAG = re.compile(
    r"(?:\s(?:-R|--repo)[ =]?[\"']?|\brepos/)([\w.-]+/[\w.-]+?)(?=[\"'/\s]|$)"
)


def cited_issues(
    commands: Iterable[tuple[str, str]], *, repo_of: Callable[[str], str]
) -> list[str]:
    """The issues the ``(text, folder)`` commands say a commit or a pull request closes.

    A bare ``#N`` is in the repository the command names, else in ``repo_of(folder)``;
    one whose repository cannot be told is left out.

    >>> cited_issues([('gh pr create -R o/r --body "Closes #3, fixes o/s#4"', '/w'),
    ...               ('git commit -m "Resolves #5"', '/w'), ('rg "Closes #6"', '/w')],
    ...              repo_of=lambda folder: 'o/here')
    ['https://github.com/o/here/issues/5', 'https://github.com/o/r/issues/3', \
'https://github.com/o/s/issues/4']
    """
    found = set()
    for text, folder in commands:
        if not _SAYS_CLOSES.search(text):
            continue
        for by_url, by_name, number in _CLOSES.findall(text):
            repo = by_url or by_name
            if not repo:
                named = _REPO_FLAG.search(text)
                repo = named.group(1) if named else repo_of(folder)
            if repo:
                found.add(f"https://github.com/{repo}/issues/{number}")
    return sorted(found)


def issue_steps(
    urls: Iterable[str],
    *,
    ref_state: Callable[[str], Mapping | None],
    handoff_labels: Iterable[str] = (),
) -> tuple[list[dict], list[str]]:
    """``(steps, unknown)`` for the issues at ``urls``: a step for each one still open with
    no label of ``handoff_labels``, and the ones whose state is not known.

    >>> known = {'https://github.com/o/r/issues/1': {'state': 'open'},
    ...          'https://github.com/o/r/issues/2': {'state': 'closed'},
    ...          'https://github.com/o/r/issues/3': {'state': 'open', 'labels': ['later']}}
    >>> urls = [*known, 'https://github.com/o/r/issues/4']
    >>> steps, unknown = issue_steps(urls, ref_state=known.get, handoff_labels=['later'])
    >>> [s['next'] for s in steps], unknown
    (['close or label https://github.com/o/r/issues/1'], ['https://github.com/o/r/issues/4'])
    """
    handed = {label.casefold() for label in handoff_labels}
    steps, unknown = [], []
    for url in sorted(set(urls)):
        state = ref_state(url)
        if state is None:
            unknown.append(url)
        elif state.get("state") == "open" and not handed & {
            str(label).casefold() for label in state.get("labels") or ()
        }:
            steps.append({"rule": "issues", "next": f"close or label {url}", "url": url})
    return steps, unknown


def deploys(patterns: Iterable[str]) -> dict[str, dict]:
    """Each app's last deploy, ``{real folder: {"name", "sha", "at"}}``, out of the deploy
    records the ``patterns`` match. A file that is no record is passed over."""
    last: dict[str, dict] = {}
    for pattern in patterns:
        for file in glob.glob(os.path.expanduser(pattern)):
            try:
                doc = json.loads(Path(file).read_text(encoding="utf-8"))
                at, sources = str(doc["deployed_at"]), dict(doc["sources"])
            except (OSError, ValueError, KeyError, TypeError):
                continue
            for name, source in sources.items():
                if not str(name).startswith(_APP) or not isinstance(source, Mapping):
                    continue
                folder, sha = source.get("local_path"), source.get("git_sha")
                if not (folder and re.fullmatch(r"[0-9a-f]{7,64}", str(sha))):
                    continue
                real = os.path.realpath(str(folder))
                if real not in last or last[real]["at"] < at:
                    last[real] = {"name": name[len(_APP) :], "sha": str(sha), "at": at}
    return last


def _undeployed(folder: str, sha: str, *, git: Callable, targets: Callable) -> list[dict]:
    """The commits of the default branch that touch ``folder`` and are not in ``sha``."""
    refs = targets(folder)
    if not refs:
        raise RuntimeError("no remote default branch")
    log = git(
        ["log", "--relative", "--name-only", "--format=%x00%H %ct %s"]
        + [*refs, f"^{sha}", "--", "."],
        cwd=folder,
    )
    out = []
    for entry in log.split("\0")[1:]:
        head, *files = entry.splitlines()
        commit, at, subject = (*head.split(" ", 2), "")[:3]
        out.append(
            {
                "commit": commit,
                "at": float(at),
                "subject": subject,
                "files": [f for f in files if f],
            }
        )
    return out


def _wrote(path: str, written: Iterable[str], *, checkout: str) -> bool:
    """Did the session write ``path`` of the repository ``checkout`` is a clone of, there or
    in a worktree (told by the repository's folder name in the path)?"""
    return any(
        w.endswith(f"/{path}") and checkout in w[: -len(path)].split("/") for w in written
    )


def deploy_steps(
    written: Iterable[str],
    *,
    between: tuple[float, float],
    apps: Mapping[str, Mapping],
    undeployed: Callable[[str, str], list[dict]],
    handed_off: Callable[[str], bool],
) -> tuple[list[dict], list[str]]:
    """``(steps, unknown)``: a step for each of ``apps`` whose default branch holds a commit
    made ``between`` the two times, changing a file of ``written``, that its last deploy
    does not; and the names of the apps that could not be read."""
    paths = [w.replace(os.sep, "/") for w in written]
    steps, unknown = [], []
    for folder, app in sorted(apps.items()):
        checkout = _checkout_name(folder)
        if not any(checkout in w.split("/") for w in paths):
            continue
        try:
            waiting = [
                c
                for c in undeployed(folder, app["sha"])
                if between[0] <= c["at"] <= between[1]
                and any(_wrote(f, paths, checkout=checkout) for f in c["files"])
            ]
            if not waiting or handed_off(folder):
                continue
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            unknown.append(app["name"])
            continue
        steps.append(
            {
                "rule": "deploy",
                "next": f"deploy {app['name']}, or file a {NEEDS_DEPLOY} issue for it",
                "commits": [c["commit"] for c in waiting],
            }
        )
    return steps, unknown


def _checkout_name(folder: str) -> str:
    """The name of the checkout an app's folder is in (the folder's own when in none)."""
    here = Path(folder)
    top = next((p for p in (here, *here.parents) if (p / ".git").exists()), here)
    return top.name


def _acts(work: OwnWork, *, repo_of: Callable[[str], str]) -> dict:
    return {
        "cited": cited_issues(((c.text, c.cwd) for c in work.commands), repo_of=repo_of),
        "written": sorted(work.written),
    }


def looker(
    settings: CloseoutSettings,
    *,
    ref_state: Callable[[str], Mapping | None] | None = None,
    refs: Mapping[str, Mapping] | None = None,
    claims: Iterable[Mapping] | None = None,
    derived: MutableMapping[str, Any] | None = None,
) -> Callable[[LiveSession], dict]:
    """``(session) -> {"steps": [...], "unknown": [...]}``, for one run over many sessions.

    ``ref_state`` and ``refs`` are :mod:`crowsnest.refstate`'s reader and store, ``claims``
    :func:`crowsnest.ghclaims.local_claims`, ``derived`` where what a transcript says is
    kept while it is unchanged (:func:`crowsnest.guard.derived_store`).
    """
    from crowsnest import ghclaims, guard, ownwork, refstate

    refs = refstate.dflt_store() if refs is None else refs
    if ref_state is None:

        def ref_state(url: str) -> Mapping | None:
            return refstate.state_of(url, store=refs)

    claims = list(ghclaims.local_claims() if claims is None else claims)
    apps = deploys(settings.deploy_records)
    memo: dict = {}

    def once(key: tuple, make: Callable[[], Any]) -> Any:
        if key not in memo:
            try:
                memo[key] = make()
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                memo[key] = exc
        if isinstance(memo[key], Exception):
            raise memo[key]
        return memo[key]

    def repo_of(folder: str) -> str:
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            return once(("repo", folder), lambda: ownwork._slug(Path(folder), guard._git))
        return ""

    def undeployed(folder: str, sha: str) -> list[dict]:
        return once(
            ("log", folder),
            lambda: _undeployed(
                folder, sha, git=guard._git, targets=guard._default_branches
            ),
        )

    def handed_off(folder: str) -> bool:
        repo = repo_of(folder)
        if not repo:
            return False
        for tracker in (repo, *settings.trackers):
            for item in (refs.get(tracker) or {}).get("items", {}).values():
                title = str(item.get("title") or "").casefold()
                marks = (title, *(str(x).casefold() for x in item.get("labels") or ()))
                if (
                    item.get("state") == "open"
                    and any(NEEDS_DEPLOY in m for m in marks)
                    and (tracker == repo or repo.casefold() in title)
                ):
                    return True
        return False

    def acts(session: LiveSession) -> dict:
        files = guard._transcripts(Path(session.transcript))
        stamp = guard._files_stamp(files)
        key = guard._derived_key("closeout", session)
        if derived is not None and stamp is not None:
            with contextlib.suppress(KeyError, TypeError, ValueError, OSError):
                kept = derived[key]
                if kept["files"] == stamp and kept["v"] == ACTS_VERSION:
                    return kept
        found = _acts(ownwork.own_work(files), repo_of=repo_of)
        if derived is not None and stamp is not None:
            with contextlib.suppress(Exception):  # a cache never fails its reader
                derived[key] = {**found, "files": stamp, "v": ACTS_VERSION}
        return found

    def look(session: LiveSession) -> dict:
        did = acts(session)
        claimed = {
            str(c.get("target") or "")
            for c in claims
            if c.get("session_id") == session.session_id
        }
        issues, unknown = issue_steps(
            {u for u in claimed if github_ref(u)[0] == "issue"} | set(did["cited"]),
            ref_state=ref_state,
            handoff_labels=settings.handoff_labels,
        )
        began = guard._first_stamp(Path(session.transcript)) or session.started_at or 0.0
        waiting, unread = deploy_steps(
            did["written"],
            between=(began, guard._last_active(session) + LANDS_WITHIN_S),
            apps=apps,
            undeployed=undeployed,
            handed_off=handed_off,
        )
        return {"steps": [*issues, *waiting], "unknown": [*unknown, *unread]}

    return look
