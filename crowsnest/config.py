"""The homes a roster covers, and the ``claude`` a spawn starts -- what a config file says.

A *home* is a Claude Code config directory -- the thing ``claude_home()`` returns -- and
crowsnest reads one of them unless told otherwise. A person with two accounts on one
machine has two; a person who syncs a server's ``~/.claude`` down with ``xa sync`` has a
third, whose registry pids belong to another machine. This module turns a small TOML file
into a list of :class:`Home` records so that every reader can loop over them.

.. code-block:: toml

    # ~/.config/crowsnest/config.toml
    claude_bin = "claude-next"            # what `spawn` runs; default: this session's own

    [[homes]]
    name = "main"
    path = "~/.claude"

    [[homes]]
    name = "iq"
    path = "~/.claude-iq"

    [[homes]]
    name = "server"
    path = "~/.cache/xa/remotes/server"   # a synced copy
    remote = true                         # liveness by freshness, no pid check

    [[homes]]
    name = "mac"
    path = "~/.cache/xa/remotes/mac"      # a mirror the Mac pushes (`xa push`)
    liveness = "mirror"                   # alive while the mirror's stamp is fresh

The one other top-level setting is ``claude_bin`` (:func:`claude_bin_setting`), for a
machine whose Claude Code is not the ``claude`` a login shell finds first. **It goes
above the first** ``[[homes]]``: TOML gives every key after a table header to that
table, so a ``claude_bin`` written at the bottom belongs to the last home and does
nothing. :func:`claude_bin_setting` refuses that arrangement rather than ignoring it.

The ``[attention]`` table (:func:`attention_settings`) holds the hours the *Later*
presets land on and the ages at which something counts as stale or stuck
(:mod:`crowsnest.attention`). Every key is optional; a key it does not know is an error.

.. code-block:: toml

    [attention]
    evening_hour = 18      # "this evening", local time
    morning_hour = 9       # "tomorrow morning", local time
    max_snoozes = 3        # put off this often, and Drop is offered first
    stale_after = "24h"    # a number is hours; or "90m", "2d"
    stuck_after = "6h"

The ``[report]`` table (:func:`report_settings`) names the ledger directory the report's
rows are triaged from. The attention verbs and ``crowsnest watch`` read the same table, so
all three build a row the same way without a flag each (:mod:`crowsnest.rows`).

.. code-block:: toml

    [report]
    ledger_dir = "~/sync/crowsnest/ledger"   # absolute, or starting with ~

The ``[publish]`` table (:func:`publish_settings`) says where ``crowsnest publish`` sends
the page: ``to`` (a local path or a ``host:path``) or ``command`` (:mod:`crowsnest.publish`).

The ``[ledgers]`` table (:func:`ledger_settings`) says where ``crowsnest publish`` also
pushes this machine's ledger folder, and the page each ledger can then be read at
(:mod:`crowsnest.ledger_mirror`).

On Windows write paths in single quotes (``path = 'C:\\Users\\me\\.claude'``): a TOML
double-quoted string treats a backslash as an escape.

``remote = true`` is the one thing a home needs to say about itself: its pids cannot be
checked here, so a record counts as live while its status is fresh (``fresh_seconds``,
default one hour). A *mirror* (``liveness = "mirror"``, which implies ``remote``) is a copy
the other machine pushes holding only its live sessions, with a stamp file saying when
(:data:`crowsnest.registry.MIRROR_STAMP`): every record in it is live while the stamp is
fresh, however long a session has been idle. Reading crosses accounts and machines; messaging and spawning do not,
and nothing in this module pretends otherwise.

>>> homes(path='/nonexistent-config-for-doctest')[0].name
'local'
"""

from __future__ import annotations

import math
import os
import re
import sys
import warnings
from collections.abc import Callable
from dataclasses import dataclass, field, fields, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

from crowsnest.registry import claude_home

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

__all__ = [
    "ATTENTION_KEY",
    "CLAUDE_BIN_KEY",
    "CONFIG_ENV_VAR",
    "DFLT_FRESH_SECONDS",
    "GUARD_KEY",
    "PUBLISH_KEY",
    "REPORT_KEY",
    "SPAWN_PERMISSION_MODE_KEY",
    "WATCH_KEY",
    "AttentionSettings",
    "GuardSettings",
    "Home",
    "PublishSettings",
    "ReportSettings",
    "WatchSettings",
    "attention_settings",
    "claude_bin_setting",
    "config_path",
    "configured_homes",
    "guard_settings",
    "homes",
    "publish_settings",
    "report_settings",
    "root_bypass_ok_setting",
    "spawn_memory_max_setting",
    "spawn_model_setting",
    "spawn_permission_mode_setting",
    "watch_settings",
]

#: The top-level config key naming the command that starts a session. See
#: :func:`crowsnest.account.claude_bin` for what a person would put there and why.
CLAUDE_BIN_KEY = "claude_bin"

#: The top-level config key naming the permission mode a spawned session starts in. See
#: :func:`crowsnest.spawn.pick_permission_mode` for the order the choices are taken in.
SPAWN_PERMISSION_MODE_KEY = "spawn_permission_mode"

#: The top-level config key naming the model a spawn starts on when none is given (#160).
#: See :func:`crowsnest.spawn.pick_model`.
SPAWN_MODEL_KEY = "spawn_model"
SPAWN_MEMORY_MAX_KEY = "spawn_memory_max"

#: The top-level config key saying that, on this machine, the bypass flag works as root
#: (a launcher sets ``IS_SANDBOX=1``). See :func:`crowsnest.spawn.pick_permission_mode`.
ROOT_BYPASS_OK_KEY = "root_bypass_ok"

#: Overrides the config file location outright.
CONFIG_ENV_VAR = "CROWSNEST_CONFIG"

#: How recently a remote home's registry record must have changed to count as live.
DFLT_FRESH_SECONDS = 3600.0

#: The name of the one home used when no config file exists.
DFLT_HOME_NAME = "local"


@dataclass(frozen=True)
class Home:
    """One Claude Code config directory to read, and how to judge liveness in it."""

    name: str
    path: Path
    remote: bool = False
    fresh_seconds: float = DFLT_FRESH_SECONDS
    #: ``""`` derives it: ``"fresh"`` for a remote home, else ``"pid"``.
    liveness: str = ""
    #: The account's name as the person says it (``iqc``), where it differs from the
    #: home's name; a claim on a private repository shows it (:mod:`crowsnest.ghclaims`).
    account: str = ""
    #: The scheme this home's session links are printed with (#563): a browser's own
    #: (``x-safari-https``) opens the link in the browser signed in to this account.
    link_scheme: str = "https"

    def __post_init__(self) -> None:
        """Default ``liveness`` to ``fresh`` for a remote home and ``pid`` for a local one; any other liveness implies a remote home. Check ``link_scheme``."""
        object.__setattr__(
            self, "link_scheme", check_link_scheme(self.link_scheme, home=self.name)
        )
        if not self.liveness:
            object.__setattr__(self, "liveness", "fresh" if self.remote else "pid")
        if self.liveness != "pid" and not self.remote:
            object.__setattr__(self, "remote", True)
        if self.liveness not in LIVENESS:
            raise ValueError(
                f"home {self.name!r}: liveness is one of {LIVENESS}, not {self.liveness!r}"
            )


#: How a home's sessions are judged live: by pid (this machine), by how recently each
#: record changed (a pulled copy), or by the stamp a pushed mirror carries.
LIVENESS = ("pid", "fresh", "mirror")

#: A URL scheme as RFC 3986 spells one, kept short.
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]{0,31}")
#: Schemes that run or read something instead of opening a page: never a session link.
NEVER_SCHEMES = frozenset({"javascript", "vbscript", "data", "file", "blob", "about"})


def check_link_scheme(value: object, *, home: str = "") -> str:
    """``value`` as a session link's scheme, lower-cased, or a ``ValueError`` (#563).

    >>> check_link_scheme("X-Safari-HTTPS")
    'x-safari-https'
    >>> check_link_scheme("javascript")
    Traceback (most recent call last):
    ...
    ValueError: home '': link_scheme 'javascript' runs code or reads files; use a browser's scheme such as 'x-safari-https'
    """
    if not isinstance(value, str):
        raise ValueError(  # noqa: TRY004 -- a config error, like every other here
            f"home {home!r}: link_scheme {value!r} is not a URL scheme "
            "(text such as 'x-safari-https')"
        )
    scheme = value.strip().lower().removesuffix("://").removesuffix(":")
    if not _SCHEME.fullmatch(scheme):
        raise ValueError(
            f"home {home!r}: link_scheme {value!r} is not a URL scheme "
            "(letters, digits, '+', '-', '.'; for example 'x-safari-https')"
        )
    if scheme in NEVER_SCHEMES:
        raise ValueError(
            f"home {home!r}: link_scheme {value!r} runs code or reads files; "
            "use a browser's scheme such as 'x-safari-https'"
        )
    return scheme


def link_scheme(home: str | Path | None = None, *, path: str | Path | None = None) -> str:
    """The scheme ``home``'s session links are printed with (#563): its ``[[homes]]``
    entry's ``link_scheme``, found by name or by folder (``None`` or ``""``: the default
    home), else ``https``. A config file that cannot be read gives ``https``: a link is
    never refused for it.

    >>> link_scheme("main", path="/nonexistent-config-for-doctest")
    'https'
    """
    try:
        entries = configured_homes(path=path)
    except (OSError, ValueError):
        return "https"
    named = str(home or "")
    for entry in entries:
        if named and entry.name == named:
            return entry.link_scheme
    folder = os.path.realpath(Path(named).expanduser() if named else claude_home())
    for entry in entries:
        if os.path.realpath(entry.path) == folder:
            return entry.link_scheme
    return "https"


def liveness_rule(home: Home) -> Callable[..., bool] | None:
    """The ``is_live`` rule :func:`crowsnest.registry.live_sessions` needs for ``home``.

    ``None`` means the pid check. Every reader of several homes builds its rule here, so
    a new kind of home is one branch, not one per caller.

    >>> liveness_rule(Home("local", Path("/h"))) is None
    True
    """
    from crowsnest.registry import fresh_within, mirror_fresh

    if home.liveness == "mirror":
        return mirror_fresh(home.path, home.fresh_seconds)
    if home.liveness == "fresh":
        return fresh_within(home.fresh_seconds)
    return None


def config_path(path: str | Path | None = None) -> Path:
    """``path``, else ``$CROWSNEST_CONFIG``, else ``$XDG_CONFIG_HOME/crowsnest/config.toml``."""
    if path:
        return Path(path).expanduser()
    override = os.environ.get(CONFIG_ENV_VAR)
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "crowsnest" / "config.toml"


def _loaded(path: str | Path | None) -> dict:
    """The config file as a mapping, empty when there is none.

    A file that cannot be parsed raises, here as in :func:`homes`: a person who wrote one
    meant it, and a silent fallback would spawn under settings they did not choose.
    """
    file = config_path(path)
    if not file.is_file():
        return {}
    with file.open("rb") as f:
        return tomllib.load(f)


def claude_bin_setting(*, path: str | Path | None = None) -> str:
    """The ``claude_bin`` the config file names, or ``''`` when it names none.

    .. code-block:: toml

        claude_bin = "claude-next"   # a name on PATH, or an absolute path

    Whether it can actually run is :func:`crowsnest.account.claude_bin`'s business, not
    this module's: reading a config file and vetting a command are different jobs, and
    the one that fails needs to say so in terms of the command.
    """
    data = _loaded(path)
    value = data.get(CLAUDE_BIN_KEY)
    if value is None:
        _refuse_a_misplaced_claude_bin(data, path)
        return ""
    if not isinstance(value, str):
        raise TypeError(
            f"{config_path(path)}: {CLAUDE_BIN_KEY} must be a string naming a command, "
            f"not {type(value).__name__} ({value!r})"
        )
    return value.strip()


def spawn_permission_mode_setting(*, path: str | Path | None = None) -> str | None:
    """The ``spawn_permission_mode`` the config file names, or ``None`` when it names none.

    .. code-block:: toml

        spawn_permission_mode = "acceptEdits"   # or "bypass", "plan", ... ; "" = claude's own

    It is the mode for spawns from *outside* any session -- a watchdog's cron job, a
    shell; a session spawning another passes on its own mode instead
    (:func:`crowsnest.spawn.pick_permission_mode`). ``None`` when the file names none.
    """
    data = _loaded(path)
    value = data.get(SPAWN_PERMISSION_MODE_KEY)
    if value is None:
        _refuse_a_misplaced_key(data, path, SPAWN_PERMISSION_MODE_KEY)
        return None
    if not isinstance(value, str):
        raise TypeError(
            f"{config_path(path)}: {SPAWN_PERMISSION_MODE_KEY} must be a string naming a "
            f"permission mode, not {type(value).__name__} ({value!r})"
        )
    return value.strip()


def spawn_model_setting(*, path: str | Path | None = None) -> str | None:
    """The ``spawn_model`` the config file names, or ``None`` when it names none.

    .. code-block:: toml

        spawn_model = "sonnet"   # or "haiku", "opus", ... ; "" = the account's default

    The model a spawn starts on when it names none (:func:`crowsnest.spawn.pick_model`).
    ``""`` restores the old behaviour: no ``--model``, so the session inherits whatever
    the account's settings say, which is the expensive model exactly when nobody chose.
    """
    data = _loaded(path)
    value = data.get(SPAWN_MODEL_KEY)
    if value is None:
        _refuse_a_misplaced_key(data, path, SPAWN_MODEL_KEY)
        return None
    if not isinstance(value, str):
        raise TypeError(
            f"{config_path(path)}: {SPAWN_MODEL_KEY} must be a string naming a model, "
            f"not {type(value).__name__} ({value!r})"
        )
    return value.strip()


def spawn_memory_max_setting(*, path: str | Path | None = None) -> str | None:
    """The ``spawn_memory_max`` the config file names, or ``None`` when it names none.

    .. code-block:: toml

        spawn_memory_max = "8G"   # each session and all it starts; "" = no limit

    The hard memory limit of a session started here that is given none
    (:func:`crowsnest.spawn.pick_memory_max`). It needs Linux's systemd.
    """
    from crowsnest.memlimit import parse_size

    data = _loaded(path)
    value = data.get(SPAWN_MEMORY_MAX_KEY)
    if value is None:
        _refuse_a_misplaced_key(data, path, SPAWN_MEMORY_MAX_KEY)
        return None
    if not isinstance(value, str):
        raise TypeError(
            f"{config_path(path)}: {SPAWN_MEMORY_MAX_KEY} must be a string such as "
            f'"8G", not {type(value).__name__} ({value!r})'
        )
    try:
        parse_size(value)
    except ValueError as exc:
        raise ValueError(f"{config_path(path)}: {SPAWN_MEMORY_MAX_KEY}: {exc}") from None
    return value.strip()


