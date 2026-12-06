"""Cross-repository change sets: validate the set together before any of it lands (#314).

A change that needs a change in another repository says so (``Depends-On:``, mergeset's
:mod:`mergeset.depends`), and the merge hook (:mod:`crowsnest.dependsguard`) refuses to
land it before what it needs. That fixes the *order*. It does not prove the *set*: the
library change can land and release, and the consumer still fail against it. This module
proves it first.

The set
    :func:`collect` walks from one change to every change it needs (its ``Depends-On``
    lines, transitively) and every open change that needs it (``dependents=``: by
    default a GitHub search for the change in open pull request bodies, kept only when
    the hit itself declares the change), and orders them with
    :func:`mergeset.depends.landing_order`, which refuses a cycle.
Trust
    It runs the code it reaches, so it reaches only so far. A change must live under a
    **trusted owner** (the asking change's owner, the owners of the config file's
    ``[lander."owner/name"]`` repositories, and ``[changeset] owners``), and an open one
    must be by the repository's owner, a member or a collaborator. A search hit outside
    is ignored; a declared dependency outside, an outside author, a change closed without
    landing, an unreadable change or line, a cycle, two open changes of one repository
    that do not stack: each is an **error of the set**, and a set with errors is never
    run, nor answered from the store.
The run
    :func:`validate` installs one tree per repository into one fresh ``uv`` environment,
    editable, so each consumer imports the others' heads, not their releases: an open
    change's head (``refs/pull/N/head``; of a stack in one repository, its tip), else a
    merged change's merge commit (several merged: the default branch). Each consumer also
    gets its test extras and groups (:data:`TEST_EXTRAS`) and ``pytest``. Then the gate of
    every change that needs another runs in its own tree, in that environment, with a
    ``HOME`` of its own: ``[changeset.gates] "owner/name"`` when the config file names
    one, else ``python -m pytest -q``. A step past its time ends with its whole process
    group. A clone or a fetch that fails is ``environment``, on the set: nobody's change.
    An install the resolver refuses (the trees do not fit together) is ``fail``: that is
    what a set is checked for.
The verdict
    Kept per *plan* (:func:`plan`: what is installed at which commit, and each consumer's
    gate) under ``data_dir()/changesets/``, so the same plan is not run twice
    (``again=True`` runs anyway). ``environment`` is never kept.

Nothing here merges, and nothing calls it on its own: ``crowsnest changeset show`` and
``crowsnest changeset validate`` do, and a lander may. Python repositories only in this
slice. Seams: ``read=`` (mergeset's ``StateOf`` shape: a ``ChangeRef`` in, a mapping
out), ``dependents=``, ``owners=``, ``run=``, ``gate_of=``, ``clone_url=``, ``store=``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

#: Verdicts: per consumer ``pass``/``fail``; for the set also ``environment`` (the
#: workspace could not be made, nobody's change) and ``nothing`` (no change needs another).
PASS, FAIL, ENVIRONMENT, NOTHING = "pass", "fail", "environment", "nothing"

#: The authors whose open change may be run.
TRUSTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

#: The extras and dependency groups a consumer's tests are installed with, when it has them.
TEST_EXTRAS = ("test", "tests", "testing", "dev")

#: Seconds one clone, fetch or install may take, and one gate.
STEP_TIMEOUT_S = 600
GATE_TIMEOUT_S = 1800

#: How many changes a set may hold before :func:`collect` stops walking.
MAX_CHANGES = 20

#: The gate when the config file names none.
DFLT_GATE = "python -m pytest -q"

#: How much of a failing step's output is kept.
TAIL_CHARS = 4000

#: What a resolver says when the trees do not fit together (uv, pip).
_UNRESOLVABLE = re.compile(
    r"No solution found|ResolutionImpossible|conflicting dependencies|"
    r"are incompatible|unsatisfiable",
    re.IGNORECASE,
)

#: An ``owner/name`` GitHub accepts, lowercased; a name never starts with a dot.
_REPO = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?/[a-z0-9_-][a-z0-9_.-]*$")


@dataclass(frozen=True)
class Change:
    """One change of a set: where it is, and what it needs."""

    repo: str
    number: int
    state: str = ""
    head: str = ""
    title: str = ""
    needs: tuple[str, ...] = ()
    author: str = ""
    merge_commit: str = ""

    @property
    def ref(self) -> str:
        """``owner/name#N``, the key the change is known by in a set."""
        return f"{self.repo}#{self.number}"

    @property
    def is_open(self) -> bool:
        """Whether the change is still open (its head is what would land)."""
        return self.state.upper() == "OPEN"

    @property
    def is_merged(self) -> bool:
        """Whether the change has landed (its merge commit is what is installed)."""
        return self.state.upper() == "MERGED"


