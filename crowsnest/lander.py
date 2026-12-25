"""The standing lander: one per repository, it batches the changes handed to it, validates
each batch once with mergeset, and squash-lands each change in mergeset's order (#304).

In a repository where many sessions work in parallel lanes, each lane landing its own
change means each one merges the base back in, waits for a gate on its own, and lands
on a base that moved under it (in the pilot repository, half of all changes merged the
base back in and 40% merged before CI finished). A lander does that once for many:

Hand-off
    A session whose change is ready runs ``crowsnest land`` (:func:`hand_off`). Its PR
    gets the :data:`LABEL` and one comment recording who handed it off, and the session
    stops there: it does not merge (the merge hook refuses it, :mod:`crowsnest.dependsguard`).
Tick
    On a cadence (a timer runs ``crowsnest lander tick``), :func:`tick` collects the
    open PRs carrying the label, sets aside drafts and changes whose ``Depends-On``
    changes are not in yet, and takes up to ``batch`` of the rest, oldest first, stacks
    whole. One :func:`mergeset.analyze` validates them merged together onto the default
    branch: the base is checked first (unless its tree is the one the last batch gated,
    version bumps marked ``[skip ci]`` since then aside,
    with the same validator, less than :data:`BASE_TRUST_HOURS` ago; i2mint/mergeset#68),
    and only a failure is searched, narrowed to the failing tests where the validator
    can (i2mint/mergeset#72).
Landing
    The best set mergeset verified lands one squash commit per stack tip (a lone change
    is its own tip), in mergeset's order; a stack lands bottom-up, each of its changes
    squash-merged through the forge in turn (so every PR reads as merged to ``gh`` and
    to anything that waits on it, #649). Before the first merge every
    intermediate tree is computed with ``git merge-tree`` and the last must equal the
    gated tree; before each merge the default branch, the switch and the PRs are read
    again; after each merge the default branch must have moved by exactly that commit to
    exactly that tree. Anything else stops the landing there (:func:`land_in_order`).
Replies
    Each change gets one PR comment, ``Landed`` or ``Sent back, because ...``, and the
    session that handed it off, when it is alive on this machine and takes messages, is
    told the same line. A change is sent back only when mergeset proved it bad (it does
    not merge, it fails alone on a base checked this tick, or it fails with changes
    that landed) or the forge refused to merge it; anything else stays queued. When the
    default branch moves under a run before anything lands, the batch is rebased onto it
    and gated once more (:func:`rebased_tree`, up to :data:`REBASES` times), and lands
    if that passes; otherwise each change gets one ``Still queued`` comment per head
    (no session is woken: there is nothing to do). After a landing on a moved base,
    nothing dropped is sent back that tick, since mergeset's evidence was against the
    old base (#592). A reply is written down before its first step, as a merge is
    before it is asked for, and what the forge did not take, or a run did not get to, the
    next tick finishes, once (#848).
The switch, and the heartbeat
    Whether a repository lands through the lander is a variable on the repository
    itself (:data:`SWITCH_VARIABLE`), so every machine a session runs on reads the same
    answer: ``crowsnest lander on|off owner/name``. Every tick also stamps
    :data:`HEARTBEAT_VARIABLE`, and stamps it again every :data:`BEAT_EVERY_S` while it
    runs and a gate run has started or ended within :func:`quiet_limit_s` (#569: a gate
    can outlast the stale window; a lander stuck in one step must not); a lander whose
    stamp is older than
    :data:`STALE_AFTER_HOURS` is treated as absent (:func:`accepting`): ``crowsnest land``
    says so, and the merge hook lets sessions merge again. This machine's
    ``[lander."owner/name"]`` table says *how* (checkout, validation, batch size).
Status
    Every tick writes the repository's queue status (:mod:`crowsnest.queues`, #201;
    ``validating`` before the long run) and appends one line per batch to
    ``runs.jsonl``: members, evaluations, what landed and what was sent back, which is
    what measures whether batching pays.

Seams, one keyword argument each: ``forge=`` (default :class:`GhForge`, the ``gh``
CLI), ``analyze=`` (default :func:`mergeset.analyze`), ``validate=`` (default built from
the settings with :func:`mergeset.command_validation`), ``depends=`` (default
:func:`mergeset.depends.check_change`), ``tell=`` (default :func:`_tell_session`),
``load=`` (default the one-minute load average), ``state_dir=`` and ``queues_dir=``.
``mergeset`` is the ``integrate`` extra.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePath
from urllib.parse import quote

from crowsnest.config import LanderSettings

#: The repository variable that is the switch: ``on`` lands through the lander.
SWITCH_VARIABLE = "CROWSNEST_LANDER"
#: The repository variable every tick stamps with the time it started.
HEARTBEAT_VARIABLE = "CROWSNEST_LANDER_TICK"
#: The repository variable every tick stamps with the box it runs on (#635): one box
#: carries a repository's lander at a time, and a tick refuses while another box's
#: heartbeat is recent (:func:`elsewhere`). Kept apart from the heartbeat so a reader of
#: the heartbeat alone (an older crowsnest) reads it as it always did.
HOST_VARIABLE = "CROWSNEST_LANDER_HOST"
ON = "on"
OFF = "off"

#: A lander whose last tick is older than this is treated as absent.
STALE_AFTER_HOURS = 3.0

#: How often a lander restamps :data:`HEARTBEAT_VARIABLE` while it validates (#569): a
#: gate can outrun :data:`STALE_AFTER_HOURS`, and a lander that looks absent mid-run
#: lets sessions merge under it and halt the run. Well inside the stale window.
BEAT_EVERY_S = 15 * 60

#: How long a base tree gated by the last batch is trusted without checking it again.
BASE_TRUST_HOURS = 12.0
#: How a commit says that no check needs to run on it, as a release's version bump does.
NO_CHECK = re.compile(
    r"\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]", re.IGNORECASE
)
#: How many such commits may follow the gated one.
MOST_UNCHECKED = 10

#: How long a red default branch, with no new change handed off, is left before it is
#: checked again. Measured on the pilot: a red base costs about eight gate runs a tick
#: (the base, the batch, each change alone, each run twice), so repeating it every tick
#: while nothing changed spends a night of machine time to learn nothing.
RED_RECHECK_HOURS = 2.0

#: How many ticks in a row a gate's failure may be put down to the machine (a full disk,
#: #717) before it is read as any other failure: a test that itself prints ``ENOSPC``, or a
#: change that eats the memory, must not hold the queue for good.
MACHINE_TRIES = 3

#: How long after the last one such a failure still counts towards :data:`MACHINE_TRIES`.
MACHINE_FAILURE_HOURS = 24

#: The label that hands a change to the lander. A protocol between machines, so it is
#: not configurable per machine.
LABEL = "lander"

#: The sender a told session sees, and the prefix of every comment the lander writes.
SENDER = "crowsnest lander"

#: The hidden line a hand-off comment carries, read back by :func:`parse_handoff`.
HANDOFF_MARK = "<!-- crowsnest-lander handoff"

#: Seconds one ``gh`` or ``git`` call may take.
CALL_TIMEOUT = 60

#: The landing strategies :func:`land_in_order` knows.
LANDINGS = ("squash",)

#: ``risk`` values a lander table may give (``""``: no change is singled out).
RISKS = ("", "history")


def _mergeset_has_fail_first() -> bool:
    """Whether the installed mergeset has the failure history (``fail_first``, ``risk``)."""
    import importlib.util

    try:
        return importlib.util.find_spec("mergeset.history") is not None
    except ModuleNotFoundError:
        return False


#: Branch names never deleted after a landing, whatever a PR's head is called.
KEEP_BRANCHES = frozenset({"main", "master", "develop", "dev", "trunk"})


class LanderError(RuntimeError):
    """A forge or git call failed in a way the tick must not paper over;
    ``exit_status`` and ``out`` (its stdout) are the program's, when it ran to its end."""

    exit_status: int | None = None
    out: str = ""


class Unreproducible(LanderError):
    """Landing the tips one squash at a time would not give the validated tree;
    ``change_id`` is the change at which it goes wrong."""

    def __init__(self, change_id: str, why: str) -> None:
        """Keep the ``change_id`` at which the squashes stop reproducing the validated tree, with ``why``."""
        super().__init__(f"{change_id} {why}")
        self.change_id = change_id


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _parse(at) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(at))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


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


#: How long a repository this box handed a change to stays in ``crowsnest queue`` (#674).
HANDED_KEEP_DAYS = 30

_REPO = re.compile(r"[\w.-]+/[\w.-]+")


def _handed_dir(path: str | Path | None = None) -> Path:
    from crowsnest.paths import data_dir

    return Path(path) if path else data_dir() / "lander" / "handed"


def remember_hand_off(
    repo: str, *, path: str | Path | None = None, now: datetime | None = None
) -> None:
    """Record that a session on this box handed a change to ``repo``'s lander, so
    ``crowsnest queue`` lists that lander though it never ran here (#674). One file per
    repository (:func:`slug`), holding its name and dated by its time, so two sessions
    handing off at once never lose each other's record."""
    if not _REPO.fullmatch(repo):
        return
    folder = _handed_dir(path)
    folder.mkdir(parents=True, exist_ok=True)
    where = folder / slug(repo)
    tmp = folder / f".{slug(repo)}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(repo, encoding="utf-8")
    os.replace(tmp, where)
    if now is not None:
        os.utime(where, (now.timestamp(), now.timestamp()))


def handed_repos(
    *, path: str | Path | None = None, now: datetime | None = None
) -> list[str]:
    """The repositories this box handed a change to within :data:`HANDED_KEEP_DAYS`."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=HANDED_KEEP_DAYS)
    out = []
    try:
        files = list(_handed_dir(path).iterdir())
    except OSError:
        return []
    for file in files:
        if file.name.startswith("."):
            continue
        try:
            repo = file.read_text(encoding="utf-8").strip()
            when = file.stat().st_mtime
        except (OSError, UnicodeDecodeError):
            continue  # one stray file hides no other record
        if _REPO.fullmatch(repo) and when >= since.timestamp():
            out.append(repo)
    return sorted(out)


# --------------------------------------------------------------------------- the forge


class Unanswered(LanderError):
    """A forge call that got no answer about what it asked: the network, a timeout, the
    forge's own trouble (5xx), or this machine's credentials (401, 403, 429). It says
    nothing about a change, and its words are this machine's, never a comment's."""


def _forge_said(text: str) -> tuple[str, str]:
    """The forge's words and its status in what a failed ``gh`` printed, on one line;
    the status is ``""`` when the forge answered nothing.

    >>> _forge_said("gh api failed: gh: Not mergeable (HTTP 405)")
    ('Not mergeable (HTTP 405)', '405')
    >>> _forge_said("gh: Rules broken\\n\\nCheck ci is expected.\\n\\n (HTTP 405)")
    ('Rules broken Check ci is expected. (HTTP 405)', '405')
    >>> _forge_said("gh: Not Found (HTTP 404)\\ngh: This needs the `workflow` scope.")
    ('Not Found (HTTP 404)', '404')
    >>> _forge_said("error connecting to api.github.com")
    ('error connecting to api.github.com', '')
    """
    _, after, words = text.partition("gh: ")
    words = words if after else text
    lines = [words] if after else text.splitlines()  # its words may take several lines
    for said in lines:
        if found := re.search(r"^.*?\(HTTP (\d{3})\)", said, re.DOTALL):
            return " ".join(found[0].split()), found[1]
    return " ".join(words.split()), ""


def _unanswered(argv: Sequence[str], said: str) -> bool:
    """Whether a failed ``argv`` that printed ``said`` is :class:`Unanswered`.

    >>> _unanswered(["gh", "api"], "gh: Pull Request is not mergeable (HTTP 405)")
    False
    >>> _unanswered(["gh", "api"], "error connecting to api.github.com")
    True
    """
    if argv[0] != "gh":
        return False
    status = _forge_said(said)[1]
    return not status or status[0] == "5" or status in ("401", "403", "429")


def _forge_words(message: str) -> str:
    """The forge's own words in a :class:`LanderError`'s ``message``, fit for a comment.

    >>> _forge_words("gh api -X PUT failed: gh: Not mergeable (HTTP 405)")
    'Not mergeable (HTTP 405)'
    """
    return _forge_said(message)[0]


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
        raise Unanswered(f"{argv[0]}: {exc}") from exc
    if done.returncode:
        said = (done.stderr or done.stdout).strip()
        kind = Unanswered if _unanswered(argv, said) else LanderError
        said = said if len(said) <= 400 else said[:399] + "…"
        error = kind(f"{' '.join(argv[:4])} failed: {said}")
        error.exit_status, error.out = done.returncode, done.stdout
        raise error
    return done.stdout


#: How long a timed-out group has between SIGTERM and SIGKILL.
GROUP_GRACE_S = 1.0


class Groups:
    """The process groups of calls still running, for a caller that returns before they
    are done and must end them itself (``crowsnest queue``, #664: a daemon thread is
    frozen at exit before its own timeout can end its child). Starting a call and
    recording its group happen under one lock, and so does :meth:`close`, so a call is
    either recorded before the close (and ended with the rest) or never started."""

    def __init__(self) -> None:
        import threading

        self._lock = threading.Lock()
        self._live: set[int] = set()
        self.closed = False

    def start(self, popen: Callable[[], subprocess.Popen]) -> subprocess.Popen:
        """``popen()``, recorded; :class:`LanderError` once closed, without starting."""
        with self._lock:
            if self.closed:
                raise LanderError("past the deadline: not started")
            child = popen()
            self._live.add(child.pid)
            return child

    def done(self, pgid: int) -> None:
        with self._lock:
            self._live.discard(pgid)

    def close(self) -> list[int]:
        """Refuse every later start; the groups still running."""
        with self._lock:
            self.closed = True
            return sorted(self._live)


def end_groups(pgids: Sequence[int], *, grace: float = GROUP_GRACE_S) -> None:
    """End the process groups ``pgids``: SIGTERM to all, then SIGKILL to those still
    there after ``grace``. Nothing where there are no process groups (Windows, where a
    call left running at a deadline still outlives its caller)."""
    import signal

    from crowsnest.courier import group_alive

    if not pgids or not hasattr(os, "killpg"):
        return
    for pgid in pgids:
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGTERM)
    end = time.monotonic() + grace
    while time.monotonic() < end and any(group_alive(p) for p in pgids):
        time.sleep(0.05)
    for pgid in filter(group_alive, pgids):  # one that is gone may be another's by now
        with contextlib.suppress(OSError):
            os.killpg(pgid, signal.SIGKILL)


def _end_own_group(child: subprocess.Popen, *, grace: float = GROUP_GRACE_S) -> None:
    """End ``child``'s process group: SIGTERM, then SIGKILL to what is still there after
    ``grace``, the leader or the helpers it left behind (a helper cleaning up after its
    leader has the rest of the grace, #686). The leader is reaped as this waits, so a
    group that dies at once costs no grace (:func:`end_groups` cannot tell a zombie
    leader from a live one), and a group seen gone is sent nothing: its number may be
    another's by then."""
    import signal

    from crowsnest.courier import group_alive

    if not hasattr(os, "killpg"):  # pragma: no cover -- Windows has no process groups
        child.kill()
        child.wait()
        return
    end = time.monotonic() + grace
    with contextlib.suppress(OSError):
        os.killpg(child.pid, signal.SIGTERM)
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(timeout=grace)
    while there := group_alive(child.pid):
        if time.monotonic() >= end:
            break
        time.sleep(0.02)
    if there:
        with contextlib.suppress(OSError):
            os.killpg(child.pid, signal.SIGKILL)
    child.wait()


def run_in_group(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    input: str | None = None,
    timeout: float = CALL_TIMEOUT,
    groups: Groups | None = None,
) -> str:
    """:func:`_run`, with ``argv`` in a process group of its own: past ``timeout`` the
    whole group is ended (SIGTERM, then SIGKILL), helpers ``gh`` started included, and
    :class:`LanderError` says so. With ``groups``, the call is started and recorded
    there, and refused once they are closed."""

    def popen() -> subprocess.Popen:
        return subprocess.Popen(
            list(argv),
            cwd=cwd,
            stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )

    try:
        child = groups.start(popen) if groups is not None else popen()
    except OSError as exc:
        raise LanderError(f"{argv[0]}: {exc}") from exc
    try:
        try:
            out, err = child.communicate(input, timeout=max(0.0, timeout))
        except subprocess.TimeoutExpired:
            _end_own_group(child)
            raise LanderError(f"{argv[0]}: timed out after {timeout:.1f} s") from None
    finally:
        if groups is not None:
            groups.done(child.pid)
    if child.returncode and child.returncode < 0:
        raise LanderError(f"{argv[0]}: ended by signal {-child.returncode}")
    if child.returncode:
        raise LanderError(f"{' '.join(argv[:4])} failed: {(err or out).strip()[:400]}")
    return out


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
        """The value of the repository variable ``name``; ``""`` if it is not set."""
        try:
            out = self.run(["gh", "variable", "get", name, "-R", self.repo])
        except LanderError as exc:
            if "not found" in str(exc).lower():
                return ""
            raise
        return out.strip()

    def variables(self) -> dict[str, str]:
        """Every repository variable, by name, in one call."""
        out = self.run(
            ["gh", "variable", "list", "-R", self.repo, "--json", "name,value"]
        )
        try:
            rows = json.loads(out or "[]")
        except ValueError as exc:
            raise LanderError(f"gh variable list: unreadable answer: {exc}") from exc
        return {
            str(r.get("name")): str(r.get("value") or "")
            for r in rows
            if isinstance(r, dict)
        }

    def set_variable(self, name: str, value: str) -> None:
        """Set the repository variable ``name`` to ``value``."""
        self.run(["gh", "variable", "set", name, "-R", self.repo, "--body", value])

    def default_branch(self) -> str:
        """The name of the repository's default branch."""
        return self._api(f"repos/{self.repo}", "--jq", ".default_branch").strip()

    def queued(self, label: str) -> list[dict]:
        """The open pull requests carrying ``label``, as ``gh`` JSON (at most 200).

        GitHub finds them in its search index, which may lag behind a close or a label
        taken off a moment ago: what each one says of itself is what counts."""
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
        return [
            pr
            for pr in json.loads(out or "[]")
            if pr.get("state", "OPEN") == "OPEN"
            and ("labels" not in pr or label in {lb.get("name") for lb in pr["labels"]})
        ]

    def pr(self, number: int) -> dict:
        """The pull request ``number`` as ``gh`` JSON."""
        out = self.run(
            ["gh", "pr", "view", str(number), "-R", self.repo, "--json", PR_FIELDS]
        )
        return json.loads(out)

    def comments(self, number: int) -> list[str]:
        """The bodies of every comment on pull request ``number``, oldest first."""
        out = self._api(
            "--paginate",
            "--slurp",
            f"repos/{self.repo}/issues/{number}/comments?per_page=100",
        )
        pages = json.loads(out or "[]")
        return [str(c.get("body") or "") for page in pages for c in page]

    def add_label(self, number: int, label: str) -> None:
        """Put the label on ``number``, creating the label first if the repository has none of that name."""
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
        """Take the label off ``number``; a label that is not there is not an error."""
        try:
            self._api(
                "-X",
                "DELETE",
                f"repos/{self.repo}/issues/{number}/labels/{quote(label, safe='')}",
            )
        except LanderError as exc:
            if "label does not exist" not in str(exc).lower():
                raise

    def comment(self, number: int, body: str) -> None:
        """Comment ``body`` on ``number``."""
        self._api(
            f"repos/{self.repo}/issues/{number}/comments", "-F", "body=@-", input=body
        )

    def retarget(self, number: int, base: str) -> None:
        """Change the base branch of pull request ``number`` to ``base``."""
        self._api(
            "-X", "PATCH", f"repos/{self.repo}/pulls/{number}", "-f", f"base={base}"
        )

    def close(self, number: int) -> None:
        """Close pull request ``number`` without merging."""
        self._api(
            "-X", "PATCH", f"repos/{self.repo}/pulls/{number}", "-f", "state=closed"
        )

    def children(self, branch: str) -> list[int]:
        """The numbers of the open pull requests whose base is ``branch``."""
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
        """Squash-merge ``number`` with the title ``subject`` and message ``body``, only if its head is still ``head_sha``."""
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
        """Delete the remote branch ``branch``; one that is already gone is not an error."""
        try:
            self._api(
                "-X",
                "DELETE",
                f"repos/{self.repo}/git/refs/heads/{quote(branch, safe='/')}",
            )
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
        "close",
    )

    def __init__(self, forge, *, only: Iterable[int] = ()) -> None:
        """Wrap ``forge``: reads pass through and writes are only recorded in ``writes``; ``only`` names PR numbers that stand for the queue."""
        self.forge = forge
        self.only = [int(n) for n in only]
        self.writes: list[tuple] = []

    def queued(self, label: str) -> list[dict]:
        """The pull requests in ``only`` if any, else the forge's queue for ``label``."""
        if self.only:
            return [self.forge.pr(n) for n in self.only]
        return self.forge.queued(label)

    def __getattr__(self, name):
        """Record a write call in ``writes`` without making it; pass any other attribute to the wrapped forge."""
        if name in self._WRITES:
            return lambda *a, **kw: self.writes.append((name, a, kw))
        return getattr(self.forge, name)


# --------------------------------------------------------------------------- git


def git(checkout: str, *args: str) -> str:
    """``git -C checkout args``, stdout stripped; :class:`LanderError` on failure."""
    return _run(["git", "-C", checkout, *args]).strip()


def tree_of(checkout: str, ref: str) -> str:
    """The tree object id of ``ref`` in ``checkout``."""
    return git(checkout, "rev-parse", f"{ref}^{{tree}}")


#: The id of a git object, on a line of its own.
_OBJECT_ID = re.compile(r"[0-9a-f]{40,64}\s")


def merge_tree(checkout: str, ours: str, theirs: str) -> str | None:
    """The tree of merging ``theirs`` into ``ours`` (what a squash merge commits), or
    ``None`` when they conflict. No checkout, no working tree.

    Only exit status 1 with a tree printed is git's word for a conflict (a missing
    object gives 1 too, and no tree). Any other failure, a timeout or a kill, says
    nothing about the changes, and is raised."""
    try:
        out = git(checkout, "merge-tree", "--write-tree", "--no-messages", ours, theirs)
    except LanderError as exc:
        if exc.exit_status == 1 and _OBJECT_ID.match(exc.out):
            return None
        raise
    return out.splitlines()[0].strip() if out else None


def expected_trees(
    checkout: str, base: str, heads: Sequence[tuple[str, str]]
) -> list[str]:
    """The tree after each ``(id, head)`` lands in turn as one squash commit.

    Raises :class:`Unreproducible` naming the change when one would conflict: then
    the order does not reproduce on the forge, and nothing may land. A git call that
    fails is a plain :class:`LanderError`, which blames no change.
    """
    trees: list[str] = []
    current = base
    for change_id, head in heads:
        tree = merge_tree(checkout, current, head)
        if tree is None:
            raise Unreproducible(change_id, "conflicts when landed in this order")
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


def _host_mark(host: str, session: str) -> str:
    """What a comment says of a machine: enough for the machine itself to know it is
    meant. Each session's is another, so two comments do not show they share one.

    >>> _host_mark("mac", "abc") == _host_mark("mac", "abc") != _host_mark("mac", "abd")
    True
    """
    return "h-" + hashlib.sha256(f"{session}@{host}".encode()).hexdigest()[:12]


def handoff_comment(*, session: Mapping, host: str, at: str) -> str:
    """The comment a hand-off leaves: one line for people, one marker for the lander.
    ``host`` goes in as it is given (:func:`hand_off` gives this machine's mark)."""
    sid = str(session.get("session_id") or "")
    # the comment may be public: a name Claude Code made is a title of the conversation
    name = str(session.get("public_name") or "") or sid[:8]
    mark = (
        f"{HANDOFF_MARK} session={sid or '-'} "
        f"name={name.replace(' ', '_') or '-'} host={host} at={at} -->"
    )
    name = name or "a person"
    return (
        f"**{SENDER}**: handed off by {name}. The lander validates it with the other "
        "ready changes and replies here: **Landed**, or **Sent back** with the reason.\n\n"
        + mark
    )


def enrolled(repo: str, *, forge=None) -> bool:
    """Whether ``repo``'s switch is on (:data:`SWITCH_VARIABLE`)."""
    forge = forge or GhForge(repo)
    return forge.variable(SWITCH_VARIABLE).strip().lower() == ON


class _Progress:
    """When a tick last started or finished a gate run (:func:`_watched`): the heartbeat
    goes on only while one did so recently (#569), so a lander stuck in a step no
    timeout bounds (a hung git call) goes stale, however long its gate may run."""

    def __init__(self) -> None:
        self.at = time.monotonic()

    def touch(self) -> None:
        self.at = time.monotonic()

    def quiet_s(self) -> float:
        return time.monotonic() - self.at


def quiet_limit_s(settings: LanderSettings) -> float:
    """How long a tick may go without starting or finishing a gate run and still beat:
    one run with every retry at ``timeout_minutes``, plus one ``interval_minutes``.

    >>> quiet_limit_s(LanderSettings()) / 3600
    4.25
    """
    run = settings.timeout_minutes * (settings.retries + 1)
    return (run + settings.interval_minutes) * 60


#: What mergeset reads off a validation callable (``mergeset.validation``), copied by
#: name onto a watched one, since ``update_wrapper`` copies only the instance's own.
_GATE_ATTRS = ("validator_fingerprint", "component_local", "made_for")


def _nothing() -> None:
    """What :func:`_around` does before or after a run when only its outcome matters."""


def _around(
    validate: Callable,
    *,
    before: Callable[[], None],
    after: Callable[[], None],
    judge: Callable[[object], None] | None = None,
) -> Callable:
    """``validate`` with ``before()`` called as each run starts and ``after()`` as it
    ends (also when it raises), and ``judge(outcome)`` on what it returns (it may raise,
    and the outcome is then never seen by mergeset), keeping the attributes mergeset reads (its fingerprint,
    so cached results are still reused). Its ``narrow`` is kept too, and every narrowed
    check it returns is wrapped in turn: a shrink runs several of them back to back
    (#569 review 3)."""
    import functools

    def run(*args, **kwargs):
        before()
        try:
            outcome = validate(*args, **kwargs)
        finally:
            after()
        # after the clean-up: what the run left may fill the disk `judge` writes to
        if judge is not None:
            judge(outcome)
        return outcome

    functools.update_wrapper(run, validate)
    for name in _GATE_ATTRS:
        if hasattr(validate, name):
            setattr(run, name, getattr(validate, name))
    narrow = getattr(validate, "narrow", None)

    def around(check):
        return _around(check, before=before, after=after, judge=judge)

    if callable(narrow):

        def narrowed(*args, **kwargs):
            check = narrow(*args, **kwargs)
            return check if check is None else around(check)

        functools.update_wrapper(narrowed, narrow)
        run.narrow = narrowed  # type: ignore[attr-defined]
    rerun = getattr(validate, "rerun", None)
    if callable(rerun):
        # The fail-first probe (i2mint/mergeset fail_first) runs through it.

        def rerunning(*args, **kwargs):
            check = rerun(*args, **kwargs)
            return check if check is None else around(check)

        functools.update_wrapper(rerunning, rerun)
        run.rerun = rerunning  # type: ignore[attr-defined]
    return run


def _machine_failures(folder: Path, *, now: datetime) -> int:
    """How many ticks in a row the machine has failed the gate, ``0`` once the last is
    older than :data:`MACHINE_FAILURE_HOURS`: it is then another matter."""
    kept = _read_state(folder).get("machine_failures")
    kept = kept if isinstance(kept, dict) else {}
    at = _parse(kept.get("at"))
    if at is None or now - at > timedelta(hours=MACHINE_FAILURE_HOURS):
        return 0
    return int(kept.get("count") or 0)


def _on_this_machine(
    validate: Callable,
    *,
    repo: str,
    settings: LanderSettings,
    folder: Path,
    now: datetime,
    remember: bool = True,
    stopped: Callable[[], bool] = bool,
) -> Callable:
    """``validate`` told apart from the machine it runs on (#717): each run gets a
    temporary folder on disk (:func:`crowsnest.gatehost.dflt_tmpdir`, or ``tmpdir``), and
    a failure that is the machine's is no verdict: it raises :class:`GateDeferred`, so
    neither the default branch nor a change is blamed, up to :data:`MACHINE_TRIES` ticks in
    a row (state ``machine_failures``, not written when ``remember`` is false; each tick
    counts once). A run the tick itself ``stopped()`` says nothing of either."""
    from crowsnest.gatehost import dflt_tmpdir, gate_tmpdir, machine_failure

    own = not settings.tmpdir
    tmpdir = dflt_tmpdir(repo) if own else os.path.expanduser(settings.tmpdir)
    counted: list[bool] = []  # this tick's failure is in the state
    running: list = []

    def begin() -> None:
        room = gate_tmpdir(tmpdir, empty=own)
        room.__enter__()
        running.append(room)

    def end() -> None:
        running.pop().__exit__(None, None, None)

    def judge(outcome) -> None:
        why = "" if stopped() else machine_failure(outcome)
        if not why:
            return
        if not counted:
            # read here, not once a tick: a verdict in between has cleared it
            before = _machine_failures(folder, now=now)
            if before >= MACHINE_TRIES:
                return
            if remember:
                # a disk still too full to count it on is no verdict on the code either
                with contextlib.suppress(OSError):
                    _update_state(
                        folder, machine_failures={"count": before + 1, "at": _iso(now)}
                    )
                    counted.append(True)
        raise GateDeferred(
            f"the gate failed for the machine it runs on, not for the code: {why}",
            f"the machine ({why})",
        )

    return _around(validate, before=begin, after=end, judge=judge)


def _watched(validate: Callable, progress: _Progress) -> Callable:
    """``validate``, noting progress as each run starts and ends (:func:`_around`)."""
    return _around(validate, before=progress.touch, after=progress.touch)


class GateDeferred(Exception):
    """A gate run the tick will not start: the machine is loaded or its disk full, or the
    tick's time is spent. The tick ends ``waiting`` before anything lands, and the batch is gated again
    on a later tick."""

    def __init__(self, why: str, waiting_on: str):
        super().__init__(why)
        self.why = why
        self.waiting_on = waiting_on


def tick_budget_s(settings: LanderSettings) -> float:
    """How long one tick may keep starting gate runs: ``tick_minutes``, else every
    evaluation it may spend at ``timeout_minutes`` each (``max_evaluations + 1`` runs),
    so by default only the load defers a tick. A budget shorter than the runs a batch
    needs would defer it every tick and start again from scratch (the red-base search
    and narrowed runs keep no log between ticks).

    >>> tick_budget_s(LanderSettings()) / 60
    840.0
    >>> tick_budget_s(LanderSettings(tick_minutes=45)) / 60
    45.0
    """
    return (
        settings.tick_minutes or settings.timeout_minutes * (settings.max_evaluations + 1)
    ) * 60


def tick_deadline_s(settings: LanderSettings) -> float:
    """The longest a tick may run by its settings (#645): its budget for starting gate
    runs (:func:`tick_budget_s`), plus one gate call at its limit
    (:func:`run_deadline_s`: every stage and retry), plus one ``interval_minutes``. A tick still running past it is hung in some step no
    timeout bounds: :class:`_Deadline` stops its gate runs, and the queue status reads
    as stopped from then (:func:`crowsnest.queues.stopped`).

    >>> tick_deadline_s(LanderSettings()) / 60
    1100.0
    >>> tick_deadline_s(LanderSettings(tick_minutes=120)) / 60
    380.0
    """
    return (
        tick_budget_s(settings)
        + run_deadline_s(settings)
        + settings.interval_minutes * 60
    )


#: The states a tick publishes while it is still running: its status carries its
#: deadline then (#645). Any other state is published as the tick ends.
TICK_RUNNING = ("validating",)

#: How long a tick's processes have between SIGTERM and SIGKILL when its deadline stops
#: them (#645): a test runner may want a moment to end its own workers.
OVERRUN_GRACE_S = 10.0

#: Past its own timeout, every attempt counted, how long a gate call may still run
#: before the deadline watcher stops it (#645): its worktree set-up and tear-down.
#: mergeset kills a run at ``timeout_minutes`` itself; this catches the run it could not.
RUN_GRACE_S = 300.0

#: How often the deadline watcher looks (#645). While a tick is over, it stops what runs
#: again at each look, so a retry started after a stop is stopped too.
WATCH_EVERY_S = 5.0


def run_deadline_s(settings: LanderSettings) -> float:
    """The longest one gate call may run (#645): every attempt (``retries + 1``) of
    every stage (two with a ``setup`` command, each bounded by ``timeout_minutes``),
    plus :data:`RUN_GRACE_S`.

    >>> run_deadline_s(LanderSettings()) / 60
    245.0
    >>> run_deadline_s(LanderSettings(setup="npm ci")) / 60
    485.0
    """
    stages = 2 if settings.setup else 1
    return settings.timeout_minutes * 60 * stages * (settings.retries + 1) + RUN_GRACE_S


#: How long the stop's ``ps`` listing may take (#645): the watcher holds its lock
#: through a stop, and a stop must end before the tick does.
LIST_TIMEOUT_S = 5.0


def descendants(
    pid: int | None = None,
    *,
    ps: Callable[[], str] | None = None,
    timeout: float = LIST_TIMEOUT_S,
) -> list[tuple[int, int]] | None:
    r"""Every process below ``pid`` (default: this one), as ``(pid, process group)``,
    from one ``ps`` listing; ``None`` when it cannot be read (not "none left"). A process whose parent died
    first was handed to init and is not found.

    >>> listing = "1 0 1\n10 1 10\n11 10 10\n12 11 12\n13 12 12\n14 1 14\n"
    >>> descendants(10, ps=lambda: listing)
    [(11, 10), (12, 12), (13, 12)]
    """

    def listed() -> str:
        return subprocess.run(
            ["ps", "-A", "-o", "pid=,ppid=,pgid="],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        ).stdout

    try:
        text = (ps or listed)()
    except (OSError, subprocess.SubprocessError):
        return None
    kids: dict[int, list[tuple[int, int]]] = {}
    for row in text.splitlines():
        parts = row.split()
        if len(parts) == 3 and all(p.isdigit() for p in parts):
            child, parent, group = map(int, parts)
            kids.setdefault(parent, []).append((child, group))
    found, todo, seen = [], [os.getpid() if pid is None else pid], set()
    while todo:
        for child, group in kids.get(todo.pop(), ()):
            if child not in seen:
                seen.add(child)
                found.append((child, group))
                todo.append(child)
    return sorted(found)


def stop_descendants(
    *,
    grace: float = OVERRUN_GRACE_S,
    listing: Callable[[], list[tuple[int, int]] | None] = descendants,
) -> list[int]:
    """Stop every process below this one that leads or sits in a process group of its
    own (a gate run: mergeset starts each in its own session): SIGTERM to each such
    group, then SIGKILL to what is still listed after ``grace``. A process in this
    process's group (the lander's own ``git`` and ``gh`` calls) is never signalled: a
    killed ``git merge-tree`` reads to mergeset as a conflict, which it keeps. Returns
    the pids it signalled. Nothing without process groups."""
    import signal

    if not hasattr(os, "killpg"):  # pragma: no cover -- Windows
        return []
    own = os.getpgrp()

    def signal_all(found: list[tuple[int, int]], sig: int) -> None:
        for group in {group for _, group in found}:
            with contextlib.suppress(OSError):
                os.killpg(group, sig)

    found = [(pid, group) for pid, group in listing() or () if group != own]
    signal_all(found, signal.SIGTERM)
    end = time.monotonic() + grace
    left = found
    while left and time.monotonic() < end:
        time.sleep(0.2)
        now = listing()
        if now is None:
            continue  # unread is not gone: SIGKILL still follows (#645's last review)
        still = {pid for pid, group in now if group != own}
        left = [(pid, group) for pid, group in found if pid in still]
    signal_all(left, signal.SIGKILL)
    return [pid for pid, _ in found]