def root_bypass_ok_setting(*, path: str | Path | None = None) -> bool:
    """Whether the config file says the bypass flag works as root here (default ``False``).

    .. code-block:: toml

        claude_bin = "/usr/local/bin/claude-launcher"   # sets IS_SANDBOX=1 for root
        root_bypass_ok = true

    Claude Code refuses ``--dangerously-skip-permissions`` to root unless its own
    environment has ``IS_SANDBOX=1``. When this process's environment has it, crowsnest
    sees that for itself; a launcher that sets it only for the child is invisible from
    here, and this key is how a person says so (#161).
    """
    data = _loaded(path)
    value = data.get(ROOT_BYPASS_OK_KEY)
    if value is None:
        _refuse_a_misplaced_key(data, path, ROOT_BYPASS_OK_KEY)
        return False
    if not isinstance(value, bool):
        raise TypeError(
            f"{config_path(path)}: {ROOT_BYPASS_OK_KEY} must be true or false, "
            f"not {type(value).__name__} ({value!r})"
        )
    return value


def _refuse_a_misplaced_claude_bin(data: dict, path: str | Path | None) -> None:
    """Raise if ``claude_bin`` was written under a table (see :func:`_refuse_a_misplaced_key`)."""
    _refuse_a_misplaced_key(data, path, CLAUDE_BIN_KEY)


def _refuse_a_misplaced_key(data: dict, path: str | Path | None, top_key: str) -> None:
    """Raise if top-level ``top_key`` was written under a table: a ``[[homes]]`` entry, ``[attention]``.

    The easy mistake, and a silent one: TOML hands every key after a table header to
    that table, so a key like ``claude_bin`` added at the end of the file becomes a field of the
    last table -- read by nothing, reported by nothing, and the setting stays whatever
    it was. Cheaper to say so than to let someone re-read their own config file.
    """
    for key, value in data.items():
        entries = value if isinstance(value, list) else [value]
        for entry in entries:
            if not (isinstance(entry, dict) and top_key in entry):
                continue
            where = (
                f"[[{key}]] entry {entry.get('name', '?')!r}"
                if isinstance(value, list)
                else f"[{key}] table"
            )
            raise ValueError(
                f"{config_path(path)}: {top_key} is inside the {where}, where "
                f"it does nothing -- TOML gives every key after a table header to that "
                f"table. Move it above the first table header."
            )


#: The config table holding the attention settings.
ATTENTION_KEY = "attention"

#: The hour "this evening" lands on, local time. After it, the preset means tomorrow morning.
DFLT_EVENING_HOUR = 18

#: The hour "tomorrow morning" lands on, local time.
DFLT_MORNING_HOUR = 9

#: How often an item may be put off before the Later sheet offers Drop first.
DFLT_MAX_SNOOZES = 3

#: How long a seen item may wait on a person before the review band lists it.
DFLT_STALE_AFTER = timedelta(hours=24)

#: How long a working session may go without a material change before it counts as stuck.
DFLT_STUCK_AFTER = timedelta(hours=6)

_HOURS_IN_A_DAY = 24

#: A duration written as text: a number and one unit.
_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([mhd])\s*$")
_DURATION_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


@dataclass(frozen=True)
class AttentionSettings:
    """The ``[attention]`` table, validated. Every field has the default the research suggests.

    >>> AttentionSettings().evening_hour
    18
    >>> AttentionSettings(morning_hour=24)
    Traceback (most recent call last):
      ...
    ValueError: morning_hour must be a whole hour from 0 to 23, not 24
    """

    evening_hour: int = DFLT_EVENING_HOUR
    morning_hour: int = DFLT_MORNING_HOUR
    max_snoozes: int = DFLT_MAX_SNOOZES
    stale_after: timedelta = DFLT_STALE_AFTER
    stuck_after: timedelta = DFLT_STUCK_AFTER

    def __post_init__(self) -> None:
        """Refuse an hour of the day out of range and the other malformed attention settings."""
        for key in ("evening_hour", "morning_hour"):
            value = getattr(self, key)
            if not _is_int(value) or not 0 <= value < _HOURS_IN_A_DAY:
                raise ValueError(
                    f"{key} must be a whole hour from 0 to {_HOURS_IN_A_DAY - 1}, "
                    f"not {value!r}"
                )
        if not _is_int(self.max_snoozes) or self.max_snoozes < 1:
            raise ValueError(
                f"max_snoozes must be a whole number of at least 1, not {self.max_snoozes!r}"
            )
        for key in ("stale_after", "stuck_after"):
            value = getattr(self, key)
            if not isinstance(value, timedelta) or value <= timedelta(0):
                raise ValueError(f"{key} must be a positive duration, not {value!r}")


def _is_int(value: Any) -> bool:
    # `True` is an int to Python and a typo to a person writing `evening_hour = true`.
    return isinstance(value, int) and not isinstance(value, bool)


def duration(value: Any, *, key: str) -> timedelta:
    """A config duration: a number of hours, or text like ``"90m"``, ``"24h"``, ``"2d"``.

    >>> duration(24, key='x'), duration('90m', key='x')
    (datetime.timedelta(days=1), datetime.timedelta(seconds=5400))
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        amount, unit = value, "h"
    else:
        found = _DURATION.match(value) if isinstance(value, str) else None
        if not found:
            raise ValueError(
                f"{key} must be a number of hours or text like '90m', '24h' or '2d', "
                f"not {value!r}"
            )
        amount, unit = float(found.group(1)), found.group(2)
    # TOML has `inf` and `nan`, and timedelta raises OverflowError on a huge one.
    try:
        if not math.isfinite(amount):
            raise OverflowError
        return timedelta(**{_DURATION_UNITS[unit]: amount})
    except OverflowError:
        raise ValueError(f"{key} must be a finite duration, not {value!r}") from None


_duration = duration  # the older private name, kept for its callers


def attention_settings(*, path: str | Path | None = None) -> AttentionSettings:
    """The config file's ``[attention]`` table, or the defaults when it has none.

    Refuses a key it does not know rather than ignoring it: a misspelt ``evening_hours``
    that silently kept 18:00 would be found only by someone wondering why their evening
    starts at six.
    """
    file = config_path(path)
    table = _loaded(path).get(ATTENTION_KEY)
    if table is None:
        return AttentionSettings()
    if not isinstance(table, dict):
        # A config file is input; `crowsnest` reports bad input cleanly only as ValueError.
        raise ValueError(f"{file}: [{ATTENTION_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(AttentionSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{ATTENTION_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    values = dict(table)
    try:
        for key in ("stale_after", "stuck_after"):
            if key in values:
                values[key] = _duration(values[key], key=key)
        return AttentionSettings(**values)
    except ValueError as exc:
        raise ValueError(f"{file}: [{ATTENTION_KEY}] {exc}") from None


#: The config table saying how the report's rows are built.
REPORT_KEY = "report"


@dataclass(frozen=True)
class ReportSettings:
    """The ``[report]`` table, validated: how the report builds its rows, which the attention
    verbs and the watcher must build the same way (:class:`crowsnest.rows.RowContext`).

    >>> ReportSettings().ledger_dir is None
    True
    """

    ledger_dir: Path | None = None


def report_settings(*, path: str | Path | None = None) -> ReportSettings:
    """The config file's ``[report]`` table, or the defaults when it has none.

    .. code-block:: toml

        [report]
        ledger_dir = "~/sync/crowsnest/ledger"   # the ledgers rows are triaged from

    ``ledger_dir`` must be absolute or start with ``~``. A relative one would name a
    different directory for each command run from a different place -- the report from one,
    ``crowsnest watch`` from another -- which is the disagreement this setting exists to
    end. A key the table does not know is an error, as in ``[attention]``.
    """
    file = config_path(path)
    table = _loaded(path).get(REPORT_KEY)
    if table is None:
        return ReportSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{REPORT_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(ReportSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{REPORT_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    raw = table.get("ledger_dir")
    if raw is None:
        return ReportSettings()
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{file}: [{REPORT_KEY}] ledger_dir must be a path, not {raw!r}")
    found = Path(raw.strip()).expanduser()
    if not found.is_absolute():
        raise ValueError(
            f"{file}: [{REPORT_KEY}] ledger_dir must be absolute or start with ~, not "
            f"{raw!r}: a relative one names a different directory from every directory "
            f"a command runs in"
        )
    return ReportSettings(ledger_dir=found)


#: The config table for *Your questions* (#129).
QUESTIONS_KEY = "questions"


@dataclass(frozen=True)
class QuestionsSettings:
    """The config file's ``[questions]`` table (#129, #233).

    >>> QuestionsSettings().keep_days, QuestionsSettings().to
    (14.0, '')
    """

    #: How many days a question stays on the page.
    keep_days: float = 14.0
    #: Where the register's own page goes, as ``[publish] to`` is written; a directory
    #: (a trailing slash) gets ``questions.html``. Empty: the page is not sent. Like the
    #: report, it quotes what the sessions asked and answered, so it is a place only its
    #: owner can read.
    to: str = ""
    #: Whether to render a read-only page of each session that holds an answer probably
    #: unread (or a question put off to Later), and link each card to its turn (#235).
    #: Off until a destination and an address are named: a rendered session is the most
    #: private thing this package publishes.
    pages: bool = False
    #: Where the session pages go: a directory, as ``[publish] to`` is written (``host:dir/``
    #: or a local path), **a place only its owner can read**, never an artifact or a share.
    #: It is synced with deletion, and only its ``*.html`` files are touched.
    pages_to: str = ""
    #: The address that directory is served at (``/crowsnest/sessions/`` or an ``https://``
    #: address), which the cards' links are made from.
    pages_href: str = ""


def questions_settings(*, path: str | Path | None = None) -> QuestionsSettings:
    """The config file's ``[questions]`` table, or the defaults when it has none.

    .. code-block:: toml

        [questions]
        keep_days = 7
        to = "me@myserver:/srv/crowsnest/questions/"   # the register's own page

    A key the table does not know is an error.
    """
    file = config_path(path)
    table = _loaded(path).get(QUESTIONS_KEY)
    if table is None:
        return QuestionsSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{QUESTIONS_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(QuestionsSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{QUESTIONS_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    days = table.get("keep_days", QuestionsSettings.keep_days)
    if (
        isinstance(days, bool)
        or not isinstance(days, (int, float))
        or not MIN_KEEP_DAYS <= days <= MAX_KEEP_DAYS
    ):
        # `inf` or `1e12` would make every scan read every transcript ever written (#587)
        raise ValueError(
            f"{file}: [{QUESTIONS_KEY}] keep_days must be a positive number of days, "
            f"from {MIN_KEEP_DAYS} to {MAX_KEEP_DAYS}, not {days!r}"
        )
    to = table.get("to", QuestionsSettings.to)
    if not isinstance(to, str):
        raise ValueError(  # noqa: TRY004
            f"{file}: [{QUESTIONS_KEY}] to must be a string, not {to!r}"
        )
    texts = {}
    for key in ("pages_to", "pages_href"):
        value = table.get(key, "")
        if not isinstance(value, str):
            raise ValueError(  # noqa: TRY004
                f"{file}: [{QUESTIONS_KEY}] {key} must be a string, not {value!r}"
            )
        texts[key] = value.strip()
    pages = table.get("pages", False)
    if not isinstance(pages, bool):
        raise ValueError(  # noqa: TRY004
            f"{file}: [{QUESTIONS_KEY}] pages must be true or false, not {pages!r}"
        )
    if pages and not (texts["pages_to"] and texts["pages_href"]):
        raise ValueError(
            f"{file}: [{QUESTIONS_KEY}] pages = true needs pages_to (where the session "
            f"pages are sent: a place only you can read) and pages_href (the address "
            f"they are served at); a page of a whole session goes nowhere by default"
        )
    href = texts["pages_href"]
    if href and not (
        href.startswith("https://")
        or (href.startswith("/") and not href.startswith("//"))
    ):
        raise ValueError(
            f"{file}: [{QUESTIONS_KEY}] pages_href must be a path of the same site "
            f"(/path/) or an https address, not {href!r}: whole sessions are never "
            f"linked in the clear"
        )
    if texts["pages_to"].startswith("-"):
        raise ValueError(
            f"{file}: [{QUESTIONS_KEY}] pages_to must name a folder, not {texts['pages_to']!r}"
        )
    return QuestionsSettings(keep_days=float(days), to=to.strip(), pages=pages, **texts)


#: How many days ``[questions] keep_days`` may reach back (#587). A session may set it
#: (``configset.SAFE``), so the range is what costs the person nothing they would notice:
#: each day back is more transcripts read and more gists asked of a model, and less than
#: a day empties the register.
MIN_KEEP_DAYS, MAX_KEEP_DAYS = 1, 60


def question_keep_days(*, path: str | Path | None = None, dflt: float = 14.0) -> float:
    """How many days a question stays on the page: the ``[questions]`` table's
    ``keep_days``, else ``dflt``.

    .. code-block:: toml

        [questions]
        keep_days = 7
    """
    table = _loaded(path).get(QUESTIONS_KEY)
    if not isinstance(table, dict) or "keep_days" not in table:
        questions_settings(
            path=path
        )  # raises for a table that is not one, or has a bad key
        return dflt
    return questions_settings(path=path).keep_days


#: The config table naming the person's themes (:mod:`crowsnest.themes`).
THEMES_KEY = "themes"


def theme_table(*, path: str | Path | None = None) -> dict[str, list[str]]:
    """The config file's ``[themes]`` table: ``{theme: [repo, name, glob or org:, ...]}``.

    .. code-block:: toml

        [themes]
        video = ["acme/player", "encoder", "org:acme-media"]
        website = ["web/*"]

    Empty when there is none. A theme whose value is not a list of strings is an error.
    """
    file = config_path(path)
    table = _loaded(path).get(THEMES_KEY)
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{THEMES_KEY}] must be a table")  # noqa: TRY004
    found = {}
    for name, values in table.items():
        if not isinstance(values, list) or not all(
            isinstance(v, str) and v.strip() for v in values
        ):
            raise ValueError(
                f"{file}: [{THEMES_KEY}] {name} must be a list of repositories, names, "
                f"globs or org:<owner>, not {values!r}"
            )
        found[str(name)] = [v.strip() for v in values]
    return found


#: The config table saying where ``crowsnest publish`` sends the page.
PUBLISH_KEY = "publish"


@dataclass(frozen=True)
class PublishSettings:
    """The ``[publish]`` table, validated: where the page goes (:mod:`crowsnest.publish`).

    At most one of ``to`` and ``command``. Neither is fine until something publishes.

    >>> PublishSettings().to, PublishSettings().command
    ('', ())
    """

    to: str = ""
    command: tuple[str, ...] = ()
    console: str = ""
    refs: bool = False
    actions: bool = False
    owed: bool = False
    blocked: bool = False
    questions: bool = False
    #: A Check button on each Owed row (#512): needs ``owed`` and a console.
    owed_check: bool = False


def publish_settings(*, path: str | Path | None = None) -> PublishSettings:
    """The config file's ``[publish]`` table, or the defaults when it has none.

    .. code-block:: toml

        [publish]
        to = "me@myserver:/srv/crowsnest/index.html"   # or a local path
        # command = ["aws", "s3", "cp", "{page}", "s3://my-bucket/crowsnest.html"]
        # console = "/api/crowsnest"   # the page's own store: an interactive page
        # refs = true                  # ask GitHub (gh) what the references are now
        # actions = true               # write a generated action line per Needs-you item
        # owed = true                  # an Owed register: openloops' manual-task issues
        # blocked = true               # a Free to proceed register: issues whose blockers closed
        # owed_check = true            # a Check button per Owed row (held ask; needs owed, console)

    A key the table does not know is an error, as in ``[attention]``, and so is giving
    both: which one wins would be a guess.
    """
    file = config_path(path)
    table = _loaded(path).get(PUBLISH_KEY)
    if table is None:
        return PublishSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{PUBLISH_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(PublishSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{PUBLISH_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    to, command = table.get("to", ""), table.get("command", [])
    if not isinstance(to, str):
        raise ValueError(f"{file}: [{PUBLISH_KEY}] to must be a string, not {to!r}")  # noqa: TRY004
    if not (isinstance(command, list) and all(isinstance(a, str) for a in command)):
        raise ValueError(
            f"{file}: [{PUBLISH_KEY}] command must be a list of strings, not {command!r}"
        )
    if to.strip() and command:
        raise ValueError(f"{file}: [{PUBLISH_KEY}] gives both to and command; keep one")
    console = table.get("console", "")
    if not isinstance(console, str):
        raise ValueError(  # noqa: TRY004
            f"{file}: [{PUBLISH_KEY}] console must be a string, not {console!r}"
        )
    flags = {}
    for flag in ("refs", "actions", "owed", "blocked", "questions", "owed_check"):
        flags[flag] = table.get(flag, False)
        if not isinstance(flags[flag], bool):
            raise ValueError(  # noqa: TRY004
                f"{file}: [{PUBLISH_KEY}] {flag} must be true or false, not {flags[flag]!r}"
            )
    return PublishSettings(
        to=to.strip(), command=tuple(command), console=console.strip(), **flags
    )


#: The config table for the relations page (:mod:`crowsnest.relations_page`).
RELATIONS_KEY = "relations"

#: The lenses a relations page may open on (:data:`crowsnest.relations_page.ENTRIES`,
#: repeated here so that reading the config file does not import the page).
RELATIONS_ENTRIES = ("inbox", "map", "hybrid", "docket", "board")


@dataclass(frozen=True)
class RelationsSettings:
    """The ``[relations]`` table: whether ``crowsnest publish`` also sends the relations
    page, where, and how that page opens.

    >>> RelationsSettings().to, RelationsSettings().entry, RelationsSettings().since
    ('', 'inbox', '7d')
    """

    #: Where the relations page goes, as ``[publish] to`` is written. Empty (and no
    #: ``command``): not sent.
    to: str = ""
    #: What sends it instead, as ``[publish] command`` is written: argv, ``{page}`` the file.
    command: tuple[str, ...] = ()
    #: The lens it opens on.
    entry: str = "inbox"
    #: How far back the event log is read for who messaged whom.
    since: str = "7d"
    #: The page's title.
    title: str = "crowsnest"
    #: The address of the page with the full record of the owner's questions (the
    #: report's questions register), which the inbox links to under the unread answers:
    #: a page of the same site (``/all/#questions``) or a web address. Empty: no link.
    questions_page: str = ""
    #: Links to the owner's other pages, in the order written: ``(label, address)``.
    nav: tuple[tuple[str, str], ...] = ()
    #: Where the owner's phone board (openloops, ``openloops.board_server``) is mounted
    #: on the same site, such as ``/api/openloops``: the page's bar then links to the
    #: Pile app, with the count it reads from the board's ``pile.json``. Empty: no Pile.
    pile: str = ""
    #: The Pile app's address on the same site, such as ``/pile/``. Empty: the page the
    #: board's own app serves, ``<pile>/pile/``.
    pile_app: str = ""
    #: Where this machine's inbox goes for the other machines' pages
    #: (:mod:`crowsnest.inboxes`): a folder, local or ``[user@]host:path``, in which it
    #: writes ``<machine>.json``, or a file name ending in ``.json`` (``{machine}`` is
    #: replaced). Empty: not sent.
    share: str = ""
    #: The local folder the other machines' inboxes are in: the page then lists them
    #: too. Empty: this machine's inbox alone.
    inboxes: str = ""
    #: This machine's name on those pages. Empty: its short host name.
    machine: str = ""
    #: The folder, local or ``[user@]host:path``, that gets the log of each session for the
    #: page to load (:mod:`crowsnest.session_logs`). It holds what sessions told their
    #: owner, so it is a place only they can read, and one machine's own: its other
    #: ``log-*.json`` files are removed. Empty: none is made.
    logs_to: str = ""
    #: Where the page loads them from, a path on its own site (``/api/crowsnest/logs/``).
    #: Empty: the page offers no log.
    logs_href: str = ""


def is_same_site_path(value: str) -> bool:
    """Whether ``value`` is a path on this site (``/api/x``): no scheme, no host, no
    query, no fragment, nothing that climbs.

    >>> [is_same_site_path(a) for a in ("/api/openloops", "/a/b/")]
    [True, True]
    >>> [is_same_site_path(a) for a in ("//evil.example", "https://x", "/a/../b", "api", "/a?b", "/")]
    [False, False, False, False, False, False]
    """
    return (
        isinstance(value, str)
        and bool(re.fullmatch(r"(/[A-Za-z0-9_.~-]+)+/?", value))
        and ".." not in value.split("/")
    )


def is_page_address(value: str) -> bool:
    """Whether ``value`` is an address a page may link to: a path on the same site or
    an ``http(s)`` address. ``//host/...`` is another site written as a path, and is not.

    >>> [is_page_address(a) for a in ("/all/#questions", "https://example.org/q", "#top")]
    [True, True, True]
    >>> [is_page_address(a) for a in ("//evil.example/x", "javascript:alert(1)", "all/")]
    [False, False, False]
    """
    text = str(value or "").strip().lower()
    if text.startswith("//"):
        return False
    return text.startswith(("/", "./", "#", "http://", "https://"))


def relations_settings(*, path: str | Path | None = None) -> RelationsSettings:
    """The config file's ``[relations]`` table, or the defaults when it has none.

    .. code-block:: toml

        [relations]
        to = "me@myserver:/srv/crowsnest/relations.html"   # or a local path
        # command = ["aws", "s3", "cp", "{page}", "s3://my-bucket/relations.html"]  # instead of to
        entry = "inbox"        # what the page opens on: inbox, map or board
        since = "7d"           # how far back messages are read
        questions_page = "/all/#questions"   # the full record of your questions
        pile = "/api/openloops"   # the phone board's mount: the bar links to the Pile app
        pile_app = "/pile/"       # the Pile app's address (default: <pile>/pile/)
        share = "me@myserver:/srv/crowsnest-inboxes/"   # send this machine's inbox there
        inboxes = "/srv/crowsnest-inboxes"   # show the inboxes other machines sent here
        machine = "laptop"        # this machine's name on them (default: its host name)
        logs_to = "me@myserver:/srv/crowsnest/logs/"   # each session's log, for the page
        logs_href = "/api/crowsnest/logs/"             # and where the page loads it from

        [relations.nav]        # links the page shows to your other pages
        "Every session" = "/crowsnest/all/"
        "Notes" = "https://example.org/notes/"

    A key the table does not know is an error, as in ``[publish]``, and so is giving both
    ``to`` and ``command``. The page names sessions and folders and quotes what the sessions
    asked and answered, so either sends it to a place only its owner can read, as ``[publish]
    to`` is. A ``to`` that is the report's own is refused; a ``command`` cannot be checked,
    so it must name another file than the report's.
    """
    file = config_path(path)
    table = _loaded(path).get(RELATIONS_KEY)
    if table is None:
        return RelationsSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{RELATIONS_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(RelationsSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    texts = {}
    command = table.get("command", [])
    if not (isinstance(command, list) and all(isinstance(a, str) for a in command)):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] command must be a list of strings, not {command!r}"
        )
    for key in sorted(known - {"nav", "command"}):
        value = table.get(key, getattr(RelationsSettings, key))
        if not isinstance(value, str):
            raise ValueError(  # noqa: TRY004
                f"{file}: [{RELATIONS_KEY}] {key} must be a string, not {value!r}"
            )
        texts[key] = value.strip()
    if texts["to"] and command:
        raise ValueError(f"{file}: [{RELATIONS_KEY}] gives both to and command; keep one")
    if texts["entry"] not in RELATIONS_ENTRIES:
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] entry must be one of "
            f"{', '.join(RELATIONS_ENTRIES)}, not {texts['entry']!r}"
        )
    if texts["questions_page"] and not is_page_address(texts["questions_page"]):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] questions_page must be a page of the same site "
            f"(/path) or a web address (https://...), not {texts['questions_page']!r}"
        )
    if texts["pile"] and not is_same_site_path(texts["pile"]):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] pile must be a path on the same site where the "
            f"phone board is mounted (/api/openloops), not {texts['pile']!r}"
        )
    texts["pile"] = texts["pile"].rstrip("/")
    if texts["logs_href"] and not is_same_site_path(texts["logs_href"]):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] logs_href must be a path on the same site "
            f"(/api/crowsnest/logs/), not {texts['logs_href']!r}"
        )
    if texts["pile_app"] and not is_same_site_path(texts["pile_app"]):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] pile_app must be a path on the same site "
            f"(/pile/), not {texts['pile_app']!r}"
        )
    if texts["machine"] and not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", texts["machine"]
    ):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}] machine must be a short name of letters, digits, "
            f"dots, dashes and underscores, not {texts['machine']!r}"
        )
    nav = table.get("nav", {})
    if not isinstance(nav, dict) or not all(isinstance(v, str) for v in nav.values()):
        raise ValueError(
            f"{file}: [{RELATIONS_KEY}.nav] must be a table of label = address, not {nav!r}"
        )
    return RelationsSettings(
        **texts,
        command=tuple(command),
        nav=tuple((str(k), v.strip()) for k, v in nav.items()),
    )


#: The config file's table for the courier (:mod:`crowsnest.courier`).
COURIER_KEY = "courier"


#: Who wrote an intent, from its ``source`` field: a short lowercase name. The page stamps
#: :data:`CONSOLE_SOURCE`; a confined surface stamps its own (hatchway's claude.ai
#: connector passes ``--source claude-ai``), and the caller of that surface cannot change it.
SOURCE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

#: The source of an intent typed on the console page itself, by its owner.
CONSOLE_SOURCE = "console"

#: The sources whose intents ``deliver_intents`` posts straight to their session; every
#: other one, and an intent that names none, goes to the watching session first, which
#: reads it before any session acts on it.
DFLT_DELIVER_SOURCES = (CONSOLE_SOURCE,)


#: The longest a held message may wait for its tap, in hours.
MAX_APPROVE_HOURS = 168


@dataclass(frozen=True)
class CourierSettings:
    """The ``[courier]`` table: where the page's console store lives, for ``crowsnest courier``.

    ``remote`` is that store's root, ``[user@]host:path`` or a directory: the files the
    server's routes read and write, one JSON file per document.

    >>> CourierSettings().remote
    ''
    """

    remote: str = ""
    #: Post an ``ask``/``tell`` intent straight to the live session it names, through
    #: the switchboard, instead of handing every intent to the watching session (#200).
    deliver_intents: bool = False
    #: How long such an intent waits for a busy or waiting session before the watcher
    #: gets it after all.
    hold_minutes: float = 60.0
    #: The sources whose intents ``deliver_intents`` posts straight to their session
    #: (:data:`crowsnest.courier.DFLT_DELIVER_SOURCES`: the console page only). Any other,
    #: such as ``claude-ai``, goes to the watching session first.
    deliver_sources: tuple[str, ...] = DFLT_DELIVER_SOURCES
    #: The watching session, by exact name (first live one wins): what goes to the
    #: watching session is also posted to it through the switchboard, so it never waits
    #: for a ``crowsnest watch`` that is not running. Empty: the event log only.
    watcher: tuple[str, ...] = ()
    #: Append the registry's changes (started, exited, busy, idle, waiting, error) to
    #: the event log each tick (:func:`crowsnest.eventlog.record_changes`, #141).
    record_registry: bool = False
    #: The sources whose ``tell``/``ask`` is held for the owner's tap on the page, Approve
    #: or Decline, before any session sees it (#137); empty: none. It wins over
    #: ``deliver_sources`` and the watching session.
    approve_sources: tuple[str, ...] = ()
    #: How long a held message waits for that tap before it expires, never delivered.
    approve_hours: float = 12.0
    #: The page that shows the held message, which the push opens (a link to it: the
    #: console page's own address). Without one the push still goes, with no link.
    approve_url: str = ""
    #: The ntfy-style URL the push goes to, or ``keychain:SERVICE`` for a topic kept in
    #: the macOS Keychain; empty means ``[guard] notify``.
    approve_notify: str = ""
    #: Whether the push names the held message's target and the start of its text (and
    #: the outcome push its answer), so it can be decided from the lock screen. Off: the
    #: push says only that something waits. The push service (ntfy.sh) is a public relay
    #: whose topics are secret only by obscurity, so turning it on is the owner's choice.
    approve_reveal: bool = False
    #: The sources whose messages speak for the owner, because they come from the owner's
    #: own conversation (claude.ai's connector): delivered straight (list them in
    #: ``deliver_sources`` too) under the owner's note, after a screen that holds risky text
    #: for the page's Approve. Proven by the mark where ``owner_keys`` holds the source's
    #: key, else taken on the source alone. The courier cannot see whether the client asked
    #: the owner before sending: with the tool set to allow without asking, the mark, the
    #: screen and the hourly limit are what stand (README, "The trade").
    owner_sources: tuple[str, ...] = ()
    #: Whether ``owner_sources`` messages pass that screen first. Off: nothing from them is
    #: held, and the mark (where ``owner_keys`` holds the source's key), the per-hour limit
    #: and the target session's own permission rules are what stand. The owner's choice for voice, where a
    #: second tap on a page cannot be made.
    owner_screen: bool = True
    #: Each owner source's public key (#486), ``{claude-ai = "<32 bytes, base64>"}``: a
    #: message that claims such a source is the owner's only when its writer signed it
    #: (``crowsnest intent mark``); without a valid mark it goes to the watching session.
    #: A source with no key here is taken on its ``source`` field alone, as before.
    owner_keys: dict = field(default_factory=dict)
    #: The page's public key (#494), 32 bytes in base64: with one, an ``approve`` the courier
    #: acts on must carry the mark the page server made with its private key
    #: (``CROWSNEST_PAGE_KEY``), so a document any local process wrote cannot send a held
    #: message under the owner's note. Empty: an approve is taken on its ``source`` alone.
    page_key: str = ""
    #: This courier's name for marks (#510), e.g. ``"mac"``: with one, a
    #: mark (``owner_keys``, ``page_key``) counts only when its writer made it for this
    #: name (``crowsnest intent mark --dest``, ``$CROWSNEST_MARK_DEST`` for the page), so a
    #: mark made for another courier holding the same key cannot be replayed here. Empty:
    #: marks are checked as before, and one made for a name is refused.
    mark_destination: str = ""
    #: Whether a marked message whose text holds the owner's yes to a read-back
    #: (:mod:`crowsnest.readback`) goes under the yes note, which tells the session that
    #: yes is theirs for exactly the steps ``crowsnest intent verify`` lists, public and
    #: irreversible ones included, so it does not ask again. Off: such a message goes under
    #: the owner's note like any other marked one, with the verify line all the same. The
    #: mark proves the words, not that the owner heard them, so turning it on is the
    #: owner's choice. Off by default.
    read_back_yes: bool = False
    #: At most this many of a limited source's messages released in any minute (#290):
    #: the rest wait in the hourly limit's queue, oldest first. ``0``: off. A message held
    #: back waits rather than asking for a tap, so it protects a voice setup too, and it
    #: is what makes a high hourly limit (``crowsnest intent limit``) safe.
    burst_per_minute: int | dict = 0
    #: The per-session rule (#435), for every source the hourly limit queues: at most this
    #: many of its messages to one session in ``per_session_minutes`` (at most 60); the
    #: rest wait in the same queue. ``0``: off.
    per_session: int = 0
    per_session_minutes: float = 10.0
    #: At most this many sessions a minute that a limited source has not messaged in 30
    #: days; the rest wait, so a fan-out (one message to many sessions) is spread out.
    #: ``0``: off.
    new_sessions_per_minute: int = 0
    #: Hold the first message to such a new session for the owner's tap on the page
    #: instead (#445), counted in ``new_sessions_per_minute``, which must be on; only for
    #: ``owner_sources`` with ``owner_screen`` on (elsewhere no tap can be made, and the
    #: message waits as before). A further message to that session waits for the tap,
    #: and an approved session is known afterwards. Off by default.
    new_sessions_tap: bool = False
    #: Ask a model to look at each owner-source message the deterministic screen let
    #: through (#434), and hold it for the owner's tap unless the model says ``ok``. It can
    #: only tighten, and is useful only where a hold can be tapped, so it is ignored with
    #: ``owner_screen = false``. Off by default.
    model_screen: bool = False
    #: The homes on other machines whose sessions the courier delivers to (#284): a home's
    #: name (a ``[[homes]]`` entry with ``remote = true``) to the ssh destination of its
    #: machine (``[user@]host`` or an alias). Empty: nothing crosses machines, and a message
    #: for a session there goes to the watching session, as before.
    deliver_hosts: dict = field(default_factory=dict)
    #: The ``crowsnest`` the far side runs (``crowsnest post``): a bare name its ``PATH``
    #: finds, or an absolute path, since a non-interactive ssh shell may set no ``PATH``.
    deliver_command: str = "crowsnest"
    #: Seconds between the checks of a long-running ``crowsnest courier`` (#328): it ticks
    #: when the store holds something new, else about once a minute. ``0``: off, one tick
    #: per call, as a scheduler runs it.
    every: float = 0.0
    #: Held actions (``[courier.actions]``): a name to the command and arguments the
    #: courier runs, with the key added last and the text on stdin, when the owner
    #: approves an ``action`` held under that name (:func:`crowsnest.intents.hold_action`).
    #: Only this table names a command; a document names only one of its names. Empty
    #: (the default): no action can be held or run.
    actions: dict = field(default_factory=dict)
    #: Seconds an approved action's command may run before its process group is killed
    #: (and its outcome, unknown, is tried again on a later tick).
    action_timeout: float = 60.0
    #: A local store whose held actions this machine's courier carries, after its tick
    #: on ``remote``, in an actions-only pass (``""``: it carries them in ``remote``):
    #: the store the owner's Approvals reads, when this machine is where its files live
    #: and another machine's courier carries its messages.
    actions_store: str = ""


#: The config table holding ``crowsnest watch``'s selection (#141).
WATCH_KEY = "watch"


@dataclass(frozen=True)
class WatchSettings:
    """The ``[watch]`` table, validated: which kinds ``crowsnest watch`` prints
    (``None``: all) and which sessions it never mentions.

    >>> WatchSettings().kinds is None
    True
    """

    kinds: frozenset[str] | None = None
    mute: frozenset[str] = frozenset()
    #: Patterns (``re``) a printed line must not match, and of which it must match one
    #: when any is given (#627): what a lookout's ``grep -E -f`` did.
    drop: tuple[str, ...] = ()
    keep: tuple[str, ...] = ()


def watch_settings(*, path: str | Path | None = None) -> WatchSettings:
    """The config file's ``[watch]`` table, or the defaults (everything) when it has none.

    .. code-block:: toml

        [watch]
        kinds = "loud"            # or a list: ["waiting", "error", "stopped"]; "all"
        mute = ["noisy-sweep"]    # session names, or name@home
        drop = ["\\*\\*idle\\*\\*"]   # patterns a printed line must not match
        keep = []                 # patterns it must match one of (empty: any)

    ``kinds`` takes the names :func:`crowsnest.watch.kinds_of` knows; an unknown one, or
    a key the table does not know, is an error, as in ``[attention]``.
    """
    from crowsnest.watch import kinds_of

    file = config_path(path)
    table = _loaded(path).get(WATCH_KEY)
    if table is None:
        return WatchSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{WATCH_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(WatchSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{WATCH_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    mute = table.get("mute", [])
    if not isinstance(mute, list) or not all(isinstance(m, str) for m in mute):
        raise ValueError(f"{file}: [{WATCH_KEY}] mute must be a list of session names")
    try:
        kinds = kinds_of(table.get("kinds"))
    except ValueError as exc:
        raise ValueError(f"{file}: [{WATCH_KEY}] {exc}") from None
    patterns = {}
    for key in ("drop", "keep"):
        given = table.get(key, [])
        if not isinstance(given, list) or not all(isinstance(p, str) for p in given):
            raise ValueError(f"{file}: [{WATCH_KEY}] {key} must be a list of patterns")
        for pattern in given:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(
                    f"{file}: [{WATCH_KEY}] {key} pattern {pattern!r}: {exc}"
                ) from None
        patterns[key] = tuple(given)
    return WatchSettings(kinds=kinds, mute=frozenset(m.strip() for m in mute), **patterns)


def courier_settings(*, path: str | Path | None = None) -> CourierSettings:
    """The config file's ``[courier]`` table, or the defaults when it has none.

    .. code-block:: toml

        [courier]
        remote = "me@myserver:/srv/crowsnest/db"   # or a local directory
        deliver_intents = true   # ask/tell intents go to their session, not the watcher
        hold_minutes = 60        # how long one waits for a busy session first
        deliver_sources = ["console"]   # whose intents skip the watching session
        watcher = ["cn"]         # the watching session, posted to, not only logged for
        record_registry = true   # write the registry's changes to the event log
        approve_sources = ["claude-ai"]   # held for a tap on the page (#137)
        approve_hours = 12       # ... expiring undelivered after this long
        approve_url = "https://example.com/crowsnest/"   # what the push opens
        approve_notify = ""      # ntfy URL or keychain:SERVICE; empty: the [guard] notify one
        approve_reveal = false   # the push names the target and the text's start
        owner_sources = []       # e.g. ["claude-ai"]: its messages are the owner's words
        owner_screen = true      # false: their card is the only yes, nothing held
        owner_keys = {}          # e.g. {claude-ai = "<public key>"}: needs its mark (#486)
        page_key = ""            # the page server's public key: an approve needs its mark (#494)
        mark_destination = ""    # e.g. "mac": a mark counts only when made for this name
        read_back_yes = false    # true: a marked read-back is the owner's yes (readback)
        burst_per_minute = 0     # e.g. 3, or {claude-ai = 3}: past it, a limited source waits (#290)
        per_session = 0          # e.g. 3: at most that many to one session in ... (#435)
        per_session_minutes = 10 # ... this many minutes (at most 60)
        new_sessions_per_minute = 0   # e.g. 1: a fan-out to new sessions is spread out
        new_sessions_tap = false # true: a new session's first message waits for your tap (#445)
        model_screen = false     # true: a model also looks at owner-source text; holds unless ok (#434)
        deliver_hosts = {}       # e.g. {server = "ssh-alias"}: remote homes reached (#284)
        deliver_command = "crowsnest"   # the far side's, a bare name or an absolute path
        every = 10               # seconds: run `crowsnest courier` as one long job (#328)

        action_timeout = 60      # seconds a held action's command may run, at most 120
        actions_store = "/srv/console-db"   # a local store whose held actions this courier
                                 # carries (another machine's courier carries its messages)

        [courier.actions]        # held actions: run only on the owner's Approve; needs page_key
        post = ["/usr/local/bin/sometool", "release"]   # runs it with KEY last, text on stdin

    Delivery and recording are off by default, so a table that says only ``remote``
    behaves as it did before they existed. ``deliver_sources`` names sources as
    :data:`crowsnest.courier.SOURCE` spells them.
    """
    got = _typed_table(path, COURIER_KEY, CourierSettings)
    bad = [s for s in got.deliver_sources if not SOURCE.match(s)]
    if bad:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] deliver_sources has "
            f"{', '.join(map(repr, bad))}, not a source name"
        )
    if not 0 < got.approve_hours <= MAX_APPROVE_HOURS:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] approve_hours is at most "
            f"{MAX_APPROVE_HOURS} (a week) and above zero, not {got.approve_hours}"
        )
    bad = [s for s in got.owner_sources if not SOURCE.match(s)]
    if bad:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] owner_sources has "
            f"{', '.join(map(repr, bad))}, not a source name"
        )
    stray = [s for s in got.owner_sources if s not in got.deliver_sources]
    if stray:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] owner_sources {stray} must also be "
            "in deliver_sources, or their messages go to the watching session"
        )
    keys = got.owner_keys
    if not isinstance(keys, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in keys.items()
    ):
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] owner_keys maps a source to its "
            "public key, both text"
        )
    stray = sorted(set(keys) - set(got.owner_sources))
    if stray:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] owner_keys names {stray}, not in "
            "owner_sources: a key proves an owner source only"
        )
    for source, key in keys.items():
        from crowsnest.ownermark import key_bytes

        try:
            key_bytes(key, "a public key")
        except ValueError as exc:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] owner_keys {source}: {exc}"
            ) from None
    if got.page_key:
        from crowsnest.ownermark import key_bytes

        try:
            key_bytes(got.page_key, "a public key")
        except (ValueError, TypeError) as exc:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] page_key: {exc}"
            ) from None
    if got.mark_destination:
        from crowsnest.ownermark import destination

        try:
            destination(got.mark_destination)
        except ValueError as exc:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] mark_destination: {exc}"
            ) from None
    both = [s for s in got.owner_sources if s in got.approve_sources]
    if both:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] {both} is in both owner_sources and "
            "approve_sources: choose one (approve_sources holds every message)"
        )
    bad = [s for s in got.approve_sources if not SOURCE.match(s)]
    if bad:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] approve_sources has "
            f"{', '.join(map(repr, bad))}, not a source name"
        )
    from crowsnest.intents import MAX_LIMIT

    burst = got.burst_per_minute
    entries = burst.values() if isinstance(burst, dict) else (burst,)
    if not all(
        isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_LIMIT
        for n in entries
    ) or (isinstance(burst, dict) and not all(isinstance(k, str) for k in burst)):
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] burst_per_minute is 0 (off) to "
            f"{MAX_LIMIT}, or a table of source = that (``*`` for the others), "
            f"not {burst}"
        )
    from crowsnest.courier import check_per_session

    try:
        check_per_session(
            got.per_session,
            # the window matters only while the per-session count is on
            minutes=got.per_session_minutes if got.per_session else 10,
            new_per_minute=got.new_sessions_per_minute,
            tap_new=got.new_sessions_tap,
        )
    except ValueError as exc:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] per_session, per_session_minutes, "
            f"new_sessions_per_minute, new_sessions_tap: {exc}"
        ) from None
    if got.deliver_hosts:
        from crowsnest.switchboard import via_hosts

        try:
            via_hosts(got.deliver_hosts, command=got.deliver_command)
        except ValueError as exc:
            raise ValueError(f"{config_path(path)}: [{COURIER_KEY}] {exc}") from None
        every = homes(path=path)
        remote = {h.name for h in every if h.remote}
        stray = sorted(set(got.deliver_hosts) - remote)
        if stray:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] deliver_hosts names {stray}, not "
                "a [[homes]] entry with remote = true (a synced copy of another machine)"
            )
        # A name is matched by name, and a local home may share it (#452): its sessions
        # would then be sent over ssh, past their own inbound check.
        shared = sorted(set(got.deliver_hosts) & {h.name for h in every if not h.remote})
        if shared:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] deliver_hosts names {shared}, "
                "which a local home is also called: give the remote home its own name"
            )
    else:
        from crowsnest.switchboard import FAR_COMMAND

        if not FAR_COMMAND.fullmatch(
            got.deliver_command
        ) or got.deliver_command.startswith("-"):
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] deliver_command "
                f"{got.deliver_command!r} is not a command: a bare name or an absolute path"
            )
    from crowsnest import courier as _courier

    try:
        actions = _courier.check_actions(got.actions)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{config_path(path)}: [{COURIER_KEY}] {exc}") from None
    if actions and not _courier.actions_supported():
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}.actions]: {_courier.ACTIONS_POSIX_ONLY}"
        )
    if got.actions_store:
        if not _courier.actions_supported():
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] actions_store: "
                f"{_courier.ACTIONS_POSIX_ONLY}"
            )
        if _courier.is_remote(got.actions_store) or "://" in got.actions_store:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] actions_store is a local path, not "
                f"{got.actions_store!r}: an action's key and its command are on this "
                "machine"
            )
        if not Path(got.actions_store).expanduser().is_absolute():
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] actions_store is an absolute "
                f"path, not {got.actions_store!r}"
            )
        if got.remote and _courier.store_key(got.remote) == _courier.store_key(
            got.actions_store
        ):
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] actions_store is the store "
                "remote already names: leave actions_store out to carry its actions "
                "with its messages"
            )
        if not got.page_key:
            raise ValueError(
                f"{config_path(path)}: [{COURIER_KEY}] actions_store needs "
                f"[{COURIER_KEY}] page_key, as [{COURIER_KEY}.actions] does"
            )
    if actions and not got.page_key:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}.actions] needs [{COURIER_KEY}] page_key: "
            "without the page's mark an approve is taken on its source field, which any "
            "local process can write"
        )
    from crowsnest.courier import MAX_ACTION_TIMEOUT_S

    if not got.action_timeout <= MAX_ACTION_TIMEOUT_S:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] action_timeout is above 0 and at most "
            f"{MAX_ACTION_TIMEOUT_S:g} seconds (the tick's time for actions), not "
            f"{got.action_timeout}"
        )
    blank = [w for w in got.watcher if not w.strip()]
    if blank:
        raise ValueError(
            f"{config_path(path)}: [{COURIER_KEY}] watcher has an empty name"
        )
    return replace(
        got,
        remote=got.remote.strip(),
        watcher=tuple(w.strip() for w in got.watcher),
        approve_url=got.approve_url.strip(),
        approve_notify=got.approve_notify.strip(),
        actions=actions,
    )


#: Fields that take a whole number or a table of them (``burst_per_minute``, #435).
TABLE_TOO = frozenset({"burst_per_minute"})


def _typed_table(path: str | Path | None, key: str, cls: type) -> Any:
    """The ``[key]`` table read into ``cls``, every value checked against its default's type
    (a float must also be positive); an unknown key is an error."""
    return _typed_values(config_path(path), key, _loaded(path).get(key), cls)


def _typed_values(file: Path, key: str, table: Any, cls: type) -> Any:
    """``table`` (the ``[key]`` table of ``file``, or ``None``) read into ``cls``."""
    if table is None:
        return cls()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{key}] must be a table")  # noqa: TRY004
    known = {f.name: f for f in fields(cls)}
    unknown = sorted(set(table) - set(known))
    if unknown:
        raise ValueError(
            f"{file}: [{key}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    values = {}
    for name, value in table.items():
        wanted = type(getattr(cls(), name))
        if name in TABLE_TOO and isinstance(value, dict):
            wanted = dict  # a whole number, or a ``{source = n}`` table
        if wanted is float and _is_int(value):
            value = float(value)
        if wanted is tuple and isinstance(value, list):
            if not all(isinstance(v, str) for v in value):
                raise ValueError(f"{file}: [{key}] {name} must be a list of strings")
            value = tuple(value)
        if type(value) is not wanted:
            raise ValueError(
                f"{file}: [{key}] {name} must be a {wanted.__name__}, not {value!r}"
            )
        if wanted is float and (value <= 0 or not math.isfinite(value)):
            # `inf` passes `> 0` and then overflows whatever takes it (#587)
            raise ValueError(
                f"{file}: [{key}] {name} must be a positive, finite number, not {value!r}"
            )
        values[name] = value
    try:
        return cls(**values)
    except ValueError as exc:
        raise ValueError(f"{file}: [{key}] {exc}") from None


#: The config file's table for the weekly-usage pace guard (:mod:`crowsnest.pace`, #249).
PACE_KEY = "pace"


@dataclass(frozen=True)
class PaceSettings:
    """The ``[pace]`` table: the even line a week's usage is held to, and which lanes it may pause.

    ``act`` is what ``crowsnest pace`` does about an account over its line: ``"report"``
    (the default) only says, ``"apply"`` messages the idle lanes. ``target`` is the usage
    to reach at the reset and ``reserve`` the points kept for the owner's own sessions, so
    the line runs from 0 at the week's start to ``target - reserve`` at ``resets_at``.
    ``ahead`` is how many points over the line pauses the lanes and ``resume`` how many
    under it (or a new week) lets them go on. ``lanes`` are fnmatch patterns of session
    names the guard may message: none, none touched.

    >>> PaceSettings().act, PaceSettings().lanes
    ('report', ())
    """

    act: str = "report"
    target: float = 95.0
    reserve: float = 5.0
    ahead: float = 3.0
    resume: float = 1.5
    week_hours: float = 168.0
    lanes: tuple[str, ...] = ()


def pace_settings(*, path: str | Path | None = None) -> PaceSettings:
    """The config file's ``[pace]`` table, or the defaults when it has none.

    .. code-block:: toml

        [pace]
        act = "report"       # "apply": message the idle lanes of an account over its line
        target = 95          # usage wanted at the reset
        reserve = 5          # points kept for your own sessions
        ahead = 3            # points over the line that pause the lanes
        resume = 1.5         # points under it that let them go on
        lanes = ["burn-*"]   # names of the sessions the guard may message
    """
    got = _typed_table(path, PACE_KEY, PaceSettings)
    if got.act not in ("report", "apply"):
        raise ValueError(f"[{PACE_KEY}] act must be 'report' or 'apply', not {got.act!r}")
    return got


#: The config file's table for the early conflict warning (:mod:`crowsnest.conflictwarn`).
CONFLICT_WARN_KEY = "conflict_warn"


@dataclass(frozen=True)
class ConflictWarnSettings:
    """The ``[conflict_warn]`` table: which repositories warn when a change opens (#305).

    ``repos`` lists ``owner/name`` patterns (``fnmatch``: ``owner/*``, or ``*`` for every
    repository). Empty, the default, is off: nothing is checked and nobody is told.
    ``on_push`` also checks when a branch with an open PR is pushed again. ``tell_owners``
    tells the live session working on the other change, as well as the one that opened
    this one.

    >>> ConflictWarnSettings().repos, ConflictWarnSettings().on_push
    ((), True)
    """

    repos: tuple = ()
    on_push: bool = True
    tell_owners: bool = True


def conflict_warn_settings(*, path: str | Path | None = None) -> ConflictWarnSettings:
    """The config file's ``[conflict_warn]`` table, or the defaults (off).

    .. code-block:: toml

        [conflict_warn]
        repos = ["me/busy-app", "me/other-app"]
    """
    return _typed_table(path, CONFLICT_WARN_KEY, ConflictWarnSettings)


#: The config file's table for the event log's lines (:mod:`crowsnest.cloudevent`).
EVENT_LOG_KEY = "event_log"


@dataclass(frozen=True)
class EventLogSettings:
    """The ``[event_log]`` table: how a line is written (#180). ``cloudevents``, off by
    default, writes each as a CloudEvent; readers take both.

    >>> EventLogSettings()
    EventLogSettings(cloudevents=False)
    """

    cloudevents: bool = False


def event_log_settings(*, path: str | Path | None = None) -> EventLogSettings:
    """The config file's ``[event_log]`` table, or the defaults.

    .. code-block:: toml

        [event_log]
        cloudevents = true   # first restart every running `crowsnest watch`, and any program importing it
    """
    return _typed_table(path, EVENT_LOG_KEY, EventLogSettings)


#: The config file's table for the push when a session waits (:mod:`crowsnest.waitpush`).
WAIT_PUSH_KEY = "wait_push"


@dataclass(frozen=True)
class WaitPushSettings:
    """The ``[wait_push]`` table: push when a session starts waiting for its person (#650).

    Off by default. ``notify`` is where to (an ntfy URL or ``keychain:SERVICE``); empty,
    the ``[guard] notify`` one.

    >>> WaitPushSettings()
    WaitPushSettings(enabled=False, notify='')
    """

    enabled: bool = False
    notify: str = ""


def wait_push_settings(*, path: str | Path | None = None) -> WaitPushSettings:
    """The config file's ``[wait_push]`` table, or the defaults (off).

    .. code-block:: toml

        [wait_push]
        enabled = true
        notify = "https://ntfy.sh/<topic>"  # default: the [guard] notify one
    """
    return _typed_table(path, WAIT_PUSH_KEY, WaitPushSettings)


#: The config file's table for claims on GitHub (:mod:`crowsnest.ghclaims`).
GH_CLAIMS_KEY = "gh_claims"


@dataclass(frozen=True)
class GhClaimsSettings:
    """The ``[gh_claims]`` table: where a session's claim on an issue is posted (ADR 0002).

    ``repos`` lists ``owner/name`` patterns (``fnmatch``) a claim may be posted on;
    ``never`` lists those it may not, whatever ``repos`` says (team repositories, a
    client's). Empty ``repos``, the default, posts nowhere: a claim is then kept on this
    machine only. ``hours`` is how long a claim lasts unless renewed.

    ``resolver`` is a URL with ``{session}`` behind the owner's own login (the crow's nest
    server's ``/claims/{session}``): every claim comment links to it beside the session
    id, and ``crowsnest publish`` pushes a card per claiming session for it to show
    (``cards_to``, default: a ``claims/`` folder beside the published page; one folder per
    machine, since each run replaces the cards in it). Empty, the default: no link and no
    cards. Update crowsnest on a machine before adding these keys to its config: an older
    one refuses a key it does not know.

    >>> GhClaimsSettings().repos, GhClaimsSettings().hours, GhClaimsSettings().resolver
    ((), 24.0, '')
    """

    repos: tuple = ()
    never: tuple = ()
    hours: float = 24.0
    resolver: str = ""
    cards_to: str = ""


def gh_claims_settings(*, path: str | Path | None = None) -> GhClaimsSettings:
    """The config file's ``[gh_claims]`` table, or the defaults (nothing posted).

    .. code-block:: toml

        [gh_claims]
        repos = ["me/*", "my-org/*"]
        never = ["my-org/shared-with-a-client"]
        resolver = "https://example.org/api/crowsnest/claims/{session}"
    """
    found = _typed_table(path, GH_CLAIMS_KEY, GhClaimsSettings)
    if found.resolver:
        from crowsnest.ghclaims import resolver_url

        if not resolver_url(found.resolver, "0000-session"):
            # Dropped, not raised: the link is a convenience, and a typo here must not
            # stop claims being released or renewed (the tick reads this table).
            warnings.warn(
                f"[{GH_CLAIMS_KEY}] resolver must be an https URL with {{session}} in it, "
                f"e.g. https://example.org/api/crowsnest/claims/{{session}}; ignoring "
                f"{found.resolver!r}",
                stacklevel=2,
            )
            found = replace(found, resolver="")
    return found


#: The config file's table for the overlap check at dispatch (:mod:`crowsnest.overlap`).
DISPATCH_OVERLAP_KEY = "dispatch_overlap"


@dataclass(frozen=True)
class DispatchOverlapSettings:
    """The ``[dispatch_overlap]`` table: advice on work in flight when work is handed out (#306).

    ``enabled``, the default, checks every ``crowsnest spawn`` whose brief names files
    (or ``--touches`` declares them); a brief that names none costs nothing. The check is
    advice on the dispatch line, never a refusal. ``fetch`` makes ``spawn`` bring the open
    changes' heads into the clone first; off by default, since that writes refs in a
    checkout another session may be using, so a head not already there is not compared
    (``crowsnest overlap`` always fetches). ``budget`` is the seconds the check may take.

    >>> DispatchOverlapSettings().enabled, DispatchOverlapSettings().fetch
    (True, False)
    """

    enabled: bool = True
    fetch: bool = False
    budget: float = 20.0

    def __post_init__(self) -> None:
        if not MIN_OVERLAP_BUDGET <= self.budget <= MAX_OVERLAP_BUDGET:
            raise ValueError(
                f"budget must be a positive number of seconds, from "
                f"{MIN_OVERLAP_BUDGET:g} to {MAX_OVERLAP_BUDGET:g}, not {self.budget!r}"
            )


#: How long the dispatch overlap check may take, in seconds (#587). It runs after a
#: spawn and before `crowsnest spawn` prints the session's row, so past about a minute a
#: dispatcher's tool call can time out and lose that row; under a second, the check
#: gives no advice. A session may set it (``configset.SAFE``).
MIN_OVERLAP_BUDGET, MAX_OVERLAP_BUDGET = 1.0, 60.0


def dispatch_overlap_settings(
    *, path: str | Path | None = None
) -> DispatchOverlapSettings:
    """The config file's ``[dispatch_overlap]`` table, or the defaults (on, no fetch).

    .. code-block:: toml

        [dispatch_overlap]
        enabled = false
    """
    return _typed_table(path, DISPATCH_OVERLAP_KEY, DispatchOverlapSettings)


#: The config file's table for landing in order across repositories (:mod:`crowsnest.dependsguard`).
DEPENDS_ON_KEY = "depends_on"


@dataclass(frozen=True)
class DependsOnSettings:
    """The ``[depends_on]`` table: refuse a merge whose ``Depends-On`` changes are not in (#309).

    ``enabled``, the default, checks every ``gh pr merge`` and every merge through the
    GitHub connector: a PR that declares no dependency costs one ``gh pr view`` and
    passes. False turns the check off on this machine.

    >>> DependsOnSettings().enabled
    True
    """

    enabled: bool = True


def depends_on_settings(*, path: str | Path | None = None) -> DependsOnSettings:
    """The config file's ``[depends_on]`` table, or the defaults (on).

    .. code-block:: toml

        [depends_on]
        enabled = false
    """
    return _typed_table(path, DEPENDS_ON_KEY, DependsOnSettings)


#: The config file's table for commands a session is told to put in a script
#: (:mod:`crowsnest.plaincommand`).
PLAIN_COMMANDS_KEY = "plain_commands"


#: What ``[plain_commands] sessions`` may say.
PLAIN_COMMANDS_IN = ("none", "spawned", "all")


@dataclass(frozen=True)
class PlainCommandSettings:
    """The ``[plain_commands]`` table: in which ``sessions`` a command may be refused, and
    which rules of :data:`crowsnest.plaincommand.RULES` are left out (``allow``).

    ``sessions`` is ``"none"`` (the default: ``crowsnest init --hooks`` does not register
    the hook, and one that is registered refuses nothing), ``"spawned"`` (those crowsnest
    started) or ``"all"``.

    >>> PlainCommandSettings()
    PlainCommandSettings(sessions='none', allow=('any-heredoc',))
    >>> PlainCommandSettings(sessions="some")
    Traceback (most recent call last):
        ...
    ValueError: sessions must be one of none, spawned, all, not 'some'
    """

    sessions: str = "none"
    allow: tuple[str, ...] = ("any-heredoc",)

    def __post_init__(self):
        if self.sessions not in PLAIN_COMMANDS_IN:
            raise ValueError(
                f"sessions must be one of {', '.join(PLAIN_COMMANDS_IN)}, "
                f"not {self.sessions!r}"
            )


def plain_command_settings(*, path: str | Path | None = None) -> PlainCommandSettings:
    """The config file's ``[plain_commands]`` table, or the defaults.

    .. code-block:: toml

        [plain_commands]
        sessions = "spawned"
        allow = ["any-heredoc", "sed"]
    """
    return _typed_table(path, PLAIN_COMMANDS_KEY, PlainCommandSettings)


#: The config file's table for what a finished session may still owe (:mod:`crowsnest.closeout`).
CLOSEOUT_KEY = "closeout"


@dataclass(frozen=True)
class CloseoutSettings:
    """The ``[closeout]`` table: the steps ``close --finished`` shows beside a session.

    ``handoff_labels`` are the labels that hand an open issue to someone, so it is not the
    session's to close; ``deploy_records`` the files saying what each app's last deploy
    held (none: deploys are not looked at); ``trackers`` the repositories, besides the
    app's own, whose ``needs-deploy`` issues count. False in ``enabled`` shows nothing.

    >>> CloseoutSettings().enabled, CloseoutSettings().deploy_records
    (True, ())
    """

    enabled: bool = True
    handoff_labels: tuple[str, ...] = ("manual-task", "needs-deploy", "icebox")
    deploy_records: tuple[str, ...] = ()
    trackers: tuple[str, ...] = ()


def closeout_settings(*, path: str | Path | None = None) -> CloseoutSettings:
    """The config file's ``[closeout]`` table, or the defaults.

    .. code-block:: toml

        [closeout]
        deploy_records = ["~/platform/deploy.lock", "~/platform/deploy_locks/*.lock"]
        trackers = ["me/chores"]
    """
    return _typed_table(path, CLOSEOUT_KEY, CloseoutSettings)


#: The config file's table for the standing lander (:mod:`crowsnest.lander`, #304).
LANDER_KEY = "lander"


@dataclass(frozen=True)
class LanderSettings:
    """One repository's ``[lander."owner/name"]`` table: how this machine's lander lands it.

    The table says *how*; whether the repository lands through the lander at all is
    the repository's own switch, read from the forge (:func:`crowsnest.lander.enrolled`),
    so every machine a session runs on sees the same answer.

    ``checkout`` is a local clone (worktrees are made off it, nothing is checked out in
    it); ``validate`` the command that gates a merged tree, run in a worktree;
    ``narrow`` a command template rerunning only what failed (``{tests}``, ``{files}``),
    which lets a failed batch be narrowed to its failing tests (i2mint/mergeset#72).
    ``batch`` is how many changes one run validates together; ``0`` takes every ready
    change, so the whole pending set is validated first and mergeset searches inside it
    only when it fails (its search is recursive halving). A cap of about 1/sqrt(p) for a
    failure rate p (4 at p = 6-10%) pays only when failing runs cost as much as passing
    ones; with ``fail_first`` a failing set ends in minutes. ``fail_first`` runs, before
    each set's full gate, the tests mergeset's failure history predicts for it
    (``narrow`` is the template it runs them with); ``risk = "history"`` runs changes
    with a bad record alone first and splits a failing set riskiest first;
    ``decompose = false`` validates the whole batch before any file-overlap component
    (i2mint/mergeset fail-first). ``setup`` (with ``setup_fingerprint``, files such as
    ``package-lock.json``) makes the gate two stages, the install skipped while those
    files are unchanged, so a probe never runs on stale dependencies.
    A batch smaller than ``min_batch`` waits, up to
    ``wait_minutes`` for its oldest change, for others to join. ``interval_minutes`` is
    how often the tick is scheduled (the queue status reads as stopped after three);
    ``max_evaluations`` bounds the validation runs one tick may spend; ``max_load`` (0:
    off) holds a batch while the machine's one-minute load average is above it, since a
    gate on a loaded machine fails on timing tests. ``timeout_minutes`` bounds one gate
    run and ``tick_minutes`` (0: ``timeout_minutes`` for each of its ``max_evaluations +
    1`` runs) the time a tick may keep starting them; both it and ``max_load`` are checked before every run, and a tick past either
    stops before its next run, lands nothing and gates the batch again next tick. ``worktree`` is the folder validation
    reuses (default under the data directory), so dependencies install once.
    ``retries`` reruns a failing validation that many times before believing it: a
    gate with timing tests fails on a loaded machine, and a change sent back for a
    flake is the lander's expensive error (measured on the pilot: a README-only
    change failed a UI timing test at a load average of 25). The label
    that hands a change off is not here: it is the protocol between machines
    (:data:`crowsnest.lander.LABEL`).
    ``tmpdir`` is the ``TMPDIR`` a gate run gets, used as it is and never emptied; by
    default a folder of the lander's own on disk, emptied as each run starts, where the
    system's temporary folder is held in memory, and the system's elsewhere.
    ``min_free_gb`` (0: off) holds the batch while the disk under the worktree or the
    temporary folder has less room (#717).

    >>> s = LanderSettings(); s.batch, s.landing
    (4, 'squash')
    """

    checkout: str = ""
    validate: str = ""
    narrow: str = ""
    timeout_minutes: float = 120.0
    tick_minutes: float = 0.0
    batch: int = 4
    min_batch: int = 2
    wait_minutes: float = 30.0
    interval_minutes: float = 15.0
    max_evaluations: int = 6
    max_load: float = 0.0
    retries: int = 1
    worktree: str = ""
    landing: str = "squash"
    fail_first: bool = False
    risk: str = ""
    decompose: bool = True
    setup: str = ""
    setup_fingerprint: str = ""
    tmpdir: str = ""
    min_free_gb: float = 1.0


def lander_repos(
    *, path: str | Path | None = None, tables_only: bool = True
) -> list[str]:
    """The repositories this machine's config says how to land (``[lander."owner/name"]``).

    ``tables_only=False`` names every key of ``[lander]``, a malformed entry included: a
    reader asking which landers this box means to carry (the guard's queues, #659) must
    not take a broken entry for a lander that left.
    """
    table = _loaded(path).get(LANDER_KEY) or {}
    if not isinstance(table, dict):
        raise ValueError(f"{config_path(path)}: [{LANDER_KEY}] must be a table")  # noqa: TRY004
    return sorted(k for k, v in table.items() if not tables_only or isinstance(v, dict))


KEEP_KEY = "keep"


@dataclass(frozen=True)
class KeepSettings:
    """What ``crowsnest keep NAME`` starts when the session is gone (``[keep.NAME]``)."""

    #: The folder a fresh start runs in.
    cwd: str = ""
    #: A file with the brief of a fresh start.
    prompt_file: str = ""
    model: str = ""
    #: The account: a ``[[homes]]`` name or a path.
    home: str = ""
    #: Also make sure the running session's ``crowsnest watch`` runs.
    rewatch: bool = False


def names_kept(*, path: str | Path | None = None) -> set[str]:
    """The names that have a ``[keep.<name>]`` table, its contents good or not; none when
    the file cannot be read."""
    try:
        tables = _loaded(path).get(KEEP_KEY)
    except ValueError:
        return set()
    return set(tables) if isinstance(tables, dict) else set()


def keep_settings(name: str, *, path: str | Path | None = None) -> KeepSettings:
    """``[keep.<name>]``, or the defaults (nothing) when the file has none (#718).

    .. code-block:: toml

        [keep.lookout]
        cwd = "~/projects"
        prompt_file = "~/.config/crowsnest/lookout.md"
        model = "sonnet"
        rewatch = true
    """
    file = config_path(path)
    tables = _loaded(path).get(KEEP_KEY)
    if tables is None:
        return KeepSettings()
    table = tables.get(name, {}) if isinstance(tables, dict) else None
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{KEEP_KEY}.{name}] must be a table")  # noqa: TRY004
    known = {f.name: type(f.default) for f in fields(KeepSettings)}
    if unknown := sorted(set(table) - set(known)):
        raise ValueError(
            f"{file}: [{KEEP_KEY}.{name}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    for key, value in table.items():
        if not isinstance(value, known[key]):
            kind = "true or false" if known[key] is bool else "a string"
            raise ValueError(f"{file}: [{KEEP_KEY}.{name}] {key} must be {kind}")  # noqa: TRY004
    return KeepSettings(**table)


def queue_landers(*, path: str | Path | None = None) -> list[str]:
    """The repositories whose landers ``crowsnest queue`` lists though none runs here
    (#674): ``landers`` in ``[queue]``, ``owner/name`` each. ``ValueError`` when it is
    not a list of such names.

    .. code-block:: toml

        [queue]
        landers = ["me/busy-app"]
    """
    table = _loaded(path).get("queue") or {}
    if not isinstance(table, dict):
        raise ValueError(f"{config_path(path)}: [queue] must be a table")  # noqa: TRY004
    names = table.get("landers") or []
    if not isinstance(names, list) or not all(
        isinstance(n, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", n) for n in names
    ):
        raise ValueError(
            f'{config_path(path)}: [queue] landers must be a list of "owner/name"'
        )
    return sorted(names)


def lander_settings(repo: str, *, path: str | Path | None = None) -> LanderSettings:
    """``[lander."<repo>"]``, read into :class:`LanderSettings`; ``KeyError`` when absent.

    .. code-block:: toml

        [lander."me/busy-app"]
        checkout = "~/src/busy-app"
        validate = "npm ci && npm run gate"
        narrow = "npx vitest run {files}"
    """
    table = (_loaded(path).get(LANDER_KEY) or {}).get(repo)
    if table is None:
        known = {k.lower(): k for k in lander_repos(path=path)}
        table = (_loaded(path).get(LANDER_KEY) or {}).get(known.get(repo.lower(), ""))
    if table is None:
        raise KeyError(
            f'{config_path(path)} has no [{LANDER_KEY}."{repo}"] table: '
            "it says where the checkout is and how to validate"
        )
    return _typed_values(
        config_path(path), f'{LANDER_KEY}."{repo}"', table, LanderSettings
    )


#: The config file's table for coalescing cadences (:mod:`crowsnest.cadence`).
CADENCE_KEY = "cadence"


@dataclass(frozen=True)
class CadenceSettings:
    """One ``[cadence.<name>]`` table: requests gathered, then one command for them all.

    ``command`` runs for a single requested item (``{item}`` is replaced, shell-quoted);
    ``command_all`` runs when several items are due at once, and covers them all (a full
    deploy). ``window_minutes`` is the least time between two runs: a request made
    sooner waits for the next tick after it. ``env`` is extra environment, ``NAME=value``
    strings (a deploy lock wait, say). The table says *how*; whether the cadence is on is
    its switch (:func:`crowsnest.cadence.switch`), one command each way.

    >>> CadenceSettings().window_minutes
    30.0
    """

    command: str = ""
    command_all: str = ""
    window_minutes: float = 30.0
    timeout_minutes: float = 60.0
    env: tuple = ()


def cadence_settings(name: str, *, path: str | Path | None = None) -> CadenceSettings:
    """``[cadence.<name>]``, or the defaults (no command) when the config has no such table."""
    table = (_loaded(path).get(CADENCE_KEY) or {}).get(name)
    return _typed_values(
        config_path(path), f"{CADENCE_KEY}.{name}", table, CadenceSettings
    )


#: The config file's table for carrying ledgers to their page (:mod:`crowsnest.ledger_mirror`).
LEDGERS_KEY = "ledgers"


@dataclass(frozen=True)
class LedgerSettings:
    """The ``[ledgers]`` table: where this machine's ledgers are mirrored, and their page.

    ``mirror`` is a directory or ``[user@]host:path`` that ``crowsnest publish`` pushes the
    ledger folder into; ``url`` is one ledger's page with ``{name}`` for its stem; ``page``
    lists them all. ``mirrors``, on the machine that *receives* them, is the folder holding
    one mirror per machine (``crowsnest day`` reads it).

    >>> LedgerSettings().mirror, LedgerSettings().url
    ('', '')
    """

    mirror: str = ""
    url: str = ""
    page: str = ""
    mirrors: str = ""


def ledger_settings(*, path: str | Path | None = None) -> LedgerSettings:
    """The config file's ``[ledgers]`` table, or the defaults (no mirror) when it has none.

    .. code-block:: toml

        [ledgers]
        mirror = "me@myserver:/srv/ledger-hosts/laptop"
        url = "https://example.com/ledgers/laptop/{name}.md"
        page = "https://example.com/ledgers"
        mirrors = "/srv/ledger-hosts"   # on the receiving machine: every machine's ledgers
    """
    file = config_path(path)
    table = _loaded(path).get(LEDGERS_KEY)
    if table is None:
        return LedgerSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{LEDGERS_KEY}] must be a table")  # noqa: TRY004
    known = {f.name for f in fields(LedgerSettings)}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{LEDGERS_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    values = {}
    for key in known:
        value = table.get(key, "")
        if not isinstance(value, str):
            raise ValueError(  # noqa: TRY004
                f"{file}: [{LEDGERS_KEY}] {key} must be a string, not {value!r}"
            )
        values[key] = value.strip()
    if values["url"] and "{name}" not in values["url"]:
        raise ValueError(
            f"{file}: [{LEDGERS_KEY}] url must hold {{name}} where the ledger's name goes"
        )
    return LedgerSettings(**values)


def _default_home() -> Home:
    return Home(name=DFLT_HOME_NAME, path=claude_home())


def homes(*, path: str | Path | None = None) -> list[Home]:
    """The configured homes, or the default one when the config file names none.

    A config file that cannot be parsed is an error worth seeing, not a silent fallback:
    a person who wrote one meant it.
    """
    return configured_homes(path=path) or [_default_home()]


def configured_homes(*, path: str | Path | None = None) -> list[Home]:
    """The homes the config file's ``[[homes]]`` entries name; ``[]`` when it names none.

    :func:`homes` falls back to the default home, whose path is whatever
    ``$CLAUDE_CONFIG_DIR`` the *running* process has. That is right for reading, and
    wrong for anything that must mean the same home in another account's terminal: a
    command printed for later pasting (:func:`crowsnest.lineage.open_command`), say.

    >>> configured_homes(path='/nonexistent-config-for-doctest')
    []
    """
    file = config_path(path)
    data = _loaded(path)
    found = []
    for entry in data.get("homes") or []:
        if not isinstance(entry, dict) or not entry.get("path"):
            raise ValueError(f"{file}: every [[homes]] entry needs a path")
        found.append(
            Home(
                name=str(entry.get("name") or Path(str(entry["path"])).name),
                path=Path(str(entry["path"])).expanduser(),
                remote=bool(entry.get("remote", False)),
                fresh_seconds=float(entry.get("fresh_seconds", DFLT_FRESH_SECONDS)),
                liveness=str(entry.get("liveness") or ""),
                account=str(entry.get("account") or ""),
                link_scheme=_link_scheme_of(entry, file),
            )
        )
    return found


def boxes(*, path: str | Path | None = None) -> list:
    """The other boxes work may move to (#635), the ``[[boxes]]`` entries; ``[]`` when none.

    .. code-block:: toml

        [[boxes]]
        name = "iqb"
        ssh = "iqb"                                  # an ssh destination or alias
        command = "/root/.local/bin/crowsnest"       # crowsnest there (default: crowsnest)
        paths = { "~/proj" = "/root/proj" }          # a folder here, and the same one there

    >>> boxes(path='/nonexistent-config-for-doctest')
    []
    """
    from crowsnest.offload import LOAD_PROBE, Box

    file = config_path(path)
    found = []
    for entry in _loaded(path).get("boxes") or []:
        if not isinstance(entry, dict):
            raise ValueError(f"{file}: every [[boxes]] entry must be a table")  # noqa: TRY004
        unknown = sorted(set(entry) - {"name", "ssh", "command", "probe", "paths"})
        if unknown:
            raise ValueError(
                f"{file}: [[boxes]] has no {', '.join(unknown)}; "
                "it knows command, name, paths, probe, ssh"
            )
        name, ssh = entry.get("name"), entry.get("ssh")
        if not (isinstance(name, str) and name.strip()):
            raise ValueError(f"{file}: every [[boxes]] entry needs a name")
        if not (isinstance(ssh, str) and ssh.strip()) or ssh.strip().startswith("-"):
            raise ValueError(f"{file}: [[boxes]] {name} needs an ssh destination")
        command = entry.get("command", "crowsnest")
        probe = entry.get("probe", LOAD_PROBE)
        paths = entry.get("paths", {})
        if not (isinstance(command, str) and command.strip()):
            raise ValueError(f"{file}: [[boxes]] {name} command must be a command")
        if not (isinstance(probe, str) and probe.strip()):
            raise ValueError(f"{file}: [[boxes]] {name} probe must be a command")
        if not isinstance(paths, dict) or not all(
            isinstance(k, str)
            and isinstance(v, str)
            and k.startswith(("/", "~"))
            and v.startswith("/")
            for k, v in paths.items()
        ):
            raise ValueError(
                f"{file}: [[boxes]] {name} paths must map an absolute (or ~) folder here "
                "to an absolute folder there"
            )
        found.append(
            Box(
                name=name.strip(),
                ssh=ssh.strip(),
                command=command.strip(),
                probe=probe.strip(),
                paths=tuple(paths.items()),
            )
        )
    names = [b.name for b in found]
    if len(set(names)) != len(names):
        raise ValueError(f"{file}: two [[boxes]] entries share a name")
    return found


def _link_scheme_of(entry: dict, file) -> str:
    """A ``[[homes]]`` entry's ``link_scheme``, else ``https``. One that is wrong is
    warned about and read as ``https``: a key that only changes how links print must not
    stop the roster, the courier or a spawn from reading the homes (#563 review)."""
    if "link_scheme" not in entry:
        return "https"
    try:
        return check_link_scheme(entry["link_scheme"], home=str(entry.get("name") or ""))
    except ValueError as exc:
        warnings.warn(f"{file}: {exc}; printing https links", stacklevel=3)
        return "https"


TRUST_KEY = "trust"
#: Paths under a trust root that are never trusted on their own (#559): other people's
#: repositories, scratch, and everything else.
DFLT_TRUST_EXCLUDE = ("forks", "_tmp", "misc")


@dataclass(frozen=True)
class TrustSettings:
    """The ``[trust]`` table (#559): which folders a spawn or revive trusts by itself.

    **Off by default** (``roots`` empty). Only the person turns it on, in their own
    config file; an agent never edits that line. A folder is trusted only when it lies
    under one of ``roots``, under none of ``exclude`` (paths relative to the root), and
    inside a git working tree whose GitHub ``origin`` belongs to one of ``owners``
    (``None``: the rendered owners table, :func:`crowsnest.autotrust.rendered_owners`).

    >>> TrustSettings().enabled
    False
    >>> TrustSettings(roots=('/',))
    Traceback (most recent call last):
      ...
    ValueError: a trust root must be a folder inside the home folder or elsewhere, never one holding it, not '/'
    """

    roots: tuple[str, ...] = ()
    exclude: tuple[str, ...] = DFLT_TRUST_EXCLUDE
    owners: tuple[str, ...] | None = None

    @property
    def enabled(self) -> bool:
        """Whether any folder can be trusted this way: a root is named."""
        return bool(self.roots)

    def __post_init__(self) -> None:
        """Refuse a root that is the filesystem root or the home folder, and an exclusion that climbs out of its root."""
        home = Path.home().resolve()
        for root in self.roots:
            where = Path(os.path.expandvars(root)).expanduser().resolve()
            if where == Path(where.anchor) or where == home or where in home.parents:
                raise ValueError(
                    "a trust root must be a folder inside the home folder or "
                    f"elsewhere, never one holding it, not {root!r}"
                )
            try:
                # POSIX only: Windows reports every folder's mode as writable by all.
                writable_by_all = os.name == "posix" and where.stat().st_mode & 0o002
            except OSError:
                writable_by_all = 0
            if writable_by_all:
                raise ValueError(
                    f"a trust root must not be writable by every user, as {root!r} is"
                )
        for path in self.exclude:
            if Path(path).is_absolute() or ".." in Path(path).parts or not path.strip():
                raise ValueError(f"exclude names paths inside each root, not {path!r}")


def trust_settings(*, path: str | Path | None = None) -> TrustSettings:
    """The config file's ``[trust]`` table, or the defaults (off) when it has none.

    .. code-block:: toml

        [trust]                              # OFF unless roots is set; the person sets it, never an agent
        roots = ["~/projects"]               # folders whose own repositories need no trust dialog
        exclude = ["forks", "_tmp", "misc"]  # the default; paths relative to each root
        owners = ["me", "my-org"]            # default: the rendered owners table

    A key the table does not know is an error.
    """
    file = config_path(path)
    table = _loaded(path).get(TRUST_KEY)
    if table is None:
        return TrustSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{TRUST_KEY}] must be a table")  # noqa: TRY004
    known = {"roots", "exclude", "owners"}
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{TRUST_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )

    def strings(key):
        value = table[key]
        if not isinstance(value, list) or not all(
            isinstance(v, str) and v.strip() for v in value
        ):
            raise ValueError(f"{file}: [{TRUST_KEY}] {key} must be a list of names")
        return tuple(value)

    values = {key: strings(key) for key in known if key in table}
    try:
        return TrustSettings(**values)
    except ValueError as exc:
        raise ValueError(f"{file}: [{TRUST_KEY}] {exc}") from exc


#: The config table bounding how many sessions a machine runs, and how it sheds them (#171).
GUARD_KEY = "guard"

#: What a session's process gets as ``oom_score_adj``, by what it is doing. A protected
#: session (the lookout) sits below every worker and above production services, which
#: their own units pin lower; idle workers are the kernel's first victims. ``outside``
#: is what an outside memory hog gets while memory is short, when ``bias_outside_gb`` is
#: set (#646): above every session's tier, so the kernel takes it first.
DFLT_OOM_TIERS = {
    "protected": -300,
    "busy": 300,
    "waiting": 500,
    "idle": 800,
    "outside": 900,
}

#: Values an OOM tier may not take: ``0`` is a process nobody has biased, and ``700`` is
#: the bias tw_platform's ``reap-stale-claude.sh`` writes and then reaps by. A tier equal
#: to either would be mistaken for that script's own and killed at three days.
RESERVED_OOM_VALUES = frozenset({0, 700})

#: The modes ``crowsnest guard tick`` can run the reaper in.
REAP_MODES = ("off", "report", "apply")

_SIZE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([MG])B?\s*$", re.IGNORECASE)


def _megabytes(value: Any, *, key: str) -> int:
    """A memory size in MB: a number of megabytes, or text like ``"800M"`` or ``"1.5G"``.

    >>> _megabytes(330, key='x'), _megabytes('1.5G', key='x'), _megabytes('800M', key='x')
    (330, 1536, 800)
    """
    if _is_int(value) and value >= 0:
        return value
    found = _SIZE.match(value) if isinstance(value, str) else None
    if not found:
        raise ValueError(
            f"{key} must be a number of megabytes or text like '800M' or '1.5G', "
            f"not {value!r}"
        )
    amount = float(found.group(1))
    return int(amount * (1024 if found.group(2).upper() == "G" else 1))


#: A beacon's source name: what Bosun's beacon tools accept, a subset of beaconry's own.
BEACON_SOURCE = re.compile(r"[a-z][a-z0-9_-]{0,31}")


def _beacon_to_ok(to: str) -> bool:
    """Whether ``to`` can receive a beacon's history: ``""`` (nowhere), a
    ``[user@]host:path`` with a path, or an absolute or ``~`` folder; never one that
    starts with ``-``, which rsync would read as an option.

    >>> [_beacon_to_ok(t) for t in ("", "me@box:/b/h", "~/b", "/b", "box:", "b", "-e x")]
    [True, True, True, True, False, False, False]
    """
    from crowsnest.publish import is_remote

    if not to:
        return True
    if to.startswith("-"):
        return False
    if is_remote(to):
        return bool(to.split(":", 1)[1].strip())
    return os.path.isabs(os.path.expanduser(to))


@dataclass(frozen=True)
class GuardSettings:
    """The ``[guard]`` table, validated: the spawn gate, the reaper and the OOM tiers.

    Sizes are in megabytes. ``max_sessions`` ``None`` derives the cap from the machine's
    memory (:func:`crowsnest.guard.session_cap`); ``reap`` is what ``crowsnest guard
    tick`` does with the sessions it would close: ``"report"`` (the default) only says.

    >>> GuardSettings().reap, GuardSettings().oom["idle"]
    ('report', 800)
    >>> GuardSettings(reap='kill')
    Traceback (most recent call last):
      ...
    ValueError: reap must be one of off, report, apply, not 'kill'
    """

    protect: frozenset[str] = frozenset()
    max_sessions: int | None = None
    min_available_mb: int = 1536
    session_mb: int = 330
    reserve_mb: int = 2048
    idle_hours: float = 24.0
    archive_quiet_minutes: float = 15.0
    require_done: bool = True
    reap: str = "report"
    max_closes: int = 3
    notify: str = ""
    drop_zones: tuple[str, ...] = ()
    pressure_below_percent: float = 0.0
    pressure_every_hours: float = 6.0
    recent_days: int = 0
    resources: bool = False
    load_per_core_above: float = 4.0
    disk_free_below_percent: float = 5.0
    disk_free_below_gb: float = 0.0
    bin_above_gb: float = 0.0
    bin_stale_hours: float = 24.0
    swap_above_gb: float = 0.0
    alert_every_hours: float = 6.0
    propose_every_hours: float = 24.0
    propose_idle_days: float = 3.0
    bin_keep_days: int = 7
    scratch_roots: tuple[str, ...] = ()
    watch_queues: bool = True
    writers_window_hours: float = 3.0
    beacon: str = ""
    beacon_to: str = ""
    history: bool = True
    serves_apps: bool = False
    handler: str = ""
    handover_after_minutes: float = 30.0
    bias_outside_gb: float = 0.0
    oom: dict = field(default_factory=lambda: dict(DFLT_OOM_TIERS))

    def __post_init__(self) -> None:
        """Refuse a ``reap`` mode that is not one of ``REAP_MODES`` and other malformed guard settings."""
        if self.reap not in REAP_MODES:
            raise ValueError(
                f"reap must be one of {', '.join(REAP_MODES)}, not {self.reap!r}"
            )
        if self.max_sessions is not None and (
            not _is_int(self.max_sessions) or self.max_sessions < 1
        ):
            raise ValueError(
                f"max_sessions must be a whole number of at least 1, not {self.max_sessions!r}"
            )
        if not _is_int(self.max_closes) or self.max_closes < 0:
            raise ValueError(
                f"max_closes must be a whole number, not {self.max_closes!r}"
            )
        if (
            isinstance(self.idle_hours, bool)
            or not isinstance(self.idle_hours, (int, float))
            or not math.isfinite(self.idle_hours)
            or self.idle_hours <= 0
        ):
            raise ValueError(
                f"idle_hours must be a positive number, not {self.idle_hours!r}"
            )
        if (
            isinstance(self.archive_quiet_minutes, bool)
            or not isinstance(self.archive_quiet_minutes, (int, float))
            or not math.isfinite(self.archive_quiet_minutes)
            or self.archive_quiet_minutes < 0
        ):
            raise ValueError(
                "archive_quiet_minutes must be a number of minutes, "
                f"not {self.archive_quiet_minutes!r}"
            )
        for key, low in (("pressure_below_percent", 0), ("pressure_every_hours", 0)):
            value = getattr(self, key)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < low
                or (key == "pressure_below_percent" and value > 100)
            ):
                top = " to 100" if key == "pressure_below_percent" else ""
                raise ValueError(f"{key} must be a number from {low}{top}, not {value!r}")
        from crowsnest.recent import MAX_DAYS

        if not _is_int(self.recent_days) or not 0 <= self.recent_days <= MAX_DAYS:
            raise ValueError(
                f"recent_days must be a whole number of days from 0 to {MAX_DAYS}, "
                f"not {self.recent_days!r}"
            )
        for key in (
            "load_per_core_above",
            "disk_free_below_percent",
            "disk_free_below_gb",
            "bin_above_gb",
            "bin_stale_hours",
            "swap_above_gb",
            "alert_every_hours",
            "propose_every_hours",
            "propose_idle_days",
            "bias_outside_gb",
        ):
            value = getattr(self, key)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value < 0
                or (key == "disk_free_below_percent" and value > 100)
            ):
                top = " to 100" if key == "disk_free_below_percent" else ""
                raise ValueError(f"{key} must be a number from 0{top}, not {value!r}")
        if not _is_int(self.bin_keep_days) or self.bin_keep_days < 0:
            raise ValueError(
                f"bin_keep_days must be a whole number of days, not {self.bin_keep_days!r}"
            )
        w = self.writers_window_hours
        if (
            isinstance(w, bool)
            or not isinstance(w, (int, float))
            or not math.isfinite(w)
            or w <= 0
        ):
            raise ValueError(
                f"writers_window_hours must be a number of hours above 0, not {w!r}"
            )
        if not isinstance(self.beacon, str) or (
            self.beacon and not BEACON_SOURCE.fullmatch(self.beacon)
        ):
            raise ValueError(
                "beacon must be a source name of lowercase letters, digits, '_' and '-', "
                f"starting with a letter (at most 32), not {self.beacon!r}"
            )
        if self.beacon and not self.resources:
            raise ValueError("beacon needs resources = true: the beacon is its figures")
        if not isinstance(self.beacon_to, str) or not _beacon_to_ok(self.beacon_to):
            raise ValueError(
                "beacon_to must be a [user@]host:/path or an absolute or ~ folder, "
                f"not {self.beacon_to!r}"
            )
        if self.beacon_to and not self.beacon:
            raise ValueError("beacon_to needs beacon: the source whose notices it copies")
        if not isinstance(self.handler, str):
            raise ValueError(f"handler must be a session name, not {self.handler!r}")  # noqa: TRY004
        if self.handler and not self.resources:
            raise ValueError(
                "handler needs resources = true: the handover is its load alert"
            )
        h = self.handover_after_minutes
        if (
            isinstance(h, bool)
            or not isinstance(h, (int, float))
            or not math.isfinite(h)
            or h < 0
        ):
            raise ValueError(
                f"handover_after_minutes must be a number of minutes from 0, not {h!r}"
            )
        for flag in ("resources", "watch_queues", "history", "serves_apps"):
            if not isinstance(getattr(self, flag), bool):
                raise ValueError(  # noqa: TRY004 -- see require_done below
                    f"{flag} must be true or false, not {getattr(self, flag)!r}"
                )
        if not isinstance(self.require_done, bool):
            # ValueError: `crowsnest` reports bad config cleanly only as ValueError.
            raise ValueError(  # noqa: TRY004
                f"require_done must be true or false, not {self.require_done!r}"
            )
        unknown = sorted(set(self.oom) - set(DFLT_OOM_TIERS))
        if unknown:
            raise ValueError(
                f"oom has no {', '.join(unknown)}; it knows {', '.join(DFLT_OOM_TIERS)}"
            )
        for tier, value in self.oom.items():
            if not _is_int(value) or not -1000 <= value <= 1000:
                raise ValueError(
                    f"oom {tier} must be a whole number from -1000 to 1000, not {value!r}"
                )
            if value in RESERVED_OOM_VALUES:
                raise ValueError(
                    f"oom {tier} may not be {value}: 0 is an unmanaged process and 700 is "
                    "what tw_platform's reap-stale-claude.sh writes, and kills at three days"
                )
        if self.bias_outside_gb:
            missing = sorted(set(DFLT_OOM_TIERS) - set(self.oom))
            if missing:
                raise ValueError(f"oom needs {', '.join(missing)}")
            sessions_top = max(v for k, v in self.oom.items() if k != "outside")
            if self.oom["outside"] <= sessions_top:
                raise ValueError(
                    f"oom outside must be above every session's tier ({sessions_top}), "
                    f"not {self.oom['outside']!r}: an outside hog is to be killed first"
                )
            if not self.resources or not (
                self.pressure_below_percent or self.swap_above_gb
            ):
                raise ValueError(
                    "bias_outside_gb needs resources = true and pressure_below_percent "
                    "or swap_above_gb: it acts only while memory or swap is crossed"
                )


def _check_drop_zone(zone: str) -> None:
    """Refuse a ``drop_zones`` entry that would exempt more than a deploy folder (#394).

    Every checkout under a zone is exempt from the unlanded-work check, so a zone that is
    relative (resolved against wherever the tick runs), the filesystem root, or the home
    folder or a parent of it would turn the check off for every repository there.

    >>> _check_drop_zone('~/deploys/site')
    >>> _check_drop_zone('~')
    Traceback (most recent call last):
    ...
    ValueError: drop_zones: '~' holds the home folder, so it would exempt every checkout there
    """
    zone = zone.strip()
    if not zone:
        return
    path = os.path.expanduser(zone)
    if not os.path.isabs(path):
        raise ValueError(f"drop_zones: {zone!r} is not an absolute path (or ~/...)")
    real = os.path.realpath(path)
    home = os.path.realpath(os.path.expanduser("~"))
    root = os.path.dirname(real) == real  # '/', or a drive's root
    if (
        root
        or home == real
        or home.startswith(real.rstrip(os.sep) + os.sep)
        or real in _HOME_PARENTS
        or os.path.normpath(path) in _HOME_PARENTS  # /home is a link on a Mac
    ):
        raise ValueError(
            f"drop_zones: {zone!r} holds the home folder, so it would exempt every "
            "checkout there"
        )
    held = _checkouts_below(real)
    if held:
        raise ValueError(
            f"drop_zones: {zone!r} holds {len(held)} other git checkouts "
            f"({', '.join(held[:3])}), so it would exempt them all from the unlanded-work "
            "check: name the one deploy checkout instead"
        )


#: The folders every account's home sits in, refused whole as a zone whichever process
#: reads the config (a job running as root has ``/root`` as its home, not ``/home``).
_HOME_PARENTS = ("/home", "/Users", "/root")
#: How far below a zone, and how many folders, :func:`_checkouts_below` looks.
ZONE_SCAN_DEPTH = 3
ZONE_SCAN_LIMIT = 2000
#: A zone may hold this many checkouts besides the one it is (a deploy folder is one).
ZONE_MAX_CHECKOUTS = 1


def _checkouts_below(zone: str) -> list[str]:
    """The git checkouts below ``zone`` beyond what a deploy folder holds (#414): none
    when ``zone`` is itself a checkout and holds no other, else the ones found when it
    holds more than :data:`ZONE_MAX_CHECKOUTS`. Bounded by :data:`ZONE_SCAN_DEPTH` and
    :data:`ZONE_SCAN_LIMIT` folders; a folder it cannot read is skipped.

    >>> _checkouts_below('/no/such/folder')
    []
    """
    own = os.path.exists(os.path.join(zone, ".git"))
    found: list[str] = []
    seen = 0
    stack = [(zone, 0)]
    while stack and seen < ZONE_SCAN_LIMIT:
        here, depth = stack.pop()
        try:
            names = sorted(os.listdir(here))
        except OSError:
            continue
        for name in names:
            seen += 1
            if name in (".git", "node_modules") or name.startswith("."):
                continue
            path = os.path.join(here, name)
            if not os.path.isdir(path) or os.path.islink(path):
                continue
            if os.path.exists(os.path.join(path, ".git")) and not (
                own and _submodule_of(path, zone)
            ):
                found.append(path)
            elif depth + 1 < ZONE_SCAN_DEPTH:  # a submodule is looked into, like a folder
                stack.append((path, depth + 1))
    allowed = 0 if own else ZONE_MAX_CHECKOUTS
    return found if len(found) > allowed else []


def _submodule_of(path: str, zone: str) -> bool:
    """Whether ``path`` is a submodule of the checkout ``zone``: its ``.git`` is a file
    whose ``gitdir`` is inside ``zone``'s own ``.git/modules`` (#472), so it is part of the
    zone. A linked worktree (``.git/worktrees``) is not.

    >>> _submodule_of('/no/such/sub', '/no/such')
    False
    """
    try:
        with open(os.path.join(path, ".git"), encoding="utf-8") as f:
            first = f.readline()
    except OSError:  # a directory, or unreadable: another checkout
        return False
    if not first.startswith("gitdir:"):
        return False
    target = os.path.realpath(os.path.join(path, first[len("gitdir:") :].strip()))
    # under .git/modules/ only: a linked worktree's gitdir is under .git/worktrees/, and
    # it is a checkout of its own branch, with unlanded work of its own
    modules = os.path.join(os.path.realpath(os.path.join(zone, ".git")), "modules")
    return target.startswith(modules + os.sep)


#: ``[guard]`` keys written as a size (``"2G"``, ``512``) -> the settings field, in MB.
#: The one place a file key and its field differ (``crowsnest config get``/``set`` take either).
GUARD_SIZE_KEYS = {
    "min_available": "min_available_mb",
    "session_mb": "session_mb",
    "reserve": "reserve_mb",
}


def guard_settings(*, path: str | Path | None = None) -> GuardSettings:
    """The config file's ``[guard]`` table, or the defaults when it has none.

    .. code-block:: toml

        [guard]
        protect = ["cn-tw"]        # never gated, never reaped, OOM tier "protected"
        max_sessions = 12          # default: derived from MemTotal, reserve and session_mb
        min_available = "1.5G"     # refuse a spawn that would leave less MemAvailable
        session_mb = 330           # what one more session is expected to take
        reserve = "2G"             # memory kept for everything that is not a session
        idle_hours = 24            # the reaper's idle threshold
        archive_quiet_minutes = 15 # a session that said it can be archived, quiet this long
        require_done = true        # the reaper closes only a session whose ledger says done
                                   # and whose last message asks nothing; false drops both
        reap = "report"            # what `crowsnest guard tick` does: off, report, apply
        max_closes = 3             # at most this many closes per run
        notify = "https://ntfy.sh/<topic>"   # where closes and new lookout links are pushed
        drop_zones = ["~/deploys/site"]  # checkouts a deploy rewrites: their dirt is never a session's work (#321)
        pressure_below_percent = 10  # tick proposes closing finished sessions below this; 0 (default) = off (#216)
        pressure_every_hours = 6     # at most one such proposal this often
        recent_days = 30           # record each closed session for a finder; 0 (default) = off (#514)
        resources = true           # the resource check: load, memory, disk, the bin (#381); off by default
        load_per_core_above = 4    # 5-minute load average per core that alerts (0 = never)
        disk_free_below_percent = 5  # free space on the data volume that alerts (0 = never)
        disk_free_below_gb = 0     # the same in gigabytes (0 = never)
        bin_stale_hours = 24       # the job that clears the agents' bin has not finished well for this long (0 = never)
        bin_above_gb = 0           # the bin size that alerts (0, the default = never: the job sees to it)
        swap_above_gb = 8          # swap in use that alerts (0 = never); macOS counts compressed memory as available, swap does not lie
        alert_every_hours = 6      # at most one push per figure this often, and only on a crossing
        propose_every_hours = 24   # how often the close pass (git over every idle session) runs; 0 = never
        propose_idle_days = 3      # a session idle this long whose ledger says nothing is proposed
        bin_keep_days = 7          # the report says how much of the bin is older than this
        scratch_roots = ["~/Library/Caches"]  # folders whose largest children a disk alert names
        watch_queues = true        # alert when a lander or cadence on this machine stops ticking
        writers_window_hours = 3   # the report's biggest writers and free-space change cover this long
        beacon = "mac"             # record memory, swap and disk as beaconry notices of this source (needs resources)
        beacon_to = "user@host:/srv/beaconry/history"  # copy them to the machine that reads them
        history = true             # keep one line of figures per tick under data_dir()/guard/history/ (needs resources)
        handler = "cn-mac"         # the session a sustained load crossing is handed to (#635; needs resources)
        handover_after_minutes = 30  # how long the load stays over before the handover
        bias_outside_gb = 8        # while memory or swap is crossed, a user's process outside Claude this big is killed first (#646; 0 = never)
        serves_apps = true         # this machine serves apps: a new session needs --for-app or --owner-asked (default false)

        [guard.oom]
        protected = -300
        busy = 300
        waiting = 500
        idle = 800
        outside = 900              # an outside hog's bias, when bias_outside_gb is set: above every session

    A key the table does not know is an error, as in ``[attention]``.
    """
    file = config_path(path)
    table = _loaded(path).get(GUARD_KEY)
    if table is None:
        return GuardSettings()
    if not isinstance(table, dict):
        raise ValueError(f"{file}: [{GUARD_KEY}] must be a table")  # noqa: TRY004
    sizes = GUARD_SIZE_KEYS
    known = {
        "protect",
        "max_sessions",
        "min_available",
        "session_mb",
        "reserve",
        "idle_hours",
        "archive_quiet_minutes",
        "require_done",
        "reap",
        "max_closes",
        "notify",
        "drop_zones",
        "pressure_below_percent",
        "pressure_every_hours",
        "recent_days",
        "resources",
        "load_per_core_above",
        "disk_free_below_percent",
        "disk_free_below_gb",
        "bin_above_gb",
        "bin_stale_hours",
        "swap_above_gb",
        "alert_every_hours",
        "propose_every_hours",
        "propose_idle_days",
        "bin_keep_days",
        "scratch_roots",
        "watch_queues",
        "writers_window_hours",
        "beacon",
        "beacon_to",
        "history",
        "serves_apps",
        "handler",
        "handover_after_minutes",
        "bias_outside_gb",
        "oom",
    }
    unknown = sorted(set(table) - known)
    if unknown:
        raise ValueError(
            f"{file}: [{GUARD_KEY}] has no {', '.join(unknown)}; "
            f"it knows {', '.join(sorted(known))}"
        )
    values = {k: v for k, v in table.items() if k not in sizes}
    try:
        for key, attr in sizes.items():
            if key in table:
                values[attr] = _megabytes(table[key], key=key)
        protect = values.pop("protect", [])
        if not isinstance(protect, list) or not all(isinstance(p, str) for p in protect):
            raise ValueError("protect must be a list of session names")
        zones = values.pop("drop_zones", [])
        if not isinstance(zones, list) or not all(isinstance(z, str) for z in zones):
            raise ValueError("drop_zones must be a list of folders")
        for zone in zones:
            _check_drop_zone(zone)
        roots = values.pop("scratch_roots", [])
        if not isinstance(roots, list) or not all(isinstance(r, str) for r in roots):
            raise ValueError("scratch_roots must be a list of folders")
        oom = values.pop("oom", {})
        if not isinstance(oom, dict):
            raise ValueError("[guard.oom] must be a table")  # noqa: TRY004
        notify = values.get("notify", "")
        if not isinstance(notify, str):
            raise ValueError(f"notify must be a URL, not {notify!r}")  # noqa: TRY004 -- input
        return GuardSettings(
            protect=frozenset(p.strip() for p in protect if p.strip()),
            drop_zones=tuple(z.strip() for z in zones if z.strip()),
            scratch_roots=tuple(r.strip() for r in roots if r.strip()),
            oom={**DFLT_OOM_TIERS, **oom},
            **values,
        )
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{file}: [{GUARD_KEY}] {exc}") from None