@dataclass
class ChangeSet:
    """The changes reachable from one change through ``Depends-On`` lines both ways.

    ``changes`` maps ``owner/name#N`` to its :class:`Change`; ``order`` is the landing
    order; ``errors`` are what make the set untrustworthy (a set with any is never run
    nor answered from the store); ``carried`` and ``skipped`` are described below.
    :meth:`to_jdict` is the JSON form ``crowsnest changeset show`` prints.
    """

    changes: dict[str, Change] = field(default_factory=dict)
    order: tuple[str, ...] = ()
    errors: list[str] = field(default_factory=list)
    #: An open change carried by the tip of its repository's stack: ``{lower: tip}``.
    carried: dict[str, str] = field(default_factory=dict)
    #: Changes a search found mentioning one of the set and that were ignored (an outside
    #: author, or a repository outside the trusted owners), so a set cannot read as
    #: complete while one that needs it was left out (#407). At most
    #: :data:`MAX_SKIPPED` are named; the rest are counted in the last entry.
    skipped: list[str] = field(default_factory=list)
    _skipped_n: int = 0

    def skip(self, text: str) -> None:
        """Record an ignored change; past :data:`MAX_SKIPPED` they are only counted."""
        self._skipped_n += 1
        if self._skipped_n <= MAX_SKIPPED:
            self.skipped.append(text)
        else:
            more = f"... and {self._skipped_n - MAX_SKIPPED} more"
            if self._skipped_n == MAX_SKIPPED + 1:
                self.skipped.append(more)
            else:
                self.skipped[-1] = more

    def to_jdict(self) -> dict:
        """The set as plain JSON-able data: order, changes, errors and what was skipped."""
        return {
            "order": list(self.order),
            "changes": {
                k: {
                    "state": c.state,
                    "head": c.head,
                    "title": c.title,
                    "needs": list(c.needs),
                    "author": c.author,
                    **({"carried_by": self.carried[k]} if k in self.carried else {}),
                }
                for k, c in self.changes.items()
            },
            "errors": list(self.errors),
            "skipped": list(self.skipped),
        }


# --------------------------------------------------------------------------------------
# The set


_PR_FIELDS = (
    "{state, merged, head: .head.sha, merge_commit_sha, title, body, author_association}"
)


