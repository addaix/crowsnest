"""The standing lander: one per repository, it batches the changes handed to it, validates
each batch once with mergeset, and squash-lands each change in mergeset's order (#304).

In a repository where many sessions work in parallel lanes, each lane landing its own
change means each one merges the base back in, waits for a gate on its own, and lands
on a base that moved under it (in the pilot repository, half of all changes merged the
base back in and 40% merged before CI finished). A lander does that once for many:

Hand-off
    A session whose change is ready runs ``crowsnest land`` (:func:`hand_off`). Its PR
    gets the :attr:`~crowsnest.config.LanderSettings.label` and one comment recording
    who handed it off, and the session stops there: it does not merge.
Tick
    On a cadence (a timer runs ``crowsnest lander tick``), :func:`tick` collects the
    open PRs carrying the label, sets aside drafts and changes whose ``Depends-On``
    changes are not in yet, and takes up to ``batch`` of the rest, oldest first, stacks
    whole. One :func:`mergeset.analyze` validates them merged together onto the default
    branch: the base is checked first (unless its tree is the one the previous batch
    gated, i2mint/mergeset#68), and only a failure is narrowed, to the failing tests
    where the validator can (i2mint/mergeset#72).
Landing
    The best set mergeset verified lands one change at a time, in its merge order, each
    as one squash commit. Before the first merge every intermediate tree is computed
    with ``git merge-tree`` and the last must equal the gated tree; after each merge the
    default branch must have moved by exactly that commit to exactly that tree, or the
    lander stops (:func:`land_in_order`). So what ends up on the default branch is the
    tree that was validated, one revertable commit per change.
Replies
    Each change gets one PR comment, ``Landed`` or ``Sent back, because ...``, and the
    session that handed it off, when it is alive on this machine and takes messages, is
    told the same line (:func:`crowsnest.switchboard.tell`). A change mergeset proved
    bad (it does not merge, it fails alone, or it fails with a change that landed) is
    sent back; one the budget left undecided stays queued for the next tick.
The switch
    Whether a repository lands through the lander is a variable on the repository
    itself (:data:`SWITCH_VARIABLE`), so every machine a session runs on reads the same
    answer: ``crowsnest lander on|off owner/name``. Off, ``crowsnest land`` refuses and
    the session lands its own change as before; turning it off sends every queued change
    back. This machine's ``[lander."owner/name"]`` table says *how* (checkout,
    validation command, batch size), never *whether*.
Status
    Every tick writes the repository's queue status (:mod:`crowsnest.queues`, #201) and
    appends one line per batch to ``runs.jsonl``: members, evaluations, seconds, what
    landed and what was sent back, which is what measures whether batching pays.

Seams, one keyword argument each: ``forge=`` (default :class:`GhForge`, the ``gh``
CLI), ``analyze=`` (default :func:`mergeset.analyze`), ``validate=`` (default built from
the settings with :func:`mergeset.command_validation`), ``depends=`` (default
:func:`mergeset.depends.check_change`), ``tell=`` (default :func:`_tell_session`),
``load=`` (default the one-minute load average), ``state_dir=`` and ``queues_dir=``.
``mergeset`` is the ``integrate`` extra.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from crowsnest.config import LanderSettings

#: The repository variable that is the switch: ``on`` lands through the lander.
SWITCH_VARIABLE = "CROWSNEST_LANDER"
ON = "on"
OFF = "off"

#: The sender a told session sees, and the prefix of every comment the lander writes.
SENDER = "crowsnest lander"

#: The hidden line a hand-off comment carries, read back by :func:`parse_handoff`.
HANDOFF_MARK = "<!-- crowsnest-lander handoff"

#: Seconds one ``gh`` or ``git`` call may take.
CALL_TIMEOUT = 60

#: The landing strategies :func:`land_in_order` knows.
LANDINGS = ("squash",)


class LanderError(RuntimeError):
    """A forge or git call failed in a way the tick must not paper over."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def slug(repo: str) -> str:
    """A file-system name for ``owner/name``.

    >>> slug('Me/Busy-App')
    'me--busy-app'
    """
    return repo.lower().replace("/", "--")


def queue_name(repo: str) -> str:
    """The repository's name in ``crowsnest queue``.

    >>> queue_name('me/app')
    'lander-me-app'
    """
    return "lander-" + repo.lower().replace("/", "-")


# --------------------------------------------------------------------------- the forge


