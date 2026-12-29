"""Read one value from the config file, from a shell, read-only (#526).

A script or a runbook step that must test a setting had only a ``python -c "from
crowsnest.config import ..."`` one-liner, which a command guard that refuses inline code
cannot accept. ``crowsnest config get SECTION.KEY`` is a plain command with an exit status:
0 when the value is set, 1 when it is unset or empty, 2 when the section or key does not
exist.

The value is what the settings loader holds (:mod:`crowsnest.config`: defaults applied,
validated, the same object the courier or the guard reads), never the raw file, so a
check agrees with what the running code sees. A dotted path may go on into a mapping
(``courier.owner_keys.claude-ai``) or an attribute. Nothing is written.

Seam: ``sections=``, a mapping of section name to a ``(*, path) -> settings`` loader
(default :data:`SECTIONS`, every section that needs no further argument, and then the
top-level keys of :data:`TOP_LEVEL` too). A section that takes a name (``lander``,
``cadence``) is not reachable here. :mod:`crowsnest.configset` writes through the same
tables.

>>> get('guard.min_available_mb', sections={'guard': lambda *, path=None: {'min_available_mb': 300}})
300
>>> is_set(()), is_set({}), is_set(''), is_set(None), is_set(0), is_set(False)
(False, False, False, False, True, True)
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from crowsnest import config as _config

#: Section name -> loader. Built from the config module's own keys and loaders, so a new
#: section reaches ``config get`` by one line here.
SECTIONS: dict[str, Callable[..., Any]] = {
    _config.ATTENTION_KEY: _config.attention_settings,
    _config.REPORT_KEY: _config.report_settings,
    _config.QUESTIONS_KEY: _config.questions_settings,
    _config.PUBLISH_KEY: _config.publish_settings,
    _config.RELATIONS_KEY: _config.relations_settings,
    _config.WATCH_KEY: _config.watch_settings,
    _config.COURIER_KEY: _config.courier_settings,
    _config.PACE_KEY: _config.pace_settings,
    _config.CONFLICT_WARN_KEY: _config.conflict_warn_settings,
    _config.EVENT_LOG_KEY: _config.event_log_settings,
    _config.WAIT_PUSH_KEY: _config.wait_push_settings,
    _config.GH_CLAIMS_KEY: _config.gh_claims_settings,
    _config.DISPATCH_OVERLAP_KEY: _config.dispatch_overlap_settings,
    _config.DEPENDS_ON_KEY: _config.depends_on_settings,
    _config.PLAIN_COMMANDS_KEY: _config.plain_command_settings,
    _config.LEDGERS_KEY: _config.ledger_settings,
    _config.GUARD_KEY: _config.guard_settings,
    _config.TRUST_KEY: _config.trust_settings,
}

#: The keys above every table, by their reader (``crowsnest config get spawn_model``).
TOP_LEVEL: dict[str, Callable[..., Any]] = {
    _config.CLAUDE_BIN_KEY: _config.claude_bin_setting,
    _config.SPAWN_PERMISSION_MODE_KEY: _config.spawn_permission_mode_setting,
    _config.SPAWN_MODEL_KEY: _config.spawn_model_setting,
    _config.SPAWN_MEMORY_MAX_KEY: _config.spawn_memory_max_setting,
    _config.ROOT_BYPASS_OK_KEY: _config.root_bypass_ok_setting,
}

#: A file key -> the settings field it is read into, where the two differ.
FIELD_OF: dict[str, str] = {
    f"{_config.GUARD_KEY}.{key}": f"{_config.GUARD_KEY}.{field}"
    for key, field in _config.GUARD_SIZE_KEYS.items()
    if key != field
}


def _step(node: Any, part: str, trail: str) -> Any:
    """One step of the path: a mapping key or an attribute.

    A key a mapping does not hold is **unset** (``None``: the mapping is data, such as
    ``owner_keys`` by source, and a check asks whether an entry is there); a field the
    settings do not have is a ``KeyError``, since that is a typo or a setting that is not
    there."""
    if isinstance(node, Mapping):
        return node.get(part)
    if node is None:
        return None
    if part and not part.startswith("_") and hasattr(node, part):
        return getattr(node, part)
    raise KeyError(f"no setting {trail!r}")


def get(
    dotted: str,
    *,
    path: str | Path | None = None,
    sections: Mapping[str, Callable[..., Any]] | None = None,
) -> Any:
    """The value at ``SECTION.KEY[.SUBKEY...]``; ``KeyError`` for a path that does not exist.

    A section name alone returns the whole settings object. A top-level key
    (:data:`TOP_LEVEL`) is read by its own reader, and a file key that names its field
    otherwise (:data:`FIELD_OF`, ``guard.min_available``) reads that field.
    """
    table = SECTIONS if sections is None else sections
    if sections is None and dotted in TOP_LEVEL:
        return TOP_LEVEL[dotted](path=path)
    for key, field in FIELD_OF.items() if sections is None else ():
        if dotted == key or dotted.startswith(key + "."):
            dotted = field + dotted[len(key) :]
    head, *rest = dotted.split(".")
    if head not in table:
        tops = (
            f"; top-level keys: {', '.join(sorted(TOP_LEVEL))}"
            if sections is None
            else ""
        )
        raise KeyError(
            f"no config section {head!r}; sections: {', '.join(sorted(table))}{tops}"
        )
    node: Any = table[head](path=path)
    trail = head
    for part in rest:
        trail = f"{trail}.{part}"
        node = _step(node, part, trail)
    return node


def is_set(value: Any) -> bool:
    """Whether a value counts as set: not ``None``, ``""`` or an empty container.

    ``0`` and ``False`` are values a person chose, so they count as set.
    """
    if value is None or value == "":
        return False
    if isinstance(value, (Mapping, list, tuple, set, frozenset)):
        return bool(value)
    return True


def _plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return value


def render(value: Any, *, as_json: bool = False) -> str:
    """A scalar as its text, anything else as JSON; ``as_json`` makes every value JSON.

    >>> render('x'), render(3), render({'a': (1, 2)})
    ('x', '3', '{"a": [1, 2]}')
    >>> render('x', as_json=True)
    '"x"'
    """
    plain = _plain(value)
    if as_json or isinstance(plain, (dict, list)):
        return json.dumps(plain, default=str, sort_keys=True)
    return str(plain)
