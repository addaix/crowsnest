"""Which group a session belongs to: its theme, its project, or the session that started it.

One answer for every surface (#108): ``crowsnest groups`` prints it and the report's board
draws it, so the two cannot disagree. :func:`placer` reads the rows once and returns a
function from a row to its :class:`Place`. Nothing is maintained by hand but the person's
``[themes]`` table (:mod:`crowsnest.themes`).

>>> rows = [{'session_id': 's1', 'label': 'lead'}, {'session_id': 's2', 'label': 'w1'}]
>>> graph = {'nodes': [{'name': 'lead', 'session_id': 's1', 'parent': None},
...                    {'name': 'w1', 'session_id': 's2', 'parent': 'lead'}]}
>>> of = placer('session', rows, lineage=graph)
>>> [of(row).name for row in rows]
['lead', 'lead']
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from crowsnest import themes as _themes
from crowsnest.links import github_ref

__all__ = ["KINDS", "Place", "live_roots", "placer", "project_of", "tag_of"]

#: What sessions can be grouped by.
KINDS = ("theme", "project", "session")


@dataclass(frozen=True)
class Place:
    """The group of one row. ``key`` tells groups apart, ``name`` is what a head shows,
    ``full`` a name no other group has. ``tag`` and ``why`` say what kind of placing it
    was, and ``rule`` is the theme rule that placed the row (0: not a theme)."""

    key: str
    name: str
    full: str
    tag: str = ""
    why: str = ""
    rule: int = 0


def tag_of(row: Mapping[str, Any]) -> str:
    """A session as the commands address it: its label, ``label@home`` in a named home.

    >>> tag_of({'label': 'w1', 'home': 'mac'}), tag_of({'label': 'w1'})
    ('w1@mac', 'w1')
    """
    label = str(row.get("label") or "")
    return f"{label}@{row['home']}" if row.get("home") else label


def project_of(row: Mapping[str, Any]) -> tuple[str, str, bool]:
    """``(key, name, is_folder)``: the repository behind the session's directory, else its
    folder.

    A session's ``project`` is the name of the directory it runs in, so sessions started
    in a parent folder were grouped as ``proj`` or ``t``: directories, not work. The
    ``origin`` of that directory names the work, and keying by ``owner/name`` puts two
    accounts' sessions on one repository together. Without one, the folder stands, said
    to be a folder.

    >>> project_of({'repo_url': 'https://github.com/o/mergeset', 'project': 'mergeset'})
    ('o/mergeset', 'mergeset', False)
    >>> project_of({'repo_url': '', 'project': 'proj'})
    ('folder:proj', 'proj', True)
    """
    _, owner, repo, _ = github_ref(str(row.get("repo_url") or ""))
    if owner and repo:
        return f"{owner}/{repo}", repo, False
    folder = str(row.get("project") or "")
    return f"folder:{folder}", folder or "(no project)", True


def _id_of(row: Mapping[str, Any]) -> str:
    return str(row.get("session_id") or tag_of(row))


def live_roots(
    rows: Sequence[Mapping[str, Any]], parents: Mapping[str, str]
) -> dict[str, str]:
    """Each row's session id to the id of its furthest ancestor among ``rows`` (itself, if
    none). An ancestor that has exited ends the climb.

    >>> sorted(live_roots([{'session_id': 'a'}, {'session_id': 'c'}], {'c': 'b', 'b': 'a'}).items())
    [('a', 'a'), ('c', 'c')]
    """
    here = {_id_of(row) for row in rows}
    roots = {}
    for sid in here:
        root, seen = sid, {sid}
        while (up := parents.get(root)) in here and up not in seen:
            root = up
            seen.add(up)
        roots[sid] = root
    return roots


def placer(
    by: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    lineage: Mapping[str, Any] | None = None,
    themes: _themes.Themes | Mapping[str, Any] | None = None,
) -> Callable[[Mapping[str, Any]], Place]:
    """What places one of ``rows`` in its group, for ``by`` in :data:`KINDS`.

    ``theme`` is :func:`crowsnest.themes.infer` over the person's ``themes`` table;
    ``project`` the repository, else the folder; ``session`` the live session furthest up
    ``lineage`` (:func:`crowsnest.lineage.graph`) from the row's own.
    """
    if by not in KINDS:
        raise ValueError(f"by must be one of {', '.join(KINDS)}, not {by!r}")
    if by == "project":
        return _in_project
    parents = _themes.parents_of(lineage)
    if by == "session":
        roots = live_roots(rows, parents)
        by_id = {_id_of(r): r for r in rows}

        def under(row: Mapping[str, Any]) -> Place:
            root = roots[_id_of(row)]
            top = by_id[root]
            return Place(root, str(top.get("label") or ""), tag_of(top))

        return under

    table = themes if isinstance(themes, _themes.Themes) else _themes.Themes.of(themes)
    theme_of = _themes.infer(rows, themes=table, parents=parents)

    def in_theme(row: Mapping[str, Any]) -> Place:
        theme = theme_of(row)
        why = f"rule {theme.rule}: {_themes.RULES[theme.rule]}"
        return Place(
            theme.name, theme.name, theme.name, tag=theme.how, why=why, rule=theme.rule
        )

    return in_theme


def _in_project(row: Mapping[str, Any]) -> Place:
    key, name, is_folder = project_of(row)
    if is_folder:
        full = f"{row.get('project')} (folder)"
        return Place(key, name, full, tag="folder", why="no repository")
    return Place(key, name, key)