def _run(argv: Sequence[str], *, cwd: str | None = None, input: str | None = None) -> str:
    """stdout of ``argv``; :class:`LanderError` with its stderr when it fails."""
    try:
        done = subprocess.run(
            list(argv),
            cwd=cwd,
            input=input,
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LanderError(f"{argv[0]}: {exc}") from exc
    if done.returncode:
        raise LanderError(
            f"{' '.join(argv[:4])} failed: {(done.stderr or done.stdout).strip()[:400]}"
        )
    return done.stdout


#: The PR fields the lander reads.
PR_FIELDS = (
    "number,title,url,state,isDraft,headRefName,headRefOid,baseRefName,body,labels,"
    "isCrossRepository"
)


@dataclass
class GhForge:
    """The forge through the ``gh`` CLI, for one repository ``owner/name``.

    Every write goes through the REST API (``gh api``), never ``gh pr edit``, which can
    exit 1 on the Projects (classic) deprecation and change nothing.
    """

    repo: str
    run: Callable[..., str] = _run

    def _api(self, *args: str, input: str | None = None) -> str:
        return self.run(["gh", "api", *args], input=input)

    def variable(self, name: str) -> str:
        try:
            out = self.run(["gh", "variable", "get", name, "-R", self.repo])
        except LanderError as exc:
            if "not found" in str(exc).lower():
                return ""
            raise
        return out.strip()

    def set_variable(self, name: str, value: str) -> None:
        self.run(["gh", "variable", "set", name, "-R", self.repo, "--body", value])

    def default_branch(self) -> str:
        return self._api(f"repos/{self.repo}", "--jq", ".default_branch").strip()

    def queued(self, label: str) -> list[dict]:
        out = self.run(
            [
                "gh",
                "pr",
                "list",
                "-R",
                self.repo,
                "--label",
                label,
                "--state",
                "open",
                "--limit",
                "200",
                "--json",
                PR_FIELDS,
            ]
        )
        return json.loads(out or "[]")

    def pr(self, number: int) -> dict:
        out = self.run(
            ["gh", "pr", "view", str(number), "-R", self.repo, "--json", PR_FIELDS]
        )
        return json.loads(out)

    def comments(self, number: int) -> list[str]:
        out = self._api(
            f"repos/{self.repo}/issues/{number}/comments?per_page=100",
            "--jq",
            "[.[].body]",
        )
        return json.loads(out or "[]")

    def add_label(self, number: int, label: str) -> None:
        try:
            self._api(
                f"repos/{self.repo}/labels",
                "-f",
                f"name={label}",
                "-f",
                "color=0e8a16",
                "-f",
                "description=handed to the standing lander",
            )
        except LanderError:
            pass  # it exists already
        self._api(f"repos/{self.repo}/issues/{number}/labels", "-f", f"labels[]={label}")

    def remove_label(self, number: int, label: str) -> None:
        try:
            self._api("-X", "DELETE", f"repos/{self.repo}/issues/{number}/labels/{label}")
        except LanderError as exc:
            if "label does not exist" not in str(exc).lower():
                raise

    def comment(self, number: int, body: str) -> None:
        self._api(
            f"repos/{self.repo}/issues/{number}/comments", "-F", "body=@-", input=body
        )

    def retarget(self, number: int, base: str) -> None:
        self._api(
            "-X", "PATCH", f"repos/{self.repo}/pulls/{number}", "-f", f"base={base}"
        )

    def children(self, branch: str) -> list[int]:
        out = self.run(
            [
                "gh",
                "pr",
                "list",
                "-R",
                self.repo,
                "--base",
                branch,
                "--state",
                "open",
                "--json",
                "number",
                "--jq",
                "[.[].number]",
            ]
        )
        return json.loads(out or "[]")

    def squash(self, number: int, *, head_sha: str, subject: str, body: str = "") -> None:
        self._api(
            "-X",
            "PUT",
            f"repos/{self.repo}/pulls/{number}/merge",
            "-f",
            "merge_method=squash",
            "-f",
            f"sha={head_sha}",
            "-f",
            f"commit_title={subject}",
            "-f",
            f"commit_message={body}",
        )

    def delete_branch(self, branch: str) -> None:
        try:
            self._api("-X", "DELETE", f"repos/{self.repo}/git/refs/heads/{branch}")
        except LanderError as exc:
            if "reference does not exist" not in str(exc).lower():
                raise


class DryForge:
    """A forge that reads through ``forge`` and records every write instead of doing it.

    ``only``: these PR numbers stand for the queue, labelled or not, so a repository can
    be measured before it is enrolled.
    """

    _WRITES = (
        "set_variable",
        "add_label",
        "remove_label",
        "comment",
        "retarget",
        "squash",
        "delete_branch",
    )

    def __init__(self, forge, *, only: Iterable[int] = ()):
        self.forge = forge
        self.only = [int(n) for n in only]
        self.writes: list[tuple] = []

    def queued(self, label: str) -> list[dict]:
        if self.only:
            return [self.forge.pr(n) for n in self.only]
        return self.forge.queued(label)

    def __getattr__(self, name):
        if name in self._WRITES:
            return lambda *a, **kw: self.writes.append((name, a, kw))
        return getattr(self.forge, name)


# --------------------------------------------------------------------------- git


def git(checkout: str, *args: str) -> str:
    """``git -C checkout args``, stdout stripped; :class:`LanderError` on failure."""
    return _run(["git", "-C", checkout, *args]).strip()


def tree_of(checkout: str, ref: str) -> str:
    return git(checkout, "rev-parse", f"{ref}^{{tree}}")


def merge_tree(checkout: str, ours: str, theirs: str) -> str | None:
    """The tree of merging ``theirs`` into ``ours`` (what a squash merge commits), or
    ``None`` when they conflict. No checkout, no working tree."""
    try:
        out = git(checkout, "merge-tree", "--write-tree", "--no-messages", ours, theirs)
    except LanderError:
        return None
    return out.splitlines()[0].strip() if out else None


def expected_trees(
    checkout: str, base: str, heads: Sequence[tuple[str, str]]
) -> list[str]:
    """The tree after each ``(id, head)`` lands in turn, as a squash merge makes them.

    Raises :class:`LanderError` when one would conflict: then the order mergeset gave
    does not reproduce on the forge, and nothing may land.
    """
    trees: list[str] = []
    current = base
    for change_id, head in heads:
        tree = merge_tree(checkout, current, head)
        if tree is None:
            raise LanderError(f"{change_id} conflicts when landed in this order")
        trees.append(tree)
        current = git(checkout, "commit-tree", tree, "-p", current, "-m", change_id)
    return trees


# --------------------------------------------------------------------------- hand-off


def parse_handoff(comments: Iterable[str]) -> dict:
    """The last hand-off marker among ``comments``: ``{session, name, host, at}``, or ``{}``.

    >>> parse_handoff(['hi', '<!-- crowsnest-lander handoff session=abc name=lane-2 host=mac at=2026-12-03T10:00:00+00:00 -->'])
    {'session': 'abc', 'name': 'lane-2', 'host': 'mac', 'at': '2026-12-03T10:00:00+00:00'}
    """
    found: dict = {}
    for body in comments:
        for line in str(body).splitlines():
            line = line.strip()
            if line.startswith(HANDOFF_MARK) and line.endswith("-->"):
                words = line[len(HANDOFF_MARK) : -3].split()
                found = dict(w.split("=", 1) for w in words if "=" in w)
    return found


def handoff_comment(*, session: Mapping, host: str, at: str) -> str:
    """The comment a hand-off leaves: one line for people, one marker for the lander."""
    name = str(session.get("name") or "") or "a person"
    mark = (
        f"{HANDOFF_MARK} session={session.get('session_id') or '-'} "
        f"name={str(session.get('name') or '-').replace(' ', '_')} host={host} at={at} -->"
    )
    return (
        f"**{SENDER}**: handed off by {name}. The lander validates it with the other "
        "ready changes and replies here: **Landed**, or **Sent back** with the reason.\n\n"
        + mark
    )


def enrolled(repo: str, *, forge=None) -> bool:
    """Whether ``repo`` lands through the lander: its :data:`SWITCH_VARIABLE` is ``on``."""
    forge = forge or GhForge(repo)
    return forge.variable(SWITCH_VARIABLE).strip().lower() == ON


def hand_off(
    number: int,
    repo: str,
    *,
    settings: LanderSettings | None = None,
    forge=None,
    session: Mapping | None = None,
    host: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Hand PR ``number`` of ``repo`` to the lander; ``{"queued", "why", ...}``.

    Refused (``queued`` false, ``why`` says what to do instead) when the repository is
    not enrolled, the PR is not open, or it is a draft. Handing off twice is harmless:
    the label is already there and the marker is rewritten.
    """
    forge = forge or GhForge(repo)
    label = (settings or LanderSettings()).label
    out = {"repo": repo, "number": number, "queued": False}
    if not enrolled(repo, forge=forge):
        out["why"] = (
            f"{repo} does not land through the lander ({SWITCH_VARIABLE} is not on): "
            "land it yourself (the landing-a-branch skill)"
        )
        return out
    pr = forge.pr(number)
    if pr.get("state") != "OPEN":
        out["why"] = f"#{number} is {str(pr.get('state', '')).lower()}, not open"
        return out
    if pr.get("isDraft"):
        out["why"] = f"#{number} is a draft: mark it ready first (gh pr ready {number})"
        return out
    if session is None:
        from crowsnest.lineage import current_session

        session = current_session()
    forge.add_label(number, label)
    forge.comment(
        number,
        handoff_comment(
            session=session, host=host or socket.gethostname(), at=_iso(now or _now())
        ),
    )
    out.update(queued=True, title=pr.get("title", ""), label=label)
    out["why"] = (
        f"#{number} is queued; do not merge it yourself. The lander replies on the PR "
        "(and here, when this session is alive): Landed, or Sent back with the reason."
    )
    return out


# --------------------------------------------------------------------------- choosing


@dataclass
class Queued:
    """One open PR carrying the label, with what the tick learned about it."""

    pr: dict
    handoff: dict = field(default_factory=dict)

    @property
    def number(self) -> int:
        return int(self.pr["number"])

    @property
    def id(self) -> str:
        return f"#{self.number}"

    @property
    def head(self) -> str:
        return str(self.pr.get("headRefOid") or "")

    @property
    def branch(self) -> str:
        return str(self.pr.get("headRefName") or "")

    @property
    def base(self) -> str:
        return str(self.pr.get("baseRefName") or "")

    @property
    def title(self) -> str:
        return str(self.pr.get("title") or "")

    @property
    def handed_at(self) -> str:
        return str(self.handoff.get("at") or "")


def pick_batch(ready: Sequence[Queued], size: int, *, default: str) -> list[Queued]:
    """Up to ``size`` changes, oldest hand-off first, stacks whole: a change based on
    another queued change rides only with it (its parent's tree is not on ``default``).

    >>> q = lambda n, base='main', at='': Queued({'number': n, 'baseRefName': base,
    ...     'headRefName': f'b{n}'}, {'at': at})
    >>> [c.number for c in pick_batch([q(3, at='2'), q(1, at='1'), q(2, 'b1', '3')], 2, default='main')]
    [1, 3]
    >>> [c.number for c in pick_batch([q(1, at='1'), q(2, 'b1', '2')], 4, default='main')]
    [1, 2]
    """
    by_branch = {c.branch: c for c in ready}

    def root_of(change: Queued) -> Queued:
        seen = set()
        while (
            change.base != default and change.base in by_branch and change.id not in seen
        ):
            seen.add(change.id)
            change = by_branch[change.base]
        return change

    chosen: list[Queued] = []
    for change in sorted(ready, key=lambda c: (c.handed_at or "~", c.number)):
        if len(chosen) >= size:
            break
        if change.base != default and root_of(change).base != default:
            continue  # based on a branch that is neither the default nor queued
        parent = by_branch.get(change.base) if change.base != default else None
        if parent is not None and parent not in chosen:
            continue  # its parent did not get a seat: it waits with it
        chosen.append(change)
    return chosen


def why_dropped(change_id: str, analysis, *, landed: Iterable[str] = ()) -> str:
    """Why mergeset kept ``change_id`` out, in one sentence, or ``''`` when it was not
    proven bad (the budget ran out first): then the change stays queued.
    """
    landed = set(landed)
    files = analysis.singleton_conflicts.get(change_id)
    if files:
        return (
            f"it does not merge onto the default branch: conflicts in {_names(files)}. "
            "Merge the default branch in, resolve, and hand it off again."
        )
    for a, b, files in analysis.textual_conflicts:
        if change_id in (a, b):
            other = b if a == change_id else a
            when = " (landed in this batch)" if other in landed else ""
            return (
                f"it conflicts with {other}{when} in {_names(files)}. "
                "Merge the default branch in after it lands, resolve, and hand it off again."
            )
    for conflict in sorted(analysis.conflicts, key=len):
        if change_id not in conflict:
            continue
        others = sorted(conflict - {change_id})
        evidence = _failure_of(analysis, conflict)
        if not others:
            return f"it fails validation alone on the default branch{evidence}."
        with_ = ", ".join(o + (" (landed)" if o in landed else "") for o in others)
        return (
            f"it fails validation together with {with_}{evidence}. "
            "Merge the default branch in, fix, and hand it off again."
        )
    return ""


def _names(files: Sequence[str], limit: int = 4) -> str:
    files = list(files)
    shown = ", ".join(f"`{f}`" for f in files[:limit])
    return shown + (f" and {len(files) - limit} more" if len(files) > limit else "")


def _failure_of(analysis, conflict) -> str:
    """``: <failing tests>`` from the log row that failed ``conflict``, or ``''``."""
    log = getattr(analysis, "log", None)
    for row in reversed(list(log.rows) if log is not None else []):
        outcome = getattr(row, "validation", None)
        if (
            getattr(row, "subset", None) == conflict
            and outcome is not None
            and not outcome.ok
        ):
            tests = list(outcome.failing_tests or outcome.failing_files or ())[:5]
            if tests:
                return ": " + ", ".join(f"`{t}`" for t in tests)
            tail = (
                (outcome.stdout_tail or "").strip().splitlines()[-1:]
                if outcome.stdout_tail
                else []
            )
            return f": `{tail[0][:200]}`" if tail else ""
    return ""


# --------------------------------------------------------------------------- landing


def land_in_order(
    checkout: str,
    forge,
    *,
    default: str,
    base_sha: str,
    members: Sequence[Queued],
    gated_tree: str,
    landing: str = "squash",
    fetch: Callable[[], None] | None = None,
) -> dict:
    """Land ``members`` one at a time onto ``default``, each as one squash commit.

    Every intermediate tree is computed first; the last must equal ``gated_tree`` (what
    was validated), or nothing lands. After each merge the default branch must have
    moved by exactly one commit, from the previous tip, to exactly the expected tree;
    otherwise the lander stops there (``halted`` says why) and leaves the rest queued.
    ``{"landed": [(id, sha)], "halted": str}``.
    """
    if landing not in LANDINGS:
        raise ValueError(f"landing must be one of {LANDINGS}, not {landing!r}")
    fetch = fetch or (lambda: git(checkout, "fetch", "--quiet", "origin"))
    trees = expected_trees(checkout, base_sha, [(m.id, m.head) for m in members])
    if trees and trees[-1] != gated_tree:
        return {
            "landed": [],
            "halted": "landing one at a time would not reproduce the validated tree",
        }
    landed: list[tuple[str, str]] = []
    tip = base_sha
    for member, tree in zip(members, trees):
        if member.base != default:
            forge.retarget(member.number, default)
        forge.squash(
            member.number,
            head_sha=member.head,
            subject=f"{member.title} (#{member.number})",
            body=f"Landed by {SENDER} with {', '.join(m.id for m in members)}.",
        )
        fetch()
        new_tip = git(checkout, "rev-parse", f"origin/{default}")
        parents = git(checkout, "rev-list", "--parents", "-n", "1", new_tip).split()[1:]
        if parents != [tip] or tree_of(checkout, new_tip) != tree:
            landed.append((member.id, new_tip))
            return {
                "landed": landed,
                "halted": (
                    f"after {member.id} the default branch is {new_tip[:8]}, not one "
                    f"commit on {tip[:8]} with the expected tree: stopped landing"
                ),
            }
        landed.append((member.id, new_tip))
        tip = new_tip
    return {"landed": landed, "halted": ""}


# --------------------------------------------------------------------------- the tick


def _state_dir(repo: str, path: str | Path | None = None) -> Path:
    from crowsnest.paths import data_dir

    root = Path(path) if path else data_dir() / "lander"
    return root / slug(repo)


def _read_state(folder: Path) -> dict:
    try:
        doc = json.loads((folder / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _write_state(folder: Path, state: Mapping) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"state.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, folder / "state.json")


def _append_run(folder: Path, row: Mapping) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


@contextmanager
def _one_at_a_time(folder: Path):
    """Yield True when this process holds the repository's tick lock, else False."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "tick.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _load() -> float:
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


def _default_validate(settings: LanderSettings):
    from mergeset import command_validation

    return command_validation(
        settings.validate,
        timeout=settings.timeout_minutes * 60,
        narrow=settings.narrow or None,
    )


def _default_depends(repo: str, number: int, body: str):
    from mergeset.depends import ChangeRef, check_change

    return check_change(ChangeRef(repo, number), body=body)


def _tell_session(
    handoff: Mapping, text: str, *, repo: str = "", branch: str = ""
) -> str:
    """Tell the session that handed a change off, when it is alive on this machine and
    takes messages; ``'told'`` or why not. Never raises."""
    try:
        from crowsnest.conflictwarn import _accepts
        from crowsnest.guard import _local_sessions
        from crowsnest.registry import pid_alive
        from crowsnest.switchboard import tell

        if handoff.get("host") and handoff["host"] != socket.gethostname():
            return f"handed off on {handoff['host']}"
        sessions = _local_sessions(home=None, config=None, is_alive=pid_alive)
        wanted = handoff.get("session")
        match = [s for s in sessions if wanted and s.session_id == wanted]
        if not match and repo and branch:
            from crowsnest.conflictwarn import owners

            match = owners(repo, {branch: branch}, sessions).get(branch, [])
        if not match:
            return "no live session"
        for session in match:
            if _accepts(session):
                tell(session, text, sender=SENDER, busy_ok=True)
        return "told"
    except Exception as exc:  # noqa: BLE001 -- a reply that cannot be delivered is not a failed tick
        return f"not told: {exc}"


def _reply(forge, change: Queued, text: str, *, tell, repo: str) -> dict:
    forge.comment(change.number, f"**{SENDER}**: {text}")
    told = tell(
        change.handoff, f"{repo}{change.id} {text}", repo=repo, branch=change.branch
    )
    return {"id": change.id, "text": text, "told": told}


def send_back(forge, change: Queued, why: str, *, label: str, tell, repo: str) -> dict:
    """Take ``change`` out of the queue, and say why on the PR and to its session."""
    forge.remove_label(change.number, label)
    return _reply(forge, change, f"**Sent back**, because {why}", tell=tell, repo=repo)


def tick(
    repo: str,
    *,
    settings: LanderSettings | None = None,
    forge=None,
    analyze: Callable | None = None,
    validate: Callable | None = None,
    depends: Callable | None = None,
    tell: Callable | None = None,
    load: Callable[[], float] = _load,
    now: datetime | None = None,
    state_dir: str | Path | None = None,
    queues_dir: str | Path | None = None,
    dry_run: bool = False,
    only: Sequence[int] = (),
) -> dict:
    """One pass of the lander over ``repo``: collect, validate one batch, land, reply.

    ``dry_run`` validates the batch and says what would land and what would be sent
    back, writing nothing to the forge, telling no session and leaving the queue status
    alone; it also runs on a repository that is not enrolled, over the PRs in ``only``
    (labelled or not), which is how a repository is measured before it is enrolled. Its
    ``runs.jsonl`` line is marked ``dry_run``.

    Returns what it did, JSON-able: ``state`` (``off``, ``busy``, ``waiting``,
    ``idle``, ``base-red``, ``landed``, ``halted``, ``error``), and the ids landed,
    sent back and held. It also writes the queue status and, for a batch, one line of
    ``runs.jsonl``. Raises nothing a forge or git hiccup causes: that is ``error``,
    and the next tick tries again from the forge's state.
    """
    from crowsnest.config import lander_settings
    from crowsnest.queues import write_status

    started = time.monotonic()
    now = now or _now()
    settings = settings or lander_settings(repo)
    forge = forge or GhForge(repo)
    if dry_run:
        forge = DryForge(forge, only=only)
        tell = lambda *a, **kw: "dry run: not told"
    tell = tell or _tell_session
    folder = _state_dir(repo, state_dir)
    status: dict = {
        "kind": "lander",
        "repo": repo,
        "running": True,
        "interval_s": int(settings.interval_minutes * 60),
    }
    result: dict = {"repo": repo, "landed": [], "sent_back": [], "held": []}

    def finish(state: str, waiting_on: str = "", **extra) -> dict:
        result.update(state=state, **extra)
        if waiting_on:
            result["waiting_on"] = waiting_on
        state_doc = _read_state(folder)
        today = now.date().isoformat()
        landed_today = state_doc.get("landed_today", {})
        if result["landed"]:
            landed_today = {today: landed_today.get(today, 0) + len(result["landed"])}
            state_doc["landed_today"] = landed_today
            _write_state(folder, state_doc)
        status.update(
            state=state,
            waiting_on=waiting_on,
            running=state != "off",
            counts={
                "ready": result.get("ready", 0),
                "landed_today": landed_today.get(today, 0),
                "held": len(result["held"]),
            },
            held=[{"id": h["id"], "why": h["why"]} for h in result["held"]],
            batch=result.get("batch", []),
            note=result.get("note", ""),
        )
        try:
            if not dry_run:
                write_status(queue_name(repo), status, queues_dir=queues_dir, now=now)
        except OSError as exc:
            result["status_error"] = str(exc)
        if dry_run:
            result["dry_run"] = True
            result["writes_skipped"] = len(forge.writes)
        result["seconds"] = round(time.monotonic() - started, 1)
        return result

    try:
        if not dry_run and not enrolled(repo, forge=forge):
            return finish("off")
    except LanderError as exc:
        return finish("error", note=str(exc))

    with _one_at_a_time(folder) as mine:
        if not mine:
            result.update(state="busy", note="another tick of this lander is running")
            return result
        try:
            return _tick_locked(
                repo,
                settings=settings,
                forge=forge,
                analyze=analyze,
                validate=validate,
                depends=depends,
                tell=tell,
                load=load,
                now=now,
                folder=folder,
                result=result,
                finish=finish,
                dry_run=dry_run,
            )
        except Exception as exc:  # noqa: BLE001 -- a timer must survive one bad tick; the status says why
            return finish("error", note=f"{type(exc).__name__}: {exc}")


def _age_minutes(at: str, now: datetime) -> float:
    try:
        moment = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return float("inf")
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (now - moment).total_seconds() / 60


def _tick_locked(
    repo,
    *,
    settings,
    forge,
    analyze,
    validate,
    depends,
    tell,
    load,
    now,
    folder,
    result,
    finish,
    dry_run=False,
):
    label = settings.label
    checkout = os.path.expanduser(settings.checkout)
    if not checkout or not settings.validate:
        return finish(
            "error", note=f'[lander."{repo}"] needs a checkout and a validate command'
        )

    queued = [Queued(pr) for pr in forge.queued(label)]
    default = forge.default_branch()
    ready: list[Queued] = []
    for change in queued:
        change.handoff = parse_handoff(forge.comments(change.number))
        if change.pr.get("isDraft"):
            result["sent_back"].append(
                send_back(
                    forge,
                    change,
                    "it is a draft: mark it ready and hand it off again.",
                    label=label,
                    tell=tell,
                    repo=repo,
                )
            )
            continue
        if change.pr.get("isCrossRepository"):
            result["sent_back"].append(
                send_back(
                    forge,
                    change,
                    "it comes from a fork, which the lander does not land.",
                    label=label,
                    tell=tell,
                    repo=repo,
                )
            )
            continue
        report = (depends or _default_depends)(
            repo, change.number, change.pr.get("body") or ""
        )
        if not report.ready:
            blocked = [f"{d.ref}: {d.reason}" for d in report.blocked]
            if report.errors or blocked:
                why = "; ".join([*report.errors, *blocked])
                result["sent_back"].append(
                    send_back(
                        forge,
                        change,
                        f"its Depends-On lines cannot be met: {why}.",
                        label=label,
                        tell=tell,
                        repo=repo,
                    )
                )
                continue
            waits = "; ".join(f"{d.ref}: {d.reason}" for d in report.waiting)
            result["held"].append({"id": change.id, "why": f"waits for {waits}"})
            continue
        ready.append(change)
    result["ready"] = len(ready)
    if not ready:
        return finish("idle")

    batch = pick_batch(ready, settings.batch, default=default)
    unseated = [
        c
        for c in ready
        if c not in batch
        and c.base != default
        and c.base not in {q.branch for q in queued}
    ]
    for change in unseated:
        result["sent_back"].append(
            send_back(
                forge,
                change,
                f"it is based on `{change.base}`, which is neither `{default}` nor "
                "a queued change: retarget it and hand it off again.",
                label=label,
                tell=tell,
                repo=repo,
            )
        )
    if not batch:
        return finish("idle")
    oldest = max(_age_minutes(c.handed_at, now) for c in batch)
    if len(batch) < settings.min_batch and oldest < settings.wait_minutes:
        result["batch"] = [{"id": c.id, "title": c.title} for c in batch]
        return finish(
            "waiting",
            f"more ready changes (oldest waited {oldest:.0f} of {settings.wait_minutes:.0f} min)",
        )
    if settings.max_load and load() > settings.max_load:
        return finish(
            "waiting",
            f"the machine's load ({load():.0f}) to fall under {settings.max_load:.0f}",
        )

    git(checkout, "fetch", "--quiet", "origin")
    base_sha = git(checkout, "rev-parse", f"origin/{default}")
    result["batch"] = [{"id": c.id, "title": c.title} for c in batch]
    state = _read_state(folder)
    base_tree = tree_of(checkout, base_sha)
    check_base = state.get("last_gated_tree") != base_tree

    from mergeset import Change, persistent_worktree

    changes = [
        Change(
            id=c.id,
            head=c.head,
            base=f"origin/{c.base}",
            source="pr",
            meta={"number": c.number, "title": c.title, "head_ref": c.branch},
        )
        for c in batch
    ]
    worktree = os.path.expanduser(settings.worktree) or str(folder / "worktree")
    if not os.path.exists(worktree):
        persistent_worktree(checkout, base_sha, worktree)
    if analyze is None:
        from mergeset import analyze
    common = {
        "base": base_sha,
        "validate": validate or _default_validate(settings),
        "base_failure": "report",
        "narrow_to_failing": bool(settings.narrow),
        "use_ci_status": False,
        "reuse_worktree": worktree,
    }
    analysis = analyze(
        checkout,
        changes,
        check_base=check_base,
        max_evaluations=settings.max_evaluations,
        **common,
    )
    run = {
        "at": _iso(now),
        "repo": repo,
        "base": base_sha,
        "members": [c.id for c in batch],
        "checked_base": check_base,
        "evaluations": analysis.evaluations_this_run,
        "narrowed": getattr(analysis, "narrowed_evaluations", 0),
    }
    if analysis.pre_existing:
        # A red default branch blames no change, but it must not hold back the change
        # that fixes it: one run of the whole batch, and if that passes, it lands. Its own
        # log: in the shared one the failed base marks every set bad unseen.
        from mergeset import EvaluationLog, MemoryLines

        fixed = analyze(
            checkout,
            changes,
            check_base=False,
            max_evaluations=1,
            log=EvaluationLog(MemoryLines()),
            **common,
        )
        run["evaluations"] += fixed.evaluations_this_run
        whole = {c.id for c in batch}
        mends = [
            p
            for p in fixed.merge_plan()
            if p.get("verified") and set(p["changes"]) == whole
        ]
        if not mends:
            state["base_red_for"] = base_sha
            _write_state(folder, state)
            run.update(outcome="base-red")
            _append_run(folder, run)
            note = (
                f"the default branch {base_sha[:8]} fails its own check, and this batch "
                f"does not fix it: {analysis.pre_existing}"
            )
            return finish("base-red", "a fix on the default branch", note=note)
        run["fixed_base"] = True
        analysis = fixed

    plans = [p for p in analysis.merge_plan() if p.get("verified")]
    if not plans:
        run.update(outcome="undecided", aborted=analysis.aborted or "")
        _append_run(folder, run)
        return finish(
            "waiting",
            "a decision mergeset could not reach within its budget",
            note=analysis.aborted or "no verified set",
        )
    plan = plans[0]
    if dry_run:
        run.update(
            outcome="dry-run",
            dry_run=True,
            would_land=list(plan["changes"]),
            would_drop=list(plan["dropped"]),
            exhausted=analysis.exhausted,
        )
        _append_run(folder, run)
        result["would_land"] = list(plan["changes"])
        result["would_send_back"] = [
            {"id": i, "why": why_dropped(i, analysis, landed=plan["changes"])}
            for i in plan["dropped"]
        ]
        return finish("dry-run")
    by_id = {c.id: c for c in batch}
    members = [by_id[i] for i in plan["changes"]]

    from mergeset.gitops import merge_sequence

    if members:
        merged = merge_sequence(
            checkout, base_sha, [(i, by_id[i].head) for i in plan["merge"]]
        )
        gated_tree = tree_of(checkout, merged.commit)
        if git(checkout, "rev-parse", f"origin/{default}") != base_sha:
            run.update(outcome="base-moved")
            _append_run(folder, run)
            return finish(
                "waiting", "the next tick: the default branch moved during validation"
            )
        git(checkout, "fetch", "--quiet", "origin")
        if git(checkout, "rev-parse", f"origin/{default}") != base_sha:
            run.update(outcome="base-moved")
            _append_run(folder, run)
            return finish(
                "waiting", "the next tick: the default branch moved during validation"
            )
        for m in members:
            current = forge.pr(m.number)
            if current.get("headRefOid") != m.head or current.get("state") != "OPEN":
                run.update(outcome="head-moved", moved=m.id)
                _append_run(folder, run)
                return finish(
                    "waiting", f"the next tick: {m.id} changed during validation"
                )
        outcome = land_in_order(
            checkout,
            forge,
            default=default,
            base_sha=base_sha,
            members=members,
            gated_tree=gated_tree,
            landing=settings.landing,
        )
        landed_ids = [i for i, _ in outcome["landed"]]
        for change_id, sha in outcome["landed"]:
            change = by_id[change_id]
            for child in forge.children(change.branch):
                forge.retarget(child, default)
            forge.remove_label(change.number, label)
            forge.delete_branch(change.branch)
            others = [i for i in landed_ids if i != change_id]
            text = f"**Landed** as {sha[:8]} on `{default}`"
            if others:
                text += f", validated once together with {', '.join(others)}"
            text += f" (base {base_sha[:8]}, {analysis.evaluations_this_run} validation runs)."
            result["landed"].append(_reply(forge, change, text, tell=tell, repo=repo))
        if outcome["landed"] and not outcome["halted"]:
            state = _read_state(folder)
            state["last_gated_tree"] = gated_tree
            _write_state(folder, state)
        if outcome["halted"]:
            run.update(outcome="halted", landed=landed_ids, halted=outcome["halted"])
            _append_run(folder, run)
            return finish(
                "halted", "a person: " + outcome["halted"], note=outcome["halted"]
            )
    else:
        landed_ids = []

    for change_id in plan["dropped"]:
        change = by_id[change_id]
        why = why_dropped(change_id, analysis, landed=landed_ids)
        if why:
            result["sent_back"].append(
                send_back(forge, change, why, label=label, tell=tell, repo=repo)
            )
        else:
            result["held"].append(
                {"id": change_id, "why": "undecided this tick; stays queued"}
            )
    run.update(
        outcome="landed" if landed_ids else "none-landed",
        landed=landed_ids,
        sent_back=[s["id"] for s in result["sent_back"]],
        exhausted=analysis.exhausted,
    )
    _append_run(folder, run)
    return finish("landed" if landed_ids else "idle")


# --------------------------------------------------------------------------- the switch


def switch(
    repo: str,
    on: bool,
    *,
    settings: LanderSettings | None = None,
    forge=None,
    tell: Callable | None = None,
) -> dict:
    """Turn ``repo``'s lander on or off: one variable on the repository.

    Turning it off sends every queued change back ("land it yourself"), so nothing
    waits for a lander that will not come.
    """
    forge = forge or GhForge(repo)
    label = (settings or LanderSettings()).label
    forge.set_variable(SWITCH_VARIABLE, ON if on else OFF)
    out = {"repo": repo, "on": on, "sent_back": []}
    if not on:
        for pr in forge.queued(label):
            change = Queued(pr, parse_handoff(forge.comments(int(pr["number"]))))
            out["sent_back"].append(
                send_back(
                    forge,
                    change,
                    "the lander was turned off for this repository: land it yourself "
                    "(the landing-a-branch skill).",
                    label=label,
                    tell=tell or _tell_session,
                    repo=repo,
                )
            )
    return out
