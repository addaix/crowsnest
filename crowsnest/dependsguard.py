"""Land in order across repositories: refuse a merge whose declared dependencies are not in (#309).

A change in one repository can need a change in another, and git cannot see it. The
change says so in its description, ``Depends-On: owner/lib#12`` (Zuul's word), and
mergeset reads the declaration and the state of each change it names
(:func:`mergeset.depends.check_change`): landed on the default branch, and released
where the repository makes releases, since a consumer that installs from a registry
sees nothing before that. A dependency in the PR's own repository needs only to land
(addaix/crowsnest#603): the PR is built on that default branch, not on a release. This module is the mode around it: *when* to ask (just before
a merge), and what to do with a change that must not land yet (refuse, and say what it
waits on).

When
    ``PreToolUse`` hooks (:data:`crowsnest.init.HOOKS`), all answered by :func:`handle`:
    ``Bash`` filtered by Claude Code's ``if`` to ``gh pr merge`` (``pre-merge``) and to
    ``gh api ... /pulls/N/merge`` (``pre-merge-api``), and the GitHub connector's
    ``merge_pull_request`` tool (``pre-merge-tool``). A merge the session's own tool
    call does not show is not seen: one run inside a script or another command (a
    landing tool that calls ``gh`` itself must ask mergeset on its own), a ``git push``
    to the default branch, a merge in the forge's web page.
What it says
    Nothing, when the PR declares no dependency or every one is ready. Otherwise a
    ``deny`` whose reason is mergeset's report: each dependency waiting (open, merged
    into another branch, or landed and not yet released), blocked (closed without
    landing) or unknown, or a declaration that cannot be read; and how to wait.
The switch
    ``[depends_on] enabled`` in the config file, on by default: the declaration is the
    opt-in, and a PR without a ``Depends-On`` line costs one GraphQL call.

A hook runs inside somebody else's turn, so :func:`handle` never raises. It fails open
on what it cannot read about the merge itself (which PR it is, or the PR's own
description): the merge goes ahead and ``hook.log`` says why. It never fails open on a
declaration: a line it cannot read, a dependency it cannot read, and a check that does
not finish within :data:`DEADLINE` seconds all refuse. ``mergeset`` is the
``integrate`` extra; without it (or with one too old to have ``mergeset.depends``)
the mode is silent.
"""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from crowsnest.conflictwarn import (
    _branch_at,
    _command_of,
    _repo_spec_at,
    directories_named,
    open_pr_of,
)
from crowsnest.hook import _log
from crowsnest.links import github_ref

#: The hook kinds this module answers (``crowsnest hook <kind>``). Three commands, not
#: one, because ``crowsnest init`` registers a command once per event.
PRE_MERGE = "pre-merge"
PRE_MERGE_API = "pre-merge-api"
PRE_MERGE_TOOL = "pre-merge-tool"
KINDS = (PRE_MERGE, PRE_MERGE_API, PRE_MERGE_TOOL)

#: The GitHub connector's merge tool, as Claude Code names an MCP tool.
MCP_MERGE = re.compile(r"^mcp__.*github.*__merge_pull_request$")

#: Seconds the whole check may take: under the hooks' own timeout (60 s), past which
#: Claude Code would let the merge go unchecked.
DEADLINE = 45.0

#: ``gh pr merge`` anywhere in a command. Claude Code's ``if`` filters first; this holds
#: when a build ignores ``if``.
_MERGES = re.compile(r"\bgh\s+pr\s+merge\b")
#: ``gh api`` merging a pull request through the REST endpoint.
_API_MERGE = re.compile(r"\brepos/(?P<repo>[\w.-]+/[\w.-]+)/pulls/(?P<n>\d+)/merge\b")

#: ``gh pr merge`` options that take a value (so the value is not read as the PR).
_VALUED = {
    "-R",
    "--repo",
    "-b",
    "--body",
    "-F",
    "--body-file",
    "-t",
    "--subject",
    "-A",
    "--author-email",
    "--match-head-commit",
}

