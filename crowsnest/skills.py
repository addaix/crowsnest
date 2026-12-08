"""The agent-facing surface: the skills, the subagent, and the command that installs them.

Four skills and one subagent, discovered from the directories rather than listed here, so
adding one is adding a directory: ``crowsnest`` (be the lookout), ``crowsnest-dispatch``
(hand work to a session), ``crowsnest-report`` (the page and its comment loop),
``crowsnest-worker`` (for every *other* session: how to answer the lookout in five lines),
and the ``crowsnest-scout`` subagent that does the reading in a fresh context.

The ``crowsnest`` command is plumbing. What a person wants is a session that runs it and
says what matters -- and that is a markdown file an agent host loads, shipped inside the
package so that upgrading the package upgrades the skill. Installing one is a symlink;
where symlinks are unavailable, a copy, and the plan says which happened.

Nothing already at a destination is overwritten: a foreign file of the same name reads
``conflict`` and stays as it was until ``force=True``. The placing itself is
:func:`skill.install_bundled`, the fleet's one installer for bundled skills (#229): this
module keeps the asset list and the command's plan shape.

>>> sorted(asset.name for asset in bundled())
['crowsnest', 'crowsnest-dispatch', 'crowsnest-report', 'crowsnest-scout', 'crowsnest-worker']
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from crowsnest.registry import claude_home

__all__ = ["Asset", "bundled", "install_skills"]

_HOST_SUBDIR = {"skill": "skills", "agent": "agents"}


@dataclass(frozen=True)
class Asset:
    """One installable thing: a skill directory or a subagent file."""

    kind: str
    name: str
    source: Path

    def destination(self, host: Path) -> Path:
        """Where this asset is installed under the agent host ``host``, by its kind."""
        directory = host / _HOST_SUBDIR[self.kind]
        return (
            directory / self.name
            if self.kind == "skill"
            else directory / f"{self.name}.md"
        )


def _data_dir() -> Path:
    return Path(__file__).parent / "data"


def bundled() -> list[Asset]:
    """Every skill and subagent this package ships, discovered from the directories."""
    skills = _data_dir() / "skills"
    agents = _data_dir() / "agents"
    assets = [
        Asset("skill", p.name, p)
        for p in (skills.iterdir() if skills.is_dir() else ())
        if (p / "SKILL.md").is_file()
    ]
    assets += [Asset("agent", p.stem, p) for p in agents.glob("*.md") if p.is_file()]
    return sorted(assets, key=lambda a: a.name)


#: The row keys the command prints, out of :func:`skill.install_bundled`'s.
_ROW_KEYS = ("kind", "name", "destination", "action", "method", "reason")


def install_skills(
    *,
    target: str | Path | None = None,
    only: Sequence[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict:
    """Make the bundled skills and the subagent visible to Claude Code. Idempotent.

    Links each into ``target`` (default ``$CLAUDE_CONFIG_DIR`` or ``~/.claude``). Returns
    the plan: one row per asset with its action -- ``install``, ``ok`` (already ours) or
    ``conflict`` (something else is there; left alone unless ``force``). ``only`` names
    the assets to install; an unknown name raises ``ValueError``.

    >>> plan = install_skills(target='/nonexistent/host', dry_run=True)
    >>> plan['counts']
    {'install': 5, 'ok': 0, 'conflict': 0}
    """
    from skill import install_bundled, install_counts

    host = claude_home(target)
    wanted = None if only is None else [n.strip() for n in only if n.strip()]
    rows = install_bundled(
        _data_dir(), homes=[host], force=force, dry_run=dry_run, only=wanted
    )
    rows = sorted(
        ({k: r.get(k, "") for k in _ROW_KEYS} for r in rows), key=lambda r: r["name"]
    )
    return {
        "target": str(host),
        "dry_run": dry_run,
        "actions": rows,
        "counts": install_counts(rows),
    }