def gh_read(ref) -> dict:
    """The default ``read``: a pull request's state (``OPEN``, ``MERGED``, ``CLOSED``),
    head, merge commit, title, body and author association, in one REST call."""
    done = subprocess.run(
        ["gh", "api", f"repos/{ref.repo}/pulls/{ref.number}", "--jq",
         _PR_FIELDS],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    if done.returncode:
        raise OSError((done.stderr or "gh api failed").strip()[:200])
    got = json.loads(done.stdout)
    merged = bool(got.get("merged"))
    return {
        "state": "MERGED" if merged else str(got.get("state") or "").upper(),
        "head": got.get("head") or "",
        "merge_commit": (got.get("merge_commit_sha") or "") if merged else "",
        "title": got.get("title") or "",
        "body": got.get("body") or "",
        "author_association": got.get("author_association") or "",
    }


#: How many ignored hits a set names one by one (#407).
MAX_SKIPPED = 20

#: How many search hits one query asks for; a full page is an error of the set (#423).
SEARCH_LIMIT = 50


def gh_dependents(ref) -> list[str]:
    """The default ``dependents``: open pull requests whose body names ``ref`` (as
    ``owner/name#N`` or its URL). Only candidates: :func:`collect` keeps one only when
    it declares ``ref`` itself. A pull request in the same repository may say ``#N``,
    which a search cannot tell from any other, so it is not looked for."""
    found = []
    limit = SEARCH_LIMIT
    for words in (f'"{ref}"', f'"github.com/{ref.repo}/pull/{ref.number}"'):
        done = subprocess.run(
            ["gh", "search", "prs", words, "--match", "body", "--state", "open",
             "--json", "repository,number", "--limit", str(limit)],
            capture_output=True, text=True, check=False, timeout=60,
        )  # fmt: skip
        if done.returncode:
            raise OSError((done.stderr or "gh search failed").strip()[:200])
        hits = json.loads(done.stdout or "[]")
        if len(hits) >= limit:
            # a full page may have pushed the real consumer out (an outsider can open
            # that many): the set cannot be trusted, so it is an error, not a short list
            raise OSError(
                f"{limit} or more open pull requests mention {ref}: "
                "the consumers cannot all be found"
            )
        for hit in hits:
            name = (hit.get("repository") or {}).get("nameWithOwner") or ""
            if name and hit.get("number"):
                found.append(f"{name.lower()}#{hit['number']}")
    return list(dict.fromkeys(found))


def parse(text: str):
    """One change reference (a pull request URL or ``owner/name#N``) as a mergeset
    ``ChangeRef``; ``ValueError`` for anything else, or a repository name GitHub would
    not accept (mergeset is an optional dependency, so the examples are in
    ``tests/test_changeset.py``).
    """
    try:
        from mergeset.depends import parse_ref
    except ImportError as exc:
        raise ValueError(
            "change sets need mergeset: install crowsnest's `integrate` extra"
        ) from exc
    ref = parse_ref(text)
    if not _REPO.match(ref.repo):
        raise ValueError(f"{ref.repo!r} is not a repository name")
    return ref


def trusted_owners(repo: str, *, path: str | Path | None = None) -> frozenset[str]:
    """The owners whose repositories a set may reach from a change in ``repo``: its own
    owner, the owners of ``[lander."owner/name"]`` repositories, ``[changeset] owners``.
    """
    from crowsnest.config import _loaded

    loaded = _loaded(path)
    names = [repo, *(loaded.get("lander") or {})]
    owners = {n.split("/", 1)[0].lower() for n in names if "/" in n}
    extra = (loaded.get("changeset") or {}).get("owners") or ()
    return frozenset(owners | {str(o).lower() for o in extra})


def collect(
    ref: str,
    *,
    read: Callable[[object], Mapping] = gh_read,
    dependents: Callable[[object], Sequence[str]] | None = gh_dependents,
    owners: Iterable[str] | None = None,
    max_changes: int = MAX_CHANGES,
) -> ChangeSet:
    """Every change reachable from ``ref`` through ``Depends-On`` lines, both ways, with
    its landing order; ``dependents=None`` walks one way only. ``owners`` defaults to
    :func:`trusted_owners`. See the module docstring for what is an error of the set.
    """
    from mergeset.base import MergesetError
    from mergeset.depends import ChangeRef, declared, landing_order

    root = parse(ref)
    owners = (
        trusted_owners(root.repo)
        if owners is None
        else frozenset(o.lower() for o in owners)
    )
    out = ChangeSet()
    todo: list[tuple[str, str]] = [
        (str(root), "")
    ]  # (change, the change it was found for)
    seen: set[str] = set()
    while todo:
        cur, wanted_by = todo.pop(0)
        if cur in seen:
            continue
        try:
            cref = parse(cur)
        except ValueError as exc:
            if not wanted_by:
                out.errors.append(f"{cur}: {exc}")
            continue
        cur = str(cref)
        if cref.repo.split("/", 1)[0] not in owners:
            if not wanted_by:  # a declared dependency, not a search hit
                out.errors.append(
                    f"{cur} is outside the trusted owners ({', '.join(sorted(owners))}): "
                    "add its owner to [changeset] owners to validate with it"
                )
            else:
                out.skip(
                    f"{cur}: repository outside the trusted owners (mentions {wanted_by})"
                )
            continue
        seen.add(cur)
        if len(seen) > max_changes:
            out.errors.append(
                f"more than {max_changes} changes: stopped walking at {cur}"
            )
            break
        try:
            got = read(cref)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            # A search hit that cannot be read may be the consumer that needs the change:
            # dropping it would validate the set without it.
            found_for = f" (found mentioning {wanted_by})" if wanted_by else ""
            out.errors.append(f"{cur}{found_for} cannot be read: {exc}")
            continue
        if (
            wanted_by
            and str(got.get("state") or "").upper() == "OPEN"
            and str(got.get("author_association") or "").upper() not in TRUSTED_AUTHORS
        ):
            # an outsider's open change found by a search for ours: ignored before its
            # body is read (a line it cannot parse is no error of the set) and left out
            # of `seen`, so a trusted change that declares it still reaches `_trouble`
            seen.discard(cur)
            out.skip(f"{cur}: open change by an outside author (mentions {wanted_by})")
            continue
        try:
            needs = tuple(str(r) for r in declared(got.get("body") or "", repo=cref.repo))
        except ValueError as exc:
            # A search hit mentions the change: its unreadable line may be the one that
            # declares it, so it is not dropped (#407).
            if wanted_by:
                out.errors.append(f"{cur} (found mentioning {wanted_by}): {exc}")
                continue
            out.errors.append(f"{cur}: {exc}")
            needs = ()
        if wanted_by and wanted_by not in needs:
            continue  # it mentions the change without depending on it
        change = Change(
            cref.repo, cref.number, str(got.get("state") or "").upper(),
            str(got.get("head") or ""), str(got.get("title") or ""), needs,
            str(got.get("author_association") or "").upper(),
            str(got.get("merge_commit") or ""),
        )  # fmt: skip
        out.changes[cur] = change
        out.errors.extend(_trouble(change))
        todo.extend((n, "") for n in needs)
        if dependents is not None and change.is_open:
            try:
                todo.extend((d.lower(), cur) for d in dependents(cref))
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                out.errors.append(f"who needs {cur} cannot be searched: {exc}")
    graph = {
        ChangeRef(*_split(k)): [ChangeRef(*_split(n)) for n in c.needs]
        for k, c in out.changes.items()
    }
    try:
        out.order = tuple(str(r) for r in landing_order(graph))
    except MergesetError as exc:
        out.errors.append(str(exc))
    else:
        _stack(out)
    return out


def _trouble(change: Change) -> list[str]:
    """Why ``change`` cannot be part of a run, if it cannot."""
    if change.is_open:
        out = []
        if change.author not in TRUSTED_AUTHORS:
            who = change.author or "unknown"
            out.append(
                f"{change.ref} is by an outside author ({who}): its code is not run"
            )
        if not change.head:
            out.append(f"{change.ref} has no head commit to check out")
        return out
    if change.is_merged:
        if change.merge_commit:
            return []
        return [f"{change.ref} is merged but its merge commit is unknown"]
    return [f"{change.ref} was closed without landing ({change.state or 'unknown'})"]


def _split(ref: str) -> tuple[str, int]:
    repo, _, number = ref.partition("#")
    return repo.lower(), int(number)


def _stack(found: ChangeSet) -> None:
    """Fill ``carried``: of the open changes of one repository, the tip carries the rest
    when it needs each of them, directly or not; else it is an error of the set."""
    closure: dict[str, set[str]] = {}

    def reach(ref: str) -> set[str]:
        if ref not in closure:
            closure[ref] = set()
            for n in found.changes[ref].needs if ref in found.changes else ():
                closure[ref] |= {n, *reach(n)}
        return closure[ref]

    by_repo: dict[str, list[str]] = {}
    for k, c in found.changes.items():
        if c.is_open:
            by_repo.setdefault(c.repo, []).append(k)
    for repo, refs in by_repo.items():
        if len(refs) < 2:
            continue
        tips = [r for r in refs if set(refs) - {r} <= reach(r)]
        if not tips:
            found.errors.append(
                f"open changes {', '.join(sorted(refs))} of {repo} do not stack (none "
                "needs all the others): validate them in separate sets"
            )
            continue
        found.carried.update({r: tips[0] for r in refs if r != tips[0]})


# --------------------------------------------------------------------------------------
# The plan and the run


def dflt_gate_of(repo: str, *, path: str | Path | None = None) -> str:
    """``[changeset.gates] "<repo>"`` from the config file, else :data:`DFLT_GATE`.

    Not the lander's ``validate``: that is written for its own checkout, and may build
    its own environment against the releases (``uv run``), which would test nothing here.
    """
    from crowsnest.config import _loaded

    gates = (_loaded(path).get("changeset") or {}).get("gates") or {}
    return str(gates.get(repo) or DFLT_GATE)


def plan(
    found: ChangeSet,
    *,
    gate_of: Callable[[str], str] = dflt_gate_of,
    heads: Mapping[str, str] | None = None,
) -> dict:
    """What a run installs and gates, without running anything.

    ``installs``: one ``{repo, ref, commit, fetch}`` per repository (``commit`` ``''`` is
    its default branch, with the merge commits it must hold under ``merged``; ``fetch``
    the pull request to fetch first, or ``0``). ``consumers``: ``{ref, repo, gate,
    needs}`` for each installed open change that needs another (itself or a change it
    carries). ``carries``: ``{tip, ref, head, fetch}`` for each lower change a tip must
    contain. ``heads``: the commit each default-branch install is pinned to (``heads_of``);
    ``key``: the plan's store key, which holds the carried heads and those commits, so
    code that was not tested never answers for the set (#407).
    """
    by_repo: dict[str, list[Change]] = {}
    for c in found.changes.values():
        if c.ref in found.carried:
            continue
        if c.is_open:
            by_repo.setdefault(c.repo, []).insert(0, c)
        elif c.is_merged:
            by_repo.setdefault(c.repo, []).append(c)
    installs, consumers = [], []
    for repo, cs in sorted(by_repo.items()):
        top = cs[0]
        if top.is_open:
            installs.append(
                {"repo": repo, "ref": top.ref, "commit": top.head, "fetch": top.number}
            )
            needs = set(top.needs)
            for low, tip in found.carried.items():
                if tip == top.ref:
                    needs |= set(found.changes[low].needs)
            needs -= {top.ref, *found.carried}
            if needs:
                gate = gate_of(repo)
                consumers.append(
                    {"ref": top.ref, "repo": repo, "gate": gate, "needs": sorted(needs)}
                )
        elif len(cs) == 1:
            installs.append(
                {"repo": repo, "ref": top.ref, "commit": top.merge_commit, "fetch": 0}
            )
        else:
            merged = sorted(c.merge_commit for c in cs)
            installs.append(
                {
                    "repo": repo,
                    "ref": "",
                    "commit": (heads or {}).get(repo, ""),
                    "fetch": 0,
                    "merged": merged,
                }
            )
    carries = [
        {
            "tip": tip,
            "ref": low,
            "head": found.changes[low].head,
            "fetch": found.changes[low].number,
        }
        for low, tip in sorted(found.carried.items())
    ]
    text = json.dumps(
        {"installs": installs, "consumers": consumers, "carries": carries},
        sort_keys=True,
    )
    key = hashlib.sha256(text.encode()).hexdigest()[:32] + ".json"
    return {"installs": installs, "consumers": consumers, "carries": carries, "key": key}


def _dflt_head_of(repo: str, clone_url: Callable[[str], str]) -> str:
    """The commit a repository's default branch is at now (``git ls-remote``), ``''`` if
    it cannot be read."""
    try:
        done = subprocess.run(
            ["git", "ls-remote", clone_url(repo), "HEAD"],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return ""
    sha = done.stdout.split()[0] if done.returncode == 0 and done.stdout.split() else ""
    return sha if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) else ""


def heads_of(
    found: ChangeSet,
    *,
    head_of: Callable[[str, Callable[[str], str]], str] = _dflt_head_of,
    clone_url: Callable[[str], str] = lambda repo: f"https://github.com/{repo}.git",
) -> dict[str, str]:
    """The default-branch commit of each repository the set installs from its default
    branch (two or more merged changes and no open one); a repository it cannot read is
    left out."""
    repos = {}
    for c in found.changes.values():
        if c.ref not in found.carried:
            repos.setdefault(c.repo, []).append(c)
    out = {}
    for repo, cs in repos.items():
        pinned = not any(c.is_open for c in cs) and sum(c.is_merged for c in cs) > 1
        if pinned and (sha := head_of(repo, clone_url)):
            out[repo] = sha
    return out


def _dflt_run(argv: Sequence[str] | str, *, cwd: Path, env: Mapping, timeout: float):
    """Run a step in a process group of its own; ``(returncode, output tail)``. A string
    is run by the shell. Past ``timeout`` the whole group is ended (code 124)."""
    from crowsnest.cadence import end_group

    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=dict(env), shell=isinstance(argv, str),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            start_new_session=hasattr(os, "killpg"),
        )  # fmt: skip
    except OSError as exc:
        return 127, str(exc)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        end_group(proc)
        return 124, f"timed out after {timeout:g}s"
    return proc.returncode, (out or "")[-TAIL_CHARS:]