#: True once a check was abandoned at its deadline with ``gh`` calls still running in
#: worker threads; the CLI then exits without waiting for them.
abandoned = False

#: A target that only the shell knows (a variable, a substitution, piped arguments).
UNRESOLVABLE = "?"

#: Where a PR's description and a dependency's state come from:
#: ``(repo_spec, number) -> mergeset.depends.DependsReport``; raises when the PR itself
#: cannot be read.
Checker = Callable[[str, int], object]


def merge_targets(command: str) -> list[dict]:
    """Every merge in ``command``: ``{"pr": number | url | branch | "" | "?", "repo": spec | ""}``.

    ``"?"`` is a PR only the shell knows (``$n``, ``$(...)``, ``xargs``).

    >>> merge_targets('gh pr merge 12 --squash -R o/r')
    [{'pr': '12', 'repo': 'o/r'}]
    >>> merge_targets('cd app && gh pr merge --squash --delete-branch')
    [{'pr': '', 'repo': ''}]
    >>> merge_targets('gh pr checks 3 && gh pr merge https://github.com/o/r/pull/3 --squash')
    [{'pr': 'https://github.com/o/r/pull/3', 'repo': ''}]
    >>> merge_targets('GH_REPO=o/x gh pr merge 5')
    [{'pr': '5', 'repo': 'o/x'}]
    >>> merge_targets('gh api -X PUT repos/o/r/pulls/7/merge')
    [{'pr': '7', 'repo': 'o/r'}]
    >>> merge_targets('echo 5 | xargs gh pr merge')
    [{'pr': '?', 'repo': ''}]
    >>> merge_targets('gh pr view 3')
    []
    """
    found = []
    for segment in re.split(r"&&|\|\||;|\||\n", command):
        api = _API_MERGE.search(segment)
        if api and re.search(r"\bgh\s+api\b", segment):
            found.append({"pr": api.group("n"), "repo": api.group("repo")})
            continue
        if not _MERGES.search(segment):
            continue
        try:
            words = shlex.split(segment)
        except ValueError:
            words = segment.split()
        try:
            at = next(
                i
                for i in range(len(words) - 2)
                if words[i : i + 3] == ["gh", "pr", "merge"]
            )
        except StopIteration:
            continue
        before, rest = words[:at], words[at + 3 :]
        repo = next((w.split("=", 1)[1] for w in before if w.startswith("GH_REPO=")), "")
        pr, skip = "", False
        for i, word in enumerate(rest):
            if skip:
                skip = False
                continue
            name = word.split("=", 1)[0]
            if name in ("-R", "--repo"):
                repo = (
                    word.split("=", 1)[1]
                    if "=" in word
                    else (rest[i + 1] if i + 1 < len(rest) else "")
                )
                skip = "=" not in word
            elif name in _VALUED:
                skip = "=" not in word
            elif not word.startswith("-") and not pr:
                pr = word
        if "xargs" in before or pr.startswith(("$", "`", "<")) or "$(" in segment:
            pr = UNRESOLVABLE
        found.append({"pr": pr, "repo": repo})
    return found


def resolve_target(
    target: Mapping,
    directories: Iterable[str],
    *,
    find_pr: Callable[[str, str], int | None] = open_pr_of,
    environ: Mapping[str, str] = os.environ,
) -> tuple[str, int] | None:
    """``(owner/name, number)`` of the PR a merge names, or ``None``.

    As ``gh`` reads it: a url names both; otherwise the repository is ``--repo``, else
    ``$GH_REPO``, else the checkout the command runs in; no argument, or a branch name,
    is that branch's open PR.
    """
    pr, repo_spec = str(target.get("pr") or ""), str(target.get("repo") or "")
    if pr == UNRESOLVABLE:
        return None
    kind, owner, name, number = (
        github_ref(pr) if pr.startswith("http") else ("", "", "", "")
    )
    if kind == "pr":
        return f"{owner}/{name}", int(number)
    directories = list(directories)
    checkout = next((d for d in reversed(directories) if _repo_spec_at(d)), "")
    repo_spec = (
        repo_spec
        or environ.get("GH_REPO", "")
        or (_repo_spec_at(checkout) if checkout else "")
    )
    if not repo_spec:
        return None
    if pr.lstrip("#").isdigit():
        return repo_spec, int(pr.lstrip("#"))
    branch = pr or (_branch_at(checkout) if checkout else "")
    number = find_pr(repo_spec, branch) if branch else None
    return (repo_spec, number) if number is not None else None


