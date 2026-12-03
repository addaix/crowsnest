"""What work a session made itself, and whether that work has landed (#198).

The reaper used to blame a session for every dirty file and unmerged branch in any
repository it had touched: one leftover in a shared checkout kept 7.5 sessions on
average, so idle, finished sessions could not close. This module attributes work to the
session that made it, from the session's own tool calls (its subagents' included):

* the files its edit tools wrote (``file_path`` / ``notebook_path`` of any tool but a
  read-only one), and the text of its shell commands, never a tool's *result* -- a
  ``git branch -a`` listing other sessions' branches attributes nothing;
* the folders it ran in (each record's ``cwd``).

Then, per checkout it touched (:func:`own_unlanded`):

* an **uncommitted change** counts when its path is one the session's edits wrote, or one
  a *writing* shell command names (``sed -i``, a redirect, ``tee``, ``git add``, ``mv``...);
* a **branch** counts when its name is a word of the session's commands (or the branch of
  a worktree it entered with ``EnterWorktree``);
* a **worktree's HEAD** counts, off the default branch, for a linked worktree the session
  ran in or named, and for a main checkout only when the session named its branch (a
  shared checkout is left on whatever branch its last user checked out);
* an **operation in progress** (merge, rebase...) counts in any worktree it touched;
* a **stash** counts when the session ran ``git stash`` and the stash moved after it began.

A branch or HEAD is *landed* when merged into a remote's default branch, or when its tip is
the head of a merged pull request (a squash merge is never an ancestor of main; GitHub
keeps ``refs/pull/N/head``, so deleting such a ref loses nothing). It is *held* when an
open pull request from it is a draft or states its hold (a body line starting ``Held:``,
or a title starting "Held"; thorwhalen/my_skills#224): the work has a pointer, which is
the outcome the landing rules accept. A worktree whose directory is gone is what ``git
worktree prune`` would drop, not work; and a checkout under an app's data directory
(``~/.local/share``) holds runtime state, not a session's work.

Every doubt keeps: a git call that fails raises (the reaper keeps the session), and a
pull-request lookup that fails reads as "no pull request", so nothing is credited.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

__all__ = [
    "READ_ONLY_TOOLS",
    "WRITE_VERB",
    "OwnWork",
    "data_roots",
    "gh_prs",
    "is_held",
    "own_unlanded",
    "own_work",
    "standing",
]

#: Tools whose ``file_path`` is read, never written. Any other tool's counts as a write,
#: which errs toward keeping a session.
READ_ONLY_TOOLS = frozenset({"Read", "Grep", "Glob", "NotebookRead", "LS"})

#: A shell command line that writes files. A read (``cat``, ``rg``, ``sed -n``) attributes
#: nothing.
WRITE_VERB = re.compile(
    r"sed -i|perl -pi|(?<![<>&\d])>{1,2}\s*[^\s&>]|\btee\b"
    r"|\bgit\s+(?:-C\s+\S+\s+)?(?:add|mv|rm|apply|commit|checkout\s+--|restore)\b"
    r"|\b(?:mv|cp|rm|touch|patch|mkdir|unzip|tar|ln|install|rsync)\s"
)

#: A ``git stash`` that sets work aside (not one that lists, shows or takes it back).
_STASH_PUSH = re.compile(
    r"\bgit\s+(?:-C\s+\S+\s+)?stash(?:\s+(?:push|save)\b|\s*(?:$|[;&|\n]|-))"
)

#: A hold stated in a pull request (thorwhalen/my_skills#224).
_HELD_LINE = re.compile(r"^\s*(?:[*_]{0,2})held\s*:", re.IGNORECASE | re.MULTILINE)
_HELD_TITLE = re.compile(r"^\s*\[?held\b", re.IGNORECASE)

DEFAULT_BRANCHES = ("main", "master")

_IN_PROGRESS = (
    "MERGE_HEAD",
    "rebase-merge",
    "rebase-apply",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
)


def data_roots() -> tuple[str, ...]:
    """Where apps keep their data: ``$XDG_DATA_HOME``, else ``~/.local/share``. A git
    checkout under one is an app's store (equerry's verdicts, say), not a session's work."""
    root = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (os.path.realpath(root),)


# --------------------------------------------------------------------------------------
# What the session did


def _word(token: str) -> re.Pattern:
    return re.compile(r"(?<![\w./-])" + re.escape(token) + r"(?![\w./-])")


