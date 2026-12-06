"""Cross-repository change sets: validate the set together before any of it lands (#314).

A change that needs a change in another repository says so (``Depends-On:``, mergeset's
:mod:`mergeset.depends`), and the merge hook (:mod:`crowsnest.dependsguard`) refuses to
land it before what it needs. That fixes the *order*. It does not prove the *set*: the
library change can land and release, and the consumer still fail against it. This module
proves it first.

The set
    :func:`collect` walks from one change to every change it needs (its ``Depends-On``
    lines, transitively) and every open change that needs it (``dependents=``: by
    default a GitHub search for the change in open pull request bodies), and orders them
    with :func:`mergeset.depends.landing_order`, which refuses a cycle.
The run
    :func:`validate` checks out each open change's head (``refs/pull/N/head``) in a
    temporary workspace, installs every one of them into one fresh ``uv`` environment
    (editable, so each consumer imports the others' heads, not their releases), then
    runs the gate of every change that needs another: ``[lander."owner/name"] validate``
    when the config file has one, else ``python -m pytest -q``. A clone, a fetch or an
    install that fails is reported as ``environment``, on the set: it is nobody's change.
The verdict
    Kept per set of heads under ``data_dir()/changesets/`` (:func:`dflt_store`), so the
    same heads are not run twice (``again=True`` runs anyway).

Nothing here merges, and nothing calls it on its own: ``crowsnest changeset show`` and
``crowsnest changeset validate`` do, and a lander may. Python repositories only in this
slice. Seams: ``read=``, ``dependents=``, ``run=``, ``gate_of=``, ``store=``.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

#: Verdicts: per consumer ``pass``/``fail``; for the set also ``environment`` (the
#: workspace could not be made, nobody's change) and ``nothing`` (no change needs another).
PASS, FAIL, ENVIRONMENT, NOTHING = "pass", "fail", "environment", "nothing"

#: Seconds one clone, fetch or install may take, and one gate.
STEP_TIMEOUT_S = 600
GATE_TIMEOUT_S = 1800

#: How many changes a set may hold before :func:`collect` stops walking.
MAX_CHANGES = 20

#: The gate when the config file names none.
DFLT_GATE = "python -m pytest -q"

#: How much of a failing step's output is kept.
TAIL_CHARS = 4000


@dataclass(frozen=True)
class Change:
    """One change of a set: where it is, and what it needs."""

    repo: str
    number: int
    state: str = ""
    head: str = ""
    title: str = ""
    needs: tuple[str, ...] = ()

    @property
    def ref(self) -> str:
        return f"{self.repo}#{self.number}"

    @property
    def is_open(self) -> bool:
        return self.state.upper() == "OPEN"


@dataclass
class ChangeSet:
    changes: dict[str, Change] = field(default_factory=dict)
    order: tuple[str, ...] = ()
    errors: list[str] = field(default_factory=list)

    @property
    def heads(self) -> tuple[str, ...]:
        """The set's identity: each open change at its head, sorted."""
        return tuple(
            sorted(f"{c.ref}@{c.head}" for c in self.changes.values() if c.is_open)
        )

    def to_jdict(self) -> dict:
        return {
            "order": list(self.order),
            "changes": {
                k: {
                    "state": c.state,
                    "head": c.head,
                    "title": c.title,
                    "needs": list(c.needs),
                }
                for k, c in self.changes.items()
            },
            "errors": list(self.errors),
        }


# --------------------------------------------------------------------------------------
# The set


def gh_read(repo: str, number: int) -> dict:
    """The default ``read``: a pull request's state, head, title and body."""
    done = subprocess.run(
        ["gh", "pr", "view", str(number), "-R", repo, "--json",
         "state,headRefOid,title,body"],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip
    if done.returncode:
        raise OSError((done.stderr or "gh pr view failed").strip()[:200])
    got = json.loads(done.stdout)
    return {
        "state": got.get("state") or "",
        "head": got.get("headRefOid") or "",
        "title": got.get("title") or "",
        "body": got.get("body") or "",
    }


def gh_dependents(repo: str, number: int) -> list[str]:
    """The default ``dependents``: open pull requests whose body names ``repo#number``
    (as ``owner/name#N`` or its URL); a pull request in the same repository may say
    ``#N``, which a search cannot tell from any other, so it is not looked for."""
    found = []
    for words in (f'"{repo}#{number}"', f'"github.com/{repo}/pull/{number}"'):
        done = subprocess.run(
            ["gh", "search", "prs", words, "--match", "body", "--state", "open",
             "--json", "repository,number", "--limit", "50"],
            capture_output=True, text=True, check=False, timeout=60,
        )  # fmt: skip
        if done.returncode:
            raise OSError((done.stderr or "gh search failed").strip()[:200])
        for hit in json.loads(done.stdout or "[]"):
            name = (hit.get("repository") or {}).get("nameWithOwner") or ""
            if name and hit.get("number"):
                found.append(f"{name.lower()}#{hit['number']}")
    return list(dict.fromkeys(found))


def _split(ref: str) -> tuple[str, int]:
    repo, _, number = ref.partition("#")
    return repo.lower(), int(number)


def collect(
    ref: str,
    *,
    read: Callable[[str, int], Mapping] = gh_read,
    dependents: Callable[[str, int], Sequence[str]] | None = gh_dependents,
    max_changes: int = MAX_CHANGES,
) -> ChangeSet:
    """Every change reachable from ``ref`` (``owner/name#N``) through ``Depends-On``
    lines, both ways, with its landing order. ``dependents=None`` walks one way only.

    A change that cannot be read, or a line that cannot be read, is an ``error`` of the
    set: a set with errors must not be taken as whole.
    """
    try:
        from mergeset.base import MergesetError
        from mergeset.depends import ChangeRef, declared, landing_order
    except ImportError as exc:
        raise ValueError(
            "change sets need mergeset: install crowsnest's `integrate` extra"
        ) from exc

    out = ChangeSet()
    todo, seen = [ref.lower()], set()
    while todo:
        cur = todo.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        if len(seen) > max_changes:
            out.errors.append(
                f"more than {max_changes} changes: stopped walking at {cur}"
            )
            break
        repo, number = _split(cur)
        try:
            got = read(repo, number)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            out.errors.append(f"{cur} cannot be read: {exc}")
            continue
        try:
            needs = tuple(str(r) for r in declared(got.get("body") or "", repo=repo))
        except ValueError as exc:
            out.errors.append(f"{cur}: {exc}")
            needs = ()
        out.changes[cur] = Change(
            repo, number, str(got.get("state") or ""), str(got.get("head") or ""),
            str(got.get("title") or ""), needs,
        )  # fmt: skip
        todo.extend(needs)
        if dependents is not None and out.changes[cur].is_open:
            try:
                todo.extend(d.lower() for d in dependents(repo, number))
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
    return out


# --------------------------------------------------------------------------------------
# The run


def _dflt_run(argv: Sequence[str] | str, *, cwd: Path, env: Mapping, timeout: float):
    """Run a step; ``(returncode, output tail)``. A string is run by the shell."""
    try:
        done = subprocess.run(
            argv, cwd=cwd, env=dict(env), shell=isinstance(argv, str),
            capture_output=True, text=True, timeout=timeout, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout:g}s"
    except OSError as exc:
        return 127, str(exc)
    return done.returncode, ((done.stdout or "") + (done.stderr or ""))[-TAIL_CHARS:]


def dflt_gate_of(repo: str) -> str:
    """``[lander."<repo>"] validate`` from the config file, else :data:`DFLT_GATE`."""
    from crowsnest.config import lander_settings

    try:
        return lander_settings(repo).validate or DFLT_GATE
    except (KeyError, ValueError):
        return DFLT_GATE


def _clean_env(venv: Path) -> dict:
    """An environment that runs the workspace's venv, with no provider keys in it."""
    keep = ("HOME", "USER", "LANG", "LC_ALL", "TMPDIR", "SHELL")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    bin_dir = venv / ("Scripts" if os.name == "nt" else "bin")
    env["PATH"] = os.pathsep.join([str(bin_dir), os.environ.get("PATH", "")])
    env["VIRTUAL_ENV"] = str(venv)
    return env


def validate(
    found: ChangeSet,
    *,
    workspace: str | Path | None = None,
    run: Callable = _dflt_run,
    gate_of: Callable[[str], str] = dflt_gate_of,
    clone_url: Callable[[str], str] = lambda repo: f"https://github.com/{repo}.git",
) -> dict:
    """Check out every open change's head, install them all into one environment, and
    run the gate of each that needs another (see the module docstring).

    Returns ``{"verdict", "heads", "consumers": {ref: {"verdict", "gate", "tail"}},
    "environment": {"step", "tail"} | None}``.
    """
    heads = list(found.heads)
    result: dict = {"heads": heads, "consumers": {}, "environment": None}
    if found.errors:
        return {**result, "verdict": ENVIRONMENT,
                "environment": {"step": "collect", "tail": "; ".join(found.errors)}}  # fmt: skip
    opened = [c for c in found.changes.values() if c.is_open]
    consumers = [c for c in opened if c.needs]
    if not consumers:
        return {**result, "verdict": NOTHING}
    own = workspace is None
    root = (
        Path(tempfile.mkdtemp(prefix="crowsnest-changeset-")) if own else Path(workspace)
    )
    try:
        return _run_set(opened, consumers, root, result, run, gate_of, clone_url)
    finally:
        if own:
            shutil.rmtree(root, ignore_errors=True)


def _run_set(opened, consumers, root, result, run, gate_of, clone_url) -> dict:
    def broken(step: str, tail: str) -> dict:
        return {
            **result,
            "verdict": ENVIRONMENT,
            "environment": {"step": step, "tail": tail},
        }

    env = dict(os.environ)
    dirs = {}
    for c in opened:
        where = root / c.repo.replace("/", "__")
        if not where.exists():
            clone = ["git", "clone", "--quiet", "--filter=blob:none", clone_url(c.repo)]
            code, tail = run(
                [*clone, str(where)], cwd=root, env=env, timeout=STEP_TIMEOUT_S
            )
            if code:
                return broken(f"clone {c.repo}", tail)
        for step in (
            ["git", "fetch", "--quiet", "origin", f"pull/{c.number}/head"],
            ["git", "checkout", "--quiet", "--detach", c.head or "FETCH_HEAD"],
        ):
            code, tail = run(step, cwd=where, env=env, timeout=STEP_TIMEOUT_S)
            if code:
                return broken(f"check out {c.ref}", tail)
        dirs[c.ref] = where
    venv = root / ".venv"
    code, tail = run(["uv", "venv", "--quiet", str(venv)], cwd=root, env=env,
                     timeout=STEP_TIMEOUT_S)  # fmt: skip
    if code:
        return broken("make the environment", tail)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    install = ["uv", "pip", "install", "--quiet", "--python", str(python)]
    for d in dirs.values():
        install += ["-e", str(d)]
    code, tail = run(install, cwd=root, env=_clean_env(venv), timeout=STEP_TIMEOUT_S)
    if code:
        return broken("install the heads together", tail)
    verdict = PASS
    for c in consumers:
        gate = gate_of(c.repo)
        code, tail = run(
            gate, cwd=dirs[c.ref], env=_clean_env(venv), timeout=GATE_TIMEOUT_S
        )
        ok = code == 0
        result["consumers"][c.ref] = {
            "verdict": PASS if ok else FAIL,
            "gate": gate,
            "needs": list(c.needs),
            "tail": "" if ok else tail,
        }
        verdict = verdict if ok else FAIL
    return {**result, "verdict": verdict}


# --------------------------------------------------------------------------------------
# The verdict store


def dflt_store(root: str | Path | None = None) -> MutableMapping[str, dict]:
    """One JSON file per set of heads under ``root`` (default
    ``<data dir>/changesets``)."""
    from dol import JsonFiles

    if root is None:
        from crowsnest.paths import data_dir

        root = data_dir() / "changesets"
    Path(root).mkdir(parents=True, exist_ok=True)
    return JsonFiles(str(root))


def key_of(heads: Sequence[str]) -> str:
    """A set of heads' store key.

    >>> key_of(['o/a#1@x', 'o/b#2@y']) == key_of(['o/b#2@y', 'o/a#1@x'])
    True
    """
    return hashlib.sha256("\n".join(sorted(heads)).encode()).hexdigest()[:32] + ".json"


def validated(
    found: ChangeSet,
    *,
    store: MutableMapping[str, dict] | None = None,
    again: bool = False,
    now: datetime | None = None,
    **validate_kw,
) -> dict:
    """:func:`validate`, unless this set of heads already has a verdict (``again`` runs
    it anyway). An ``environment`` verdict is not kept: it is no verdict on the heads."""
    store = dflt_store() if store is None else store
    key = key_of(found.heads)
    if not again and found.heads:
        try:
            return {**store[key], "cached": True}
        except KeyError:
            pass
    got = validate(found, **validate_kw)
    if got["verdict"] in (PASS, FAIL):
        when = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        store[key] = {**got, "at": when}
    return {**got, "cached": False}
