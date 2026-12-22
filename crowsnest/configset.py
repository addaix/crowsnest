"""Write one setting into the config file, checked by the real reader (#581, #565).

The writing half of :mod:`crowsnest.configget`. Turning a feature on meant a hand edit of
``config.toml`` or a one-off script (a ``printf … | cat - config.toml > new && mv``) that a
runbook guard rightly refuses as a redirect into a config file. ``crowsnest config set
SECTION.KEY VALUE`` and ``crowsnest config unset SECTION.KEY`` are plain commands instead:

- **Adds, never overwrites, by default.** A key already set to another value is refused
  unless ``replace=True``; setting it to the value it has is a no-op, so a runbook step
  can run twice.
- **Checked by the real reader.** The edited file is loaded through the section's own
  settings function (``config get``'s tables, :data:`crowsnest.configget.SECTIONS` and
  :data:`~crowsnest.configget.TOP_LEVEL`), with its warnings made errors, before it
  replaces the old one. An unknown key or a bad value is the reader's error, and the
  file is left as it was.
- **Keeps the person's comments and layout.** One line is inserted, replaced or removed
  under its table header (a top-level key above the first header, where TOML reads it);
  the file is never re-serialised, and its line endings are kept. The edit is then parsed
  and must change exactly that one value, or it is refused (a value spanning lines, an
  odd layout): edit those by hand.
- **Atomic, with a backup.** The new text goes to a temporary file beside the old one,
  ``config.toml.bak`` keeps the one it replaces (one backup: the next change overwrites
  it), and a rename puts the new one in place. A file changed by someone else while this
  ran is left alone.
- **Only a few keys without a person.** A key is written freely only when it is in
  :data:`SAFE`: thresholds, schedules and display settings, whose worst effect is a
  louder or quieter alert here. Every other key (the courier's sources, keys and
  delivery, ``[trust]``, where data is sent, what runs, the guard's closing, any key added
  later) is :func:`protected` and written only when ``confirm`` approves the diff; without
  one it is refused with :class:`NeedsPerson`. The CLI asks only at an interactive
  terminal with no Claude Code session in sight (:func:`person_at_terminal`). That is a
  speed bump, not a boundary: a session can edit the file directly, and can pass the check
  itself, by detaching (``setsid``: its parent becomes pid 1) or by opening a window in a
  tmux server and typing the answer with ``send-keys``. A gate that holds needs a mark only
  the person can make (#588). What it makes sure is
  that the sanctioned verb never widens what one session may do to another, and a
  runbook guard can tell the two kinds of key apart (``--json``'s ``protected``).

VALUE is read as one TOML value (``8``, ``true``, ``["a", "b"]``, ``"quoted"``); text that
is not one is a string (``mac``, ``user@host:/srv/x``). Quote a string that would read as
another type: ``'"8"'``.

Seams: ``readers=`` (section name to a ``(*, path)`` loader that raises on a file it
refuses), ``safe=`` (the dotted keys written without a person), ``confirm=``
(``(diff) -> bool``).

>>> parse_value('8'), parse_value('mac'), parse_value('true'), parse_value('["a"]')
(8, 'mac', True, ['a'])
>>> toml_value('a "b"'), toml_value([1, 2.5, True])
('"a \\\\"b\\\\""', '[1, 2.5, true]')
"""

from __future__ import annotations

import copy
import datetime as _dt
import difflib
import math
import os
import re
import shutil
import sys
import tempfile
import warnings
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from crowsnest import config as _config
from crowsnest.configget import FIELD_OF, SECTIONS, TOP_LEVEL

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]


def _keys(section: str, *keys: str) -> set[str]:
    return {f"{section}.{k}" for k in keys}


#: The keys written without a person's yes: their worst effect is an alert, a schedule or
#: a display here. Everything else needs one, including a key added later (#581 review):
#: the spawn gate (``max_sessions``, ``min_available``, ``reserve``, ``session_mb``), what
#: decides the close pass (``resources``, ``propose_every_hours``), the bin's age in the
#: proposed ``agent-trash empty``, ``spawn_model`` (every spawn's spend), ``beacon`` (whose
#: history a copy writes into), ``recent_days`` (how long closed sessions can be found),
#: and ``propose_idle_days`` (which sessions the close proposal names). The two budgets
#: once read unbounded (``dispatch_overlap.budget``, ``questions.keep_days``) are back now
#: that their readers refuse a value past their cap (#587).
SAFE: frozenset[str] = frozenset(
    {
        *_keys(
            _config.ATTENTION_KEY,
            "evening_hour",
            "morning_hour",
            "max_snoozes",
            "stale_after",
            "stuck_after",
        ),
        *_keys(_config.RELATIONS_KEY, "title", "since", "entry"),
        *_keys(_config.DISPATCH_OVERLAP_KEY, "fetch", "budget"),
        *_keys(_config.QUESTIONS_KEY, "keep_days"),
        *_keys(
            _config.GUARD_KEY,
            "alert_every_hours",
            "bin_above_gb",
            "disk_free_below_gb",
            "disk_free_below_percent",
            "load_per_core_above",
            "pressure_below_percent",
            "pressure_every_hours",
            "swap_above_gb",
            "watch_queues",
            "writers_window_hours",
        ),
    }
)

