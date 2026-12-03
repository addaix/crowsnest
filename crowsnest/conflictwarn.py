"""Early conflict warning: when a change opens as a PR, say what it will collide with (#305).

Two sessions working in parallel lanes of one repository find out that they edited the
same lines when the second one lands, an hour or a day later, and has to update and
resolve. The collision was knowable the moment the second PR opened: ``git merge-tree
--write-tree`` against each other open PR, chained through the base, answers it in
milliseconds with no checkout. The oracle that does so is mergeset's
(:func:`mergeset.collide.pr_collisions`); this module is the mode around it: *when* to
ask, *whom* to tell, and the switch that turns it on.

When
    A ``PostToolUse`` hook on ``Bash``, filtered by Claude Code's ``if`` to
    ``gh pr create`` (and, with ``on_push``, to ``git push``), runs
    ``crowsnest hook pr-opened`` / ``crowsnest hook pushed`` (:data:`crowsnest.init.HOOKS`).
    The PR is read from the command's own output (``gh pr create`` prints its url), or,
    for a push, looked up by the pushed branch.
Who is told
    The session that opened or pushed, in the same turn: the hook's
    ``additionalContext``, which Claude Code shows the model next to the tool result. And,
    with ``tell_owners``, each live session whose checkout is on the other PR's branch, by
    :func:`crowsnest.switchboard.tell`.
What they are told
    A certain textual **conflict** (git's own list of files) apart from **shares files,
    may interact** (a clean merge of changes to the same files, which only a test can
    clear). The oracle's words: :func:`mergeset.collide.describe`.
The switch
    ``[conflict_warn] repos`` in the config file (:func:`crowsnest.config.conflict_warn_settings`).
    Empty is off, and a repository not listed is never checked: the mode is rolled out
    to the repositories with parallel lanes first.

A hook runs inside somebody else's turn, so :func:`handle` never raises: every failure is
one line in ``hook.log`` and a ``skipped`` reason in the result, and the turn goes on.
``mergeset`` is the ``integrate`` extra; without it the mode is silent.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

from crowsnest.hook import _identify, _log, _now, _one_line, append_event
from crowsnest.links import github_ref
from crowsnest.registry import LiveSession

#: The two hook kinds this module answers (``crowsnest hook <kind>``).
OPENED = "pr-opened"
PUSHED = "pushed"
KINDS = (OPENED, PUSHED)

#: The sender a told session sees.
SENDER = "crowsnest conflict warning"

#: Seconds any one ``git``/``gh`` call here may take.
CALL_TIMEOUT = 30

#: Seconds the oracle may take in all (``gh``, fetches, merges); what it leaves no time
#: for is reported as not compared. Under the hooks' own timeout (:data:`crowsnest.init.HOOKS`).
ORACLE_BUDGET = 60.0

#: At most this many open PRs are compared.
MAX_PRS = 100

#: The commands each kind answers. Claude Code's ``if`` filters first; these hold when a
#: build ignores ``if``, or a settings file reached a machine whose Claude Code predates it.
_OPENS = re.compile(r"\bgh\s+pr\s+create\b")
_PUSHES = re.compile(r"\bgit\b(?:\s+-C\s+\S+)*\s+push\b")

_PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")

#: The oracle: ``(repo_spec, number, *, repo) -> report`` with mergeset's report shape.
Oracle = Callable[..., object]


def enrolled(repo_spec: str, patterns: Iterable[str]) -> bool:
    """True when ``repo_spec`` matches one of the ``[conflict_warn] repos`` patterns.

    >>> enrolled('me/app', ['me/*']), enrolled('Me/App', ['me/app']), enrolled('me/app', [])
    (True, True, False)
    """
    spec = repo_spec.lower()
    return any(fnmatch.fnmatchcase(spec, str(p).lower()) for p in patterns)


def pr_in_output(text: str) -> tuple[str, int] | None:
    """The ``(owner/name, number)`` of the last PR url in ``text`` (what ``gh pr create`` prints).

    >>> pr_in_output('Creating pull request...\\nhttps://github.com/o/r/pull/12\\n')
    ('o/r', 12)
    >>> pr_in_output('no url here') is None
    True
    """
    found = _PR_URL.findall(text or "")
    if not found:
        return None
    _, owner, repo, number = github_ref(found[-1])
    return f"{owner}/{repo}", int(number)


def _output_of(payload: Mapping) -> str:
    """The Bash tool's output in a ``PostToolUse`` payload, stdout and stderr together."""
    response = payload.get("tool_response")
    if isinstance(response, Mapping):
        return "\n".join(
            str(response.get(k) or "") for k in ("stdout", "stderr", "output")
        )
    return str(response or "")