def _mergeset_checker(repo_spec: str, number: int):
    from mergeset.depends import ChangeRef, check_change

    return check_change(ChangeRef(repo_spec, number))


def reason_for(reports: Iterable) -> str:
    """The text a refused merge shows the session: mergeset's lines, then what to do."""
    from mergeset.depends import describe

    reports = list(reports)
    head = "Refused by crowsnest: this PR declares a dependency that is not in yet"
    lines = [f"{head} (Depends-On, #309)."]
    lines += [describe(r) for r in reports]
    first = reports[0].change if reports else "OWNER/REPO#N"
    if any(r.blocked for r in reports):
        lines.append(
            "A blocked dependency was closed without landing: no wait lands it. Re-point "
            "the Depends-On line at the change that replaced it, or remove the line."
        )
    lines.append(
        f"To land it once it is ready, run `mergeset depends {first} --wait 1800` in the "
        "background, then merge. To leave it for later, leave it open: its Depends-On "
        "line is the hold a sweep reads, and it lifts when the dependency is in. If the "
        "declaration is wrong, edit the description and merge again."
    )
    return "\n".join(lines)


def _checked(prs, checker: Checker, deadline: float) -> tuple[list, list]:
    """``(reports, unread)``: each PR's report, the PRs whose own reading failed; all in
    parallel, within ``deadline`` seconds. Past it, a ``TimeoutError``."""
    pool = ThreadPoolExecutor(max(1, len(prs)))
    try:
        futures = [(pr, pool.submit(checker, *pr)) for pr in prs]
        reports, unread = [], []
        for pr, future in futures:
            try:
                reports.append(future.result(timeout=deadline))
            except FutureTimeout:
                global abandoned
                abandoned = True
                raise TimeoutError(
                    f"{pr[0]}#{pr[1]} not checked in {deadline:.0f}s"
                ) from None
            except ImportError:
                raise
            except Exception as exc:  # noqa: BLE001 -- the asking PR unread: fail open
                unread.append((pr, exc))
        return reports, unread
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _lander_on(repo_spec: str) -> bool:
    """Whether ``repo_spec`` lands through a standing lander that is ticking; ``False``
    when unreadable, and when the lander has stopped ticking (then sessions land
    themselves rather than wait for nothing)."""
    try:
        from crowsnest.lander import accepting

        return accepting(repo_spec)[0]
    except Exception as exc:  # noqa: BLE001 -- unreadable: the merge is not held up for it
        _log(f"depends guard: lander switch of {repo_spec} unread ({exc!r}); let it go")
        return False


def lander_reason(prs: Iterable[tuple[str, int]]) -> str:
    """The text a merge refused for the lander shows the session.

    >>> print(lander_reason([('o/app', 12)]))
    Refused by crowsnest: o/app lands through its standing lander, so sessions do not merge there. Hand it off instead: `crowsnest land 12 --repo o/app`. The lander validates it with the other ready changes and replies on the PR and in this session: Landed, or Sent back with the reason. If the lander itself is stuck, `crowsnest lander off o/app` turns it off for every session.
    """
    prs = list(prs)
    repo = prs[0][0]
    numbers = " ".join(str(n) for _, n in prs)
    return (
        f"Refused by crowsnest: {repo} lands through its standing lander, so sessions do "
        f"not merge there. Hand it off instead: `crowsnest land {numbers} --repo {repo}`. "
        "The lander validates it with the other ready changes and replies on the PR and in "
        "this session: Landed, or Sent back with the reason. If the lander itself is stuck, "
        f"`crowsnest lander off {repo}` turns it off for every session."
    )