class _Deadline:
    """A tick's two limits (#645), watched by a thread that looks every ``every``
    seconds: the tick's (``seconds``, :func:`tick_deadline_s`) and each gate call's
    (``run_s``, :func:`run_deadline_s`, from :meth:`run_began`). Over either while the
    tick is ``validating``, no gate call starts any more, and while one is running it
    stops the processes below the tick (``stop``, default :func:`stop_descendants`: the
    gate runs, in groups of their own, and whatever they started; never the lander's own
    ``git`` calls), again at every look while it stays over (a retry the gate starts
    after a stop); and
    :meth:`check` turns every later gate call, and the outcome of the one it stopped,
    into :class:`GateDeferred`: nothing lands and nothing is sent back on a stopped run's
    evidence. In any other stage it stops nothing (the analysis's git calls; a merge may
    be under way) and only the status says it is late. :meth:`land_ready` checks and
    enters ``landing`` under the same lock the watcher stops under, so a stop never
    overlaps a landing."""

    def __init__(
        self,
        seconds: float,
        *,
        run_s: float | None = None,
        stop: Callable[[], Sequence[int]] | None = None,
        every: float = WATCH_EVERY_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        import threading

        self.seconds = seconds
        self.run_s = run_s
        self.stage = "starting"
        self.stopped_in = ""
        self.over = ""  # "the tick" or "a gate run", once one limit passed
        self.stopped: list[int] = []
        self.overran = threading.Event()
        self._stop = stop or stop_descendants
        self._every = every
        self._clock = clock
        self._began = clock()
        self._run_began: float | None = None
        self._runs = 0  # gate calls started
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self.on_run: Callable[[], object] | None = None  # the status, shown again

    def __enter__(self) -> _Deadline:  # noqa: PYI034 -- Self needs 3.11
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._closed.set()
        # a stop under way finishes before the next tick starts (its grace, then KILL)
        self._thread.join(timeout=OVERRUN_GRACE_S + self._every + 5)

    def enter(self, stage: str) -> None:
        with self._lock:
            self.stage = stage

    def run_began(self) -> None:
        """A gate call starts: :meth:`check` first, then its own limit runs."""
        self.check()
        with self._lock:
            self._run_began = self._clock()
            self._runs += 1
        self._show()

    def _show(self) -> None:
        if self.on_run is not None:
            with contextlib.suppress(Exception):  # a status not written stops nothing
                self.on_run()

    def run_ended(self) -> None:
        """A gate call returned: its limit ends, then :meth:`check`."""
        with self._lock:
            self._run_began = None
        self._show()
        self.check()

    def running_s(self) -> tuple[int, float] | None:
        """Which gate call of the tick is running, and for how many seconds; ``None``
        between two."""
        began = self._run_began
        return None if began is None else (self._runs, self._clock() - began)

    def left_s(self) -> float:
        """Seconds until the nearer limit: the tick's, or the running gate call's."""
        now = self._clock()
        left = self.seconds - (now - self._began)
        if self._run_began is not None and self.run_s is not None:
            left = min(left, self.run_s - (now - self._run_began))
        return left

    def _watch(self) -> None:
        while not self._closed.wait(self._every):
            with contextlib.suppress(Exception):  # a watcher thread must not die loudly
                self._look()

    def _look(self) -> None:
        with self._lock:
            if self.stage != "validating":
                if not self.overran.is_set() and self.left_s() <= 0 and not self.over:
                    self.over = "the tick"  # late outside a gate: the status says so
                return
            now = self._clock()
            run_over = (
                self._run_began is not None
                and self.run_s is not None
                and now - self._run_began >= self.run_s
            )
            if not (run_over or now - self._began >= self.seconds):
                return
            self.over = self.over or ("a gate run" if run_over else "the tick")
            self.stopped_in = "validating"
            self.overran.set()  # no gate call starts from now on
            if self._run_began is None:
                return  # between runs: the analysis's own git calls are not stopped
            for pid in self._stop():
                if pid not in self.stopped:
                    self.stopped.append(pid)

    def land_ready(self) -> None:
        """:meth:`check`, then the ``landing`` stage, with no stop in between."""
        with self._lock:
            self.check()
            self.stage = "landing"

    @property
    def why(self) -> str:
        what = (
            f"its {len(self.stopped)} processes were stopped"
            if self.stopped
            else "nothing was stopped"
        )
        limit = (
            f"a gate run passed its limit ({(self.run_s or 0) / 60:.0f} min)"
            if self.over == "a gate run"
            else f"the tick passed its deadline ({self.seconds / 60:.0f} min)"
        )
        return (
            f"{limit} while {self.stopped_in or self.stage}; {what}, and nothing lands "
            "or is sent back on this tick's evidence"
        )

    def check(self) -> None:
        """:class:`GateDeferred` once a limit has passed while validating."""
        if self.overran.is_set():
            raise GateDeferred(self.why, "the next tick (this one passed its deadline)")


def _paced(
    validate: Callable,
    *,
    settings: LanderSettings,
    load: Callable[[], float],
    started: float,
    clock: Callable[[], float] = time.monotonic,
    room: Callable[[], str] = str,
) -> Callable:
    """``validate``, refusing to start a run (:class:`GateDeferred`) once the tick has
    spent :func:`tick_budget_s` since ``started``, while the load is above
    ``max_load`` (0: off), or while ``room()`` says the disk is too full (#717). Checked before *every* run, not only when the tick starts: a
    tick gates up to ``max_evaluations`` sets, each up to ``timeout_minutes``, and on a
    loaded machine one ran for hours while the load rose past 100. A run already
    started is never stopped here (its own timeout bounds it), so a tick ends within
    its budget plus one run, a run being up to ``retries + 1`` attempts of
    ``timeout_minutes``. The landing step's recheck is not paced."""

    def before() -> None:
        spent = clock() - started
        budget = tick_budget_s(settings)
        if spent >= budget:
            raise GateDeferred(
                f"the tick spent {spent / 60:.0f} of its {budget / 60:.0f} minutes; "
                "the batch is gated again next tick",
                "the next tick (this one used its time)",
            )
        if settings.max_load:
            now_load = load()
            if now_load > settings.max_load:
                raise GateDeferred(
                    f"the load rose to {now_load:.0f} during the tick (above "
                    f"{settings.max_load:.0f}); the batch is gated again next tick",
                    f"the machine's load to fall under {settings.max_load:.0f}",
                )
        full = room()
        if full:
            raise GateDeferred(
                f"{full}; the batch is gated again next tick", "room on the disk"
            )

    return _around(validate, before=before, after=lambda: None)


@contextmanager
def _beating(
    forge,
    *,
    every_s: float | None = None,
    alive: Callable[[], bool] | None = None,
    on: bool = True,
    host: str = "",
):
    """Restamp :data:`HEARTBEAT_VARIABLE` every ``every_s`` (:data:`BEAT_EVERY_S`) while
    the block runs (#569), from a daemon thread that stops with it, and only while
    ``alive()`` (none: always) says the work moves. A stamp that fails is skipped: the
    heartbeat only says the lander is alive, and the next one may pass. One already
    under way when the block ends may still land, up to the forge's call timeout later."""
    import threading

    if not on:
        yield
        return
    every = BEAT_EVERY_S if every_s is None else every_s
    stop = threading.Event()

    def beat() -> None:
        while not stop.wait(every):
            if alive is not None and not alive():
                continue  # nothing moved for too long: let the lander go stale
            if stop.is_set():
                return
            with contextlib.suppress(Exception):  # a missed beat fails nothing
                if host:
                    if owner_of(forge) not in ("", host):
                        return  # another box took it over: never take it back
                    _stamp(forge, host, _now())
                else:
                    forge.set_variable(HEARTBEAT_VARIABLE, _iso(_now()))

    thread = threading.Thread(target=beat, name="lander-heartbeat", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=5)


def box_name() -> str:
    """This box's short name, as the guard names it."""
    return socket.gethostname().split(".")[0]


#: Seconds a tick waits after claiming a repository before reading the claim back: two
#: boxes that read "nobody" in the same minute both claim, and the later write wins.
CLAIM_SETTLE_S = 3.0


def other_box_window_s(settings: LanderSettings) -> float:
    """How recent another box's heartbeat must be for a tick here to refuse: two of its
    intervals, and never less than three heartbeats of a running gate plus two forge
    calls, so one missed beat (a stamp that failed) never opens the door.

    >>> other_box_window_s(LanderSettings(interval_minutes=15))
    2820.0
    """
    return float(
        max(2 * settings.interval_minutes * 60, 3 * BEAT_EVERY_S + 2 * CALL_TIMEOUT)
    )


def host_stamp(host: str, at: datetime) -> str:
    """The :data:`HOST_VARIABLE` value: the box, then the time it stamped the heartbeat
    with, so a heartbeat some other writer stamped is told apart.

    >>> host_stamp('iqb', datetime(2026, 1, 2, tzinfo=timezone.utc))
    'iqb 2026-01-02T00:00:00+00:00'
    """
    return f"{host} {_iso(at)}"


def _read_stamp(value) -> tuple[str, datetime | None]:
    """``(box, time)`` from a :data:`HOST_VARIABLE` value; ``('', None)`` when unset."""
    box, _, at = str(value or "").strip().partition(" ")
    return box, _parse(at) if at else None


def owner_of(forge) -> str:
    """The box that last claimed the repository, or ``''``."""
    return _read_stamp(forge.variable(HOST_VARIABLE))[0]


def elsewhere(forge, settings: LanderSettings, *, host: str, now: datetime) -> str:
    """Why this box must not tick, or ``''`` (#635): the heartbeat is within
    :func:`other_box_window_s` and another box claimed the repository, or no box did
    (a crowsnest older than #635 ticks it), or this box's claim is older than the
    heartbeat (some writer that names no box ticked since). A repository is claimed
    afresh once its heartbeat is older than the window, so moving to a new crowsnest
    costs one window at most."""
    last = _parse(forge.variable(HEARTBEAT_VARIABLE))
    if last is None:
        return ""
    window = other_box_window_s(settings)
    age = (now - last).total_seconds()
    if age > window:
        return ""
    box, stamped = _read_stamp(forge.variable(HOST_VARIABLE))
    clears = _iso(last + timedelta(seconds=window))
    if box and box != host:
        return (
            f"{box} carries this lander: it ticked {age / 60:.0f} min ago. One box "
            f"lands a repository at a time; take the [lander] table out of {box}'s "
            f"config, and this box may tick after {clears}"
        )
    if not box or (stamped is not None and (last - stamped).total_seconds() > 1):
        return (
            f"a lander that names no box ticked {age / 60:.0f} min ago (a crowsnest "
            "older than #635, on some box): update crowsnest there or take its [lander] "
            f"table out; this box may tick after {clears}"
        )
    return ""


def _stamp(forge, host: str, at: datetime) -> None:
    """Stamp this box's claim, then the heartbeat it names: a failure between the two
    leaves the claim newer than the heartbeat, which :func:`elsewhere` never refuses."""
    forge.set_variable(HOST_VARIABLE, host_stamp(host, at))
    forge.set_variable(HEARTBEAT_VARIABLE, _iso(at))


def checkout_problem(checkout: str) -> str:
    """What stops ``checkout`` from serving a lander, or ``''`` (#635): it must exist, git
    must read it, and fetching ``origin`` must bring every branch, or a pull request's
    head is never seen (a single-branch clone fetches only its own)."""
    folder = Path(checkout).expanduser()
    if not folder.is_dir():
        return f"the checkout {checkout} does not exist on this box"

    def git_says(*args: str) -> tuple[int, str]:
        done = subprocess.run(
            ["git", "-C", str(folder), *args],
            capture_output=True,
            text=True,
            timeout=CALL_TIMEOUT,
            check=False,
        )
        lines = (done.stderr or done.stdout).strip().splitlines()
        return done.returncode, done.stdout if done.returncode == 0 else (
            lines[-1] if lines else f"exit {done.returncode}"
        )

    try:
        code, said = git_says("rev-parse", "--git-dir")
        if code != 0:
            return f"git cannot read the checkout {checkout}: {said}"
        code, said = git_says("config", "--get-all", "remote.origin.fetch")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"git cannot read the checkout {checkout}: {exc}"
    specs = said if code == 0 else ""  # 1: no such key, which is the case below
    sources = {spec.strip().lstrip("+").split(":")[0] for spec in specs.splitlines()}
    if not sources & {"refs/heads/*", "refs/*"}:
        return (
            f"the checkout {checkout} fetches only some branches from origin, so the "
            "lander cannot see pull requests' heads: run `git -C "
            f"{checkout} config --replace-all remote.origin.fetch "
            "'+refs/heads/*:refs/remotes/origin/*'` and fetch"
        )
    return ""


def tooling_problem(*, find_spec: Callable[[str], object] | None = None) -> str:
    """What the default analysis lacks, or ``''``: mergeset must be importable where
    crowsnest runs (the ``integrate`` extra), or every tick fails on import (#635)."""
    import importlib.util

    find = find_spec or importlib.util.find_spec
    if find("mergeset") is None:
        return (
            "mergeset is not installed where crowsnest runs: install crowsnest with its "
            "`integrate` extra (with uv: `--with mergeset`, or `--with-editable` a checkout)"
        )
    return ""


#: What a box name in :data:`HOST_VARIABLE` may hold, for :func:`located` to print it.
_BOX_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}")


def located(
    repo: str,
    *,
    forge=None,
    host: str | None = None,
    now: datetime | None = None,
) -> dict:
    """Where ``repo``'s lander runs, read off the repository rather than this box (#654).

    ``{"on", "host", "last_tick", "where"}``: the switch, the box that last claimed it
    (:data:`HOST_VARIABLE`), its heartbeat (:data:`HEARTBEAT_VARIABLE`), and ``where``:

    * ``unknown`` -- the variables were read and none of the three is set: a repository
      that was never switched to a lander (one the token cannot read raises instead);
    * ``off`` -- switched off;
    * ``absent`` -- no tick on any box for :data:`STALE_AFTER_HOURS`, as :func:`accepting`
      reads it;
    * ``here`` -- this box (``host``) holds the claim, and stamped the last heartbeat;
    * ``elsewhere`` -- another box ticks it, or a writer that names no box (a crowsnest
      older than #635) stamped the heartbeat after the claim, as :func:`elsewhere` reads it.

    A status file on this box can outlive a lander that moved or a tick that was killed;
    the repository's variables cannot. One read of the forge when it has ``variables()``
    (:class:`GhForge`), else one per variable.
    """
    forge = forge or GhForge(repo)
    names = (SWITCH_VARIABLE, HEARTBEAT_VARIABLE, HOST_VARIABLE)
    if hasattr(forge, "variables"):
        values = forge.variables()
        switch, beat, stamp = (str(values.get(n) or "") for n in names)
    else:
        switch, beat, stamp = (forge.variable(n) for n in names)
    last = _parse(beat)
    box, stamped = _read_stamp(stamp)
    if not _BOX_NAME.fullmatch(box):
        box = ""  # printed on a line: anything but a host name is not one
    on = switch.strip().lower() == ON
    if not (switch.strip() or beat.strip() or stamp.strip()):
        where = "unknown"
    elif not on:
        where = "off"
    elif last is None or (now or _now()) - last > timedelta(hours=STALE_AFTER_HOURS):
        where = "absent"
    elif (
        box
        and box == (host or box_name())
        and not (stamped is not None and (last - stamped).total_seconds() > 1)
    ):
        where = "here"
    else:
        where = "elsewhere"
    return {
        "on": on,
        "host": box if where != "elsewhere" or box != (host or box_name()) else "",
        "last_tick": _iso(last) if last else "",
        "where": where,
    }


def accepting(repo: str, *, forge=None, now: datetime | None = None) -> tuple[bool, str]:
    """``(True, '')`` when ``repo`` lands through a lander that is ticking, else
    ``(False, why)``: switched off, or no tick for :data:`STALE_AFTER_HOURS`."""
    forge = forge or GhForge(repo)
    if not enrolled(repo, forge=forge):
        return False, (
            f"{repo} does not land through the lander ({SWITCH_VARIABLE} is not on)"
        )
    last = _parse(forge.variable(HEARTBEAT_VARIABLE))
    if last is None or (now or _now()) - last > timedelta(hours=STALE_AFTER_HOURS):
        when = _iso(last) if last else "never"
        return False, (
            f"{repo}'s lander is switched on but has not ticked since {when}: it is "
            f"treated as absent (`crowsnest lander off {repo}` makes that official)"
        )
    return True, ""


def hand_off(
    number: int,
    repo: str,
    *,
    forge=None,
    session: Mapping | None = None,
    host: str | None = None,
    now: datetime | None = None,
    tell: Callable | None = None,
) -> dict:
    """Hand PR ``number`` of ``repo`` to the lander; ``{"queued", "why", ...}``.

    Refused (``queued`` false, ``why`` says what to do instead) when the repository has
    no lander ticking, the PR is not open, it is a draft, or a ``Depends-On`` line in its
    description cannot be read (:func:`unreadable_depends`, #675: the tick would only send
    it back, hours later, with the same words). Handing off twice is harmless: the label
    is already there and the marker is rewritten. A PR already in the queue whose line went
    bad since is sent back (:func:`send_back`: a comment on it, and ``tell``, default
    :func:`_tell_session`, to the session that handed it off, unless that is this one).
    """
    from crowsnest.lineage import current_session

    forge = forge or GhForge(repo)
    if session is None:
        session = current_session()
    else:  # a caller that names a session gives it the name to show
        session = {"public_name": session.get("name"), **session}
    out = {"repo": repo, "number": number, "queued": False}
    ok, why = accepting(repo, forge=forge, now=now)
    if not ok:
        out["why"] = why + ": land it yourself (the landing-a-branch skill)"
        return out
    pr = forge.pr(number)
    if pr.get("state") != "OPEN":
        out["why"] = f"#{number} is {str(pr.get('state', '')).lower()}, not open"
        return out
    if pr.get("isDraft"):
        out["why"] = f"#{number} is a draft: mark it ready first (gh pr ready {number})"
        return out
    unreadable = unreadable_depends(pr.get("body") or "", repo=repo)
    if unreadable:
        if LABEL in {
            str(lab.get("name") if isinstance(lab, Mapping) else lab)
            for lab in pr.get("labels") or ()
        }:
            # handed off before the line went bad: the tick would send it back hours
            # later, which is what this refusal is for
            out["sent_back"] = _send_back_unreadable(
                forge, pr, unreadable, session=session, tell=tell, repo=repo
            )
        out["why"] = (
            f"#{number}'s description has a Depends-On line the lander cannot read: "
            f"{unreadable}. Fix the line (gh pr edit {number} -R {repo} --body-file ...) "
            "and hand it off again. (Read with this machine's mergeset; the lander's may "
            "be another version.)"
        )
        sent = out.get("sent_back") or {}
        if sent.get("error"):
            out["why"] += (
                f" It is still in the queue: its `{LABEL}` label could not be removed "
                f"({sent['error']})."
            )
        elif sent:
            out["why"] += " It was taken out of the queue"
            out["why"] += (
                f", but the comment saying so failed ({sent['comment_error']})."
                if sent.get("comment_error")
                else ", with a comment on it."
            )
        return out
    forge.add_label(number, LABEL)
    forge.comment(
        number,
        handoff_comment(
            session=session,
            host=host
            or _host_mark(socket.gethostname(), session.get("session_id") or "-"),
            at=_iso(now or _now()),
        ),
    )
    out.update(queued=True, title=pr.get("title", ""), label=LABEL)
    out["why"] = (
        f"#{number} is queued; do not merge it yourself. The lander replies on the PR "
        "(and here, when this session is alive): Landed, or Sent back with the reason."
    )
    return out


def _send_back_unreadable(
    forge, pr: Mapping, unreadable: str, *, session: Mapping, tell, repo: str
) -> dict:
    """Send a queued PR back for its ``Depends-On`` line (#683); :func:`send_back`'s
    answer. The session handing it off again reads the refusal, so it is not told too."""
    change = Queued(dict(pr))
    # without the marker, the comment still says it
    with contextlib.suppress(LanderError, ValueError):
        change.handoff = parse_handoff(forge.comments(change.number))
    if tell is None:
        import functools

        mine = str((session or {}).get("session_id") or "")
        tell = functools.partial(_tell_session, exclude=mine)
    why = (
        f"its description has a Depends-On line the lander cannot read: {unreadable}. "
        "Fix the line and hand it off again."
    )
    return send_back(forge, change, why, tell=tell, repo=repo)


def unreadable_depends(body: str, *, repo: str) -> str:
    """Why a ``Depends-On`` line of ``body`` cannot be read, or ``''``.

    The parser is the tick's own (:func:`mergeset.depends.declared`), so a line accepted
    here is not sent back for its wording, as long as the hand-off's machine and the
    tick's run the same mergeset. Without mergeset nothing is checked here: the tick says
    what it can.

    >>> unreadable_depends('Depends-On: #12', repo='o/app')
    ''
    >>> unreadable_depends('Depends-On: #12 (stacked: merged in)', repo='o/app')[:46]  # doctest: +SKIP
    "cannot read '(stacked: merged in)' in a Depend"
    """
    try:
        from mergeset.depends import declared
    except ImportError:
        return ""
    try:
        declared(body, repo=repo)
    except ValueError as exc:
        return str(exc)
    return ""


# --------------------------------------------------------------------------- choosing


@dataclass
class Queued:
    """One open PR carrying the label, with what the tick learned about it."""

    pr: dict
    handoff: dict = field(default_factory=dict)
    #: What was said on it when it was read: a reply given since is told from those.
    comments: tuple[str, ...] = ()

    @classmethod
    def read(cls, forge, pr: dict) -> Queued:
        """``pr`` with its latest hand-off."""
        said = forge.comments(int(pr["number"]))
        return cls(pr, parse_handoff(said), tuple(said))

    @property
    def number(self) -> int:
        """The pull request's number."""
        return int(self.pr["number"])

    @property
    def id(self) -> str:
        """The number as ``#N``."""
        return f"#{self.number}"

    @property
    def head(self) -> str:
        """The head commit id."""
        return str(self.pr.get("headRefOid") or "")

    @property
    def branch(self) -> str:
        """The head branch name."""
        return str(self.pr.get("headRefName") or "")

    @property
    def base(self) -> str:
        """The base branch name."""
        return str(self.pr.get("baseRefName") or "")

    @property
    def title(self) -> str:
        """The pull request's title."""
        return str(self.pr.get("title") or "")

    @property
    def handed_at(self) -> str:
        """When it was handed to the lander (the handoff's ``at``), or ``""``."""
        return str(self.handoff.get("at") or "")


_NEVER = datetime.max.replace(tzinfo=timezone.utc)


def _sort_key(change: Queued):
    at = _parse(change.handed_at)
    return (at is None, at or _NEVER, change.number)


def stacks_of(ready: Sequence[Queued], *, default: str) -> list[list[Queued]]:
    """``ready`` grouped into stacks, parents first; a change based on a branch that is
    neither ``default`` nor a ready change's is left out (it waits for its parent).

    >>> q = lambda n, base='main': Queued({'number': n, 'baseRefName': base, 'headRefName': f'b{n}'})
    >>> [[c.number for c in s] for s in stacks_of([q(2, 'b1'), q(1), q(3), q(4, 'gone')], default='main')]
    [[1, 2], [3]]
    """
    by_branch = {c.branch: c for c in ready}
    children: dict[str, list[Queued]] = {}
    for change in ready:
        if change.base != default and change.base in by_branch:
            children.setdefault(change.base, []).append(change)
    stacks = []
    for root in ready:
        if root.base != default:
            continue
        stack, todo = [], [root]
        while todo:
            change = todo.pop(0)
            if change in stack:
                continue
            stack.append(change)
            todo += sorted(children.get(change.branch, []), key=_sort_key)
        stacks.append(stack)
    return stacks


def pick_batch(ready: Sequence[Queued], size: int, *, default: str) -> list[Queued]:
    """Up to ``size`` changes, whole stacks only, the stack holding the oldest hand-off
    first. A stack bigger than ``size`` rides alone when it comes first. ``size`` 0
    takes every ready change: the whole pending set is validated first, and mergeset
    searches inside it only when it fails.

    >>> q = lambda n, base='main', at='': Queued({'number': n, 'baseRefName': base,
    ...     'headRefName': f'b{n}'}, {'at': at})
    >>> [c.number for c in pick_batch([q(3, at='2026-01-02'), q(1, at='2026-01-03'),
    ...     q(2, 'b1', '2026-01-01')], 2, default='main')]
    [1, 2]
    >>> [c.number for c in pick_batch([q(1, at='2026-01-01'), q(5, at='2026-01-02')], 1, default='main')]
    [1]
    >>> len(pick_batch([q(n, at=f'2026-01-{n:02}') for n in range(1, 21)], 0, default='main'))
    20
    """
    stacks = sorted(
        stacks_of(ready, default=default), key=lambda s: min(map(_sort_key, s))
    )
    chosen: list[Queued] = []
    for stack in stacks:
        if size and chosen and len(chosen) + len(stack) > size:
            continue
        chosen += stack
        if size and len(chosen) >= size:
            break
    return chosen


class _Proven(Exception):
    """A part of the batch passed the gate while the search for what fails goes on."""

    def __init__(self, ids: frozenset[str]):
        super().__init__(f"{', '.join(sorted(ids))} passed")
        self.ids = ids


class _FixFirst(Exception):
    """The batch failed in a test that a ready change outside it edits."""

    def __init__(self, change: Queued, tests: Sequence[str]):
        super().__init__(f"{change.id} edits {', '.join(tests)}")
        self.change = change
        self.tests = list(tests)


def edits_failing_test(
    outcome, others: Iterable[Queued], *, files_of: Callable[[Queued], Iterable[str]]
) -> tuple[Queued, list[str]] | None:
    """The first of ``others`` (ready changes outside the batch) that edits a file whose
    tests failed in ``outcome``, and those files (#720): it may well be the fix, a flaky
    test's above all, and until it lands every batch pays for the failure."""
    named = [
        *(getattr(outcome, "failing_files", None) or ()),
        *(
            str(t).split("::", 1)[0]
            for t in getattr(outcome, "failing_tests", None) or ()
        ),
    ]
    failing = {PurePath(str(f)).as_posix().removeprefix("./") for f in named if f}
    if not failing:
        return None
    for change in others:
        # a runner may name a file by its full path, or from its package's folder
        same = [
            path
            for path in files_of(change)
            if any(path == f or f"/{path}".endswith(f"/{f}") for f in failing)
            or any(f.endswith(f"/{path}") for f in failing)
        ]
        if same:
            return change, sorted(same)
    return None