def _command_of(payload: Mapping) -> str:
    tool_input = payload.get("tool_input")
    return str(tool_input.get("command") or "") if isinstance(tool_input, Mapping) else ""


def directories_named(command: str, cwd: str) -> list[str]:
    """``cwd``, then every directory the command moves to or points git at, in order.

    >>> def posix(paths): return [Path(p).as_posix() for p in paths]
    >>> posix(directories_named('cd /w/app && gh pr create --fill', '/home'))
    ['/home', '/w/app']
    >>> posix(directories_named('git -C ../lib push', '/w/app'))
    ['/w/app', '/w/lib']
    >>> posix(directories_named('cd a && cd b && grep -C 3 x', '/w'))
    ['/w', '/w/a', '/w/a/b']
    """
    found = [cwd] if cwd else []
    if os.sep == "\\":
        # shlex reads a backslash as an escape; a Windows path is full of them.
        command = command.replace("\\", "/")
    try:
        words = shlex.split(command.replace("&&", " ; ").replace(";", " ; "))
    except ValueError:
        return found
    here = cwd or "."
    for i, word in enumerate(words[1:], start=1):
        before = words[i - 1]
        if before in ("cd", "pushd"):
            here = os.path.join(here, os.path.expanduser(word))
            found.append(here)
        elif before == "-C" and "git" in words[max(0, i - 3) : i - 1]:
            found.append(os.path.join(here, os.path.expanduser(word)))
    return list(dict.fromkeys(os.path.normpath(p) for p in found if p))


def _run(argv: Sequence[str], cwd: str | None = None) -> str:
    """stdout of ``argv``, or ``''`` when it fails or takes too long."""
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
    return done.stdout.strip() if done.returncode == 0 else ""


def _repo_spec_at(directory: str) -> str:
    """``owner/name`` of ``directory``'s ``origin`` on GitHub, or ``''``."""
    from crowsnest.tools import (
        repo_url,
    )

    kind, owner, repo, _ = github_ref(repo_url(directory))
    return f"{owner}/{repo}" if kind == "repo" else ""


def clone_for(repo_spec: str, directories: Iterable[str]) -> str:
    """The first of ``directories`` that is a checkout of ``repo_spec``, or ``''``."""
    for directory in directories:
        if (
            directory
            and Path(directory).is_dir()
            and _repo_spec_at(directory).lower() == repo_spec.lower()
        ):
            return directory
    return ""


def _branch_at(directory: str) -> str:
    branch = _run(["git", "-C", directory, "rev-parse", "--abbrev-ref", "HEAD"])
    return "" if branch == "HEAD" else branch


def open_pr_of(repo_spec: str, branch: str) -> int | None:
    """The number of the open PR whose head is ``branch`` in ``repo_spec``, if any."""
    out = _run(
        [
            "gh",
            "pr",
            "list",
            "--repo",
            repo_spec,
            "--head",
            branch,
            "--state",
            "open",
            "--json",
            "number",
            "--jq",
            ".[0].number",
        ]
    )
    return int(out) if out.isdigit() else None


