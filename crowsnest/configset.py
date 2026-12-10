"""Write one setting into the config file, checked by the real reader (#581, #565).

The writing half of :mod:`crowsnest.configget`. Turning a feature on meant a hand edit of
``config.toml`` or a one-off script (a ``printf … | cat - config.toml > new && mv``) that a
runbook guard rightly refuses as a redirect into a config file. ``crowsnest config set
SECTION.KEY VALUE`` and ``crowsnest config unset SECTION.KEY`` are plain commands instead:

- **Adds, never overwrites, by default.** A key already set to another value is refused
  unless ``replace=True``; setting it to the value it has is a no-op, so a runbook step
  can run twice.
- **Checked by the real reader.** The edited file is loaded through the section's own
  settings function (:data:`READERS`: the loaders ``config get`` reads through, plus
  ``[trust]`` and the top-level keys) before it replaces the old one. An unknown key or a
  bad value is the reader's error, and the file is left as it was.
- **Keeps the person's comments and layout.** One line is inserted, replaced or removed
  under its table header (a top-level key above the first header, where TOML reads it);
  the file is never re-serialised. The edit is then parsed and must change exactly that
  one value, or it is refused (a value spanning lines, an odd layout): edit those by hand.
- **Atomic, with a backup.** The new text goes to a temporary file beside the old one,
  ``config.toml.bak`` keeps the old one, and a rename puts the new one in place. A file
  changed by someone else while this ran is left alone.
- **Trust anchors need a person.** A key in :data:`PROTECTED` (``[trust]``, the
  courier's sources, keys and delivery, the guard's closing, the spawn mode and binary)
  widens what one session may do to another, so it is written only when ``confirm``
  approves the diff; without one it is refused. The CLI asks only at an interactive
  terminal outside any Claude Code session (:func:`person_at_terminal`).

VALUE is read as a TOML value (``8``, ``true``, ``["a", "b"]``, ``"quoted"``); text that
is not one is a string (``mac``, ``user@host:/srv/x``). Quote a string that would read as
another type: ``'"8"'``.

Seams: ``readers=`` (section name, or ``''`` for top-level keys, to a ``(*, path)``
loader that raises on a file it refuses), ``protected=`` (dotted keys, ``SECTION.*`` for
a whole section), ``confirm=`` (``(diff) -> bool``).

>>> parse_value('8'), parse_value('mac'), parse_value('true'), parse_value('["a"]')
(8, 'mac', True, ['a'])
>>> toml_value('a "b"'), toml_value([1, 2.5, True])
('"a \\\\"b\\\\""', '[1, 2.5, true]')
"""

from __future__ import annotations

import copy
import difflib
import math
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

from crowsnest import config as _config
from crowsnest.configget import SECTIONS

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

#: The top-level keys, by the reader that checks each (the key is ``''``'s field).
TOP_LEVEL: dict[str, Callable[..., Any]] = {
    _config.CLAUDE_BIN_KEY: _config.claude_bin_setting,
    _config.SPAWN_PERMISSION_MODE_KEY: _config.spawn_permission_mode_setting,
    _config.SPAWN_MODEL_KEY: _config.spawn_model_setting,
    _config.ROOT_BYPASS_OK_KEY: _config.root_bypass_ok_setting,
}

#: Section name -> the loader that checks it: ``config get``'s, plus ``[trust]``.
READERS: dict[str, Callable[..., Any]] = {
    **SECTIONS,
    _config.TRUST_KEY: _config.trust_settings,
}

#: Keys that widen what one session may do to another: written only with a person's yes.
PROTECTED: frozenset[str] = frozenset(
    {
        _config.CLAUDE_BIN_KEY,
        _config.SPAWN_PERMISSION_MODE_KEY,
        _config.ROOT_BYPASS_OK_KEY,
        f"{_config.TRUST_KEY}.*",
        *(
            f"{_config.COURIER_KEY}.{k}"
            for k in (
                "remote",
                "deliver_intents",
                "deliver_sources",
                "watcher",
                "approve_sources",
                "owner_sources",
                "owner_screen",
                "owner_keys",
                "page_key",
                "mark_destination",
                "deliver_hosts",
                "deliver_command",
            )
        ),
        *(
            f"{_config.GUARD_KEY}.{k}"
            for k in ("reap", "protect", "max_closes", "drop_zones")
        ),
    }
)