class _NotInLog(Exception):
    """A question the evaluation log does not answer: a gate run would have to."""


#: How long a gate run must take, in ticks' intervals, for a passed part of a batch to
#: land before the search ends (#722): with a quicker gate, the next tick is the slower way.
EARLY_AFTER = 1.0


class _Search:
    """What the culprit search is doing, from mergeset's events (``on_event``): it ends
    the search with :class:`_Proven` once a part of a set that failed has passed, when a
    gate run takes at least ``slow_s`` (#722). The rest of the search is then done by the
    next ticks, on top of what landed, instead of what passed waiting for it. With a
    quicker gate, finishing the search is quicker than another tick. A set that leaves
    out another that passed does not end it: that one would have to be run again (the
    batch's unrelated parts, which mergeset runs one by one before all together)."""

    def __init__(
        self,
        *,
        slow_s: float,
        last_s: float = 0.0,
        worth: Callable[..., bool] = lambda ids, failed: True,
        on_failure: Callable[[object], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.slow_s = slow_s
        self.last_s = last_s  # the last tick's longest run, until this one makes its own
        self.worth = worth  # may this part land without the rest?
        self.on_failure = on_failure  # given the first failure's outcome; may raise
        self.outcome: object = None  # of the last gate run
        self.runs = 0
        self.declined: set[frozenset[str]] = set()  # passed, but not by the full gate
        self._clock = clock
        self._began = clock()
        self.longest = 0.0
        self.failed: list[frozenset[str]] = []
        self._passed: list[frozenset[str]] = []

    def saw(self, outcome) -> None:
        """Keep a gate run's ``outcome`` (``judge`` in :func:`_around`): the events name
        no test."""
        self.outcome = outcome

    def __call__(self, name: str, payload: Mapping) -> None:
        if name == "validating":
            self._began = self._clock()
        if name != "evaluated":
            return
        ids = frozenset(payload.get("subset") or ())
        if not payload.get("cached"):
            self.runs += 1
            self.longest = max(self.longest, self._clock() - self._began)
        if payload.get("verdict") == "fail":
            self.failed.append(ids)
            if (
                self.on_failure is not None
                and len(self.failed) == 1
                and not self._passed
                and not payload.get("cached")
            ):
                self.on_failure(self.outcome)
        if payload.get("verdict") != "pass" or not ids:
            return
        self._passed.append(ids)
        if (
            any(ids < failed for failed in self.failed)
            and all(passed <= ids for passed in self._passed)
            and ids not in self.declined
            and (self.longest if self.runs else self.last_s) >= self.slow_s
            and self.worth(ids, self.failed)
        ):
            raise _Proven(ids)


def failed_together(
    sets: Iterable[Mapping[str, str]], *, landed: Iterable[str], gone: Iterable[str] = ()
) -> list[dict[str, str]]:
    """What a search that ended early knows of the changes it left (#722): the smallest
    of ``sets`` (each ``{change id: head}`` that failed the gate) without what landed,
    and none that held a change sent back, which explains it.

    Only a hint for the next batch (:func:`without_known_failures`), never a verdict:
    the default branch has moved, and a flake or a change that mends another looks the
    same here.

    >>> failed_together([{"a": "1", "b": "2", "c": "3"}, {"b": "2", "c": "3"}], landed=["a"])
    [{'b': '2', 'c': '3'}]
    >>> failed_together([{"a": "1", "b": "2"}], landed=["a"])
    []
    """
    landed, gone = set(landed), set(gone)
    left = [
        {i: head for i, head in failed.items() if i not in landed}
        for failed in sets
        if not gone & set(failed)
    ]
    out: list[dict[str, str]] = []
    for failed in sorted(left, key=len):
        if len(failed) > 1 and not any(set(k) <= set(failed) for k in out):
            out.append(failed)
    return out


def without_known_failures(
    batch: Sequence[Queued], failed: Iterable[Mapping[str, str]], *, default: str
) -> list[Queued]:
    """``batch`` without the second half of each set in ``failed`` it holds whole, at the
    same heads: that set would fail again, and its first half goes on with the search
    where the last tick left it. A stack is left out whole: a parent gated without its
    child can fail alone and be sent back for it."""
    kept = list(batch)
    for hint in failed:
        inside = [c for c in kept if hint.get(c.id) == c.head]
        if len(hint) < 2 or len(inside) != len(hint):
            continue
        out = {c.id for c in inside[(len(inside) + 1) // 2 :]}
        while True:
            branches = {c.branch for c in batch if c.id in out}
            bases = {c.base for c in batch if c.id in out} - {default}
            more = {
                c.id
                for c in kept
                if (c.base != default and c.base in branches) or c.branch in bases
            }
            if more <= out:
                break
            out |= more
        kept = [c for c in kept if c.id not in out] or kept
    return kept


def why_dropped(
    change_id: str, analysis, *, landed: Iterable[str] = (), base_checked: bool = True
) -> str:
    """Why mergeset kept ``change_id`` out, in one sentence, or ``''`` when it was not
    proven bad against what landed: then the change stays queued.

    A failure alone counts only when the base was checked this tick; a failure (or a
    textual conflict) with other changes only when every one of them landed.
    """
    landed = set(landed)
    files = analysis.singleton_conflicts.get(change_id)
    if files:
        return (
            f"it does not merge onto the default branch: conflicts in {_names(files)}. "
            "Merge the default branch in, resolve, and hand it off again."
        )
    for a, b, files in analysis.textual_conflicts:
        other = b if a == change_id else a if b == change_id else None
        if other is not None and other in landed:
            return (
                f"it conflicts with {other}, which landed, in {_names(files)}. Merge "
                "the default branch in, resolve, and hand it off again."
            )
    for conflict in sorted(analysis.conflicts, key=len):
        if change_id not in conflict:
            continue
        others = sorted(conflict - {change_id})
        evidence = _failure_of(analysis, conflict)
        if not others and base_checked:
            return f"it fails validation alone on the default branch{evidence}."
        if others and set(others) <= landed:
            return (
                f"it fails validation together with {', '.join(others)}, which landed"
                f"{evidence}. Merge the default branch in, fix, and hand it off again."
            )
    return ""


def _names(files: Sequence[str], limit: int = 4) -> str:
    files = list(files)
    shown = ", ".join(f"`{f}`" for f in files[:limit])
    return shown + (f" and {len(files) - limit} more" if len(files) > limit else "")


def _machine_note(outcome) -> str:
    """What to add to a failure that reads as the machine's and was believed after
    :data:`MACHINE_TRIES` ticks: this head's result is kept, so only a new one is run."""
    from crowsnest.gatehost import machine_failure

    why = machine_failure(outcome)
    return why and (
        f" (the log reads as a failure of the machine it ran on, {why}, but gate runs "
        f"here have ended that way {MACHINE_TRIES + 1} times in a row; if the code is not "
        "the cause, a new commit has it run again)"
    )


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
            line = _quotable(failure_line(outcome.stdout_tail or ""))
            said = ", ".join(f"`{_quotable(t)}`" for t in tests) or (
                f"`{line}`" if line else ""
            )
            return (f": {said}" if said else "") + _machine_note(outcome)
    return ""


def _quotable(text: str) -> str:
    """What a program or the forge said, fit for a comment that anyone may read.

    >>> _quotable("FAILED tests/test_a.py - open /srv/ana/work/a.js")
    'FAILED tests/test_a.py - open …/a.js'
    """
    from crowsnest.egress import drop_cut_words
    from crowsnest.live import publishable_line, squeezed_note

    # first the colours, which may stand in the middle of a word; and what is cut is
    # judged before it goes
    plain = _TERMINAL_CODE.sub("", str(text))
    return squeezed_note(plain) or without_folders(
        publishable_line(drop_cut_words(plain))
    )


_KEY_ENDS = re.compile(r"-{4,5} ?END [^-\n]{0,80}KEY[^-\n]{0,40}-{4,5}")
_KEY_BODY = re.compile(r"\s*[A-Za-z0-9+/]{40,}\s*")


def _without_key_end(tail: str) -> str:
    """``tail`` without the end of a private key whose beginning it left out: told by a
    line of its body right above, not by a line that only names such an end."""
    end = _KEY_ENDS.search(tail)
    if not end or re.search(r"-{4,5} ?BEGIN ", tail[: end.start()]):
        return tail
    above = tail[: end.start()].splitlines()[-3:]
    return tail[end.end() :] if any(map(_KEY_BODY.fullmatch, above)) else tail


#: What :func:`without_folders` looks at: the URLs, ``git@`` addresses, web routes and
#: closing tags it leaves alone, then a quoted absolute path (spaces and all) and any
#: other of two parts or more, a one-letter option's (``-I/...``), an editor's
#: ``vscode://file/...`` and one reached by ``../`` among them. Another relative path is
#: neither.
#: An editor's link to a file here (``vscode://file/...``), told from a host or a bucket
#: that is called ``file``.
_EDITOR = r"(?!(?i:https?|git\+\w+|s3|gs|webpack):)[A-Za-z][\w+.-]{0,30}://"
_LOCAL_PATH = re.compile(
    rf"(?P<kept>(?<![\w+.-])(?!file:|{_EDITOR}(?:(?i:file)/|open\?))[A-Za-z][\w+.-]*://"
    r"[^\s'\"`<>]*|\bgit@[\w.-]+:[^\s'\"`]*"
    r"|\b(?:GET|HEAD|POST|PUT|PATCH|DELETE|OPTIONS) /\S*|</\w+>)"
    rf"|(?<=['\"`])(?:file://|{_EDITOR}(?i:file)(?=/))?(?:…|~|[A-Za-z]:|\\)?"
    r"[/\\][^'\"`\n]*[/\\][^'\"`\n]*(?=['\"`])"
    rf"|(?:(?:file://|{_EDITOR}(?i:file)/*(?=/)|(?<![\w/\\.~-])"
    r"|(?:(?<=[\s'\"`(\[]-[A-Za-z])|(?<=^-[A-Za-z])|(?<=-isystem))(?=/[^-]))"
    r"(?:…|~|[A-Za-z]:|\\)?/"
    r"|(?<![\w/.])(?:\.\./)+|(?<!\w)(?:[A-Za-z]:|\\)\\)"
    r"(?:(?<!:/)[/\\]{1,8})?[^\s/\\'\"`:(),]+(?:[/\\]{1,8}[^\s/\\'\"`:(),]+)+[/\\]?",
    re.MULTILINE,
)
#: A terminal's colour or cursor code, also written out, or left without its first byte.
_TERMINAL_CODE = re.compile(
    r"(?:\x1b|\\u001[bB]|\\x1[bB]|\\033|\\e)(?:\[[0-?]{0,40}[ -/]{0,4}[@-~]|[()][A-Z0-9])"
    r"|\[\d{1,3}(?:[;:]\d{0,3}){0,6}m(?=[~/\\])"
)


def without_folders(text: str, *, home: str | Path | None = None) -> str:
    """``text`` with each absolute path cut to its last part: a gate's own words are
    quoted on the pull request, and must not name this machine's folders there. ``home``
    (default: this user's) is known, so a path under it is told whatever it holds.

    >>> without_folders("Error: Cannot find module '/srv/me/worktree/src/a.js'")
    "Error: Cannot find module '…/a.js'"
    >>> without_folders("src/a.ts(3,1): see https://example.com/a/b and tests/x/y.py")
    'src/a.ts(3,1): see https://example.com/a/b and tests/x/y.py'
    """
    home = str(home if home is not None else Path.home())
    text = _TERMINAL_CODE.sub("", str(text))  # a colour code hides where a path begins
    if len(home) > 1:
        text = re.sub(re.escape(home) + r"(?=[/\\])", "…", text)
        bare = r"(?<![\w.:/\\-])" + re.escape(home) + r"(?![\w-]|\.\w)"
        text = re.sub(bare, "…", text)

    def cut(found: re.Match) -> str:
        if found["kept"]:
            # a dev server's address for a file outside its project holds the whole path
            route, served, path = found[0].partition("/@fs/")
            return route + served + "…/" + path.split("/")[-1] if served else found[0]
        return "…/" + re.split(r"[/\\]", found[0].rstrip("/\\"))[-1]

    return _LOCAL_PATH.sub(cut, text)


def failure_line(tail: str) -> str:
    r"""The line of a validation's output that says what failed: the first that starts
    with ``FAIL`` (or a test runner's cross), else the last that is not a package
    manager's warning; ``''`` when there is none.

    >>> failure_line('PASS  a\nFAIL  test / Test (vitest)\nGATE FAIL\nnpm warn x')
    'FAIL  test / Test (vitest)'
    >>> failure_line('ok\nError: boom\nnpm warn deprecated y')
    'Error: boom'
    """
    from crowsnest.live import cut_short, withhold_lines

    # judged while its lines are together: what gives a secret away may stand on another
    tail = withhold_lines(_without_key_end(_TERMINAL_CODE.sub("", tail)))
    lines = [x.strip() for x in tail.splitlines() if x.strip()]
    for line in lines:
        if line.split()[0] in {"FAIL", "FAILED", "×", "✗"}:
            return cut_short(line, 200)
    rest = [x for x in lines if not x.lower().startswith(("npm warn", "npm notice"))]
    return cut_short(rest[-1], 200) if rest else ""


# --------------------------------------------------------------------------- landing


#: How many more times a stack's child the forge refused right after its parent's
#: squash is tried, and how far apart (#649's review: GitHub answers 405 "Base branch
#: was modified" for a moment after a merge moved it).
SQUASH_RETRIES = 2
SQUASH_RETRY_S = 5.0
#: How many ticks in a row a change's merge may go without an answer from the forge
#: before the change is sent back, so the ones behind it land.
MERGE_TICKS = 3
#: How long a merge that was never seen to finish is asked about, when every read of it
#: fails, before it is forgotten.
UNREAD_DAYS = 7
#: How old an ``index.lock`` in the gate's checkout is before it is a dead git's: only the
#: tick that holds the lander's lock works there, and it has not begun to yet.
STALE_LOCK_S = 600


def land_in_order(
    checkout: str,
    forge,
    *,
    default: str,
    base_sha: str,
    tips: Sequence[Queued],
    gated_tree: str,
    landing: str = "squash",
    still_ok: Callable[[Queued], str] | None = None,
    about_to: Callable[[Queued, str], None] | None = None,
    fetch: Callable[[], None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Land ``tips`` one at a time onto ``default``, each as one squash commit.

    Every intermediate tree is computed first; the last must equal ``gated_tree``.
    Before each merge the default branch must still be the previous tip and
    ``still_ok(tip)`` must say nothing; after it, the default branch must have moved by
    exactly one commit to exactly the expected tree. Anything else stops there, and so
    does a merge the forge refuses (its message is in ``refused``, keyed by id).
    ``about_to(tip, base)`` is called before the first write for each, so that the caller
    can write down what a run that ends there leaves undone.

    A stack's child the forge refuses right after its parent landed in this run is
    tried :data:`SQUASH_RETRIES` more times, :data:`SQUASH_RETRY_S` apart, and then
    ``held`` (``{id: message}``), never ``refused``: the forge may only be catching up
    with the moved base, and the next tick lands it (#649). So is any change whose merge
    the forge did not answer (:class:`Unanswered`). After every refusal it reads
    the default branch and the change again: one that is merged (by a timed-out try, or
    one of an earlier run) counts as landed, and a base that moved otherwise, or cannot
    be read, holds it at once.

    Returns ``{"landed": [(id, sha)], "halted": str, "refused": {id: message},
    "unreproducible": id, "moved_to": sha, "unread": True}`` (``unreproducible`` only
    when nothing was merged because the squash sequence would not give the validated
    tree, ``moved_to`` only when it stopped because the default branch had moved there,
    ``unread`` only when it or the change could not be read); it never raises
    once a merge may have happened, so the caller always replies for what landed.
    """
    if landing not in LANDINGS:
        raise ValueError(f"landing must be one of {LANDINGS}, not {landing!r}")
    fetch = fetch or (lambda: git(checkout, "fetch", "--quiet", "origin"))
    result: dict = {"landed": [], "halted": "", "refused": {}}
    try:
        trees = expected_trees(checkout, base_sha, [(m.id, m.head) for m in tips])
    except Unreproducible as exc:
        result["halted"] = f"landing one squash at a time would not work: {exc}"
        result["unreproducible"] = exc.change_id
        return result
    except LanderError as exc:
        result["halted"] = f"before landing: {exc}"
        return result
    if trees and trees[-1] != gated_tree:
        result["halted"] = (
            "landing one squash at a time would not reproduce the validated tree"
        )
        result["unreproducible"] = tips[-1].id
        return result
    tip = base_sha
    landed_branches: set[str] = set()

    def _after_refusal(member: Queued, tree: str) -> str:
        """After the forge refused ``member``: ``"merged"`` when a try that seemed to
        fail merged it after all (a timeout after the forge acted: the default branch is
        one commit on ``tip`` with ``tree``, or the change reads merged), the default
        branch's new head when it moved otherwise (a "Base branch was modified" that was
        someone's push), ``"unreadable"`` when either cannot be read (nothing is squashed
        blind), else ``""``."""
        try:
            fetch()
            now_at = git(checkout, "rev-parse", f"origin/{default}")
            if now_at != tip:
                line = git(checkout, "rev-list", "--parents", "-n", "1", now_at)
                if line.split()[1:] == [tip] and tree_of(checkout, now_at) == tree:
                    said = git(checkout, "log", "-1", "--format=%s", now_at)
                    meant = f"{member.title} (#{member.number})"
                    if " ".join(said.split()) == " ".join(meant.split()):
                        return "merged"  # its squash: its subject, its tree, on the tip
                    state = str(forge.pr(member.number).get("state") or "").upper()
                    if state == "MERGED":
                        return "merged"  # a title the forge rewrote
                return now_at
            state = str(forge.pr(member.number).get("state") or "").upper()
        except Exception:  # noqa: BLE001 -- any failure to read is no licence to squash
            return "unreadable"
        return "merged" if state == "MERGED" else ""

    for member, tree in zip(tips, trees):
        try:
            fetch()
            now_at = git(checkout, "rev-parse", f"origin/{default}")
            if now_at != tip:
                result["halted"] = (
                    f"the default branch moved to {now_at[:8]} (not {tip[:8]}) before "
                    f"{member.id}: stopped landing"
                )
                result["moved_to"] = now_at
                return result
            why = still_ok(member) if still_ok else ""
            if why:
                result["halted"] = f"{why}: stopped landing"
                return result
            if about_to:
                about_to(member, tip)
            if member.base != default:
                forge.retarget(member.number, default)
        except LanderError as exc:
            result["halted"] = f"before {member.id}: {exc}"
            return result
        # a stack's child, right after its parent's squash moved the base: GitHub
        # often answers "Base branch was modified" for a moment (#649's review)
        after_parent = member.base in landed_branches
        lost = False  # a try whose answer never came may still merge it
        for attempt in range(SQUASH_RETRIES + 1):
            try:
                forge.squash(
                    member.number,
                    head_sha=member.head,
                    subject=f"{member.title} (#{member.number})",
                    body=f"Landed by {SENDER}.",
                )
                break
            except LanderError as exc:
                answered = not isinstance(exc, Unanswered)
                lost = lost or not answered
                if after_parent or lost:
                    sleep(SQUASH_RETRY_S)
                again = _after_refusal(member, tree)
                if again == "merged":
                    break  # a try did merge it: checked below as landed
                if answered and not after_parent and not again and not lost:
                    result["refused"][member.id] = str(exc)
                    result["halted"] = f"the forge refused to merge {member.id}"
                    return result
                if not again and attempt < SQUASH_RETRIES:
                    continue
                # its parent is in, or the forge never answered: it waits for the next
                # tick, never sent back on a refusal that may be the forge catching up or
                # that says nothing of it (after a lost try, that one may still be
                # merging it), and never squashed onto a base nobody validated
                result["held"] = {member.id: str(exc)}
                if again == "unreadable":
                    result["unread"] = True
                    result["halted"] = (
                        f"{member.id} or the default branch could not be read again "
                        "after the forge refused it: stopped landing"
                    )
                elif again:
                    result["moved_to"] = again
                    result["halted"] = (
                        f"the default branch moved to {again[:8]} while {member.id} "
                        "was retried: stopped landing"
                    )
                else:
                    result["halted"] = f"the forge refused to merge {member.id}"
                return result
        try:
            fetch()
            new_tip = git(checkout, "rev-parse", f"origin/{default}")
            line = git(checkout, "rev-list", "--parents", "-n", "1", new_tip)
            moved_right = line.split()[1:] == [tip] and tree_of(checkout, new_tip) == tree
        except LanderError as exc:
            result["landed"].append((member.id, ""))
            result["halted"] = (
                f"after {member.id}, the default branch was unreadable: {exc}"
            )
            return result
        # a merge the forge reported that the branch does not show yet names no commit
        result["landed"].append((member.id, "" if new_tip == tip else new_tip))
        landed_branches.add(member.branch)
        if not moved_right:
            result["halted"] = (
                f"after {member.id} the default branch is {new_tip[:8]}, not one commit "
                f"on {tip[:8]} with the expected tree: stopped landing"
            )
            return result
        tip = new_tip
    return result


#: How many times one run rebases its validated batch onto a default branch that moved
#: under it (a person's merge in the web UI, a tool that does not ask the hook) and runs
#: the gate once more, before it leaves the batch to the next tick (#592).
REBASES = 2


#: The reason :func:`rebased_tree` gives when the batch conflicts with the moved base:
#: the one case where the next tick will likely send a change back.
CONFLICTS_NOW = "it does not merge cleanly on the new default branch"


def _build_failure(made) -> str:
    """What kept :func:`mergeset.gitops.merged_worktree` from building a tree, in words
    fit for a public comment: never its ``detail``, which names local folders.

    >>> from types import SimpleNamespace as N
    >>> _build_failure(N(conflicting_files=["a.py"], detail="/srv/x"))
    'it conflicts in `a.py`'
    >>> _build_failure(N(conflicting_files=[], detail="reuse_worktree='/r' is not a git worktree"))
    'its reuse worktree is missing'
    >>> _build_failure(N(conflicting_files=[], detail="could not check out into /r: busy"))
    'git refused to check it out there'
    """
    files = list(getattr(made, "conflicting_files", None) or [])
    detail = str(getattr(made, "detail", "") or "")
    if files:
        shown = ", ".join(f"`{f}`" for f in files[:3])
        return f"it conflicts in {shown}" + (
            f" and {len(files) - 3} more" if len(files) > 3 else ""
        )
    if "is not a git worktree" in detail:
        return "its reuse worktree is missing"
    if "could not check out" in detail:
        return "git refused to check it out there"
    return "an unexpected git failure"


def _exception_text(exc: BaseException) -> str:
    """An exception for this machine's own records, never for a public comment."""
    return f"{type(exc).__name__}: {exc}"


def _exception_kind(exc: BaseException) -> str:
    """An exception fit for a public comment: its type, or the lander's own words.

    >>> _exception_kind(OSError("/srv/x: no space left"))
    'OSError'
    >>> _exception_kind(GateDeferred("the load rose to 9 during the tick", "the load"))
    'the load rose to 9 during the tick'
    """
    return exc.why if isinstance(exc, GateDeferred) else type(exc).__name__


def rebased_tree(
    checkout: str,
    *,
    old: str,
    new: str,
    heads: Sequence[tuple[str, str]],
    validate: Callable,
    worktree: str | None = None,
    note: Callable[[str], None] | None = None,
) -> tuple[str, str]:
    """The tree of the batch ``heads`` rebased from ``old`` onto ``new``, checked once by
    ``validate``: ``(tree, "")``, or ``("", why)`` when it cannot be landed this run.

    Only a move that is safe to build on is taken: ``new`` must descend from ``old``,
    the commits between them may change no file the batch changes (a change there may
    break what the batch relies on in ways its own files do not show), the batch must
    still merge cleanly, and the gate must pass on the result. Anything else, the batch
    stays queued for the next tick, which validates it from the start.

    The gate runs here, on exactly the tree returned, and not through mergeset's
    ``analyze`` (#607, tried and reviewed): that is a search. It orders the batch itself,
    so it can gate another tree than the one that lands; it looks for the culprit after a
    failure, unpaced, in the landing step; and it logs a failure nobody confirmed, which
    the next tick would believe and send a good change back for.

    ``why`` is posted on the pull request, so it names a failure's kind only (#716): its
    own words, which can name this machine's folders, go to ``note``.
    """
    note = note or (lambda _text: None)
    from mergeset.gitops import (
        changed_files,
        is_ancestor,
        merge_sequence,
        merged_worktree,
    )

    if not is_ancestor(checkout, old, new):
        return "", "the default branch was rewritten, not moved forward"
    before = merge_sequence(checkout, old, heads)
    if not before.ok:
        return "", "the batch no longer merges on the base it was validated on"
    after = merge_sequence(checkout, new, heads)
    if not after.ok:
        return "", CONFLICTS_NOW
    theirs = set(changed_files(checkout, old, new))
    shared = sorted(theirs & set(changed_files(checkout, old, before.commit)))
    if shared:
        listed = ", ".join(f"`{f}`" for f in shared[:3])
        more = f" and {len(shared) - 3} more" if len(shared) > 3 else ""
        return (
            "",
            (
                f"the commits that moved it change {listed}{more}, which this batch "
                "changes too"
            ),
        )
    try:
        with merged_worktree(checkout, new, heads, reuse=worktree) as (tree_dir, made):
            if tree_dir is None:
                # say what failed (#607), by kind only: mergeset's detail holds
                # local paths, and this reason is posted on the PR
                note(str(getattr(made, "detail", "") or ""))
                return "", (
                    "its merged tree could not be built on the new default branch "
                    f"({_build_failure(made)})"
                )
            outcome = validate(tree_dir)
    except Exception as exc:  # noqa: BLE001 -- nothing has landed: say so, never raise
        note(_exception_text(exc))
        return "", (
            f"its gate could not be run on the new default branch ({_exception_kind(exc)})"
        )
    if not getattr(outcome, "ok", False):
        return "", "its gate fails on the new default branch"
    return tree_of(checkout, after.commit), ""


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


def _hints(kept) -> list[dict[str, str]]:
    """The state's ``failed_together``, or nothing when it is damaged."""
    return [h for h in kept if isinstance(h, dict)] if isinstance(kept, list) else []


def _remember(folder: Path, **hints) -> None:
    """:func:`_update_state` for what only shapes the next batch: a state file it cannot
    write costs a longer search, never this tick."""
    with contextlib.suppress(Exception):
        _update_state(folder, **hints)


def _update_state(folder: Path, **changes) -> dict:
    state = _read_state(folder)
    state.update(changes)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"state.json.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, folder / "state.json")
    return state


def _append_run(folder: Path, row: Mapping) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "runs.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True) + "\n")


@contextmanager
def _one_at_a_time(folder: Path):
    """Yield True when this process holds the tick lock in ``folder``, else False."""
    from crowsnest.locks import held

    with held(Path(folder) / "tick.lock") as mine:
        yield mine


def _load() -> float:
    try:
        return os.getloadavg()[0]
    except OSError:
        return 0.0


def _default_validate(settings: LanderSettings):
    """The settings' command, its narrowing, and ``retries`` reruns of a failure.

    With a ``setup`` command, two stages: ``setup`` (skipped in the reused worktree
    while the ``setup_fingerprint`` files are unchanged), then ``gate``, the
    ``validate`` command, narrowed by ``narrow``. A probe or a narrowed check then
    installs first when the dependencies changed, instead of running on stale ones.
    """
    from mergeset import command_validation
    from mergeset.validation import (
        ValidationStage,
        file_fingerprint,
        flake_tolerant,
        staged_validation,
    )

    timeout = settings.timeout_minutes * 60
    if settings.setup:
        watched = settings.setup_fingerprint.split()
        validate = staged_validation(
            [
                ValidationStage(
                    "setup",
                    settings.setup,
                    fingerprint=file_fingerprint(*watched) if watched else None,
                    timeout=timeout,
                ),
                ValidationStage(
                    "gate",
                    settings.validate,
                    timeout=timeout,
                    narrow=settings.narrow or None,
                ),
            ]
        )
    else:
        validate = command_validation(
            settings.validate, timeout=timeout, narrow=settings.narrow or None
        )
    return (
        flake_tolerant(validate, retries=settings.retries)
        if settings.retries
        else validate
    )


def _default_depends(repo: str, number: int, body: str):
    from mergeset.depends import ChangeRef, check_change

    return check_change(ChangeRef(repo, number), body=body)


def _tell_session(
    handoff: Mapping, text: str, *, repo: str = "", branch: str = "", exclude: str = ""
) -> str:
    """Tell the session that handed a change off, when it is alive on this machine and
    takes messages; ``'told'`` or why not. Never raises. ``exclude`` is a session id not
    to tell: the one that is asking, and reads the answer itself."""
    try:
        from crowsnest.conflictwarn import _accepts
        from crowsnest.guard import _local_sessions
        from crowsnest.registry import pid_alive
        from crowsnest.switchboard import tell

        here = socket.gethostname()
        # by its name, as an older crowsnest wrote it, or by its mark
        if handoff.get("host") and handoff["host"] not in (
            here,
            _host_mark(here, handoff.get("session") or "-"),
        ):
            return "handed off on another machine"
        sessions = _local_sessions(home=None, config=None, is_alive=pid_alive)
        wanted = handoff.get("session")
        if exclude:
            if wanted == exclude:
                return "it is the session asking"
            sessions = [s for s in sessions if s.session_id != exclude]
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


def _comment_of(text: str) -> str:
    return f"**{SENDER}**: {text}"


def _times_said(text: str, comments: Iterable[str]) -> int:
    """How many of ``comments`` are the reply ``text``, however the forge spaces it."""
    words = _comment_of(text).split()
    return sum(c.split() == words for c in comments)


def _reply(forge, change: Queued, text: str, *, tell, repo: str) -> dict:
    out = {"id": change.id, "text": text}
    try:
        forge.comment(change.number, _comment_of(text))
    except Exception as exc:  # noqa: BLE001 -- what follows is owed whatever the forge says
        out["comment_error"] = str(exc) or repr(exc)
    out["told"] = tell(
        change.handoff, f"{repo}{change.id} {text}", repo=repo, branch=change.branch
    )
    return out


def _no_tell(*_args, **_kwargs) -> bool:
    """A reply that wakes no session (one that asks nothing of it)."""
    return False


def _entries(folder: Path, key: str) -> dict[str, dict]:
    """The state's ``key`` as ``{change id: entry}``; what is damaged reads as empty."""
    kept = _read_state(folder).get(key)
    kept = kept if isinstance(kept, dict) else {}
    return {i: e if isinstance(e, dict) else {} for i, e in kept.items()}


def _debt(change: Queued, text: str, **what) -> dict:
    """What the state's ``owed`` keeps of a reply not given yet: enough to give it when
    the change has left the queue. ``landed`` and ``close``: see :func:`_cleanup`."""
    return {
        "text": text,
        "head": change.head,
        "branch": change.branch,
        "handoff": dict(change.handoff),
        "said": _times_said(text, change.comments),  # before this one
        **what,
    }


def _owe(folder: Path | None, debts: Mapping[str, dict], **changes) -> None:
    """Write ``debts`` down before the first step of any of them, with ``changes`` to the
    state in the same write: a run that ends in between leaves them to :func:`_pay_owed`."""
    if folder is not None:
        _remember(folder, owed={**_entries(folder, "owed"), **debts}, **changes)


def _paid(folder: Path | None, change_id: str) -> None:
    """Forget what was owed to ``change_id``."""
    if folder is not None and change_id in (owed := _entries(folder, "owed")):
        del owed[change_id]
        _remember(folder, owed=owed)


def _still_owed(folder: Path | None, change_id: str) -> None:
    """Its session was told, and something else of the reply failed: tried again by the
    next tick, which tells no session twice."""
    if folder is not None and change_id in (owed := _entries(folder, "owed")):
        owed[change_id]["told"] = True
        _remember(folder, owed=owed)


def _labelled(forge, number: int) -> bool | None:
    """Whether the change carries the label now; ``None`` when it cannot be read."""
    try:
        return LABEL in {lb.get("name") for lb in forge.pr(number).get("labels") or []}
    except Exception:  # noqa: BLE001 -- unknown is an answer here
        return None


def send_back(
    forge, change: Queued, why: str, *, tell, repo: str, folder: Path | None = None
) -> dict:
    """Take ``change`` out of the queue, and say why on the PR and to its session.

    The label's removal may be done though its answer was lost, so the change is read
    again: one that is out of the queue is told why, whatever was answered. With the
    lander's state ``folder``, a reply that fails is owed, and the next tick gives it.

    There, one handed off again since it was read stays queued: ``why`` is of the other."""
    text = f"**Sent back**, because {why}"
    with contextlib.suppress(LanderError):  # unread: it is told why, which is no loss
        # in a tick alone: a gate has run since the hand-off was read
        if folder is not None and (
            parse_handoff(forge.comments(change.number)).get("at")
            != change.handoff.get("at")
        ):
            return {"id": change.id, "text": why, "error": "it was handed off again"}
    _owe(folder, {change.id: _debt(change, text)})
    try:
        forge.remove_label(change.number, LABEL)
    except LanderError as exc:
        there = _labelled(forge, change.number)
        if there is not False:
            if there:  # it did not leave the queue: the next tick judges it again
                _paid(folder, change.id)
            return {"id": change.id, "text": why, "error": str(exc)}
    out = _reply(forge, change, text, tell=tell, repo=repo)
    (_still_owed if "comment_error" in out else _paid)(folder, change.id)
    return out


def _cleanup(
    forge,
    change: Queued,
    text: str,
    *,
    default: str,
    tell,
    repo: str,
    close: bool = False,
    theirs: Callable[[int], bool] | None = None,
    delete: bool = True,
    said: bool = False,
    folder: Path | None = None,
) -> dict:
    """After a landing: children retargeted (but for ``theirs``), label off, closed
    (a rider), branch deleted (unless ``delete`` is false, or a child is still based on
    it), reply sent (unless ``said`` already). Each step on its own: one failure does not
    lose the reply, nor the other children. Every step can be done twice, and what failed
    is, by the next tick, when it is owed in the lander's state ``folder``; but for what
    the forge answered no to, which it would again."""
    errors, unanswered = [], False

    def step(do: Callable[..., object], *args) -> bool:
        nonlocal unanswered
        try:
            do(*args)
        except Exception as exc:  # noqa: BLE001 -- it landed: the reply is owed whatever fails
            errors.append(str(exc) or repr(exc))
            unanswered |= not isinstance(exc, LanderError) or isinstance(exc, Unanswered)
            return False
        return True

    children: list[int] = []

    def move(child: int) -> None:
        if theirs is None or not theirs(child):
            forge.retarget(child, default)

    moved = step(lambda: children.extend(forge.children(change.branch)))
    for child in children:
        moved = step(move, child) and moved
    step(lambda: forge.remove_label(change.number, LABEL))
    if close:
        step(lambda: forge.close(change.number))
    if (
        delete
        and moved
        and change.branch
        and change.branch != default
        and change.branch not in KEEP_BRANCHES
    ):
        step(lambda: forge.delete_branch(change.branch))
    out = {"id": change.id, "text": text}
    if not said:
        out = _reply(forge, change, text, tell=tell, repo=repo)
    if errors:
        out["cleanup_errors"] = errors
    failed = unanswered or "comment_error" in out
    (_still_owed if failed else _paid)(folder, change.id)
    return out


def _check_settings(repo: str, settings: LanderSettings) -> str:
    """What is wrong with ``settings``, or ``''``: checked before anything is paid for."""
    if not settings.checkout or not settings.validate:
        return f'[lander."{repo}"] needs a checkout and a validate command'
    if settings.landing not in LANDINGS:
        return f'[lander."{repo}"] landing must be one of {LANDINGS}'
    if settings.retries < 0:
        return f'[lander."{repo}"] retries must be 0 or more'
    if settings.batch < 0 or settings.max_evaluations < 1:
        return (
            f'[lander."{repo}"] batch must be 0 (every ready change) or more, '
            "max_evaluations at least 1"
        )
    if settings.risk not in RISKS:
        return f'[lander."{repo}"] risk must be one of {RISKS}'
    if (settings.fail_first or settings.risk) and not _mergeset_has_fail_first():
        return (
            f'[lander."{repo}"] fail_first and risk need a mergeset with fail-first '
            "(mergeset.history); upgrade it"
        )
    if settings.tick_minutes < 0 or settings.timeout_minutes <= 0:
        return (
            f'[lander."{repo}"] timeout_minutes must be above 0, tick_minutes 0 or more'
        )
    return ""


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
    host: str | None = None,
    deadline_s: float | None = None,
    run_s: float | None = None,
    stop: Callable[[], Sequence[int]] | None = None,
    watch_every: float | None = None,
) -> dict:
    """One pass of the lander over ``repo``: collect, validate one batch, land, reply.

    Returns what it did, JSON-able: ``state`` (``off``, ``busy``, ``waiting``, ``idle``,
    ``base-red``, ``landed``, ``halted``, ``error``, ``dry-run``), and the ids landed,
    sent back and held. It also writes the queue status and, for a batch, one line of
    ``runs.jsonl``. It never raises: a failure is ``error`` with a ``note``, and the next
    tick starts again from the forge's state.

    ``dry_run`` validates the batch and says what would land and what would be sent
    back, writing nothing to the forge, telling no session and leaving the queue status
    alone; it also runs on a repository that is not enrolled, over the PRs in ``only``
    (labelled or not), which is how a repository is measured before it is enrolled. Its
    ``runs.jsonl`` line is marked ``dry_run``.

    Before anything is paid for, a tick refuses (``error``) a checkout that does not
    exist or fetches only some branches, and a default analysis without mergeset; and a
    tick that is not a dry run refuses (``elsewhere``) while another box carries the
    repository (:func:`elsewhere`; ``host`` is this box, default :func:`box_name`). A dry
    run is never refused for that: it is how a lander is tried on the box it moves to.

    A tick has a deadline (#645, ``deadline_s``, default :func:`tick_deadline_s`), which
    the queue status carries as ``deadline`` while the tick runs, with its ``stage``,
    when it ``began`` and the ``gate_run`` under way (which one, since when), so that a
    tick that is long but moving can be told from one that is hung:
    past it the status reads as stopped, and a tick still validating has its processes
    stopped (``stop``, default :func:`stop_descendants`) and ends ``waiting``, landing
    and sending back nothing (:class:`_Deadline`).
    """
    from crowsnest.queues import write_status

    started = time.monotonic()
    clock = (lambda: now) if now is not None else _now
    now = clock()
    folder = _state_dir(repo, state_dir)
    result: dict = {"repo": repo, "landed": [], "sent_back": [], "held": []}
    status: dict = {"kind": "lander", "repo": repo}
    watch: list[_Deadline] = []  # the tick's deadline, once it has one
    last: list = []  # publish's last arguments, for the deadline to show again

    def publish(state: str, waiting_on: str = "", *, interval_s: int = 0) -> None:
        last[:] = [state, waiting_on, interval_s]
        if watch:
            watch[0].enter(state)
        if dry_run:
            return
        if watch and state in TICK_RUNNING:
            ends = clock() + timedelta(seconds=watch[0].left_s())
            status.update(deadline=_iso(ends), stage=state, began=_iso(now))
            status.pop("gate_run", None)
            if running := watch[0].running_s():
                since = clock() - timedelta(seconds=running[1])
                status["gate_run"] = {"n": running[0], "since": _iso(since)}
        else:
            for key in ("deadline", "stage", "began", "gate_run"):
                status.pop(key, None)
        today = now.date().isoformat()
        landed_today = _read_state(folder).get("landed_today", {}).get(today, 0)
        minutes = settings.interval_minutes if settings else 15.0
        status.update(
            state=state,
            waiting_on=waiting_on,
            running=state != "off",
            interval_s=interval_s or int(minutes * 60),
            counts={
                "ready": result.get("ready", 0),
                "landed_today": landed_today,
                "held": len(result["held"]),
            },
            held=[{"id": h["id"], "why": h["why"]} for h in result["held"]],
            batch=result.get("batch", []),
            note=result.get("note", ""),
        )
        try:
            write_status(queue_name(repo), status, queues_dir=queues_dir, now=clock())
        except OSError as exc:
            result["status_error"] = str(exc)

    def finish(state: str, waiting_on: str = "", **extra) -> dict:
        result.update(state=state, **extra)
        # one that stepped aside for another may have landed after all
        done = {x["id"] for x in result["landed"]}
        result["held"] = [h for h in result["held"] if h["id"] not in done]
        if waiting_on:
            result["waiting_on"] = waiting_on
        if result["landed"] and not dry_run:
            today = now.date().isoformat()
            counts = _read_state(folder).get("landed_today", {})
            counts = {today: counts.get(today, 0) + len(result["landed"])}
            with contextlib.suppress(
                OSError
            ):  # a full disk costs a count, not the status
                _update_state(folder, landed_today=counts)
        publish(state, waiting_on)
        if dry_run:
            result["dry_run"] = True
        result["seconds"] = round(time.monotonic() - started, 1)
        return result

    try:
        if settings is None:
            from crowsnest.config import lander_settings

            settings = lander_settings(repo)
        problem = _check_settings(repo, settings)
    except (KeyError, ValueError) as exc:
        problem = str(exc.args[0] if exc.args else exc)
    if problem:
        return finish("error", note=problem)

    forge = forge or GhForge(repo)
    if dry_run:
        forge = DryForge(forge, only=only)
        tell = lambda *a, **kw: "dry run: not told"
    tell = tell or _tell_session

    try:
        if not dry_run and not enrolled(repo, forge=forge):
            return finish("off")
        problem = checkout_problem(settings.checkout) or (
            tooling_problem() if analyze is None else ""
        )
        if problem:
            return finish("error", note=problem)
        with _one_at_a_time(folder) as mine:
            if not mine:
                result.update(state="busy", note="another tick of this lander is running")
                return result
            me = "" if dry_run else (host or box_name())
            if me:
                taken = elsewhere(forge, settings, host=me, now=now)
                if taken:
                    return finish("elsewhere", note=taken)
                _stamp(forge, me, now)
                time.sleep(CLAIM_SETTLE_S)  # another box claiming at once: last wins
                if owner_of(forge) != me:
                    return finish(
                        "elsewhere",
                        note=f"{owner_of(forge)} claimed this lander at the same time",
                    )
                if _parse(forge.variable(HEARTBEAT_VARIABLE)) != _parse(_iso(now)):
                    # writes interleaved with another claim: ours stands, so say so
                    _stamp(forge, me, now)
            progress = _Progress()
            quiet = quiet_limit_s(settings)
            beat = _beating(
                forge,
                on=not dry_run,
                alive=lambda: progress.quiet_s() < quiet,
                host=me,
            )
            deadline = _Deadline(
                tick_deadline_s(settings) if deadline_s is None else deadline_s,
                run_s=run_deadline_s(settings) if run_s is None else run_s,
                stop=stop,
                **({} if watch_every is None else {"every": watch_every}),
            )
            deadline.on_run = lambda: (
                last and publish(last[0], last[1], interval_s=last[2])
            )
            watch.append(deadline)
            # alive while its gate runs move, for hours if they do (#569); stopped past
            # the deadline (#645)
            with beat, deadline:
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
                        publish=publish,
                        dry_run=dry_run,
                        progress=progress,
                        started=started,
                        host=me,
                        deadline=deadline,
                    )
                except GateDeferred as deferred:
                    # said on the PRs while the tick lock is still held (#607)
                    try:
                        _say_deferred(
                            forge,
                            folder,
                            result,
                            deferred,
                            now=now + timedelta(seconds=time.monotonic() - started),
                            dry_run=dry_run,
                        )
                    except Exception as exc:  # noqa: BLE001 -- never fails the tick
                        result["deferred_error"] = str(exc)
                    raise
    except GateDeferred as deferred:
        # Raised before anything landed; leaving the `with` released the tick lock.
        row = {
            "at": _iso(now),
            "repo": repo,
            "members": [c["id"] for c in result.get("batch", [])],
            "outcome": "deferred",
            "why": deferred.why,
            "dry_run": dry_run,
        }
        with contextlib.suppress(OSError):  # a full disk may be why it was put off
            _append_run(folder, row)
        return finish("waiting", deferred.waiting_on, note=deferred.why)
    except Exception as exc:  # noqa: BLE001 -- a timer must survive one bad tick; the status says why
        if (
            watch
            and watch[0].overran.is_set()
            and watch[0].stopped_in == "validating"
            and isinstance(exc, (subprocess.SubprocessError, OSError))
        ):
            # a step the deadline stopped fails as it dies: that is the deadline's doing
            return finish(
                "waiting",
                "the next tick (this one passed its deadline)",
                note=f"{watch[0].why} ({type(exc).__name__}: {exc})",
            )
        return finish("error", note=f"{type(exc).__name__}: {exc}")


#: How long a deferral already said on a PR is remembered, so the same head is not told
#: again on every tick the machine stays loaded.
DEFERRED_KEEP_DAYS = 7


def _say_deferred(
    forge,
    folder: Path,
    result: dict,
    deferred: GateDeferred,
    *,
    now: datetime,
    dry_run: bool = False,
) -> None:
    """One comment on each PR of a batch whose gate was put off (the load, the tick's
    time, a gate run past its limit): the step it stopped in and since when (#607).

    Said once per head: a batch deferred tick after tick on a loaded machine is told
    once, and told again only when its head moves. A comment wakes no session: there
    is nothing for it to do. State ``deferred`` maps a change to the head it was told
    for and when; a dry run records nothing."""
    told = dict(_read_state(folder).get("deferred") or {})
    since = now - timedelta(days=DEFERRED_KEEP_DAYS)
    told = {
        i: e
        for i, e in told.items()
        if isinstance(e, dict) and (_parse(str(e.get("at") or "")) or now) > since
    }
    if not dry_run:
        # first: where it cannot be kept, a comment would be said again on every tick
        _update_state(folder, deferred=told)
    replies = []
    for member in result.get("batch") or []:
        change_id, head = str(member.get("id") or ""), str(member.get("head") or "")
        if not change_id.startswith("#") or told.get(change_id, {}).get("head") == head:
            continue
        number = int(change_id[1:])
        text = (
            f"**Still queued**: its gate was put off at {_iso(now)}: "
            f"{deferred.why}. It waits for {deferred.waiting_on}; nothing to do."
        )
        out = {"id": change_id, "text": text}
        try:
            forge.comment(number, f"**{SENDER}**: {text}")
        except LanderError as exc:
            out["comment_error"] = str(exc)
        else:
            told[change_id] = {"head": head, "at": _iso(now)}
        replies.append(out)
    if replies:
        result["deferred"] = replies
    if not dry_run:
        _update_state(folder, deferred=told)


def _age_minutes(at: str, now: datetime) -> float:
    moment = _parse(at)
    return float("inf") if moment is None else (now - moment).total_seconds() / 60


def _gated_is_trusted(
    state: Mapping, trees: Collection[str], settings: LanderSettings, now: datetime
) -> bool:
    """Whether the last batch gated one of ``trees`` (:func:`_as_checked`), by the same
    validator, recently enough to skip checking the base again. Trust costs little when
    it is wrong: a batch is gated on the tree that lands, and one that fails on a base
    not checked this tick is blamed only after the base is. A ``[skip ci]`` commit that
    does break it costs that batch's gate runs and one more tick."""
    gated = state.get("gated") or {}
    at = _parse(gated.get("at"))
    return (
        gated.get("tree") in trees
        and gated.get("validator") == settings.validate
        and at is not None
        and now - at < timedelta(hours=BASE_TRUST_HOURS)
    )


def _as_checked(checkout: str, base: str) -> list[str]:
    """The tree of ``base``, then of the commits before it for as long as each one after
    says that no check needs to run on it (:data:`NO_CHECK`): a release pushes its
    version bump after every merge, and the base was gated again for it (#743)."""
    count = f"--max-count={MOST_UNCHECKED + 1}"
    try:
        said = git(checkout, "log", "--first-parent", count, "--format=%T %s", base)
    except (LanderError, UnicodeDecodeError):
        # a subject of other bytes costs a check of the base, never the tick
        return [tree_of(checkout, base)]
    trees = []
    for line in said.split("\n"):
        tree, _, subject = line.partition(" ")
        trees.append(tree)
        if not NO_CHECK.search(subject):
            break
    return trees


def landing_order(
    merge: Sequence[str], members: Sequence[Queued], by_id: Mapping[str, Queued]
) -> list[str]:
    """The ids to squash-merge, in turn: each of mergeset's ``merge`` tips, preceded by
    the members it is stacked on that no earlier entry lands, bottom of the stack first
    (#649). A member is never listed twice.

    >>> class Q:
    ...     def __init__(self, id, branch, base):
    ...         self.id, self.branch, self.base = id, branch, base
    >>> ms = [Q("#1", "p", "main"), Q("#2", "c", "p"), Q("#3", "g", "c"), Q("#4", "x", "main")]
    >>> landing_order(["#3", "#4"], ms, {m.id: m for m in ms})
    ['#1', '#2', '#3', '#4']
    >>> landing_order(["#1", "#2"], ms, {m.id: m for m in ms})
    ['#1', '#2']
    """
    planned = set(merge)
    order: list[str] = []
    for tip in merge:
        below = [a for a in _ancestors(tip, members, by_id) if a not in planned]
        for change_id in [*reversed(below), tip]:
            if change_id not in order:
                order.append(change_id)
    return order


def _ancestors(
    tip_id: str, members: Sequence[Queued], by_id: Mapping[str, Queued]
) -> list[str]:
    """The ids of the members ``tip_id`` is stacked on, nearest first."""
    by_branch = {m.branch: m for m in members}
    found: list[str] = []
    change = by_id[tip_id]
    while change.base in by_branch and by_branch[change.base].id not in found:
        change = by_branch[change.base]
        found.append(change.id)
    return found


def _collect(
    repo,
    forge,
    *,
    default,
    tell,
    depends,
    result,
    unseen: Mapping[str, str] | None = None,
    landed: Collection[str] = (),
    folder: Path | None = None,
) -> list[Queued]:
    """The queue, read: drafts, forks and unmeetable ``Depends-On`` sent back, waiting
    ones held, the rest returned ready (each with its hand-off marker). ``unseen``: why one
    stacked on a branch waits (:func:`_unseen_branches`). ``folder``: where
    :func:`send_back` keeps a reply it still owes. ``landed``: the ids of those that did,
    though the forge shows them queued: judged now, one would conflict with itself."""
    unseen = unseen or {}
    queued = [Queued.read(forge, pr) for pr in forge.queued(LABEL)]
    ready: list[Queued] = []
    for change in queued:
        if change.id in landed:
            why = "it landed, and what follows a landing could not be done yet"
            result["held"].append({"id": change.id, "why": why})
            continue
        why = ""
        if change.pr.get("isDraft"):
            why = "it is a draft: mark it ready and hand it off again."
        elif change.pr.get("isCrossRepository"):
            why = "it comes from a fork, which the lander does not land."
        else:
            report = (depends or _default_depends)(
                repo, change.number, change.pr.get("body") or ""
            )
            if not report.ready:
                blocked = [f"{d.ref}: {d.reason}" for d in report.blocked]
                if report.errors or blocked:
                    why = (
                        "its Depends-On lines cannot be met: "
                        + "; ".join([*report.errors, *blocked])
                        + "."
                    )
                else:
                    waits = "; ".join(f"{d.ref}: {d.reason}" for d in report.waiting)
                    result["held"].append({"id": change.id, "why": f"waits for {waits}"})
                    continue
        if why:
            result["sent_back"].append(
                send_back(forge, change, why, tell=tell, repo=repo, folder=folder)
            )
            continue
        ready.append(change)
    branches = {q.branch for q in queued}
    for change in ready:
        if change.base != default and change.base not in branches:
            if change.base in unseen:
                result["held"].append({"id": change.id, "why": unseen[change.base]})
                continue
            why = (
                f"it is based on `{change.base}`, which is neither `{default}` nor a "
                "queued change: retarget it and hand it off again."
            )
            result["sent_back"].append(
                send_back(forge, change, why, tell=tell, repo=repo, folder=folder)
            )
    return [c for c in ready if c.base == default or c.base in branches]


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
    publish,
    dry_run=False,
    progress: _Progress | None = None,
    started: float | None = None,
    host: str = "",
    deadline: _Deadline | None = None,
):
    started = time.monotonic() if started is None else started
    checkout = os.path.expanduser(settings.checkout)
    default = forge.default_branch()
    unsettled: set[str] = set()
    if not dry_run:
        _pay_owed(
            repo,
            forge,
            folder,
            checkout=checkout,
            default=default,
            tell=tell,
            result=result,
        )
        unsettled = _settle_unmerged(
            repo,
            forge,
            folder,
            checkout=checkout,
            default=default,
            tell=tell,
            result=result,
        )
    ready = _collect(
        repo,
        forge,
        default=default,
        tell=tell,
        depends=depends,
        result=result,
        unseen=_unseen_branches(folder),
        landed=_landed_owed(folder),
        folder=None if dry_run else folder,
    )
    ready = _without_carried(forge, folder, ready, result=result, unsettled=unsettled)
    result["ready"] = len(ready)
    batch = pick_batch(ready, settings.batch, default=default)
    if not batch:
        return finish("idle")
    result["batch"] = [{"id": c.id, "title": c.title, "head": c.head} for c in batch]
    oldest = max(_age_minutes(c.handed_at, now) for c in batch)
    if len(batch) < settings.min_batch and oldest < settings.wait_minutes:
        return finish(
            "waiting",
            f"more ready changes (oldest waited {oldest:.0f} of "
            f"{settings.wait_minutes:.0f} min)",
        )
    hints = _hints(_read_state(folder).get("failed_together"))
    batch = without_known_failures(batch, hints, default=default)
    result["batch"] = [{"id": c.id, "title": c.title, "head": c.head} for c in batch]
    if settings.max_load and (busy := load()) > settings.max_load:
        raise GateDeferred(
            f"the load is {busy:.0f} (above {settings.max_load:.0f})",
            f"the machine's load to fall under {settings.max_load:.0f}",
        )
    worktree = os.path.expanduser(settings.worktree) or str(folder / "worktree")

    def room() -> str:
        from crowsnest.gatehost import dflt_tmpdir, room_problem

        tmp = os.path.expanduser(settings.tmpdir) or dflt_tmpdir(repo)
        return room_problem(
            [worktree, tmp or tempfile.gettempdir()], min_free_gb=settings.min_free_gb
        )

    if not settings.tmpdir:
        from crowsnest.gatehost import clear_leftovers, dflt_tmpdir

        clear_leftovers(dflt_tmpdir(repo))  # before room is asked for: it may be why not
    if os.path.exists(os.path.join(worktree, ".git")):
        # and what the last gate run left in the checkout, which mergeset clears only as
        # the next one starts
        _clear_stale_lock(worktree)
        with contextlib.suppress(LanderError):
            git(worktree, "clean", "-fdq")
    full = room()
    if full:
        raise GateDeferred(full, "room on the disk")

    git(checkout, "fetch", "--quiet", "origin")
    base_sha = git(checkout, "rev-parse", f"origin/{default}")
    state = _read_state(folder)
    trees = _as_checked(checkout, base_sha)
    check_base = not _gated_is_trusted(state, trees, settings, now)
    red = state.get("red") or {}
    red_at = _parse(red.get("at"))
    if (
        red.get("base") == base_sha
        and {c.id for c in ready} <= set(red.get("tried") or ())
        and red_at is not None
        and now - red_at < timedelta(hours=RED_RECHECK_HOURS)
    ):
        again = _iso(red_at + timedelta(hours=RED_RECHECK_HOURS))
        return finish(
            "base-red",
            f"the default branch to move, a new hand-off, or {again}",
            note=f"the default branch {base_sha[:8]} failed its own check at "
            f"{red['at']}, and no ready change fixed it: {red.get('why', '')}",
        )

    from mergeset import Change, EvaluationLog, MemoryLines, persistent_worktree

    def change_of(c: Queued):
        meta = {"number": c.number, "title": c.title, "head_ref": c.branch}
        meta["base_ref"] = c.base  # what makes mergeset see a stack (detect_stacks)
        if c.base != default:
            meta["stacked_on"] = c.base  # parents first in mergeset's merge order
        return Change(
            id=c.id, head=c.head, base=f"origin/{c.base}", source="pr", meta=meta
        )

    if not os.path.exists(worktree):
        persistent_worktree(checkout, base_sha, worktree)
    if analyze is None:
        from mergeset import analyze

    def paced(gate: Callable) -> Callable:
        gate = _paced(gate, settings=settings, load=load, started=started, room=room)
        if deadline is None:
            return gate
        # no run starts past the deadline, each has its own limit, and a run the
        # watcher stopped proves nothing (#645)

        return _around(gate, before=deadline.run_began, after=deadline.run_ended)

    def here(gate: Callable) -> Callable:
        return _on_this_machine(
            gate,
            repo=repo,
            settings=settings,
            folder=folder,
            now=now,
            remember=not dry_run,
            stopped=lambda: deadline is not None and deadline.overran.is_set(),
        )

    # What the state forgets once the gate gives a verdict (a dry run changes no count).
    verdict = {} if dry_run else {"machine_failures": None}

    gate = here(validate or _default_validate(settings))
    # The landing step's recheck of a rebased tree is not paced: by then the analysis
    # has usually spent the budget, and a refused recheck would land nothing.
    unpaced = _watched(gate, progress) if progress else gate
    common = {
        "base": base_sha,
        "validate": _watched(paced(gate), progress) if progress else paced(gate),
        "base_failure": "report",
        "narrow_to_failing": bool(settings.narrow),
        "use_ci_status": False,
        "reuse_worktree": worktree,
        # Passed only when set, so a lander on an older mergeset runs as it did.
        **({"fail_first": True} if settings.fail_first else {}),
        **({"risk": settings.risk} if settings.risk else {}),
        **({} if settings.decompose else {"decompose": False}),
    }
    longest = settings.timeout_minutes * (settings.max_evaluations + 1)
    publish(
        "validating",
        f"the gate on {len(batch)} changes",
        interval_s=int((longest + settings.interval_minutes) * 60),
    )

    def not_in_log() -> None:
        raise _NotInLog

    def from_log(ids: frozenset[str]):
        """The verified plan for exactly ``ids`` as the log has it, with no gate run."""
        known = {k: v for k, v in common.items() if k not in ("fail_first", "risk")}
        try:
            found = analyze(
                checkout,
                [change_of(c) for c in batch if c.id in ids],
                check_base=False,
                max_evaluations=1,
                **{
                    **known,
                    "validate": _around(gate, before=not_in_log, after=not_in_log),
                },
            )
        except _NotInLog:
            return None
        for p in found.merge_plan():
            if p.get("verified") and set(p["changes"]) == ids:
                return found, p
        return None

    def files_of(change: Queued) -> list[str]:
        said = git(checkout, "diff", "--name-only", f"{base_sha}...{change.head}")
        return said.splitlines()

    fixes = _read_state(folder).get("fix_first")
    fixes = fixes if isinstance(fixes, dict) else {}
    now_at = {c.id: c.head for c in ready}

    def still(kept) -> dict[str, str]:
        kept = kept if isinstance(kept, dict) else {}
        return {i: h for i, h in kept.items() if now_at.get(i) == h}

    tried, waited = still(fixes.get("tried")), still(fixes.get("aside"))
    inside = {c.id for c in batch}
    # a stack is never gated in part (its parent may need the child), one tried first already had its turn, and a
    # batch steps aside once: however many changes edit a popular test file, it is next
    outside = [
        c
        for c in sorted(ready, key=_sort_key)
        if c.id not in inside
        and c.base == default
        and c.id not in tried
        and not any(q.base == c.branch for q in ready)
    ]
    if inside & set(waited):
        outside = []

    def fix_first(outcome) -> None:
        with contextlib.suppress(LanderError):  # its files unread: the search goes on
            if edits_failing_test(outcome, batch, files_of=files_of):
                return  # one of the batch may be what broke it, or what mends it
            found = edits_failing_test(outcome, outside, files_of=files_of)
            if found:
                raise _FixFirst(*found)

    def worth(ids: frozenset[str], failed: Iterable[frozenset[str]] = ()) -> bool:
        """May ``ids`` land before the rest? Half of the batch at least, never a parent
        without the change stacked on it, and not when one change at most is left to
        search: naming it takes a run or two here, and more from the start on the next
        base. A change that a set in ``failed`` already names (it failed alone, or with
        what passed) is not left to search."""
        landing = {c.branch for c in batch if c.id in ids}
        failed = list(failed)
        left = [
            c
            for c in batch
            if c.id not in ids and not any(f <= ids | {c.id} for f in failed)
        ]
        return (
            2 * len(ids) >= len(batch)
            and len(left) > 1
            and not any(c.id not in ids and c.base in landing for c in batch)
        )

    last_s = _read_state(folder).get("gate_run_s")
    search = _Search(
        slow_s=EARLY_AFTER * settings.interval_minutes * 60,
        last_s=last_s if isinstance(last_s, (int, float)) else 0.0,
        worth=worth,
        on_failure=fix_first,
    )
    common["validate"] = _around(
        common["validate"], before=_nothing, after=_nothing, judge=search.saw
    )
    aside: list[Queued] = []  # the batch, while a change that may mend it goes first
    first: _FixFirst | None = None
    early = None  # what passed while the search went on, and its plan (#722)

    def go_first(fix: _FixFirst) -> None:
        nonlocal first, aside, batch
        first, aside, batch = fix, batch, [fix.change]
        search.on_failure = None
        result["batch"] = [{"id": c.id, "title": c.title, "head": c.head} for c in batch]
        publish(
            "validating",
            f"the gate on {fix.change.id}, which edits a test that failed",
            interval_s=int((longest + settings.interval_minutes) * 60),
        )

    # a tick that ended before the likely fix had its verdict: it is still its turn
    due = fixes.get("next") if isinstance(fixes.get("next"), dict) else {}
    for change in outside:
        if (change.id, change.head) == (due.get("id"), due.get("head")):
            tests = due.get("tests")
            tests = [str(t) for t in tests] if isinstance(tests, list) else []
            go_first(_FixFirst(change, tests))
            break
    while True:
        try:
            analysis = analyze(
                checkout,
                [change_of(c) for c in batch],
                check_base=check_base,
                max_evaluations=max(1, settings.max_evaluations - search.runs),
                on_event=search,
                **common,
            )
            break
        except _Proven as proven:
            early = from_log(proven.ids)
            if early:
                analysis = early[0]
                break
            search.declined.add(proven.ids)
        except _FixFirst as fix:
            go_first(fix)
            if not dry_run:  # kept until it has its verdict: this tick may be cut short
                due = {"id": fix.change.id, "head": fix.change.head, "tests": fix.tests}
                kept = {"tried": tried, "aside": waited, "next": due}
                _remember(folder, fix_first=kept)
    if deadline is not None:
        deadline.check()
    if not dry_run:
        if first:
            tried[first.change.id] = first.change.head
        _remember(
            folder,
            # those that stepped aside stay so until they land or are sent back
            fix_first={
                "tried": tried,
                "aside": {**waited, **{c.id: c.head for c in aside}},
            },
            **({"gate_run_s": round(search.longest, 1)} if search.runs else {}),
        )
    run = {
        "at": _iso(now),
        "repo": repo,
        "base": base_sha,
        "members": [c.id for c in batch],
        "checked_base": check_base,
        "evaluations": search.runs if early or first else analysis.evaluations_this_run,
        "narrowed": getattr(analysis, "narrowed_evaluations", 0),
        "dry_run": dry_run,
    }
    if first:
        run["fix_first"] = {"id": first.change.id, "tests": first.tests}
        why = (
            f"a batch with it failed in {_names(first.tests)}, which {first.change.id} "
            "edits: that one goes first"
        )
        result["held"] += [{"id": c.id, "why": why} for c in aside]
    by_id = {c.id: c for c in ready}

    if analysis.pre_existing:
        _refuse_unbuilt(analysis, result)
        # A red default branch blames no change, but it must not hold back the change
        # that fixes it. Try the batch whole, then each ready change alone (newest
        # first, at most `batch` of them, 0 for all); each run has its own log, since in
        # the shared one the failed base marks every set bad unseen.
        alone = [
            [c] for c in sorted(ready, key=_sort_key, reverse=True) if c.base == default
        ]
        # A failing candidate proves nothing here, so a flake costs only a missed fix:
        # no reruns, which would double the cost of every candidate that fails.
        once = paced(here(validate or _default_validate(replace(settings, retries=0))))
        if progress:
            once = _watched(once, progress)
        mend = None
        # with a likely fix going first, the batch that stepped aside is tried whole too
        whole_ones = [batch] + ([aside] if aside else [])
        others = [g for g in alone if g not in whole_ones][: settings.batch or None]
        # what a tick cut short tried on this base is not tried again by the next one
        before = state.get("red_tries")
        tries: list = []
        if isinstance(before, dict) and before.get("base") == base_sha:
            heads = before.get("heads")
            tries = heads if isinstance(heads, list) else []
        for group in whole_ones + others:
            tried = " ".join(f"{c.id}@{c.head}" for c in group)
            if tried in tries:
                continue
            fixed = analyze(
                checkout,
                [change_of(c) for c in group],
                check_base=False,
                max_evaluations=1,
                log=EvaluationLog(MemoryLines()),
                # whole or not at all, in one run: its parts are tried by themselves
                # below, and which of them fails says nothing on a red base
                **{
                    **common,
                    "validate": once,
                    "decompose": False,
                    "narrow_to_failing": False,
                    "confirm_conflicts": False,
                    "shrink": lambda evaluate, failed: frozenset(failed),
                },
            )
            if deadline is not None:
                deadline.check()
            _refuse_unbuilt(fixed, result)
            run["evaluations"] += fixed.evaluations_this_run
            whole = {c.id for c in group}
            verified = [
                p
                for p in fixed.merge_plan()
                if p.get("verified") and set(p["changes"]) == whole
            ]
            if verified:
                mend = (fixed, verified[0], group)
                break
            tries.append(tried)
            _remember(folder, red_tries={"base": base_sha, "heads": tries})
        if mend is None:
            _remember(folder, red_tries={})  # the next round tries each of them again
            red = {
                "base": base_sha,
                "tried": sorted(c.id for c in ready),
                "at": _iso(now),
                "why": str(analysis.pre_existing)[:300],
            }
            _update_state(folder, base_red_for=base_sha, gated={}, red=red, **verdict)
            run.update(outcome="base-red")
            _append_run(folder, run)
            return finish(
                "base-red",
                "a fix on the default branch",
                note=f"the default branch {base_sha[:8]} fails its own check, and no "
                f"ready change fixes it: {analysis.pre_existing}",
            )
        analysis, plan, batch = mend
        run.update(fixed_base=True, members=[c.id for c in batch])
        check_base = True  # the base was checked: it is red
    elif early:
        kept_out = [c.id for c in batch if c.id not in early[1]["changes"]]
        plan = {**early[1], "dropped": kept_out}
        run["early"] = True
    else:
        plans = [p for p in analysis.merge_plan() if p.get("verified")]
        if not plans:
            _update_state(folder, **verdict)
            if not check_base:
                _update_state(folder, gated={})  # the next tick checks the base first
            result["held"] += [
                {"id": c.id, "why": "undecided this tick; stays queued"} for c in batch
            ]
            run.update(outcome="undecided", aborted=analysis.aborted or "")
            _append_run(folder, run)
            return finish(
                "waiting",
                "a decision mergeset could not reach within its budget",
                note=analysis.aborted or "no verified set",
            )
        plan = plans[0]

    if state.get("machine_failures"):
        _update_state(folder, **verdict)
    if dry_run:
        run.update(
            outcome="dry-run",
            would_land=list(plan["changes"]),
            would_drop=list(plan["dropped"]),
            exhausted=analysis.exhausted,
        )
        _append_run(folder, run)
        result["would_land"] = list(plan["changes"])
        result["would_send_back"] = [
            {
                "id": i,
                "why": why_dropped(
                    i, analysis, landed=plan["changes"], base_checked=check_base
                ),
            }
            for i in plan["dropped"]
        ]
        return finish("dry-run")

    landed_ids: list[str] = []
    halted = ""
    if deadline is not None:
        from crowsnest.queues import STOPPED_AFTER

        deadline.land_ready()  # the last moment a late tick may stop without harm
        # the status says so: a recheck of a rebased tree is not a hung gate call
        if count := len(plan["changes"]):
            landing = f"landing {count} change{'s' if count > 1 else ''}"
            publish("landing", landing)
            # it may run the gate again on a base that moved, for as long as a run may
            usual_s = int(settings.interval_minutes * 60)
            longest_s = int(run_deadline_s(settings) // STOPPED_AFTER) + 1
            unpaced = _around(
                unpaced,
                before=lambda: publish(
                    "landing",
                    landing,
                    interval_s=max(usual_s, longest_s),
                ),
                after=lambda: publish("landing", landing),
            )
    if plan["changes"]:
        landed_ids, halted = _land(
            repo,
            plan,
            checkout=checkout,
            forge=forge,
            default=default,
            base_sha=base_sha,
            by_id=by_id,
            settings=settings,
            tell=tell,
            run=run,
            result=result,
            folder=folder,
            now=now,
            recheck=unpaced,
            worktree=worktree,
            host=host,
        )
    unproven_alone = False
    # mergeset's evidence is against the base the run started on: after a landing on a
    # moved base it proves nothing, so every dropped change waits for the next tick
    rebased = bool(run.get("rebased"))
    for change_id in plan["dropped"]:
        if early and landed_ids and not halted:
            why = "the search for what fails goes on, on top of what landed"
            result["held"].append({"id": change_id, "why": why})
            continue
        why = why_dropped(change_id, analysis, landed=landed_ids, base_checked=check_base)
        if why and not halted and not rebased:
            result["sent_back"].append(
                send_back(
                    forge, by_id[change_id], why, tell=tell, repo=repo, folder=folder
                )
            )
            continue
        if not check_base and frozenset({change_id}) in set(analysis.conflicts):
            unproven_alone = True
        result["held"].append(
            {"id": change_id, "why": "undecided this tick; stays queued"}
        )
    heads = {c.id: c.head for c in batch}
    failed = [{i: heads[i] for i in ids if i in heads} for ids in search.failed]
    # used up unless this tick moved: a hint that led nowhere is not followed again
    known = [*hints, *(failed if early else ())] if landed_ids and not first else []
    known = failed_together(
        known, landed=landed_ids, gone=[x["id"] for x in result["sent_back"]]
    )
    if known or hints:
        _remember(folder, failed_together=known)
    if unproven_alone:
        with _or_say(result):  # not written: undecided again, until it is
            _update_state(folder, gated={})  # check the base before blaming one alone
    run.update(
        outcome="halted" if halted else "landed" if landed_ids else "none-landed",
        landed=landed_ids,
        sent_back=[s["id"] for s in result["sent_back"]],
        exhausted=analysis.exhausted,
        halted=halted,
    )
    with _or_say(result):  # a full disk costs the log line, not the outcome
        _append_run(folder, run)
    if halted:
        return finish("halted", "the next tick: " + halted, note=halted)
    return finish("landed" if landed_ids else "idle")


@contextlib.contextmanager
def _or_say(result: dict):
    """A write of the lander's own files that may fail once something has landed: said in
    the tick's result, and no error of it (#771)."""
    try:
        yield
    except OSError as exc:
        result["state_error"] = str(exc)


def _reads_merged(forge, change_id: str) -> bool | None:
    """Whether the forge shows the change as merged now; ``None`` when it cannot be read."""
    try:
        state = forge.pr(int(change_id.lstrip("#"))).get("state")
    except Exception:  # noqa: BLE001 -- unknown is an answer here
        return None
    return str(state or "").upper() == "MERGED"


def _clear_stale_lock(worktree: str) -> None:
    """Remove the ``index.lock`` a git that was killed left in the gate's checkout more
    than :data:`STALE_LOCK_S` ago: git refuses every checkout there until it is gone."""
    with contextlib.suppress(LanderError, OSError):
        lock = Path(worktree, git(worktree, "rev-parse", "--git-path", "index.lock"))
        if time.time() - lock.stat().st_mtime > STALE_LOCK_S:
            lock.unlink()


def _refuse_unbuilt(analysis, result: dict) -> None:
    """Raise :class:`GateDeferred` when the last tree of ``analysis`` could not be checked
    out for the gate: no gate ran on it, so it says nothing of the default branch, nor of
    a change. git's words, which name this machine's folders, go to ``result`` alone."""
    # iterated, the log holds what this base and this gate were asked, not all it keeps
    rows = list(getattr(analysis, "log", None) or ())
    last = rows[-1] if rows else None
    made = getattr(last, "merge", None)
    if made is None or made.ok or getattr(made, "reason", "") != "error":
        return
    result["checkout_error"] = str(made.detail or "")
    raise GateDeferred(
        f"the gate's checkout could not be made ({_build_failure(made)})",
        "git to make the gate's checkout",
    )


def _pay_owed(repo, forge, folder, *, checkout, default, tell, result) -> None:
    """Finish the replies an earlier tick could not (#848): the comment, and after a
    landing the steps around it. What it did is in ``result["replied"]``.

    A comment whose answer was lost may be there, and is not said again. A change sent
    back that is in the queue again, or is not open any more, is owed nothing. What fails
    again is tried by the next tick, for :data:`UNREAD_DAYS`, and is in
    ``result["settle_errors"]``."""
    for change_id, debt in _entries(folder, "owed").items():
        try:
            out = _pay_one(
                repo,
                forge,
                folder,
                change_id,
                debt,
                checkout=checkout,
                default=default,
                tell=(lambda *a, **kw: "told before") if debt.get("told") else tell,
            )
        except Exception as exc:  # noqa: BLE001 -- the queue goes on, and this is tried again
            out = {"error": _exception_text(exc)}
        if out is None:
            continue
        failed = [
            out.get("error"),
            out.get("comment_error"),
            *out.get("cleanup_errors", ()),
        ]
        failed = [str(why) for why in failed if why]
        if failed:
            why = f"{change_id}: {'; '.join(failed)}"
            result.setdefault("settle_errors", []).append(why)
            _forget_after_a_while(folder, change_id, key="owed")
        else:
            result.setdefault("replied", []).append(out)


def _pay_one(
    repo, forge, folder, change_id, debt, *, checkout, default, tell
) -> dict | None:
    """:func:`_pay_owed` for one change; ``None`` when nothing is owed any more."""
    pr = forge.pr(int(change_id.lstrip("#")))
    text, landed = str(debt.get("text") or ""), bool(debt.get("landed"))
    queued_now = LABEL in {lb.get("name") for lb in pr.get("labels") or []}
    is_open = str(pr.get("state") or "").upper() == "OPEN"
    closes = bool(debt.get("close")) and is_open
    if (
        not text
        or (not landed and (queued_now or not is_open))
        # pushed to since: no longer what landed, so not to be closed as if it were
        or (closes and pr.get("headRefOid") != debt.get("head"))
    ):
        _paid(folder, change_id)
        return None
    handoff = debt.get("handoff")
    change = Queued(pr, dict(handoff) if isinstance(handoff, dict) else {})
    comments = forge.comments(change.number)
    before = debt.get("said")
    said = _times_said(text, comments) > (before if isinstance(before, int) else 0)
    if not landed and parse_handoff(comments).get("at") != change.handoff.get("at"):
        # out of the queue all the same, and only this says why
        text += " (Said of an earlier hand-off than the last one: hand it off again.)"
        said = said or _times_said(text, comments) > 0
    if landed:
        return _cleanup(
            forge,
            change,
            text,
            default=default,
            tell=tell,
            repo=repo,
            close=closes,
            **_branch_left(checkout, forge, change.branch, debt.get("head")),
            said=said,
            folder=folder,
        )
    out = {"id": change_id, "text": text}
    if not said:
        out = _reply(forge, change, text, tell=tell, repo=repo)
    (_still_owed if "comment_error" in out else _paid)(folder, change_id)
    return out


def _settle_unmerged(repo, forge, folder, *, checkout, default, tell, result) -> set[str]:
    """The reply and cleanup owed to a change an earlier tick merged without learning of
    it: the forge never answered, and could not be read again before that tick ended
    (#730). It reads merged now and left the queue with its label on, so nothing else
    looks at it; the changes that landed inside its squash are still open, and are seen
    to with it. A run that ended right after the forge's answer leaves the same (#848).

    One still open stays as it is, but for its base, set back to the change it is stacked
    on when only the merge moved it, also when a person took it out of the queue. One
    closed, merged elsewhere than into ``default``, or without its label (a person or
    another tick saw to it) is forgotten.
    A forge that cannot be read leaves them for the next tick. A failure never stops the
    tick: it is in ``result["settle_errors"]``, and its change in what is returned."""
    failed: set[str] = set()
    for change_id in _entries(folder, "unmerged"):
        # read again: seeing to one may change what is kept of another, or drop it
        entry = _entries(folder, "unmerged").get(change_id)
        if entry is None:
            continue
        try:
            _settle_one(
                repo,
                forge,
                folder,
                change_id,
                entry,
                checkout=checkout,
                default=default,
                tell=tell,
                result=result,
            )
        except Exception as exc:  # noqa: BLE001 -- the queue goes on, and this is tried again
            result.setdefault("settle_errors", []).append(
                f"{change_id}: {_exception_text(exc)}"
            )
            failed.add(change_id)
            _forget_after_a_while(folder, change_id)
        else:
            left = _entries(folder, "unmerged")
            if left.get(change_id, {}).pop("unread_since", None):  # it was read now
                _remember(folder, unmerged=left)
    return failed


def _forget_after_a_while(folder, change_id: str, *, key: str = "unmerged") -> None:
    """Drop an entry of ``key`` whose change could not be seen to for :data:`UNREAD_DAYS`
    (or whose id is none), so that it is not asked about for good."""
    left = _entries(folder, key)
    if change_id not in left:
        return  # settled, and what failed came after
    entry = left[change_id]
    since = _moment(entry.get("unread_since"))
    if not change_id.lstrip("#").isdigit() or (
        since and _now() - since > timedelta(days=UNREAD_DAYS)
    ):
        del left[change_id]
    elif since is None:
        left[change_id] = {**entry, "unread_since": _now().isoformat()}
    else:
        return
    try:
        _update_state(folder, **{key: left})
    except OSError:
        pass  # the next tick tries again


def _moment(said) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(said))
    except ValueError:
        return None
    return at if at.tzinfo else None


def _landed_owed(folder: Path) -> dict[str, dict]:
    """The debts of :func:`_owe` of changes that landed: whatever the forge shows of one,
    it is on the default branch."""
    return {i: e for i, e in _entries(folder, "owed").items() if e.get("landed")}


def _unseen_branches(folder) -> dict[str, str]:
    """``{branch: why a change stacked on it waits}``: the branches of the changes whose
    merge nobody saw finish, and of those that landed while the changes based on their
    branch could not be moved off it."""
    landed = (
        "{}, which it is stacked on, landed: it could not be moved off its branch yet"
    )
    unseen = (
        "{}, which it is stacked on, may have landed: its merge could not be read yet"
    )
    return {
        entry["branch"]: why.format(change_id)
        for why, entries in (
            (landed, _landed_owed(folder)),
            (unseen, _entries(folder, "unmerged")),
        )
        for change_id, entry in entries.items()
        if isinstance(entry.get("branch"), str)
    }


def _without_carried(
    forge, folder, ready, *, result, unsettled: Collection[str] = ()
) -> list[Queued]:
    """``ready`` without the changes that may have landed inside a squash nobody saw
    finish yet (#730): checked against a default branch that may hold them already, they
    would be sent back for a conflict with themselves. One goes on when the change that
    carried it is queued too, or reads open. A queued change this tick could not settle
    (``unsettled``) waits as well, with what its merge carries."""
    queued = {c.id for c in ready}
    held: dict[str, str] = {}
    for tip_id, entry in _entries(folder, "unmerged").items():
        riders = entry.get("riders")
        riders = riders if isinstance(riders, list) else []
        riders = {str(r.get("id")) for r in riders if isinstance(r, dict)}
        if tip_id in queued and tip_id in unsettled:
            held |= {i: tip_id for i in (riders | {tip_id}) & queued}
            continue
        if tip_id in queued or not riders & queued:
            continue
        try:
            state = str(forge.pr(int(tip_id.lstrip("#"))).get("state") or "").upper()
        except Exception:  # noqa: BLE001 -- unknown: wait for the next tick
            state = ""
        if state != "OPEN":
            held |= {rider: tip_id for rider in riders & queued}
    for change_id, tip_id in held.items():
        why = f"it may have landed inside {tip_id}, whose merge could not be read yet"
        if tip_id in unsettled and tip_id in queued:
            why = f"whether {tip_id} was merged could not be settled yet"
        result["held"].append({"id": change_id, "why": why})
    return [c for c in ready if c.id not in held]


def _settle_one(
    repo, forge, folder, change_id, entry, *, checkout, default, tell, result
) -> None:
    """:func:`_settle_unmerged` for one change. Everything is read before anything is
    written, and it is forgotten before its reply: said twice is worse than an error."""

    def read(an_id: str) -> tuple[dict, bool]:
        pr = forge.pr(int(an_id.lstrip("#")))
        return pr, LABEL in {lb.get("name") for lb in pr.get("labels") or []}

    pr, labelled = read(change_id)
    state = str(pr.get("state") or "").upper()
    if state == "OPEN" and not labelled and entry.get("refused"):
        return  # nothing to do until it is handed off again
    if state == "OPEN" and (labelled or entry.get("stacked_on")):
        why = _put_back(
            forge, folder, change_id, entry, pr, checkout=checkout, default=default
        )
        if why and labelled:
            change = Queued.read(forge, pr)
            out = send_back(forge, change, why, tell=tell, repo=repo, folder=folder)
            if "error" in out:  # still queued: not to be landed by this tick
                raise LanderError(out["error"])
            result["sent_back"].append(out)
        elif why:
            result.setdefault("settle_errors", []).append(f"{change_id}: {why}")
        return
    landed, riders = None, []
    if state == "MERGED" and labelled and pr.get("baseRefName") == default:
        landed = Queued.read(forge, pr)
        carried = entry.get("riders") if landed.head == entry.get("head") else None
        for rider in carried or ():
            below, waits = read(rider["id"])
            # pushed to since, or taken out: no longer what the squash carried
            same = below.get("headRefOid") == rider["head"]
            if str(below.get("state") or "").upper() == "OPEN" and waits and same:
                riders.append(Queued.read(forge, below))
    left = _entries(folder, "unmerged")
    left.pop(change_id, None)
    if landed is None:
        _update_state(folder, unmerged=left)
        return
    inside = f" with the changes it is stacked on ({', '.join(r.id for r in riders)})"
    text = f"**Landed**: it reads merged into `{default}`{inside if riders else ''}." + (
        " An earlier run asked for the merge and could not see it finish."
        if landed.head == entry.get("head")
        else ""
    )
    below = (
        f"**Landed** inside {change_id}'s squash commit on `{default}`, which is "
        "stacked on it; closed."
    )
    replies = [(landed, text, False), *((rider, below, True) for rider in riders)]
    # a session was never told, so it may have gone on pushing to its branch
    now = {c.id: _branch_left(checkout, forge, c.branch, c.head) for c, *_ in replies}
    owed = {c.id: _debt(c, said, landed=True, close=cl) for c, said, cl in replies}
    left = _without_landed(left, {change_id, *(r["id"] for r in carried or ())})
    _update_state(folder, unmerged=left, owed={**_entries(folder, "owed"), **owed})
    for change, said, close in replies:
        result["landed"].append(
            _cleanup(
                forge,
                change,
                said,
                default=default,
                tell=tell,
                repo=repo,
                close=close,
                **now[change.id],
                folder=folder,
            )
        )


def _put_back(forge, folder, change_id, entry, pr, *, checkout, default) -> str:
    """Base a change that is still open on the one it is stacked on again, when a merge
    that did not go through had moved it to ``default``: else the next tick would take it
    for a change of its own, and land the other with it (#848). Not when its author
    rebased it off that one since. :class:`LanderError` when its squash is on ``default``
    all the same: the forge has not caught up, and nothing may be done with it.

    Returns why it must leave the queue: the forge will not take that base again. That is
    kept (``refused``) as long as it holds the other's commits, whoever hands it off."""
    _refuse_landed(checkout, entry, pr, default=default)
    under = entry.get("stacked_on")
    if not isinstance(under, dict):
        return ""
    parent = forge.pr(int(under["id"].lstrip("#")))
    left = _entries(folder, "unmerged")
    state = str(parent.get("state") or "").upper()
    if (
        pr.get("baseRefName") == default
        and state != "MERGED"
        and _holds_work_of(
            checkout, pr, (under.get("head"), parent["headRefOid"]), default=default
        )
    ):
        try:
            forge.retarget(int(pr["number"]), under["branch"])
        except Unanswered:
            raise
        except LanderError as exc:
            left[change_id] = {**_off_its_base(entry), "refused": True}
            _update_state(folder, unmerged=left)
            return (
                f"it holds the commits of {under['id']}, which is {state.lower()}, not "
                f"merged, and its base could not be set back from `{default}` to "
                f"`{under['branch']}` ({_quotable(_forge_words(str(exc)))}). Set it back "
                "or take those commits out, and hand it off again; to land them too, "
                "open a new pull request."
            )
    # done once: a person may move it from here on
    left[change_id] = {k: v for k, v in entry.items() if k != "stacked_on"}
    if "branch" not in entry:  # nothing else was kept of it
        del left[change_id]
    _update_state(folder, unmerged=left)
    return ""


def _without_landed(entries: Mapping[str, dict], landed: Collection[str]) -> dict:
    """The ``unmerged`` entries without those that landed, nor a base on one that did:
    one that landed inside another's squash reads closed, as if a person dropped it."""
    kept = {i: dict(e) for i, e in entries.items() if i not in landed}
    for entry in kept.values():
        if (entry.get("stacked_on") or {}).get("id") in landed:
            del entry["stacked_on"]
            entry.pop("refused", None)
    return kept


def _off_its_base(entry: Mapping) -> dict:
    """What is kept of an ``unmerged`` entry whose merge is over, while its change is still
    to be based on the one it is stacked on: nothing that holds another change back."""
    return {k: entry[k] for k in ("head", "base", "stacked_on") if k in entry}


def _holds_work_of(checkout, pr, heads, *, default) -> bool:
    """Whether ``pr`` has commits of one of ``heads`` that ``default`` has not."""
    git(checkout, "fetch", "--quiet", "origin")
    head = git(checkout, "rev-parse", "--verify", f"{pr['headRefOid']}^{{commit}}")
    for other in filter(None, heads):
        try:
            git(checkout, "cat-file", "-e", f"{other}^{{commit}}")
        except LanderError:
            continue  # not here, and all that ``pr`` holds is
        shared = git(checkout, "merge-base", head, other)
        if git(checkout, "rev-list", "-n", "1", shared, "--not", f"origin/{default}"):
            return True
    return False


def _refuse_landed(checkout, entry, pr, *, default) -> None:
    """:class:`LanderError` when the squash of ``pr`` is on ``default`` since ``entry``'s
    ``base``, whatever the forge says of ``pr``."""
    if not entry.get("base"):
        return
    git(checkout, "fetch", "--quiet", "origin")
    since = git(checkout, "log", "--format=%s", f"{entry['base']}..origin/{default}")
    subject = f"{pr.get('title')} (#{pr['number']})"
    if " ".join(subject.split()) in {" ".join(s.split()) for s in since.splitlines()}:
        raise LanderError(f"it reads open, and its squash commit is on {default}")


def _branch_left(checkout: str, forge, branch: str, head) -> dict:
    """What :func:`_cleanup` may do about the branch of a change that landed at ``head`` a
    while ago. Pushed to since, or its name used again, it is somebody's work and stays,
    and so does the base of a change that holds some of that work (``theirs``)."""
    said = git(checkout, "ls-remote", "origin", f"refs/heads/{branch}")
    tip = said.split()[0] if said else ""
    if tip in ("", head):
        return {"delete": bool(tip)}
    git(checkout, "fetch", "--quiet", "origin")

    def theirs(number: int) -> bool:
        shared = git(checkout, "merge-base", forge.pr(number)["headRefOid"], tip)
        return bool(git(checkout, "rev-list", "-n", "1", shared, "--not", str(head)))

    return {"delete": False, "theirs": theirs}


def _land(
    repo,
    plan,
    *,
    checkout,
    forge,
    default,
    base_sha,
    by_id,
    settings,
    tell,
    run,
    result,
    folder,
    now,
    recheck=None,
    worktree=None,
    host="",
):
    """Land ``plan``'s tips, reply for every change that landed (a stack's lower
    changes inside their tip's commit), send back what the forge refused.
    ``(landed ids, halted)``.

    When the default branch moved under the run before anything landed, the batch is
    rebased onto it and checked once by ``recheck`` (:func:`rebased_tree`), up to
    :data:`REBASES` times; when that cannot be done, each change it did not land is told
    it stays queued, and why (#592)."""
    from mergeset.gitops import merge_sequence

    members = [by_id[i] for i in plan["changes"]]
    tips = [by_id[i] for i in plan["merge"]]
    heads = [(t.id, t.head) for t in tips]
    # Each change of a stack is merged through the forge, bottom-up: a change landed
    # inside its tip's squash read as closed, not merged, and a deploy waiter stalled
    # on it (#649). The order's last tree must still be the gated one.
    in_order = [by_id[i] for i in landing_order(plan["merge"], members, by_id)]
    landing_now: set[str] = set()  # the ids the order being landed squashes itself
    noted: dict[str, dict] = {}  # what about_to wrote, or could not write, of each
    merged = merge_sequence(checkout, base_sha, heads)
    gated_tree = tree_of(checkout, merged.commit)

    def still_ok(member: Queued) -> str:
        """What this squash would land is still what was validated, and still queued."""
        if not enrolled(repo, forge=forge):
            return "the lander was switched off"
        if host and (owner := owner_of(forge)) != host:
            return f"{owner or 'another box'} took this lander over"
        carried = [
            member.id,
            *(a for a in _ancestors(member.id, members, by_id) if a not in landing_now),
            # the changes stacked on it that land after it in this order: a stack lands
            # whole or not at all, so its bottom never lands alone because its top was
            # pushed or unqueued during validation (#649's review)
            *(
                i
                for i in landing_now
                if i != member.id and member.id in _ancestors(i, members, by_id)
            ),
        ]
        for m in (by_id[i] for i in carried):
            pr = forge.pr(m.number)
            if pr.get("state") != "OPEN" or pr.get("isDraft"):
                return f"{m.id} is no longer open and ready"
            if pr.get("headRefOid") != m.head:
                return f"{m.id} changed after validation"
            moved_by_forge = (
                # its parent landed just before it in this order, and the forge moved
                # it onto the default branch (a repository that deletes merged branches)
                pr.get("baseRefName") == default
                and any(by_id[i].branch == m.base for i in landing_now if i != m.id)
            )
            if pr.get("baseRefName") != m.base and not moved_by_forge:
                return f"{m.id} was retargeted after validation"
            if LABEL not in {lb.get("name") for lb in pr.get("labels") or []}:
                return f"{m.id} was taken out of the queue"
        return ""

    def about_to(member: Queued, base: str) -> None:
        """Write down what a run that ends before ``member``'s replies leaves for the next
        tick (:func:`_settle_unmerged`): that it may be merged, and what with it (#848)."""
        entries = _entries(folder, "unmerged")
        last = entries.get(member.id, {})
        so_far = last.get("count") if last.get("head") == member.head else 0
        inside = [
            by_id[a]
            for a in _ancestors(member.id, members, by_id)
            if a not in landing_now
        ]
        entry = {
            "head": member.head,
            "count": so_far if isinstance(so_far, int) else 0,
            "branch": member.branch,
            "base": base,
        }
        if inside:  # in its squash, which its base is moved for
            entry["riders"] = [{"id": c.id, "head": c.head} for c in inside]
            if inside[0].branch == member.base:
                entry["stacked_on"] = {
                    "id": inside[0].id,
                    "head": inside[0].head,
                    "branch": member.base,
                }
        noted[member.id] = entry
        with _or_say(result):  # a full disk costs the note, not the landing
            _update_state(folder, unmerged={**entries, member.id: entry})

    def land(base: str, tree: str) -> dict:
        def in_turn(order: Sequence[Queued]) -> dict:
            landing_now.clear()
            landing_now.update(m.id for m in order)
            return land_in_order(
                checkout,
                forge,
                default=default,
                base_sha=base,
                tips=order,
                gated_tree=tree,
                landing=settings.landing,
                still_ok=still_ok,
                about_to=about_to,
            )

        outcome = in_turn(in_order)
        if (
            len(in_order) != len(tips)
            and outcome.get("unreproducible")
            and not outcome["landed"]
        ):
            # a child that rewrites its parent's lines conflicts once the parent's
            # squash is in: its stack lands as one squash of its tip, as before #649
            outcome = in_turn(tips)
        return outcome

    def counted(tree_dir):
        run["evaluations"] += 1  # a gate run, counted only when it runs
        return recheck(tree_dir)

    outcome = land(base_sha, gated_tree)
    requeue_why, quiet = "", False
    for _ in range(REBASES if recheck is not None else 0):
        moved_to = outcome.get("moved_to")
        if not moved_to or outcome["landed"] or outcome["refused"]:
            break
        if outcome.get("held"):
            break  # a merge nobody saw finish may have landed: it is settled first
        details: list[str] = []
        # Nothing has landed in this loop, so a failure here may stop it but never
        # raise: the run is logged and every change keeps its place.
        try:
            # a change taken out, pushed, retargeted, or the switch turned off: no gate
            # run for it (the next tick reads the queue again), and no reply
            landing_now.clear()  # nothing is being landed: check whole stacks
            changed = next((why for t in tips if (why := still_ok(t))), "")
            if changed:
                requeue_why, quiet = changed, True
                outcome["halted"] = f"{changed}: stopped landing"
                break
            tree, requeue_why = rebased_tree(
                checkout,
                old=base_sha,
                new=moved_to,
                heads=heads,
                validate=counted,
                worktree=worktree,
                note=details.append,
            )
        except Exception as exc:  # noqa: BLE001 -- see above
            details.append(_exception_text(exc))
            tree = ""
            requeue_why = f"it could not be checked again ({_exception_kind(exc)})"
        if details:
            # what the comment leaves out, kept in runs.jsonl and the tick's result
            run["requeue_detail"] = result["requeue_detail"] = "; ".join(details)
        if not tree:
            break
        run["rebased"] = [*run.get("rebased", []), moved_to]
        base_sha, gated_tree = moved_to, tree
        outcome = land(base_sha, gated_tree)
    tip_ids = [i for i, _ in outcome["landed"]]
    # A stack's lower changes ride in the first landed tip above them (a parent that
    # is itself a tip, because its child lags it, lands on its own).
    planned_tips = {t.id for t in tips}
    riders: dict[str, list[str]] = {}
    seen: set[str] = set(tip_ids)
    for t in tip_ids:
        riders[t] = [
            a
            for a in _ancestors(t, members, by_id)
            if a not in planned_tips and a not in seen
        ]
        seen.update(riders[t])
    landed_ids = tip_ids + [r for t in tip_ids for r in riders[t]]
    replies: list[tuple[Queued, str, bool]] = []  # the change, what it is told, closed?
    for tip_id, sha in outcome["landed"]:
        others = [i for i in landed_ids if i != tip_id and i not in riders[tip_id]]
        text = f"**Landed** as {sha[:8] or 'a squash commit'} on `{default}`"
        if riders[tip_id]:
            text += f" with the changes it is stacked on ({', '.join(riders[tip_id])})"
        below = [a for a in _ancestors(tip_id, members, by_id) if a in tip_ids]
        others = [i for i in others if i not in below]
        if below:
            text += f", stacked on {', '.join(below)}, which landed just before it"
        if others:
            text += f", validated once together with {', '.join(others)}"
        text += f" (base {base_sha[:8]}, {run['evaluations']} validation runs)."
        replies.append((by_id[tip_id], text, False))
        for rider in riders[tip_id]:
            commit = f"squash commit {sha[:8]}" if sha else "squash commit"
            text = (
                f"**Landed** inside {tip_id}'s {commit} on `{default}`, "
                "which is stacked on it; closed."
            )
            replies.append((by_id[rider], text, True))
    if replies:
        # all of them before the first step of one: what this run does not get to, the
        # next tick does
        owed = {c.id: _debt(c, t, landed=True, close=cl) for c, t, cl in replies}
        left = _without_landed(_entries(folder, "unmerged"), landed_ids)
        _owe(folder, owed, unmerged=left)
    for change, text, close in replies:
        result["landed"].append(
            _cleanup(
                forge,
                change,
                text,
                default=default,
                tell=tell,
                repo=repo,
                close=close,
                folder=folder,
            )
        )
    odd = outcome.get("unreproducible")
    if odd:
        # Squash landing differs from the merges mergeset validated (a stack whose
        # parent moved on, typically). Without sending it back, every tick would pick
        # the same batch and stop at the same place.
        why = (
            "landed as one squash commit after the changes before it, it does not give "
            "the tree that was validated (with a stack: rebase it onto its parent's "
            "current head). Bring it up to date and hand it off again."
        )
        result["sent_back"].append(
            send_back(forge, by_id[odd], why, tell=tell, repo=repo, folder=folder)
        )
    refused = {
        i: f"the forge refused to merge it: {_quotable(_forge_words(message))}"
        for i, message in outcome["refused"].items()
    }

    def its_base(change: Queued) -> str:
        """The branch a change is still stacked on though its merge moved it off, or
        ``""``: one whose parent landed is where it belongs."""
        landed = {by_id[i].branch for i in landed_ids}
        return "" if change.base == default or change.base in landed else change.base

    moved_off = set()  # refused, and not based on the change it is stacked on again
    for change_id in refused:  # the forge said no: nothing is merging it any more
        if base := its_base(by_id[change_id]):
            try:
                forge.retarget(by_id[change_id].number, base)
            except Exception:  # noqa: BLE001 -- it is sent back all the same
                refused[change_id] += f" Its base was `{base}`: set it back first."
                moved_off.add(change_id)
    # a merge the forge keeps not answering must not hold the queue behind it for good
    known = _entries(folder, "unmerged")
    # a full disk may have refused some of those noted
    tries = _without_landed({**known, **noted}, landed_ids)
    counted_now = not (outcome.get("moved_to") or outcome.get("unread"))
    for change_id, message in (outcome.get("held") or {}).items():
        head, last = by_id[change_id].head, tries.get(change_id, {})
        so_far = last.get("count") if last.get("head") == head else 0
        count = (so_far if isinstance(so_far, int) else 0) + counted_now
        if count >= MERGE_TICKS and _reads_merged(forge, change_id) is False:
            words, status = _forge_said(message)
            said = f"; it said: {_quotable(words)}" if status else ""
            refused[change_id] = (
                f"the forge did not merge it in {count} ticks of the lander{said}. "
                "Look at the pull request, then hand it off again."
            )
            if base := its_base(by_id[change_id]):
                # not moved here: a merge that is still under way would land there
                refused[change_id] += f" Its base was `{base}`: set it back first."
                moved_off.add(change_id)
            continue
        tries[change_id] = {
            **(last if last.get("head") == head else {}),
            "head": head,
            "count": count,
            "branch": by_id[change_id].branch,
        }
        carried = [
            {"id": a, "head": by_id[a].head}
            for a in _ancestors(change_id, members, by_id)
            if a not in planned_tips and a not in landed_ids
        ]
        if carried:  # in its squash, if that went through unseen (#730)
            tries[change_id]["riders"] = carried
        result["held"].append(
            {
                "id": change_id,
                "why": f"the forge did not merge it, for no reason of its own ({message}); "
                "it stays queued for the next tick",
            }
        )
    kept = {
        i: t
        for i, t in tries.items()
        # one that is not in this batch is _settle_unmerged's to forget (#730)
        if i not in refused and i not in landed_ids
    }
    # the next tick sees to their base, before any of them lands
    kept |= {i: _off_its_base(noted[i]) for i in moved_off if "stacked_on" in noted[i]}
    if kept != known:
        try:
            _update_state(folder, unmerged=kept)
        except OSError as exc:  # a landing may have happened above
            result["unmerged_error"] = str(exc)
    for change_id, why in refused.items():
        result["sent_back"].append(
            send_back(forge, by_id[change_id], why, tell=tell, repo=repo, folder=folder)
        )
    # after every Landed reply: a failure here must never cost one (#592 round 3)
    try:
        if outcome.get("moved_to") and not quiet:
            if requeue_why:
                why = requeue_why
            elif outcome["landed"]:
                why = "a batch is rebased only while none of it has landed"
            elif run.get("rebased"):
                why = "it moved again after the batch was rebased onto it"
            else:
                why = "this run could not check it again"
            told = dict(_read_state(folder).get("requeued") or {})
            # a head is told once per kind of news: a conflict after "nothing to do"
            # is said again
            said = "{head}!" if why == CONFLICTS_NOW else "{head}"
            for member in members:
                if member.id in landed_ids or member.id in refused:
                    continue
                if told.get(member.id) == said.format(head=member.head):
                    continue  # said once for this head: a busy branch must not pile them up
                if member.id in (outcome.get("held") or {}) and _reads_merged(
                    forge, member.id
                ):
                    continue  # its merge went through after all, under another push
                then = (
                    "The next tick will likely send it back: merge the default branch in "
                    "and hand it off again."
                    if why == CONFLICTS_NOW
                    else "It is validated again on the next tick; nothing to do."
                )
                text = (
                    f"**Still queued**: `{default}` moved under this run to "
                    f"{outcome['moved_to'][:8]} before this change landed, and {why}. "
                    + then
                )
                # a comment only: nothing for its session to do yet, so nothing wakes it
                reply = _reply(forge, member, text, tell=_no_tell, repo=repo)
                result.setdefault("requeued", []).append(reply)
                if "comment_error" not in reply:
                    told[member.id] = said.format(head=member.head)  # else tried again
            _update_state(folder, requeued={i: h for i, h in told.items() if i in by_id})
    except Exception as exc:  # noqa: BLE001 -- a landing may have happened above
        result["requeue_error"] = str(exc)
    if tip_ids and not outcome["halted"]:
        gated = {"tree": gated_tree, "validator": settings.validate, "at": _iso(now)}
        with _or_say(result):  # a full disk costs a check of the base, and no reply
            _update_state(folder, gated=gated)
    return landed_ids, outcome["halted"]


# --------------------------------------------------------------------------- the switch


def switch(repo: str, on: bool, *, forge=None, tell: Callable | None = None) -> dict:
    """Turn ``repo``'s lander on or off: one variable on the repository.

    Turning it off sends every queued change back ("land it yourself"), so nothing
    waits for a lander that will not come.
    """
    forge = forge or GhForge(repo)
    forge.set_variable(SWITCH_VARIABLE, ON if on else OFF)
    out = {"repo": repo, "on": on, "sent_back": []}
    if not on:
        for pr in forge.queued(LABEL):
            change = Queued(pr, parse_handoff(forge.comments(int(pr["number"]))))
            out["sent_back"].append(
                send_back(
                    forge,
                    change,
                    "the lander was turned off for this repository: land it yourself "
                    "(the landing-a-branch skill).",
                    tell=tell or _tell_session,
                    repo=repo,
                )
            )
    return out