def owners(
    repo_spec: str,
    branches: Mapping[str, object],
    sessions: Iterable[LiveSession],
    *,
    exclude: str = "",
    branch_of: Callable[[str], str] = _branch_at,
    repo_of: Callable[[str], str] = _repo_spec_at,
) -> dict[object, list[LiveSession]]:
    """Which live sessions work on each of ``branches`` (head ref -> key) of ``repo_spec``.

    A session owns a branch when its working directory is a checkout of the repository
    with that branch checked out (a worktree per lane, or a lane in the main checkout).
    ``exclude`` is a session id left out: the one asking. Each directory is read once.
    """
    found: dict[object, list[LiveSession]] = {}
    seen: dict[str, tuple[str, str]] = {}
    for session in sessions:
        if not session.cwd or session.session_id == exclude:
            continue
        if session.cwd not in seen:
            seen[session.cwd] = (repo_of(session.cwd).lower(), branch_of(session.cwd))
        spec, branch = seen[session.cwd]
        if spec == repo_spec.lower() and branch in branches:
            found.setdefault(branches[branch], []).append(session)
    return found


def _default_oracle(repo_spec: str, number: int, *, repo: str, head: str = ""):
    from mergeset.collide import pr_collisions

    return pr_collisions(
        repo_spec,
        number,
        repo=repo,
        head=head or None,
        limit=MAX_PRS,
        budget=ORACLE_BUDGET,
    )


def _accepts(session: LiveSession) -> bool:
    """Whether ``session``'s home takes messages from other sessions (``accept``)."""
    from crowsnest.switchboard import inbound_of

    return inbound_of(session) == "accept"


def _told_path(path: str | Path | None = None) -> Path:
    from crowsnest.paths import data_dir

    return Path(path) if path else data_dir() / "conflictwarn" / "told.json"


def _told(path: Path) -> dict:
    """What each session was last told, ``{key: verdict}``: one small JSON object per
    machine, so a session is told again only when what collides changes (a new pair, a
    conflict that became an overlap, other files), never on every push of the same one."""
    try:
        told = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return told if isinstance(told, dict) else {}


def _record_told(path: Path, key: str, verdict: list) -> None:
    told = _told(path)
    told[key] = verdict
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(told, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _describe(report) -> str:
    from mergeset.collide import describe

    return describe(report)


def _owner_message(repo_spec: str, report, collision, opener: str) -> str:
    me = report.meta
    them = collision.meta
    files = ", ".join(list(collision.files)[:5])
    what = (
        f"conflicts textually with your #{them.get('number')} on {files}"
        if collision.kind == "conflict"
        else f"shares files with your #{them.get('number')} and may interact: {files}"
    )
    by = f", opened by {opener}," if opener else ""
    return (
        f"{repo_spec}#{me.get('number')} ({me.get('title') or me.get('head_ref')}){by} {what}. "
        "Whichever lands second will have to update from the base; agree on an order, "
        "or run the other's tests on the merge, before either lands."
    )


def notify_owners(
    repo_spec: str,
    report,
    *,
    opener: str = "",
    opener_id: str = "",
    sessions: Iterable[LiveSession] | None = None,
    tell: Callable[..., dict] | None = None,
    owners_of: Callable[..., dict] = owners,
    accepts: Callable[[LiveSession], bool] = _accepts,
    told_path: str | Path | None = None,
) -> tuple[list[dict], list[dict]]:
    """Tell each live session working on a PR in ``report.collisions``; ``(told, not_told)``.

    ``report`` is mergeset's :class:`~mergeset.collide.CollisionReport` shape (its
    ``meta`` and each collision's carry the PR's ``number``, ``title``, ``head_ref``).
    A session is told only when its home accepts messages from other sessions
    (``accepts``), and only once per distinct collision (``told_path``). A PR from a
    fork, or one whose head is named like the base, is never matched to a session: its
    branch name says nothing about this repository's checkouts.
    """
    told: list[dict] = []
    not_told: list[dict] = []
    if sessions is None:
        from crowsnest.guard import _local_sessions
        from crowsnest.registry import pid_alive

        sessions = _local_sessions(home=None, config=None, is_alive=pid_alive)
    if tell is None:
        from crowsnest.switchboard import tell
    path = _told_path(told_path)
    by_id = {c.other: c for c in report.collisions}
    base_ref = report.meta.get("base_ref")
    by_branch = {
        c.meta.get("head_ref"): c.other
        for c in report.collisions
        if c.meta.get("head_ref")
        and c.meta.get("head_ref") != base_ref
        and not c.meta.get("cross_repository")
    }
    me = report.meta.get("number")
    for other, workers in owners_of(
        repo_spec, by_branch, sessions, exclude=opener_id
    ).items():
        collision = by_id[other]
        message = _owner_message(repo_spec, report, collision, opener)
        verdict = [collision.kind, sorted(collision.files)]
        for session in workers:
            if not accepts(session):
                not_told.append(
                    {"session": session.label, "why": "takes no cross-session messages"}
                )
                continue
            key = f"{repo_spec}#{me}|#{collision.meta.get('number')}|{session.session_id}"
            if _told(path).get(key) == verdict:
                not_told.append({"session": session.label, "why": "already told"})
                continue
            try:
                tell(session, message, sender=SENDER, busy_ok=True)
            except Exception as exc:  # noqa: BLE001 -- one refusal must not stop the rest
                not_told.append({"session": session.label, "why": str(exc)})
                continue
            _record_told(path, key, verdict)
            told.append({"session": session.label, "pr": collision.meta.get("number")})
    return told, not_told


def check(
    repo_spec: str,
    number: int,
    *,
    repo: str,
    opener_id: str = "",
    opener: str = "",
    tell_owners: bool = True,
    oracle: Oracle | None = None,
    sessions: Iterable[LiveSession] | None = None,
    tell: Callable[..., dict] | None = None,
    owners_of: Callable[..., dict] = owners,
    accepts: Callable[[LiveSession], bool] = _accepts,
    head: str = "",
    told_path: str | Path | None = None,
    events_path: str | Path | None = None,
) -> dict:
    """Run the oracle for ``repo_spec#number`` in the clone ``repo``, and tell the owners.

    Returns ``{"repo", "pr", "text", "report", "told", "not_told"}``: ``text`` is what the
    opening session reads, ``told`` the sessions working on a collided PR that were told.
    ``oracle``, ``sessions`` and ``tell`` are seams (mergeset's ``pr_collisions``, this
    machine's live sessions, :func:`crowsnest.switchboard.tell`); who is told, and when,
    is :func:`notify_owners`. ``head`` is the asking PR's commit when the caller knows it better than the forge. Raises
    what the oracle raises; :func:`handle` is the caller that may not.
    """
    oracle = oracle or _default_oracle
    report = (
        oracle(repo_spec, number, repo=repo, head=head)
        if head
        else oracle(repo_spec, number, repo=repo)
    )
    text = _describe(report)
    told: list[dict] = []
    not_told: list[dict] = []
    if tell_owners and report.collisions:
        told, not_told = notify_owners(
            repo_spec,
            report,
            opener=opener,
            opener_id=opener_id,
            sessions=sessions,
            tell=tell,
            owners_of=owners_of,
            accepts=accepts,
            told_path=told_path,
        )
    append_event(
        {
            "at": _now(),
            "event": "collision",
            "session_id": opener_id,
            "name": opener,
            "project": repo_spec,
            "detail": _one_line(f"{repo_spec}#{number}: {text}"),
            "conflicts": len(report.conflicts),
            "overlaps": len(report.overlaps),
            "told": [t["session"] for t in told],
        },
        events_path=events_path,
    )
    return {
        "repo": repo_spec,
        "pr": number,
        "text": text,
        "report": report.to_jdict(),
        "told": told,
        "not_told": not_told,
    }


def context_for(result: Mapping) -> str:
    """What the opening session is shown: the oracle's lines, and who else was told."""
    head = f"Conflict check for {result['repo']}#{result['pr']} against the other open PRs (crowsnest):"
    lines = [head, result["text"]]
    if result.get("told"):
        names = ", ".join(sorted({t["session"] for t in result["told"]}))
        lines.append(f"Told the sessions working on the other PRs: {names}.")
    if result["report"]["collisions"]:
        lines.append(
            "A conflict is certain: the second to land must update and resolve it. "
            "'May interact' merges cleanly but changes the same files: run the other "
            "change's tests on the merge before landing."
        )
    return "\n".join(lines)


def handle(
    kind: str,
    payload: Mapping,
    *,
    config: str | Path | None = None,
    home: str | Path | None = None,
    find_pr: Callable[[str, str], int | None] = open_pr_of,
    **check_kwargs,
) -> dict:
    """Answer one ``PostToolUse`` hook: ``{"context": text}``, or ``{"skipped": why}``.

    ``kind`` is :data:`OPENED` or :data:`PUSHED`. Never raises: a failure is a line in
    ``hook.log`` and ``{"skipped": ...}``. Off unless the repository is enrolled.
    """
    try:
        from crowsnest.config import conflict_warn_settings

        settings = conflict_warn_settings(path=config)
        if not settings.repos:
            return {"skipped": "off: [conflict_warn] repos is empty"}
        if kind not in KINDS:
            return {"skipped": f"not a kind this answers: {kind!r}"}
        if kind == PUSHED and not settings.on_push:
            return {"skipped": "off for pushes: [conflict_warn] on_push is false"}
        cwd = str(payload.get("cwd") or "")
        command = _command_of(payload)
        if kind == OPENED and not _OPENS.search(command):
            return {"skipped": "not a gh pr create"}
        if kind == PUSHED and (not _PUSHES.search(command) or _OPENS.search(command)):
            # A push chained with `gh pr create` is answered once, by pr-opened.
            return {"skipped": "not a git push, or one pr-opened answers"}
        if kind == PUSHED and re.search(r"\s(--delete|-d)\b", command):
            return {"skipped": "a push that deletes"}
        directories = directories_named(command, cwd)
        head = ""
        if kind == OPENED:
            found = pr_in_output(_output_of(payload))
            if found is None:
                return {"skipped": "no PR url in the command's output"}
            repo_spec, number = found
            if not enrolled(repo_spec, settings.repos):
                return {"skipped": f"{repo_spec} is not enrolled"}
            repo = clone_for(repo_spec, directories)
        else:
            repo = next((d for d in reversed(directories) if _repo_spec_at(d)), "")
            repo_spec = _repo_spec_at(repo) if repo else ""
            if not repo_spec or not enrolled(repo_spec, settings.repos):
                return {
                    "skipped": f"{repo_spec or 'no GitHub repository'} is not enrolled"
                }
            branch = _branch_at(repo)
            number = find_pr(repo_spec, branch) if branch else None
            # What was just pushed; the forge's headRefOid can lag it by seconds.
            head = _run(["git", "-C", repo, "rev-parse", "HEAD"])
            if number is None:
                return {
                    "skipped": f"no open PR has {branch or 'this checkout'} as its head"
                }
        if not repo:
            return {"skipped": f"no checkout of {repo_spec} among {directories}"}
        session_id = str(payload.get("session_id") or "")
        opener, _ = _identify(session_id, cwd, home=home) if session_id else ("", "")
        result = check(
            repo_spec,
            number,
            repo=repo,
            opener_id=session_id,
            opener=opener,
            tell_owners=settings.tell_owners,
            head=head,
            **check_kwargs,
        )
        return {**result, "context": context_for(result)}
    except ImportError as exc:
        _log(f"conflict warning: mergeset is not installed ({exc})")
        return {"skipped": "mergeset is not installed (the integrate extra)"}
    except Exception as exc:  # noqa: BLE001 -- a hook may not break the turn it runs in
        _log(f"conflict warning {kind!r}: {exc!r}")
        return {"skipped": f"failed: {exc}"}


def hook_output(result: Mapping) -> dict | None:
    """The JSON a ``PostToolUse`` hook prints for ``result``, or ``None`` to print nothing."""
    context = result.get("context")
    if not context:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": context,
        }
    }