#: Environment variables a Claude Code session (or another agent) gives its commands.
SESSION_VARS = (
    "CLAUDECODE",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_PID",
    "AI_AGENT",
)

#: A key this command writes: a bare TOML key.
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
#: A table header line: ``[name]``, ``[[name]]``, ``[a.b]``, with an optional comment.
_HEADER = re.compile(r"^\s*\[")
_SIMPLE_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_-]+)\s*\]\s*(#.*)?$")


class ConfigRefused(ValueError):
    """The edit was not made; the file is as it was."""


class NeedsPerson(ConfigRefused):
    """A protected key, and no person confirmed it (the CLI exits 77 for it)."""


def parse_value(text: str) -> Any:
    """VALUE as TOML when it is exactly one TOML value, else the text itself, a string."""
    try:
        parsed = tomllib.loads(f"v = {text}")
    except tomllib.TOMLDecodeError:
        return text
    if set(parsed) != {"v"} or _trailing_comment(f"v = {text}"):
        return text  # more than one value, or a comment that would be dropped
    return parsed["v"]


def toml_value(value: Any) -> str:
    """One TOML value on one line, for the types a setting takes.

    A string goes through JSON's escaping, which TOML's basic strings accept
    (``ensure_ascii`` off, so no surrogate pair is written as two escapes TOML refuses;
    DEL, which JSON leaves alone and TOML refuses, escaped by hand).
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
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ConfigRefused("the value is not valid UTF-8 text") from None
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    if isinstance(value, (_dt.date, _dt.time)):
        raise ConfigRefused(
            f"{value} reads as a date or time: quote it to set it as text"
        )
    raise ConfigRefused(
        f"a {type(value).__name__} value is not written by `config set`: edit the file by hand"
    )


def protected(dotted: str, *, safe: Collection[str] = SAFE) -> bool:
    """Whether ``dotted`` (``section.key`` or a top-level ``key``) needs a person's yes.

    >>> protected('trust.roots'), protected('guard.swap_above_gb'), protected('guard.reap')
    (True, False, True)
    """
    return dotted not in safe


def _argv_of(pid: int, cmd: str) -> list[bytes]:
    """The process's argv, so only its executable is judged: ``/proc`` on Linux, the
    executable's whole path from ``ps -o comm=`` elsewhere (a path may hold spaces), else
    the command line's first word. A tmux server started to run ``claude`` names it only
    in its arguments, and is not one (#581 review 3). An npm Claude Code titles itself
    ``claude``: ``ps`` then gives ``node`` as the executable and ``claude`` as the command
    line, whose first word is kept (#590)."""
    import subprocess

    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        pass
    try:
        done = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if done.returncode == 0 and done.stdout.strip():
            ran, first = done.stdout.strip(), "".join(cmd.split()[:1])
            if _is_runtime(ran) and first and not _is_runtime(first):
                return [first.encode()]
            return [ran.encode(), *_script_of(cmd)]
    except (OSError, subprocess.SubprocessError):
        pass
    return [w.encode() for w in cmd.split()[:1]] + _script_of(cmd)


def _is_runtime(word: str) -> bool:
    return Path(word).name in ("node", "bun")


def _script_of(cmd: str) -> list[bytes]:
    """The words after a ``node``/``bun`` command line's first: the script it runs is what
    says it is Claude Code (an npm install), and ``ps -o comm=`` gives the runtime only."""
    words = cmd.split()
    if words and _is_runtime(words[0]):
        return [w.encode() for w in words[1:]]
    return []


def _claude_ancestor(
    rows: Sequence[tuple[int, int, str]] | None = None,
    *,
    argv_of: Callable[[int, str], Sequence[bytes]] = _argv_of,
) -> bool:
    """Whether a Claude Code process is above this one (``ps``; ``False`` when unknown).
    Each ancestor is judged by its executable (``argv_of``), never its arguments."""
    from crowsnest.guard import _is_claude
    from crowsnest.lineage import _process_table

    rows = _process_table() if rows is None else rows
    parent = {pid: (ppid, cmd) for pid, ppid, cmd in rows}
    pid, seen = os.getppid(), set()
    while pid in parent and pid not in seen and pid > 1:
        seen.add(pid)
        ppid, cmd = parent[pid]
        if _is_claude(list(argv_of(pid, cmd))):
            return True
        pid = ppid
    return False


def no_person(
    *,
    environ: Mapping[str, str] | None = None,
    stdin: Any = None,
    under_claude: Callable[[], bool] | None = None,
) -> str:
    """Why no person may be asked (``""`` when one may): stdin must be a terminal, and no
    agent in sight (none of :data:`SESSION_VARS` set, no ``claude`` process an ancestor)."""
    environ = os.environ if environ is None else environ
    stdin = sys.stdin if stdin is None else stdin
    found = [var for var in SESSION_VARS if environ.get(var)]
    if found:
        return f"{found[0]} is set: this runs inside an agent's session"
    isatty = getattr(stdin, "isatty", None)
    if not (isatty and isatty()):
        return "its input is not a terminal"
    if (_claude_ancestor if under_claude is None else under_claude)():
        return "a claude process is among its parents"
    return ""


def person_at_terminal(**kwargs: Any) -> bool:
    """Whether a person may be asked (:func:`no_person` has no reason against it)."""
    return not no_person(**kwargs)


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
    k = re.escape(key)
    pattern = re.compile(rf"""^\s*(?:{k}|"{k}"|'{k}')\s*=""")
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
            indent = lines[at][: len(lines[at]) - len(lines[at].lstrip())]
            lines[at] = indent + line + _trailing_comment(lines[at]) + newline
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


def _same(a: Any, b: Any) -> bool:
    """Equal values, ``24`` and ``24.0`` alike, ``True`` and ``1`` not (the readers tell)."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_same, a, b))
    return type(a) is type(b) and a == b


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
    """The file's text with its line endings as they are."""
    if not file.is_file():
        return ""
    with file.open(encoding="utf-8", newline="") as f:
        return f.read()


def _check(
    new_text: str,
    file: Path,
    section: str,
    key: str,
    readers: Mapping[str, Callable[..., Any]],
) -> Path:
    """Write ``new_text`` to a temporary file beside ``file`` and load it through the
    reader, warnings as errors; return that file, or raise :class:`ConfigRefused` (and
    remove it)."""
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{file.name}.", suffix=".new", dir=file.parent)
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        reader = TOP_LEVEL[key] if not section else readers[section]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                reader(path=tmp_path)
        except Exception as exc:  # noqa: BLE001 -- the reader's refusal is the answer
            message = str(exc).replace(str(tmp_path), str(file))
            raise ConfigRefused(
                f"the settings reader refused it, file unchanged: {message}"
            ) from None
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


def _why_not_placed(old: dict, dotted: str) -> str:
    """The reason the one-line edit did not give the expected file."""

    def has_nan(node: Any) -> bool:
        if isinstance(node, float):
            return math.isnan(node)
        if isinstance(node, dict):
            return any(map(has_nan, node.values()))
        if isinstance(node, list):
            return any(map(has_nan, node))
        return False

    if has_nan(old):
        return f"the file holds a nan, which no edit can be checked against: edit {dotted} by hand"
    return (
        f"could not change {dotted} by one line (a value over several lines, or a "
        "layout this command does not edit): edit it by hand"
    )


def change(
    dotted: str,
    value: Any = None,
    *,
    remove: bool = False,
    replace: bool = False,
    dry_run: bool = False,
    path: str | Path | None = None,
    readers: Mapping[str, Callable[..., Any]] | None = None,
    safe: Collection[str] = SAFE,
    confirm: Callable[[str], bool] | None = None,
) -> dict:
    """Set (or with ``remove``, unset) one key; the result says what happened.

    ``{'key', 'file', 'before', 'after', 'changed', 'protected', 'diff', 'backup'}``:
    ``before`` and ``after`` are the file's own values (``None`` when unset), ``backup``
    the ``.bak`` path when one was written. ``dotted`` may name a settings field whose
    file key differs (``guard.min_available_mb``). Raises ``KeyError`` for a key it does
    not write, :class:`NeedsPerson` for a protected key nobody confirmed and
    :class:`ConfigRefused` for any other edit it did not make.
    """
    readers = SECTIONS if readers is None else readers
    dotted = {field: key for key, field in FIELD_OF.items()}.get(dotted, dotted)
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
    after = None if remove else value
    if not remove:
        toml_value(value)  # refuses a type it does not write, before anything else
    result = {
        "key": dotted,
        "file": str(file),
        "before": before,
        "after": after,
        "changed": False,
        "protected": protected(dotted, safe=safe),
    }
    unchanged = {**result, "after": before, "diff": "", "backup": None}
    if before is None and after is None:
        return unchanged
    if before is not None and after is not None and _same(before, after):
        # 24 for 24.0, [1] for [1.0]: written only if the reader takes it
        if repr(before) != repr(after):
            same_text = _edited(text, section, key, value, remove=False)
            _check(same_text, file, section, key, readers).unlink(missing_ok=True)
        return unchanged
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
        raise ConfigRefused(_why_not_placed(old, dotted) + f" ({file})")
    diff = _diff(text, new_text, file)
    tmp = _check(new_text, file, section, key, readers)
    try:
        if dry_run:
            return {**result, "diff": diff, "backup": None}
        if result["protected"] and not (confirm and confirm(diff)):
            raise NeedsPerson(
                f"{dotted} is a protected setting: a person sets it, at a terminal "
                "outside any Claude Code session, and confirms the change"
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