@dataclass(frozen=True)
class OwnWork:
    """A session's own acts: files its edits wrote, its shell commands, where it ran, and
    the branch names it named without a command (``EnterWorktree``)."""

    written: frozenset[str] = frozenset()
    commands: tuple[str, ...] = ()
    cwds: frozenset[str] = frozenset()
    names: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return "\n".join((*self.commands, *self.names))

    @property
    def writes(self) -> str:
        """The command lines that write files."""
        lines = (ln for c in self.commands for ln in c.splitlines())
        return "\n".join(ln for ln in lines if WRITE_VERB.search(ln))

    def names_branch(self, branch: str) -> bool:
        return bool(branch) and bool(_word(branch).search(self.text))

    def wrote(self, path: str, *, root: str) -> bool:
        """Did the session write ``path`` (absolute, real), in a checkout at ``root``?"""
        if path in self.written or any(
            w.startswith(path.rstrip(os.sep) + os.sep) for w in self.written
        ):
            return True
        writes = self.writes
        if not writes:
            return False
        rel = os.path.relpath(path, root)
        tokens = {path, rel, os.path.basename(path.rstrip(os.sep))} - {"", "."}
        return any(_word(t).search(writes) for t in tokens)

    def ran_in(self, worktree: str) -> bool:
        """Did the session run in, edit in, or name this worktree?"""
        wt = worktree.rstrip(os.sep)
        inside = lambda p: p == wt or p.startswith(wt + os.sep)
        return (
            any(inside(c) for c in self.cwds)
            or any(inside(w) for w in self.written)
            or bool(_word(wt).search(self.text))
        )


def own_work(transcripts: Iterable[str | Path]) -> OwnWork:
    """The session's own acts, read from its tool *calls* in these transcripts (the main
    one and its subagents'). Raises ``OSError`` when the first cannot be read."""
    written: set[str] = set()
    commands: list[str] = []
    cwds: set[str] = set()
    names: list[str] = []
    for i, file in enumerate(transcripts):
        try:
            f = Path(file).open(encoding="utf-8", errors="replace")  # noqa: SIM115 -- closed by the with below
        except OSError:
            if i == 0:
                raise
            continue
        with f:
            for line in f:
                if '"tool_use"' not in line and '"cwd"' not in line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(record, dict):
                    continue
                if isinstance(record.get("cwd"), str) and record["cwd"]:
                    cwds.add(os.path.realpath(record["cwd"]))
                message = record.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                for c in content if isinstance(content, list) else ():
                    if not isinstance(c, dict) or c.get("type") != "tool_use":
                        continue
                    tool, given = str(c.get("name") or ""), c.get("input")
                    if not isinstance(given, dict):
                        continue
                    if tool not in READ_ONLY_TOOLS:
                        for key in ("file_path", "notebook_path"):
                            if isinstance(given.get(key), str) and given[key]:
                                written.add(os.path.realpath(given[key]))
                    if isinstance(given.get("command"), str):
                        commands.append(given["command"])
                    if tool == "EnterWorktree" and isinstance(given.get("name"), str):
                        names += [given["name"], f"worktree-{given['name']}"]
    return OwnWork(frozenset(written), tuple(commands), frozenset(cwds), tuple(names))


# --------------------------------------------------------------------------------------
# Whether a ref has landed