def handle(
    kind: str,
    payload: Mapping,
    *,
    config=None,
    checker: Checker = _mergeset_checker,
    find_pr: Callable[[str, str], int | None] = open_pr_of,
    deadline: float = DEADLINE,
    lander_on: Callable[[str], bool] | None = None,
) -> dict:
    """Answer one ``PreToolUse`` hook: ``{"deny": reason}``, ``{"ok": [...]}``, or ``{"skipped": why}``.

    A merge in a repository that lands through its standing lander (#304; ``lander_on``,
    default the repository's ``CROWSNEST_LANDER`` variable, read once per merge) is
    refused first, whatever ``[depends_on]`` says: the session hands it off instead.

    Never raises: a failure is a line in ``hook.log`` and ``{"skipped": ...}``, and the
    merge goes ahead.
    """
    try:
        from crowsnest.config import depends_on_settings

        if kind not in KINDS:
            return {"skipped": f"not a kind this answers: {kind!r}"}
        tool, tool_input = str(payload.get("tool_name") or ""), payload.get("tool_input")
        tool_input = tool_input if isinstance(tool_input, Mapping) else {}
        if MCP_MERGE.match(tool):
            owner, repo = tool_input.get("owner"), tool_input.get("repo")
            number = tool_input.get("pullNumber") or tool_input.get("pull_number")
            if not (owner and repo and str(number or "").isdigit()):
                return {"skipped": "the merge tool's input names no PR"}
            prs = [(f"{owner}/{repo}", int(number))]
        else:
            command = _command_of(payload)
            targets = merge_targets(command)
            if not targets:
                return {"skipped": "not a merge"}
            directories = directories_named(command, str(payload.get("cwd") or ""))
            prs = []
            for target in targets:
                found = resolve_target(target, directories, find_pr=find_pr)
                if found:
                    prs.append(found)
                else:
                    _log(
                        f"depends guard: could not tell which PR {target} merges; let it go"
                    )
            if not prs:
                return {"skipped": "could not tell which PR is merged"}
        landed_by_lander = [p for p in prs if (lander_on or _lander_on)(p[0])]
        if landed_by_lander:
            return {"deny": lander_reason(landed_by_lander)}
        if not depends_on_settings(path=config).enabled:
            return {"skipped": "off: [depends_on] enabled is false"}
        if checker is _mergeset_checker:
            import mergeset.depends  # noqa: F401 -- too old a mergeset: the mode is silent
        try:
            reports, unread = _checked(prs, checker, deadline)
        except TimeoutError as exc:
            _log(f"depends guard: {exc}; refused")
            return {
                "deny": (
                    f"Refused by crowsnest: the Depends-On check did not finish ({exc}). "
                    f"Run `mergeset depends {prs[0][0]}#{prs[0][1]}` to see why, then merge again."
                )
            }
        for (repo_spec, number), exc in unread:
            _log(f"depends guard: {repo_spec}#{number} unread ({exc!r}); let it go")
        waiting = [r for r in reports if not r.ready]
        if waiting:
            return {
                "deny": reason_for(waiting),
                "reports": [r.to_jdict() for r in reports],
            }
        return {"ok": [r.to_jdict() for r in reports]}
    except ImportError as exc:
        _log(f"depends guard: mergeset is not installed or too old ({exc})")
        return {"skipped": "mergeset is not installed (the integrate extra)"}
    except Exception as exc:  # noqa: BLE001 -- a hook may not break the turn it runs in
        _log(f"depends guard {kind!r}: {exc!r}")
        return {"skipped": f"failed: {exc}"}


def hook_output(result: Mapping) -> dict | None:
    """The JSON a ``PreToolUse`` hook prints for ``result``, or ``None`` to print nothing."""
    reason = result.get("deny")
    if not reason:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }
