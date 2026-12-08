"""Opt-in trust roots (#559): a spawn or revive trusts the person's own repositories.

Claude Code asks once per folder and account whether to trust it. The question guards
against a folder's own ``.claude`` settings, hooks and MCP servers running code: a
real risk for other people's repositories and downloaded data, none for the person's
own. ``[trust] roots`` names where their own repositories live. A spawn or revive
(:func:`crowsnest.spawn.spawn`) into a folder this module vouches for records the trust
itself, exactly as ``--trust`` does.

**Off by default.** Only the person turns it on, in their own config file; an agent
never edits that line. A folder is vouched for only when every one of these holds:

- it lies under one of ``roots``;
- no ``exclude`` path (relative to that root; default ``forks``, ``_tmp``, ``misc``;
  compared without regard to letter case) is a prefix of its path;
- it is inside a git working tree that also lies under the root, and is that tree's
  root or a folder holding files the tree tracks (a downloaded folder dropped inside a
  repository is not the repository's);
- that tree has an ``origin``, and **every** remote of it (``git remote -v``: a fork's
  ``upstream`` too) is a GitHub repository of one of ``owners``. The default owners
  are the rendered owners table (``$PRIV_OWNERS``, else
  ``~/.config/priv/owners.json``): every owner whose ``merge`` kind is not ``no``.
  No table and no key means no owners, so nothing is vouched for.

A tree with no ``origin``, a remote that cannot be read, or one outside GitHub is never
vouched for. With ``--trust`` a spawn answers every startup dialog; vouching answers
only the trust dialog for ``cwd`` and the add-directory one when every added folder is
vouched for, never the external-imports dialog, and no spawn ever approves an MCP
server. :func:`audit` (``crowsnest trust --audit``) lists, read-only, the trees under
the roots that each local account has not trusted yet.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path

from crowsnest.config import TrustSettings, trust_settings

__all__ = [
    "MAX_DEPTH",
    "OWNERS_ENV",
    "audit",
    "checker",
    "is_tracked",
    "remote_owners",
    "rendered_owners",
    "verdict",
]

#: Where the owners table is rendered for tools outside the package that keeps it.
OWNERS_ENV = "PRIV_OWNERS"
DFLT_OWNERS_PATH = "~/.config/priv/owners.json"
#: How deep below a root :func:`audit` looks for working trees.
MAX_DEPTH = 4
#: Folders :func:`audit` never walks into.
_SKIP = frozenset({"node_modules", "__pycache__", "site-packages"})
_GITHUB = re.compile(
    r"^(?:https?://(?:[^@/]+@)?github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"([A-Za-z0-9][A-Za-z0-9-]*)/[^/]+?(?:\.git)?/?$"
)

Remotes = Callable[[Path], dict[str, str]]


def _resolved(path: str | Path) -> Path:
    return Path(os.path.expandvars(str(path))).expanduser().resolve()


def rendered_owners(path: str | Path | None = None) -> tuple[str, ...]:
    """The owners whose ``merge`` kind is not ``no`` in the rendered owners table; ``()``
    when there is no readable table."""
    where = Path(path or os.environ.get(OWNERS_ENV) or DFLT_OWNERS_PATH).expanduser()
    try:
        table = json.loads(where.read_text()).get("owners")
    except (OSError, ValueError, AttributeError):
        return ()
    if not isinstance(table, dict):
        return ()
    return tuple(
        name
        for name, row in table.items()
        if isinstance(row, dict) and row.get("merge", "no") != "no"
    )


def _git(tree: str | Path, *args: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(tree), *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def remote_owners(tree: str | Path) -> dict[str, str]:
    """Each remote of ``tree`` to its GitHub owner, from the fetch and push URLs as
    ``git remote -v`` resolves them; ``""`` for one that is not a GitHub repository, or
    whose URLs name different owners. ``{}`` when there is none or git cannot say.

    >>> remote_owners('/no/such/tree')
    {}
    """
    seen: dict[str, set[str]] = {}
    for line in (_git(tree, "remote", "-v") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            match = _GITHUB.match(parts[1])
            seen.setdefault(parts[0], set()).add(match.group(1) if match else "")
    return {name: next(iter(o)) if len(o) == 1 else "" for name, o in seen.items()}


def is_tracked(tree: Path, folder: Path) -> bool:
    """Whether ``folder`` is ``tree``'s root or holds a file ``tree`` tracks."""
    if folder == tree:
        return True
    return bool(_git(tree, "ls-files", "-z", "--", folder.relative_to(tree).as_posix()))


def _root_of(path: Path, roots: Iterable[str]) -> Path | None:
    for root in roots:
        base = _resolved(root)
        if path == base or base in path.parents:
            return base
    return None


def _excluded(path: Path, base: Path, exclude: Iterable[str]) -> str:
    # Case-blind: macOS's disk takes `Forks/x` for `forks/x`, and excluding more is safe.
    rel = tuple(p.casefold() for p in path.relative_to(base).parts)
    for entry in exclude:
        parts = tuple(p.casefold() for p in Path(entry).parts)
        if rel[: len(parts)] == parts:
            return entry
    return ""


def verdict(
    folder: str | Path,
    *,
    settings: TrustSettings,
    owners: Sequence[str],
    remotes_of: Remotes = remote_owners,
    tracked: Callable[[Path, Path], bool] = is_tracked,
) -> tuple[bool, str]:
    """Whether ``folder`` is vouched for, and why (or why not)."""
    from crowsnest.spawn import git_root

    path = _resolved(folder)
    base = _root_of(path, settings.roots)
    if base is None:
        return False, "not under a trust root"
    entry = _excluded(path, base, settings.exclude)
    if entry:
        return False, f"excluded ({entry})"
    tree = git_root(path)
    if tree is None or _root_of(tree, [str(base)]) is None:
        return False, "not in a git working tree under the root"
    remotes = remotes_of(tree)
    if not remotes.get("origin"):
        return False, "no GitHub origin"
    allowed = {o.casefold() for o in owners}
    for name, owner in sorted(remotes.items()):
        if not owner:
            return False, f"remote {name} is not one GitHub repository"
        if owner.casefold() not in allowed:
            return False, f"remote {name}'s owner {owner} is not one of the owners"
    if not tracked(tree, path):
        return False, "not the repository's own content (it tracks no file there)"
    return True, f"{remotes['origin']}'s repository under {base}"


def checker(
    *,
    config: str | Path | None = None,
    settings: TrustSettings | None = None,
    remotes_of: Remotes = remote_owners,
) -> Callable[[str | Path], str]:
    """``(folder) -> reason``: why ``folder`` is vouched for, ``""`` when it is not.

    Reads the settings once. Off (no ``roots``), every answer is ``""``.
    """
    settings = trust_settings(path=config) if settings is None else settings
    if not settings.enabled:
        return lambda folder: ""
    owners = settings.owners if settings.owners is not None else rendered_owners()

    def check(folder: str | Path) -> str:
        ok, why = verdict(folder, settings=settings, owners=owners, remotes_of=remotes_of)
        return why if ok else ""

    return check


def _trees(base: Path, exclude: Sequence[str], *, depth: int) -> Iterator[Path | str]:
    """The working trees under ``base`` (a tree is not walked into), and for each
    excluded folder met, its exclusion entry. Symbolic links are not followed."""

    def walk(folder: Path, level: int) -> Iterator[Path | str]:
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            if entry.name.startswith(".") or entry.name in _SKIP:
                continue
            if not entry.is_dir(follow_symlinks=False):
                continue
            path = Path(entry.path)
            hit = _excluded(path, base, exclude)
            if hit:
                yield hit
                continue
            if (path / ".git").exists():
                yield path
            elif level < depth:
                yield from walk(path, level + 1)

    yield from walk(base, 1)


def audit(
    *,
    config: str | Path | None = None,
    roots: Sequence[str] | None = None,
    owners: Sequence[str] | None = None,
    depth: int = MAX_DEPTH,
    remotes_of: Remotes = remote_owners,
) -> dict:
    """The working trees under the roots that each local account has not trusted.

    Read-only: it writes no trust record. ``roots`` and ``owners`` stand in for the
    config's, so the person can look before turning the setting on. Each untrusted
    tree says whether the setting would trust it (``auto``) and why or why not. An
    account with no trust record on this machine is ``unknown``, not "all trusted".
    """
    from crowsnest.config import homes
    from crowsnest.spawn import _read_trust_projects, trust_config_path, trusted

    configured = trust_settings(path=config)
    settings = configured
    if roots is not None:
        settings = TrustSettings(
            roots=tuple(roots), exclude=configured.exclude, owners=configured.owners
        )
    owner_set = tuple(
        owners
        if owners is not None
        else settings.owners
        if settings.owners is not None
        else rendered_owners()
    )
    trees: list[Path] = []
    excluded = 0
    for root in settings.roots:
        for found in _trees(_resolved(root), settings.exclude, depth=depth):
            if isinstance(found, str):
                excluded += 1
            else:
                trees.append(found)
    verdicts = {
        tree: verdict(tree, settings=settings, owners=owner_set, remotes_of=remotes_of)
        for tree in trees
    }
    accounts = []
    for home in homes(path=config):
        if home.remote:
            continue
        projects = _read_trust_projects(trust_config_path(home.path))
        untrusted = [
            {"folder": str(tree), "auto": ok, "why": why}
            for tree, (ok, why) in verdicts.items()
            if projects is not None
            and trusted(tree, home=home.path, projects=projects) is False
        ]
        accounts.append(
            {
                "name": home.name,
                "path": str(home.path),
                "unknown": projects is None,
                "untrusted": untrusted,
            }
        )
    return {
        "enabled": configured.enabled,
        "roots": [str(_resolved(r)) for r in settings.roots],
        "exclude": list(settings.exclude),
        "owners": list(owner_set),
        "trees": len(trees),
        "excluded": excluded,
        "homes": accounts,
    }