#: A key this command writes: a bare TOML key.
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
#: A table header line: ``[name]``, ``[[name]]``, ``[a.b]``, with an optional comment.
_HEADER = re.compile(r"^\s*\[")
_SIMPLE_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_-]+)\s*\]\s*(#.*)?$")


class ConfigRefused(ValueError):
    """The edit was not made; the file is as it was."""


def parse_value(text: str) -> Any:
    """VALUE as TOML when it is a TOML value, else the text itself, as a string."""
    try:
        return tomllib.loads(f"v = {text}")["v"]
    except tomllib.TOMLDecodeError:
        return text


def toml_value(value: Any) -> str:
    """One TOML value on one line, for the types a setting takes.

    A string goes through JSON's escaping, which TOML's basic strings accept (``ensure_ascii``
    off, so no surrogate pair is written as two escapes TOML refuses).
    """
    import json

    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    raise ConfigRefused(
        f"a {type(value).__name__} value is not written by `config set`: edit the file by hand"
    )


def is_protected(dotted: str, *, protected: Collection[str] = PROTECTED) -> bool:
    """Whether ``dotted`` (``section.key`` or a top-level ``key``) needs a person's yes.

    >>> is_protected('trust.roots'), is_protected('guard.beacon'), is_protected('guard.reap')
    (True, False, True)
    """
    section = dotted.split(".", 1)[0]
    return dotted in protected or f"{section}.*" in protected


def person_at_terminal(
    *, environ: Mapping[str, str] | None = None, stdin: Any = None
) -> bool:
    """Whether a person may be asked: stdin is a terminal and no Claude Code session ran this.

    A session's commands inherit ``CLAUDECODE`` and its session id, so a trust anchor
    cannot be widened by a session's own ``config set``, even one that fakes a terminal.
    """
    environ = os.environ if environ is None else environ
    stdin = sys.stdin if stdin is None else stdin
    if environ.get("CLAUDECODE") or environ.get("CLAUDE_CODE_SESSION_ID"):
        return False
    isatty = getattr(stdin, "isatty", None)
    return bool(isatty and isatty())


def _split(dotted: str, readers: Mapping[str, Callable[..., Any]]) -> tuple[str, str]:
    """``(section, key)``, ``section`` ``''`` for a top-level key; ``KeyError`` otherwise."""
    parts = dotted.split(".")
    if len(parts) == 1:
        (key,) = parts
        if key not in TOP_LEVEL:
            raise KeyError(
                f"no top-level setting {key!r}; top-level keys: {', '.join(sorted(TOP_LEVEL))}; "
                "a section's key is SECTION.KEY"
            )
        return "", key
    if len(parts) > 2:
        raise KeyError(
            f"{dotted!r}: `config set` writes SECTION.KEY or a top-level KEY; "
            "a nested table is edited by hand"
        )
    section, key = parts
    if section not in readers:
        raise KeyError(
            f"no config section {section!r} `config set` writes; sections: "
            f"{', '.join(sorted(readers))}"
        )
    if not _BARE_KEY.match(key):
        raise KeyError(f"{key!r} is not a plain key (letters, digits, - and _)")
    return section, key


def _span(lines: list[str], section: str) -> tuple[int, int] | None:
    """The ``[start, end)`` lines of ``section``'s body (``''``: before the first header),
    or ``None`` when the file has no ``[section]`` header."""
    headers = [i for i, line in enumerate(lines) if _HEADER.match(line)]
    if not section:
        return 0, headers[0] if headers else len(lines)
    for at, i in enumerate(headers):
        m = _SIMPLE_HEADER.match(lines[i])
        if m and m.group(1) == section:
            end = headers[at + 1] if at + 1 < len(headers) else len(lines)
            return i + 1, end
    return None


def _key_line(lines: list[str], span: tuple[int, int], key: str) -> int | None:
    pattern = re.compile(
        rf"""^\s*(?:{re.escape(key)}|"{re.escape(key)}"|'{re.escape(key)}')\s*="""
    )
    for i in range(*span):
        if pattern.match(lines[i]):
            return i
    return None


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _trailing_comment(line: str) -> str:
    """The comment after a key's value on its line (``'  # why'``), or ``''``."""
    body = line.rstrip("\r\n")
    for i, ch in enumerate(body):
        if ch != "#":
            continue
        try:
            tomllib.loads(body[:i])
        except tomllib.TOMLDecodeError:
            continue
        lead = len(body[:i]) - len(body[:i].rstrip())
        return body[i - lead :]
    return ""


def _edited(text: str, section: str, key: str, value: Any, *, remove: bool) -> str:
    """``text`` with ``key`` set to ``value`` (or removed) under ``section``, one line moved."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    span = _span(lines, section)
    line = None if remove else f"{key} = {toml_value(value)}"
    if span is None:
        if remove:
            return text
        tail = [newline] if lines and lines[-1].strip() else []
        return "".join([*lines, *tail, f"[{section}]{newline}", line + newline])
    at = _key_line(lines, span, key)
    if at is not None:
        if remove:
            del lines[at]
        else:
            lines[at] = line + _trailing_comment(lines[at]) + newline
        return "".join(lines)
    if remove:
        return text
    content = [i for i in range(*span) if _is_content(lines[i])]
    if content:
        where = content[-1] + 1
    elif section:
        where = span[0]
    else:
        where = span[1]
        if where < len(lines):  # above the first header, with a blank line before it
            lines.insert(where, newline)
    lines.insert(where, line + newline)
    return "".join(lines)


def _expected(old: dict, section: str, key: str, value: Any, *, remove: bool) -> dict:
    new = copy.deepcopy(old)
    table = new.setdefault(section, {}) if section else new
    if remove:
        table.pop(key, None)
    else:
        table[key] = value
    return new


def _diff(before: str, after: str, file: Path) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=str(file),
            tofile=str(file),
        )
    )


def _read(file: Path) -> str:
    return file.read_text(encoding="utf-8") if file.is_file() else ""


def _check(
    new_text: str,
    file: Path,
    section: str,
    key: str,
    readers: Mapping[str, Callable[..., Any]],
) -> Path:
    """Write ``new_text`` to a temporary file beside ``file`` and load it through the
    reader; return that file, or raise :class:`ConfigRefused` (and remove it)."""
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{file.name}.", suffix=".new", dir=file.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        reader = TOP_LEVEL[key] if not section else readers[section]
        try:
            reader(path=tmp_path)
        except Exception as exc:  # the reader's refusal is the answer
            message = str(exc).replace(str(tmp_path), str(file))
            raise ConfigRefused(
                f"the settings reader refused it, file unchanged: {message}"
            ) from None
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


def change(
    dotted: str,
    value: Any = None,
    *,
    remove: bool = False,
    replace: bool = False,
    dry_run: bool = False,
    path: str | Path | None = None,
    readers: Mapping[str, Callable[..., Any]] | None = None,
    protected: Collection[str] = PROTECTED,
    confirm: Callable[[str], bool] | None = None,
) -> dict:
    """Set (or with ``remove``, unset) one key; the result says what happened.

    ``{'key', 'file', 'before', 'after', 'changed', 'diff', 'backup'}``: ``before`` and
    ``after`` are the file's own values (``None`` when unset), ``backup`` the ``.bak``
    path when one was written. Raises ``KeyError`` for a key it does not write and
    :class:`ConfigRefused` for an edit it did not make.
    """
    readers = READERS if readers is None else readers
    section, key = _split(dotted, readers)
    file = _config.config_path(path)
    if file.is_symlink():
        file = file.resolve()
    text = _read(file)
    try:
        old = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigRefused(
            f"{file} is not valid TOML ({exc}): fix it by hand first"
        ) from None
    table = old.get(section, {}) if section else old
    if not isinstance(table, dict):
        raise ConfigRefused(f"{file}: {section} is not a table: edit it by hand")
    before = table.get(key)
    result = {"key": dotted, "file": str(file), "before": before, "changed": False}
    if remove:
        after = None
    else:
        toml_value(value)  # refuses a type it does not write, before anything else
        after = value
    result["after"] = after
    if before == after and type(before) is type(after):
        return {**result, "diff": "", "backup": None}
    if before is not None and not remove and not replace:
        raise ConfigRefused(
            f"{dotted} is already set to {toml_value(before)} in {file}; "
            "pass --replace to change it"
        )
    new_text = _edited(text, section, key, value, remove=remove)
    try:
        placed = tomllib.loads(new_text) == _expected(
            old, section, key, value, remove=remove
        )
    except tomllib.TOMLDecodeError:
        placed = False
    if not placed:
        raise ConfigRefused(
            f"could not change {dotted} in {file} by one line (a value over several "
            "lines, or a layout this command does not edit): edit it by hand"
        )
    diff = _diff(text, new_text, file)
    tmp = _check(new_text, file, section, key, readers)
    try:
        if dry_run:
            return {**result, "diff": diff, "backup": None}
        if is_protected(dotted, protected=protected) and not (confirm and confirm(diff)):
            raise ConfigRefused(
                f"{dotted} is a trust anchor: a person sets it, at a terminal, "
                "and confirms the change"
            )
        if _read(file) != text:
            raise ConfigRefused(f"{file} changed while this ran: run it again")
        backup = None
        if file.is_file():
            backup = file.with_name(file.name + ".bak")
            shutil.copy2(file, backup)
            shutil.copymode(file, tmp)
        else:
            tmp.chmod(0o600)
        os.replace(tmp, file)
    finally:
        tmp.unlink(missing_ok=True)
    return {
        **result,
        "changed": True,
        "diff": diff,
        "backup": str(backup) if backup else None,
    }