def _slug(repo: Path, git: Callable) -> str:
    try:
        url = git(["remote", "get-url", "origin"], cwd=repo).strip()
    except (RuntimeError, OSError, subprocess.SubprocessError):
        return ""
    m = re.search(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else ""


def gh_prs(slug: str, branch: str) -> list[dict]:
    """The pull requests whose head branch is ``branch``, any state, from the ``gh`` CLI:
    ``[{state, headRefOid, isDraft, title, body}]``. ``[]`` when ``gh`` cannot answer, which
    credits nothing."""
    if not slug or not shutil.which("gh"):
        return []
    argv = [
        "gh", "pr", "list", "-R", slug, "--head", branch, "--state", "all",
        "--limit", "50", "--json", "state,headRefOid,isDraft,title,body",
    ]  # fmt: skip
    try:
        done = subprocess.run(
            argv, capture_output=True, text=True, timeout=30, check=False
        )
        found = json.loads(done.stdout or "[]") if done.returncode == 0 else []
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [p for p in found if isinstance(p, dict)] if isinstance(found, list) else []


def is_held(pr: Mapping) -> bool:
    """Is this open pull request parked on purpose: a draft, or a stated hold?"""
    if str(pr.get("state", "")).upper() != "OPEN":
        return False
    return bool(
        pr.get("isDraft")
        or _HELD_LINE.search(str(pr.get("body") or ""))
        or _HELD_TITLE.search(str(pr.get("title") or ""))
    )


def standing(
    repo: Path,
    rev: str,
    branch: str,
    *,
    is_landed: Callable[[Path, str], bool],
    prs: Callable[[str, str], list[dict]],
    git: Callable,
    memo: MutableMapping | None = None,
) -> str | None:
    """``"landed"``, ``"held"``, or ``None`` (unlanded) for ``rev``, the tip of ``branch``
    (``""`` for a detached HEAD, which only ancestry can land)."""
    if is_landed(repo, rev):
        return "landed"
    if not branch:
        return None
    memo = {} if memo is None else memo
    key = ("prs", str(repo), branch)
    if key not in memo:
        memo[key] = prs(_slug(repo, git), branch)
    found = memo[key]
    tip = git(["rev-parse", rev], cwd=repo).strip()
    if any(
        str(p.get("state", "")).upper() == "MERGED" and p.get("headRefOid") == tip
        for p in found
    ):
        return "landed"
    if any(is_held(p) for p in found):
        return "held"
    return None


# --------------------------------------------------------------------------------------
# The session's own unlanded work


def _porcelain_paths(status: str, root: str) -> Iterable[str]:
    for entry in status.splitlines():
        rel = entry[3:].split(" -> ")[-1].strip().strip('"')
        if rel:
            yield os.path.realpath(os.path.join(root, rel))


@dataclass
class _Run:
    """What :func:`own_unlanded` reads, with the git answers memoised per run."""

    git: Callable
    is_landed: Callable[[Path, str], bool]
    prs: Callable[[str, str], list[dict]]
    memo: MutableMapping = field(default_factory=dict)

    def ask(self, args: Sequence[str], *, cwd) -> str:
        key = ("git", str(cwd), tuple(args))
        if key not in self.memo:
            self.memo[key] = self.git(list(args), cwd=cwd)
        return self.memo[key]

    def standing(self, repo: Path, rev: str, branch: str) -> str | None:
        return standing(
            repo, rev, branch, is_landed=self.is_landed, prs=self.prs,
            git=self.git, memo=self.memo,
        )  # fmt: skip


def _worktree_entries(text: str) -> list[tuple[str, str, bool]]:
    """``(path, branch, prunable)`` from ``git worktree list --porcelain``."""
    out = []
    for block in text.split("\n\n"):
        lines = block.splitlines()
        if not lines or not lines[0].startswith("worktree "):
            continue
        branch = next(
            (
                ln.removeprefix("branch refs/heads/")
                for ln in lines
                if ln.startswith("branch ")
            ),
            "",
        )
        prunable = any(ln == "prunable" or ln.startswith("prunable ") for ln in lines)
        out.append((lines[0].removeprefix("worktree "), branch, prunable))
    return out


def own_unlanded(
    work: OwnWork,
    checkouts: Mapping[str, Iterable[str]],
    *,
    since: float,
    git: Callable,
    is_landed: Callable[[Path, str], bool],
    prs: Callable[[str, str], list[dict]] = gh_prs,
    memo: MutableMapping | None = None,
    not_work: Sequence[str] | None = None,
) -> list[str]:
    """Why this session's *own* work in these checkouts is not landed; ``[]`` when all of
    it is, or is held. ``checkouts`` is ``{git common dir: worktree roots it touched}``.

    ``git(args, cwd=)`` raises when git cannot answer, and so does this (the caller keeps
    the session). ``memo`` carries git and pull-request answers across sessions of one run,
    so a shared checkout is asked once.
    """
    run = _Run(git=git, is_landed=is_landed, prs=prs, memo={} if memo is None else memo)
    roots = data_roots() if not_work is None else tuple(not_work)
    under = lambda p, r: p == r or p.startswith(r.rstrip(os.sep) + os.sep)
    reasons: list[str] = []
    for common, touched in sorted(checkouts.items()):
        repo = Path(common)
        name = repo.parent.name if repo.name == ".git" else repo.name
        entries = _worktree_entries(
            run.ask(["worktree", "list", "--porcelain"], cwd=repo)
        )
        branch_of = {os.path.realpath(p): b for p, b, _ in entries}
        for wt in sorted({os.path.realpath(t) for t in touched}):
            if any(under(wt, r) for r in roots) or not Path(wt).is_dir():
                continue
            git_dir = Path(run.ask(["rev-parse", "--absolute-git-dir"], cwd=wt).strip())
            busy = [m for m in _IN_PROGRESS if (git_dir / m).exists()]
            if busy:
                reasons.append(f"{busy[0]} in progress in {wt}")
            status = run.ask(["status", "--porcelain"], cwd=wt)
            mine = [p for p in _porcelain_paths(status, wt) if work.wrote(p, root=wt)]
            if mine:
                reasons.append(f"its own uncommitted change in {wt}: {mine[0]}")
            branch = branch_of.get(wt, "")
            # A main checkout is shared: whoever ran in it last leaves it on their branch.
            # Its HEAD is this session's only when it named the branch; a linked worktree's
            # when it ran there.
            main = bool(entries) and os.path.realpath(entries[0][0]) == wt
            ours = work.names_branch(branch) if main else work.ran_in(wt)
            if ours and branch not in DEFAULT_BRANCHES:
                head = run.ask(["rev-parse", "HEAD"], cwd=wt).strip()
                state = run.standing(repo, head, branch)
                if state is None:
                    what = branch or "detached"
                    reasons.append(f"{wt}'s HEAD ({what}) is not landed")
        refs = run.ask(
            ["for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd=repo
        )
        for branch in refs.split():
            if branch in DEFAULT_BRANCHES or not work.names_branch(branch):
                continue
            if run.standing(repo, f"refs/heads/{branch}", branch) is None:
                reasons.append(f"its branch {branch} of {name} is not landed")
        if _STASH_PUSH.search(work.text):
            stash_log = repo / "logs" / "refs" / "stash"
            if stash_log.exists() and stash_log.stat().st_mtime >= since:
                reasons.append(f"a stash it pushed in {name}")
    return list(dict.fromkeys(reasons))