#: What every step keeps of this process's environment: never a provider key.
_KEPT_VARS = ("HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "SHELL", "PATH", "SYSTEMROOT",
              "UV_CACHE_DIR", "XDG_CACHE_HOME")  # fmt: skip


def _venv_env(venv: Path | None = None, home: Path | None = None) -> dict:
    env = {k: os.environ[k] for k in _KEPT_VARS if k in os.environ}
    if venv is not None:
        bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
        env["PATH"] = os.pathsep.join([str(bin_dir), env.get("PATH", "")])
        env.update(
            VIRTUAL_ENV=str(venv), UV_PROJECT_ENVIRONMENT=str(venv), UV_NO_SYNC="1"
        )
    if home is not None:  # a gate runs the change's tests: none of the person's files
        env.update(HOME=str(home), USERPROFILE=str(home))
        if (
            "UV_CACHE_DIR" not in env
        ):  # the package cache is not a credential: keep it warm
            cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
            env["UV_CACHE_DIR"] = str(Path(cache) / "uv")
        env.pop("XDG_CACHE_HOME", None)
    return env


def requirements_of(tree: Path) -> list[str]:
    """``tree``'s editable install argument with its test extras, then the requirements
    of its test dependency groups, then ``pytest``.

    >>> requirements_of(Path('/no/such/tree'))[-1]
    'pytest'
    """
    from crowsnest.config import tomllib

    try:
        meta = tomllib.loads((tree / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    extras = (meta.get("project") or {}).get("optional-dependencies") or {}
    groups = meta.get("dependency-groups") or {}
    have = [e for e in TEST_EXTRAS if e in extras]
    reqs = [r for g in TEST_EXTRAS for r in groups.get(g) or () if isinstance(r, str)]
    return ["-e", f"{tree}[{','.join(have)}]" if have else str(tree), *reqs, "pytest"]


def validate(
    found: ChangeSet,
    *,
    workspace: str | Path | None = None,
    run: Callable = _dflt_run,
    gate_of: Callable[[str], str] = dflt_gate_of,
    clone_url: Callable[[str], str] = lambda repo: f"https://github.com/{repo}.git",
    heads: Mapping[str, str] | None = None,
) -> dict:
    """Install the set's trees into one environment and run each consumer's gate in it
    (see the module docstring). Returns ``{"verdict", "key", "installs", "consumers":
    {ref: {"verdict", "gate", "needs", "tail"}}, "install": tail | None,
    "environment": {"step", "tail"} | None}``.
    """
    result: dict = {"consumers": {}, "install": None, "environment": None}
    if found.errors:
        return {**result, "verdict": ENVIRONMENT,
                "environment": {"step": "collect", "tail": "; ".join(found.errors)}}  # fmt: skip
    planned = plan(found, gate_of=gate_of, heads=heads)
    result.update(key=planned["key"], installs=planned["installs"])
    if not planned["consumers"]:
        return {**result, "verdict": NOTHING}
    own = workspace is None
    root = (
        Path(tempfile.mkdtemp(prefix="crowsnest-changeset-")) if own else Path(workspace)
    )
    try:
        return _run_plan(planned, root, result, run, clone_url)
    finally:
        if own:
            shutil.rmtree(root, ignore_errors=True)


def _run_plan(planned, root, result, run, clone_url) -> dict:
    def broken(step: str, tail: str) -> dict:
        return {
            **result,
            "verdict": ENVIRONMENT,
            "environment": {"step": step, "tail": tail},
        }

    env, trees = _venv_env(), {}
    for item in planned["installs"]:
        repo = item["repo"]
        where = root / repo.replace("/", "__")
        clone = [
            "git",
            "clone",
            "--quiet",
            "--filter=blob:none",
            clone_url(repo),
            str(where),
        ]
        code, tail = run(clone, cwd=root, env=env, timeout=STEP_TIMEOUT_S)
        if code:
            return broken(f"clone {repo}", tail)
        steps = []
        if item["fetch"]:
            steps.append(
                ["git", "fetch", "--quiet", "origin", f"pull/{item['fetch']}/head"]
            )
        if item["commit"]:
            steps.append(["git", "checkout", "--quiet", "--detach", item["commit"]])
        for step in steps:
            code, tail = run(step, cwd=where, env=env, timeout=STEP_TIMEOUT_S)
            if code:
                return broken(f"check out {item['ref'] or repo}", tail)
        trees[repo] = where
    for carry in planned.get("carries", ()):
        # a tip that needs a lower change must contain it: a Depends-On within one
        # repository does not mean the branches stack
        tip_tree = trees.get(
            next((i["repo"] for i in planned["installs"] if i["ref"] == carry["tip"]), "")
        )
        if tip_tree is None:
            continue
        for step in (
            ["git", "fetch", "--quiet", "origin", f"pull/{carry['fetch']}/head"],
            ["git", "merge-base", "--is-ancestor", carry["head"], "HEAD"],
        ):
            code, tail = run(step, cwd=tip_tree, env=env, timeout=STEP_TIMEOUT_S)
            if code:
                return broken(
                    f"{carry['tip']} does not contain {carry['ref']}",
                    tail or "its branch does not stack on the lower change's head",
                )
    # build code of the changes runs from here on: with a home of its own, as the gates do
    home = root / ".home"
    home.mkdir(parents=True, exist_ok=True)
    venv = root / ".venv"
    code, tail = run(["uv", "venv", "--quiet", str(venv)], cwd=root,
                     env=_venv_env(home=home), timeout=STEP_TIMEOUT_S)  # fmt: skip
    if code:
        return broken("make the environment", tail)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    consumers = {c["repo"] for c in planned["consumers"]}
    install = ["uv", "pip", "install", "--quiet", "--python", str(python)]
    for repo, tree in trees.items():
        install += requirements_of(tree) if repo in consumers else ["-e", str(tree)]
    code, tail = run(install, cwd=root, env=_venv_env(venv, home), timeout=STEP_TIMEOUT_S)
    if code:
        if _UNRESOLVABLE.search(tail or ""):
            return {**result, "verdict": FAIL, "install": tail}
        return broken("install the trees together", tail)
    verdict = PASS
    for c in planned["consumers"]:
        code, tail = run(c["gate"], cwd=trees[c["repo"]], env=_venv_env(venv, home),
                         timeout=GATE_TIMEOUT_S)  # fmt: skip
        ok = code == 0
        result["consumers"][c["ref"]] = {
            "verdict": PASS if ok else FAIL,
            "gate": c["gate"],
            "needs": c["needs"],
            "tail": "" if ok else tail,
        }
        verdict = verdict if ok else FAIL
    return {**result, "verdict": verdict}


# --------------------------------------------------------------------------------------
# The verdict store


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per plan under ``root`` (default ``<data dir>/changesets``)."""
    from dol import JsonFiles

    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "changesets"
    Path(root).mkdir(parents=True, exist_ok=True)
    return JsonFiles(str(root))


def validated(
    found: ChangeSet,
    *,
    store: MutableMapping[str, dict] | None = None,
    again: bool = False,
    now: datetime | None = None,
    gate_of: Callable[[str], str] = dflt_gate_of,
    head_of: Callable[[str, Callable[[str], str]], str] = _dflt_head_of,
    **validate_kw,
) -> dict:
    """:func:`validate`, unless this plan already has a verdict (``again`` runs it
    anyway). A set with errors is never answered from the store, and an ``environment``
    verdict is never kept: it is no verdict on the changes."""
    if found.errors:
        return {**validate(found, gate_of=gate_of, **validate_kw), "cached": False}
    store = dflt_store() if store is None else store
    heads = heads_of(
        found,
        head_of=head_of,
        **({"clone_url": validate_kw["clone_url"]} if "clone_url" in validate_kw else {}),
    )
    key = plan(found, gate_of=gate_of, heads=heads)["key"]
    if not again:
        try:
            return {**store[key], "cached": True}
        except KeyError:
            pass
    got = validate(found, gate_of=gate_of, heads=heads, **validate_kw)
    unpinned = (
        any(  # a default branch whose commit we could not read: not a verdict to keep
            i["ref"] == "" and not i["commit"] for i in got.get("installs") or ()
        )
    )
    if got["verdict"] in (PASS, FAIL) and not unpinned:
        when = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        store[key] = {**got, "at": when}
    return {**got, "cached": False}
