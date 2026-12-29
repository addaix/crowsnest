"""Everything a crowsnest session needs before it can be one, set up in one command.

A watching session is not a normal session: it has to hold almost nothing, delegate every
read, and survive being cleared. Those are rules, and rules only bind an agent when they
are re-read from disk on every restart -- so they live in a ``CLAUDE.md`` in the session's
own directory, shipped as a template here and written out by ``crowsnest init``.

Three things get set up, and each is idempotent because a person will run this again:

1. **The rules**: ``CLAUDE.md`` from :func:`template_text`. A file that is already the
   template is left alone; a file that differs is *never* silently overwritten, because
   the one the user hand-edited is worth more than ours.
2. **The data directory** (:func:`crowsnest.paths.data_dir`): where the ledgers and the
   event log go, per the rule that an app's own directory holds code and nothing else.
   This is the one place that creates it; everything else only reads the path.
3. **The hooks** (:data:`HOOKS`): the two that push events at the watching session --
   registered ``async`` so that watching costs the watched sessions no wall-clock -- and
   the ``SessionStart`` one that re-prints the roster after every start, clear and
   compaction, which is the only way a roster survives a compaction verbatim. Printed by
   default; merged into ``settings.json`` on request, after a timestamped backup, adding
   to the existing hook arrays and removing nothing.

>>> [h['event'] for h in HOOKS]
['Notification', 'Stop', 'PostToolUse', 'PostToolUse', 'PreToolUse', 'PreToolUse', 'PreToolUse', 'SessionStart', 'SessionStart']
"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from crowsnest.config import plain_command_settings
from crowsnest.paths import data_dir
from crowsnest.plaincommand import PREFILTER as PLAIN_COMMAND
from crowsnest.registry import claude_home

__all__ = [
    "HOOKS",
    "OPT_IN_HOOKS",
    "chosen_hooks",
    "init",
    "merged_hooks",
    "repos_beneath",
    "settings_snippet",
    "template_path",
    "template_text",
]

#: The hooks a watching session wants, as ``settings.json`` speaks of them.
#:
#: The first two are issue #7's push signal: ``Notification`` fires exactly when a session
#: asks its human for something, ``Stop`` when a turn ends with the transcript in hand.
#: Both are registered ``async``: a measured ``crowsnest hook stop`` takes about 375 ms
#: end to end, two thirds of it Python starting up, and a watcher must never be a tax on
#: the turns it watches. Nothing reads their output, so nothing is lost by not waiting.
#:
#: The third is the anti-amnesia one -- ``crowsnest --brief`` costs nothing (it reads the
#: registry, not a single transcript) and its output is re-injected on every start, clear
#: and compaction, which is what makes the roster part of the content that survives. That
#: output is the whole point, so this one stays synchronous.
#:
#: The two ``PostToolUse`` hooks are the early conflict warning (#305). They are
#: synchronous because their output is the point (``additionalContext``, read by the
#: model in the same turn), and filtered by Claude Code's ``if`` so Python starts only
#: for ``gh pr create`` and ``git push``. Neither does anything unless the repository is
#: listed in ``[conflict_warn] repos``.
#:
#: The three ``PreToolUse`` hooks land in order across repositories (#309): before a
#: ``gh pr merge``, a ``gh api`` merge or a merge through the GitHub connector, a PR whose description
#: declares ``Depends-On`` is refused while what it names has not landed (and been
#: released, where that repository makes releases). Synchronous, since a refusal is the
#: output; the ``if`` and the matcher start Python only for a merge. Three commands,
#: because :func:`merged_hooks` registers a command once per event.
#:
#: ``scope`` says which settings file each belongs in. The two push hooks are ``user``
#: hooks: every session on the machine is a session worth watching, so they go in the
#: config directory's ``settings.json``. The roster hook is a ``project`` hook: it goes in
#: the watching session's own ``<directory>/.claude/settings.json``, so that only a
#: session started there is handed a roster on start. In the user file it would print the
#: roster into every session on the machine, which is the opposite of what a watcher is for.
HOOKS = (
    {
        "event": "Notification",
        "matcher": "",
        "command": "crowsnest hook notification",
        "async": True,
        "scope": "user",
        "why": "a session is asking its human for something",
    },
    {
        "event": "Stop",
        "matcher": "",
        "command": "crowsnest hook stop",
        "async": True,
        "scope": "user",
        "why": "a session finished a turn; record its last words",
    },
    {
        "event": "PostToolUse",
        "matcher": "Bash",
        "if": "Bash(*gh pr create*)",
        "command": "crowsnest hook pr-opened",
        "async": False,
        "timeout": 120,
        "scope": "user",
        "why": "a PR opened: warn of the open PRs it collides with ([conflict_warn], #305)",
    },
    {
        "event": "PostToolUse",
        "matcher": "Bash",
        "if": "Bash(*git*push*)",
        "command": "crowsnest hook pushed",
        "async": False,
        "timeout": 120,
        "scope": "user",
        "why": "a PR's branch was pushed: warn again of its collisions ([conflict_warn], #305)",
    },
    {
        "event": "PreToolUse",
        "matcher": "Bash",
        "if": "Bash(*gh pr merge*)",
        "command": "crowsnest hook pre-merge",
        "async": False,
        "timeout": 60,
        "scope": "user",
        "why": "a PR is about to merge: refuse it while a Depends-On change is not in ([depends_on], #309)",
    },
    {
        "event": "PreToolUse",
        "matcher": "Bash",
        "if": "Bash(*gh api*merge*)",
        "command": "crowsnest hook pre-merge-api",
        "async": False,
        "timeout": 60,
        "scope": "user",
        "why": "the same, for a merge through the REST endpoint ([depends_on], #309)",
    },
    {
        "event": "PreToolUse",
        "matcher": "mcp__.*github.*__merge_pull_request",
        "command": "crowsnest hook pre-merge-tool",
        "async": False,
        "timeout": 60,
        "scope": "user",
        "why": "the same, for a merge through the GitHub connector ([depends_on], #309)",
    },
    {
        "event": "SessionStart",
        "matcher": "compact",
        "command": "crowsnest hook compacted",
        "async": False,
        "timeout": 10,
        "scope": "user",
        "why": "after a compaction, name the session's standing watches (#373)",
    },
    {
        "event": "SessionStart",
        "matcher": "startup|clear|compact",
        "command": "crowsnest --brief",
        "async": False,
        "scope": "project",
        "why": "re-print the roster after every start, clear and compaction",
    },
)

_HOOK_FIELDS = ("event", "matcher", "command", "async", "scope")


#: The hooks that can refuse what a session does and so are nobody's by default: ``on``
#: says whether the config file asks for one. ``plain-command`` (#857) reads every Bash
#: command and refuses one that Claude Code may hold for a person. Its command is a line of
#: shell that starts Python only for a few of them.
OPT_IN_HOOKS = (
    {
        "event": "PreToolUse",
        "matcher": "Bash",
        "command": PLAIN_COMMAND,
        "async": False,
        "timeout": 20,
        "scope": "user",
        "why": "a command that may stop on a prompt nobody answers: refuse it, say why ([plain_commands], #857)",
        "on": lambda: plain_command_settings().sessions != "none",
    },
)


def chosen_hooks() -> tuple:
    """:data:`HOOKS`, and those of :data:`OPT_IN_HOOKS` the config file asks for."""
    return (*HOOKS, *(h for h in OPT_IN_HOOKS if h["on"]()))


def hooks_for(scope: str, hooks=HOOKS) -> tuple:
    """The hook specs that belong in one settings file: ``user`` or ``project``.

    >>> [h['event'] for h in hooks_for('user')]
    ['Notification', 'Stop', 'PostToolUse', 'PostToolUse', 'PreToolUse', 'PreToolUse', 'PreToolUse', 'SessionStart']
    >>> [h['event'] for h in hooks_for('project')]
    ['SessionStart']
    """
    return tuple(h for h in hooks if h.get("scope") == scope)


def _checked(value, kind, message: str):
    """``value``, when it is a ``kind``.

    A settings file whose shape is wrong is a *value* problem -- the user typed something
    into a JSON file -- and the CLI turns a ``ValueError`` into one clean line rather than
    a traceback, so that is what this raises.
    """
    if not isinstance(value, kind):
        raise ValueError(message)  # noqa: TRY004
    return value


def template_path() -> Path:
    """The bundled ``CLAUDE.md`` a watching session is given."""
    return Path(__file__).parent / "data" / "templates" / "CLAUDE.md"


def template_text() -> str:
    """The text of the bundled ``CLAUDE.md``.

    >>> template_text().splitlines()[0]
    '# The lookout session'
    """
    return template_path().read_text(encoding="utf-8")


def settings_snippet(hooks=HOOKS) -> dict:
    """The ``settings.json`` fragment these hooks amount to, for a human to paste.

    >>> settings_snippet(HOOKS[-1:])['hooks']['SessionStart']
    [{'matcher': 'startup|clear|compact', 'hooks': [{'type': 'command', 'command': 'crowsnest --brief'}]}]
    """
    empty: dict[str, Any] = {}
    return merged_hooks(empty, hooks)[0]


def merged_hooks(settings: dict, hooks=HOOKS) -> tuple[dict, list[dict]]:
    """A copy of ``settings`` with every hook present, and the ones that were added.

    Additive by construction: an event's existing groups are kept, a group with the same
    matcher gains one command, and a command already registered anywhere under that event
    is not registered twice. Nothing is ever removed -- the file belongs to the user, and
    the desktop notifier already on their ``Stop`` hook has to keep working.

    >>> settings, added = merged_hooks({}, HOOKS[1:2])
    >>> settings['hooks']['Stop'][0]['hooks']
    [{'type': 'command', 'command': 'crowsnest hook stop', 'async': True}]
    >>> [h['command'] for h in added]
    ['crowsnest hook stop']
    >>> merged_hooks(settings, HOOKS[1:2])[1]
    []
    """
    merged = copy.deepcopy(dict(settings))
    events = _checked(
        merged.setdefault("hooks", {}),
        dict,
        "settings['hooks'] is not an object; fix it by hand first",
    )
    added = []
    for spec in hooks:
        groups = _checked(
            events.setdefault(spec["event"], []),
            list,
            f"settings['hooks'][{spec['event']!r}] is not a list; fix it by hand first",
        )
        if any(
            entry.get("command") == spec["command"]
            for group in groups
            if isinstance(group, dict)
            for entry in group.get("hooks", [])
            if isinstance(entry, dict)
        ):
            continue
        entry = {"type": "command", "command": spec["command"]}
        if spec.get("if"):
            entry["if"] = spec["if"]
        if spec.get("async"):
            entry["async"] = True
        if spec.get("timeout"):
            entry["timeout"] = spec["timeout"]
        same_matcher = next(
            (
                group
                for group in groups
                if isinstance(group, dict) and group.get("matcher", "") == spec["matcher"]
            ),
            None,
        )
        if same_matcher is None:
            groups.append({"matcher": spec["matcher"], "hooks": [entry]})
        else:
            same_matcher.setdefault("hooks", []).append(entry)
        added.append({k: spec[k] for k in _HOOK_FIELDS})
    return merged, added


def _read_settings(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{path} is not valid JSON ({exc}); fix it by hand first"
        ) from exc
    return _checked(loaded, dict, f"{path} is not a JSON object; fix it by hand first")


def _backup(path: Path, *, now: datetime) -> Path:
    destination = path.with_name(f"{path.name}.backup-{now.strftime('%Y%m%dT%H%M%S')}")
    destination.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    return destination


#: How many directory levels below the lookout's directory ``init`` looks for repositories.
#: A projects folder holds its repositories one or two levels down (``t/crowsnest``).
DFLT_REPO_DEPTH = 3


def repos_beneath(directory: str | Path, *, max_depth: int = DFLT_REPO_DEPTH) -> int:
    """How many git repositories lie strictly beneath ``directory``, ``max_depth`` levels down.

    The search does not enter a repository it found, nor a hidden directory, nor follow a
    symlink: the question is whether ``directory`` is an *ancestor* of sessions' working
    directories (#116), and one repository answers it as well as its submodules would.
    ``directory``'s own ``.git`` does not count.

    >>> repos_beneath('/no/such/directory')
    0
    """
    count = 0
    frontier = [(Path(directory).expanduser(), 0)]
    while frontier:
        folder, depth = frontier.pop()
        if depth >= max_depth:
            continue
        try:
            children = [
                c
                for c in folder.iterdir()
                if not c.name.startswith(".") and not c.is_symlink() and c.is_dir()
            ]
        except OSError:
            continue
        for child in children:
            if (child / ".git").exists():
                count += 1
            else:
                frontier.append((child, depth + 1))
    return count


def _claude_md_plan(path: Path, wanted: str, *, force: bool, repos: int = 0) -> dict:
    if not path.exists():
        if repos and not force:
            return {
                "action": "conflict",
                "reason": f"would be an ancestor of {repos} repositories, and every "
                "session started in one would load the lookout's rules; run init in a "
                "directory with none beneath it, or pass --force",
            }
        return {"action": "write", "reason": "not there yet"}
    if path.read_text(encoding="utf-8") == wanted:
        return {"action": "ok", "reason": "already the template"}
    if force:
        return {"action": "write", "reason": "replacing what was there (--force)"}
    return {"action": "conflict", "reason": "differs from the template; left as it is"}


def init(
    *,
    directory: str | Path | None = None,
    home: str | Path | None = None,
    store: str | Path | None = None,
    hooks: bool = False,
    force: bool = False,
    dry_run: bool = False,
    now: datetime | None = None,
) -> dict:
    """Set a directory up as a watching session's home. Idempotent; safe to re-run.

    Writes ``CLAUDE.md`` into ``directory`` (default: the current one), creates the data
    directory (``store``, else :func:`crowsnest.paths.data_dir`), and reports the hooks.
    With ``hooks=True`` it also merges the ``user``-scope hooks into ``home``'s
    ``settings.json`` (``home`` defaults to ``$CLAUDE_CONFIG_DIR`` or ``~/.claude``) and
    the ``project``-scope ones into ``directory/.claude/settings.json``, each after a
    backup. See :data:`HOOKS` for why the roster hook must not be user-wide. One of
    :data:`OPT_IN_HOOKS` is among them only where the config file asks for it.

    Returns the plan: one row per thing, each with an ``action`` -- ``write`` / ``create``
    / ``add`` when it changed, ``ok`` when it was already right, ``conflict`` when
    something else was there, ``skipped`` when it was not asked for. ``settings`` is the
    user file's row and ``project_settings`` the project file's.

    ``repos_beneath`` counts the git repositories under ``directory``
    (:func:`repos_beneath`). Claude Code loads ``CLAUDE.md`` from every ancestor of a
    session's working directory, so a lookout above them hands its rules -- "never do
    corpus work" -- to every session started in one (#116). A new ``CLAUDE.md`` is then
    not written without ``force``; one already there is reported, never moved.
    """
    chosen = (
        chosen_hooks()
    )  # first: a config that cannot be read stops this before it writes
    now = now or datetime.now(timezone.utc).astimezone()
    where = Path(directory).expanduser() if directory else Path.cwd()
    wanted = template_text()

    claude_md = where / "CLAUDE.md"
    repos = repos_beneath(where)
    md = {
        "path": str(claude_md),
        **_claude_md_plan(claude_md, wanted, force=force, repos=repos),
    }
    if md["action"] == "write" and not dry_run:
        claude_md.parent.mkdir(parents=True, exist_ok=True)
        claude_md.write_text(wanted, encoding="utf-8")

    where_data = data_dir(store)
    data = {
        "path": str(where_data),
        "action": "ok" if where_data.is_dir() else "create",
        "reason": (
            "already there"
            if where_data.is_dir()
            else "the ledgers and the event log go here"
        ),
    }
    if data["action"] == "create" and not dry_run:
        where_data.mkdir(parents=True, exist_ok=True)

    listed = [{k: h[k] for k in _HOOK_FIELDS} for h in chosen]
    settings = _apply_hooks(
        claude_home(home) / "settings.json",
        hooks_for("user", chosen),
        wanted=hooks,
        dry_run=dry_run,
        now=now,
    )
    project_settings = _apply_hooks(
        where / ".claude" / "settings.json",
        hooks_for("project", chosen),
        wanted=hooks,
        dry_run=dry_run,
        now=now,
    )

    return {
        "directory": str(where),
        "repos_beneath": repos,
        "dry_run": dry_run,
        "claude_md": md,
        "data_dir": data,
        "settings": settings,
        "project_settings": project_settings,
        "hooks": listed,
    }


def _apply_hooks(
    settings_path: Path, specs, *, wanted: bool, dry_run: bool, now: datetime
) -> dict:
    """Merge ``specs`` into one settings file (or report what would happen)."""
    if not wanted:
        return {
            "path": str(settings_path),
            "action": "skipped",
            "reason": "not asked for; pass --hooks to add them",
            "backup": "",
            "added": [],
        }
    current = _read_settings(settings_path)
    merged, added = merged_hooks(current, specs)
    backup = ""
    if added and not dry_run:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        if settings_path.is_file():
            backup = str(_backup(settings_path, now=now))
        settings_path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    return {
        "path": str(settings_path),
        "action": "add" if added else "ok",
        "reason": "already registered" if not added else "merged, nothing removed",
        "backup": backup,
        "added": added,
    }
