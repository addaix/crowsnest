"""The ledger: the durable page a session leaves for the watcher, one file per session.

The roster says a session is idle; it does not say what it decided, what it is still
waiting on a human for, or what it was doing three clears ago. A transcript says all of
that but costs a read of megabytes and a model's attention to interpret. The ledger is
the third thing: a small markdown file per session, written by the session itself and by
the ``Stop`` hook, that a watcher reads just in time and a human can open in an editor.

The file is deliberately dull::

    # lookout

    state: working
    last asked: 2026-09-06T18:12:00+00:00 · fix the widget
    last said: 2026-09-06T18:14:22+00:00 · Fixed and merged; PR 12 is green.
    open questions:
    - squash or rebase for the release?
    decisions:
    - the ledger lives under ~/.local/share/crowsnest

    ## Notes

    Anything at all. Nothing in crowsnest ever rewrites this part.

Three regions, and which is whose is the whole design:

*The preamble* -- everything above the first field -- and *the free part* -- everything
from the first ``##`` heading to the end of the file -- are preserved byte for byte by
:func:`update_ledger`. The free part is where a session writes prose it wants to survive
its own context, and where a human answers.

*The fields* are the five in :data:`FIELDS`, in that order. ``last asked`` and ``last
said`` are mechanical: the ``Stop`` hook writes them from the transcript tail (see
:mod:`crowsnest.hook`), stamped with the time, so they are true without anyone deciding
anything. ``state``, ``open questions`` and ``decisions`` are judgements, and only the
session whose ledger it is writes those -- a watcher that authored them would be
inventing the thing it went there to learn. A field is one line when its value is one
line and a bulleted list when it is several; an empty field is the bare label, so a human
opening the file always sees where to type.

:func:`update_ledger` rewrites *only* the fields it is given and leaves every other byte
of the file alone, which is what makes it safe for a hook and a human to write the same
file minutes apart.

The directory is ``<crowsnest data dir>/ledger`` (see :mod:`crowsnest.paths`), and every
function here takes ``ledger_dir=`` so a test -- or a second machine's copy -- points
somewhere else.

>>> import tempfile
>>> where = tempfile.mkdtemp()
>>> _ = update_ledger('lookout', state='working', ledger_dir=where)
>>> page = update_ledger('lookout', decisions=['ship on green'], ledger_dir=where)
>>> page['fields']['state'], page['fields']['decisions']
('working', '- ship on green')
>>> [row['name'] for row in list_ledgers(ledger_dir=where)]
['lookout']
"""

from __future__ import annotations

import hashlib
import os
import re
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from crowsnest.locks import waited
from crowsnest.paths import data_dir

__all__ = [
    "FIELDS",
    "FREE_HEADING",
    "LEDGER_DIRNAME",
    "STAMP_SEP",
    "files_touched",
    "find_ledgers",
    "ledger_conflicts",
    "ledger_dir",
    "ledger_path",
    "list_ledgers",
    "read_ledger",
    "read_ledger_file",
    "record_session",
    "safe_name",
    "session_entries",
    "split_stamp",
    "stamped",
    "update_ledger",
]

#: The subdirectory of the data directory that holds the ledgers.
LEDGER_DIRNAME = "ledger"

#: The fixed fields, in the order they are written. Two are mechanical (``last_asked``,
#: ``last_said``: the hook writes them from the transcript) and three are judgements
#: (``state``, ``open_questions``, ``decisions``: the session itself writes those). The
#: last three are identity, also mechanical: ``sessions`` is the append-only list of
#: every session that has written here (:func:`record_session`), and ``renamed_from`` /
#: ``renamed_to`` link the ledgers one session wrote under two names (crowsnest#42).
FIELDS = (
    "state",
    "state_at",
    "last_asked",
    "last_said",
    "open_questions",
    "decisions",
    "sessions",
    "renamed_from",
    "renamed_to",
    "files_touched",
    "not_run",
    "stale",
)

#: The fields a new ledger is created with. The rename links are added only when a
#: rename happens, so an ordinary ledger does not carry two empty lines about one.
_TEMPLATE_FIELDS = tuple(f for f in FIELDS[:7] if f != "state_at")

#: Everything from the first heading at this level down is the human's, and is never
#: rewritten. A new ledger is created with this one heading and nothing under it.
FREE_HEADING = "## Notes"

#: What separates a field's timestamp from its text, in the fields that carry one.
STAMP_SEP = " · "

_LABELS = {field.replace("_", " "): field for field in FIELDS}
_FIELD_RE = re.compile(r"^(" + "|".join(_LABELS) + r"):[ \t]?(.*)$")
_HEADING_RE = re.compile(r"^#{2,}\s")
_UNSAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


# --------------------------------------------------------------------------------------
# Where


def _dir(path: str | Path | None = None) -> Path:
    return Path(path).expanduser() if path else data_dir() / LEDGER_DIRNAME


def ledger_dir(path: str | Path | None = None) -> Path:
    """Where ledgers live: ``path`` when given, else ``<data dir>/ledger``.

    The directory is not created here; :func:`update_ledger` creates it when it writes.
    """
    return _dir(path)


def safe_name(name: str) -> str:
    """A session name as a file stem: anything outside ``[A-Za-z0-9._-]`` becomes a dash.

    Session names come from ``claude -n <name>`` and are not constrained to be filenames.

    >>> safe_name('cn/xa needs you')
    'cn-xa-needs-you'
    >>> safe_name('  ')
    'unnamed'
    """
    return _UNSAFE_RE.sub("-", (name or "").strip()).strip("-.") or "unnamed"


def ledger_path(name: str, *, ledger_dir: str | Path | None = None) -> Path:
    """The file one session's ledger lives in, whether or not it exists yet.

    >>> ledger_path('lookout', ledger_dir='/x/y').as_posix()
    '/x/y/lookout.md'
    """
    return _dir(ledger_dir) / f"{safe_name(name)}.md"


# --------------------------------------------------------------------------------------
# Stamped values


def stamped(text: str, at: str = "") -> str:
    """A one-line field value carrying its time: ``<when> · <what>``.

    >>> stamped('Fixed and merged.', '2026-09-06T18:14:22+00:00')
    '2026-09-06T18:14:22+00:00 · Fixed and merged.'
    >>> stamped('two\\nlines')
    'two lines'
    """
    text = " ".join((text or "").split())
    return f"{at}{STAMP_SEP}{text}" if at else text


def split_stamp(value: str) -> tuple[str, str]:
    """A stamped value back into ``(when, what)``; ``('', value)`` when it carries no time.

    >>> split_stamp('2026-09-06T18:14:22+00:00 · Fixed and merged.')
    ('2026-09-06T18:14:22+00:00', 'Fixed and merged.')
    >>> split_stamp('just words')
    ('', 'just words')
    """
    when, sep, what = (value or "").partition(STAMP_SEP)
    return (when, what) if sep else ("", value or "")


# --------------------------------------------------------------------------------------
# The format


def _split(text: str) -> tuple[list[str], list[tuple[str, list[str]]], list[str]]:
    """A ledger's three regions: the preamble, the fields with their raw lines, the free part.

    A field's raw lines are kept exactly as they were read, so a field nobody asked to
    change is written back byte for byte. Only a label in :data:`FIELDS` opens a field;
    any other line joins whatever came before it.
    """
    preamble: list[str] = []
    fields: list[tuple[str, list[str]]] = []
    free: list[str] = []
    for index, line in enumerate(text.splitlines()):
        if _HEADING_RE.match(line):
            free = text.splitlines()[index:]
            break
        match = _FIELD_RE.match(line)
        if match:
            fields.append((_LABELS[match.group(1)], [line]))
        elif fields:
            fields[-1][1].append(line)
        else:
            preamble.append(line)
    if fields:  # the blank line before the free part is the free part's, not a field's
        last = fields[-1][1]
        moved: list[str] = []
        while len(last) > 1 and not last[-1].strip():
            moved.insert(0, last.pop())
        free = moved + free
    return preamble, fields, free


def _value_of(raw: list[str]) -> str:
    """The value a field's raw lines carry, without its label and without trailing blanks."""
    head = _FIELD_RE.match(raw[0]).group(2).strip()  # raw[0] is how the field was found
    rest = [line.rstrip() for line in raw[1:]]
    while rest and not rest[-1].strip():
        rest.pop()
    if not rest:
        return head
    return "\n".join(([head] if head else []) + rest)


def _render(label: str, value: str | Sequence[str] | None) -> list[str]:
    """The lines one field occupies. A sequence becomes bullets; one plain line stays inline.

    >>> _render('state', 'working')
    ['state: working']
    >>> _render('decisions', ['ship on green', 'squash'])
    ['decisions:', '- ship on green', '- squash']
    >>> _render('open questions', '')
    ['open questions:']
    """
    if value is None or isinstance(value, str):
        parts = [line.rstrip() for line in (value or "").splitlines()]
    else:
        parts = [f"- {' '.join(str(item).split())}" for item in value]
    while parts and not parts[-1].strip():
        parts.pop()
    if not parts:
        return [f"{label}:"]
    if len(parts) == 1 and not parts[0].lstrip().startswith("-"):
        return [f"{label}: {parts[0].strip()}"]
    return [f"{label}:", *parts]


def _flat(value) -> str:
    """A field value as one comparable string."""
    parts = [value] if isinstance(value, str) else list(value or [])
    return " ".join(" ".join(str(part).split()) for part in parts)


def _template(name: str) -> str:
    body = "\n".join(f"{field.replace('_', ' ')}:" for field in _TEMPLATE_FIELDS)
    return f"# {name}\n\n{body}\n\n{FREE_HEADING}\n"


def _write(path: Path, text: str, *, still: Callable[[], bool] = lambda: True) -> bool:
    """Replace the file in one step, so a hook killed mid-write leaves the old one intact.
    The new text waits in a file of its own: another writer's is never the one moved.
    ``still`` is asked last: when it says no, nothing is written and this is ``False``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # hidden: readers and mirrors skip it; and no longer than a page's own name may be
    tmp = path.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        if written := still():
            os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return written


def _text_of(path: Path, *, errors: str = "strict") -> str | None:
    """The page as it is on disk, ``None`` when there is none. Any other failure to read
    it raises: what is there must not be taken for nothing."""
    try:
        return path.read_text(encoding="utf-8", errors=errors)
    except FileNotFoundError:
        return None


# --------------------------------------------------------------------------------------
# Read, write, list


def field_value(text: str, field: str = "state") -> str:
    """The value of ``field`` in a ledger's ``text``, read exactly as :func:`read_ledger`
    reads it (``""`` when absent).

    >>> field_value("# w\\n\\nstate:done\\nopen questions: none\\n")
    'done'
    """
    _, fields, _ = _split(text)
    values = {key: _value_of(raw) for key, raw in fields}
    return values.get(field, "")


def read_ledger(name: str, *, ledger_dir: str | Path | None = None) -> dict:
    """One session's ledger as a JSON-able dict; a shaped empty one when there is none.

    ``fields`` always carries all of :data:`FIELDS`, missing ones as ``''``, so a caller
    never has to test for a key. ``free`` is the part below the first heading, and
    ``text`` is the file exactly as it is on disk.
    """
    return read_ledger_file(ledger_path(name, ledger_dir=ledger_dir), name=name)


def read_ledger_file(path: str | Path, *, name: str | None = None) -> dict:
    """:func:`read_ledger` for a file already found: this very path is read, whatever it is
    called. ``name`` defaults to its stem."""
    path = Path(path)
    name = path.stem if name is None else name
    try:
        # `errors="replace"`, not strict: a ledger is a file a human edits, and one byte
        # that is not UTF-8 in one of two hundred of them must not raise out of a reader
        # that a roster calls in a loop. A replacement character is a visible, harmless
        # answer; `UnicodeDecodeError` is a `ValueError`, so it would also slip past every
        # `except OSError` written around this.
        text = path.read_text(encoding="utf-8", errors="replace")
        updated_at = path.stat().st_mtime
        exists = True
    except OSError:
        text, updated_at, exists = "", 0.0, False
    _, fields, free = _split(text)
    values = dict.fromkeys(FIELDS, "")
    values.update({key: _value_of(raw) for key, raw in fields})
    return {
        "name": name,
        "path": str(path),
        "exists": exists,
        "updated_at": updated_at,
        "fields": values,
        "free": "\n".join(free).strip("\n"),
        "text": text,
    }


def _stamp(state) -> str:
    """The ``state at`` value for these words: the time and a short hash of the words.

    The hash is what lets a reader tell a stamp that still belongs to the words from one a
    hand edit left behind (:func:`state_stamp`, #393).
    """
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return f"{now} #{_digest(state)}"


def _digest(state) -> str:
    """A short hash of the words of ``state`` as they read back: a list written as bullets
    and the same words read from the file hash alike."""
    text = state if isinstance(state, str) else "\n".join(str(x) for x in state or [])
    words = " ".join(re.sub(r"^\s*[-*]\s+", "", ln).strip() for ln in text.splitlines())
    return hashlib.sha256(" ".join(words.split()).encode()).hexdigest()[:8]


def state_stamp(fields: Mapping) -> str:
    """The time of the ``state`` words, or ``''`` when the stamp is for other words.

    >>> s = _stamp('done — merged')
    >>> state_stamp({'state': 'done — merged', 'state_at': s}) == s.split(' #')[0]
    True
    >>> state_stamp({'state': 'done — merged by hand', 'state_at': s})
    ''
    >>> state_stamp({'state': 'x', 'state_at': '2026-12-01T10:00:00+00:00'})  # no hash: older ledger
    '2026-12-01T10:00:00+00:00'
    """
    stamp = str(fields.get("state_at") or "").strip()
    when, _, digest = stamp.partition(" #")
    if digest and digest != _digest(fields.get("state") or ""):
        return ""
    return when


def update_ledger(
    name: str,
    *,
    ledger_dir: str | Path | None = None,
    restamp: bool = False,
    **fields,
) -> dict:
    """Rewrite the named fields of one ledger and leave every other byte of it alone.

    Each value is a string (one line, or several) or a sequence of strings (rendered as
    bullets); ``None`` means *do not touch this field*, and ``''`` means *empty it*. A
    field the file does not yet have is appended after the ones it does, above the free
    part. The file is created from a template when it is missing.

    ``restamp`` dates ``state`` now even when its words are unchanged (``archivable``: the
    session just vouched for them, #393).

    The page is read and written under a lock (:func:`crowsnest.locks.waited`), since a
    session's Stop hook and its ``crowsnest archivable`` write the same one. A session
    that edits its page itself takes no lock: a page that changed since it was read is
    read again.

    Raises ``ValueError`` on a name that is not one of :data:`FIELDS` -- a typo that
    silently wrote nothing would be worse than a stack trace -- and ``OSError`` when the
    page is there and cannot be read: a new one would take its place.
    """
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown:
        raise ValueError(
            f"not a ledger field: {', '.join(unknown)}; known: {', '.join(FIELDS)}"
        )
    wanted = {key: value for key, value in fields.items() if value is not None}
    with _one_writer(ledger_dir):
        _rewrite(name, wanted, ledger_dir=ledger_dir, restamp=restamp)
    return read_ledger(name, ledger_dir=ledger_dir)


def _one_writer(ledger_dir: str | Path | None):
    """The lock every rewrite of a page in this directory is made under."""
    return waited(_dir(ledger_dir) / ".lock")


#: How often a page that changes under a rewrite is read again before it is written anyway.
_MOST_READS = 5


def _rewrite(
    name: str, wanted: dict, *, ledger_dir: str | Path | None, restamp: bool = False
) -> None:
    """:func:`update_ledger`'s read and write, for a caller that holds the lock."""
    path = ledger_path(name, ledger_dir=ledger_dir)
    for left in reversed(range(_MOST_READS)):
        before = _text_of(path)
        text = _template(name) if before is None else before
        text = _with_fields(text, dict(wanted), restamp=restamp)
        same = partial(_is_still, path, before) if left else lambda: True
        if _write(path, text, still=same):
            return


def _is_still(path: Path, text: str | None) -> bool:
    return _text_of(path) == text


def _with_fields(text: str, wanted: dict, *, restamp: bool) -> str:
    """A page's ``text`` with its ``wanted`` fields rewritten."""
    preamble, parsed, free = _split(text)
    if "state" in wanted and "state_at" not in wanted:
        # The Stop hook rewrites the file every turn, so its mtime dates nothing: the
        # words of ``state`` carry the time they were written (#312). A rewrite of the
        # same words keeps its stamp.
        before = next((_value_of(raw) for key, raw in parsed if key == "state"), None)
        stamp = next((_value_of(raw) for key, raw in parsed if key == "state_at"), "")
        stale = state_stamp({"state": before or "", "state_at": stamp}) == ""
        if restamp or before is None or stale or _flat(before) != _flat(wanted["state"]):
            wanted["state_at"] = _stamp(wanted["state"])
    lines = list(preamble)
    for key, raw in parsed:
        lines += _render(key.replace("_", " "), wanted[key]) if key in wanted else raw
    for key in FIELDS:
        if key in wanted and key not in {k for k, _ in parsed}:
            lines += _render(key.replace("_", " "), wanted[key])
    lines += free
    return "\n".join(lines).rstrip("\n") + "\n"


def list_ledgers(*, ledger_dir: str | Path | None = None) -> list[dict]:
    """Every ledger, most recently written first: name, path, state, and how old it is.

    The cheap sweep. A watcher runs this to see which sessions have said anything lately
    and reads only the ledgers that matter.
    """
    directory = _dir(ledger_dir)
    now = time.time()
    try:
        paths = sorted(directory.glob("*.md"))
    except OSError:
        return []
    rows = []
    for path in paths:
        page = read_ledger(path.stem, ledger_dir=directory)
        rows.append(
            {
                "name": page["name"],
                "path": page["path"],
                "state": page["fields"]["state"],
                "last_said": page["fields"]["last_said"],
                "sessions": page["fields"]["sessions"],
                "updated_at": page["updated_at"],
                "age_seconds": max(0.0, now - page["updated_at"]),
            }
        )
    return sorted(rows, key=lambda row: -row["updated_at"])


# --------------------------------------------------------------------------------------
# Who has been writing (crowsnest#42)
#
# The ledger is keyed by *name* on purpose: it is a corpus's memory, and a ``/clear``, a
# restart or ``claude -n <same name>`` tomorrow all bring a new session id that must land
# in the same file. What the name alone cannot say is *who* wrote it -- so two live
# sessions sharing a name, two names that :func:`safe_name` maps to one stem, and a
# rename all used to land silently. Identity therefore lives *inside* the file.

#: One ``sessions`` entry: ``<session id>@<home> as <name> · first seen <when>``.
_SESSION_RE = re.compile(
    r"^-?\s*(?P<id>[0-9A-Za-z-]+)@(?P<home>\S*)\s+as\s+(?P<name>.*?)"
    + re.escape(STAMP_SEP)
    + r"first seen\s*(?P<at>\S*)\s*$"
)


def session_entries(value: str) -> list[dict]:
    """The ``sessions`` field's entries as ``{id, home, name, first_seen}`` dicts.

    A line that is not an entry (a human's note in the list) is skipped, not an error.

    >>> session_entries('- 5ef2882a@main as cn-proj · first seen 2026-09-09T08:12Z')
    [{'id': '5ef2882a', 'home': 'main', 'name': 'cn-proj', 'first_seen': '2026-09-09T08:12Z'}]
    """
    out = []
    for line in (value or "").splitlines():
        match = _SESSION_RE.match(line.strip())
        if match:
            out.append(
                {
                    "id": match["id"],
                    "home": match["home"],
                    "name": match["name"],
                    "first_seen": match["at"],
                }
            )
    return out


def files_touched(value: str) -> list[dict]:
    """The ``files touched`` field as rows ``{"path", "shared_with"}``: the reply contract's
    machine-readable form (the overlap check and mergeset's disjoint-files oracle read it).

    One path per bullet; ``path  [also: name, name]`` says another session touches it too.
    A path is repo-relative, or ``repo:path`` across repositories; a glob is allowed.

    >>> files_touched('- a/b.py\\n- c.py  [also: other, third]')
    [{'path': 'a/b.py', 'shared_with': []}, {'path': 'c.py', 'shared_with': ['other', 'third']}]
    >>> files_touched('none')
    []
    """
    rows = []
    for line in value.splitlines():
        item = line.strip().removeprefix("-").strip()
        if not item or item.lower() == "none":
            continue
        match = _ALSO_RE.search(item)
        path = item[: match.start()].strip() if match else item
        names = [n.strip() for n in match.group(1).split(",")] if match else []
        rows.append({"path": path, "shared_with": [n for n in names if n]})
    return rows


_ALSO_RE = re.compile(r"\s*\[also:\s*([^\]]*)\]\s*$")


def _bullets(value: str) -> list[str]:
    return [
        line.strip().removeprefix("- ")
        for line in (value or "").splitlines()
        if line.strip()
    ]


def _one_or_list(items: list[str]) -> str | list[str]:
    """One item inline (``renamed from: old``), several as bullets."""
    return items[0] if len(items) == 1 else items


def find_ledgers(session_id: str, *, ledger_dir: str | Path | None = None) -> list[str]:
    """The names of the ledgers a session has written to; ``session_id`` may be a prefix.

    The search the issue wanted the id in the filename for, without the per-process
    shards that would cost: grep the ``sessions`` fields.
    """
    wanted = (session_id or "").strip().lower()
    if not wanted:
        return []
    return [
        row["name"]
        for row in list_ledgers(ledger_dir=ledger_dir)
        if any(
            e["id"].lower().startswith(wanted) for e in session_entries(row["sessions"])
        )
    ]


def record_session(
    name: str,
    session_id: str,
    *,
    home: str = "",
    at: str = "",
    ledger_dir: str | Path | None = None,
) -> dict | None:
    """Append ``session_id`` to the ledger's ``sessions`` unless it is already there.

    Returns the updated page, or ``None`` when nothing was written (the session was
    already recorded) -- the common case, every turn after a session's first.

    When the session is new *here* but already recorded in another ledger, it has been
    renamed: each ledger's ``renamed_from`` / ``renamed_to`` names the other, so the old
    one no longer reads like the ledger of a session that simply ended.
    """
    if not session_id:
        return None
    home = "-".join(str(home or "").split())  # one token, or the entry would never parse

    def read(page: str) -> dict:
        """A page's fields; one that is there and cannot be read raises, for the entries
        it holds are written back with the new one."""
        path = ledger_path(page, ledger_dir=ledger_dir)
        # a byte that is no text is no reason to record nothing (`read_ledger`)
        text = _text_of(path, errors="replace") or ""
        return dict.fromkeys(FIELDS, "") | {k: _value_of(v) for k, v in _split(text)[1]}

    def is_there(sessions: str) -> bool:
        entries = session_entries(sessions)
        return any(e["id"] == session_id and e["home"] == home for e in entries)

    if is_there(read(name)["sessions"]):
        return None
    # every ledger is read for this one: before the lock is taken, not under it
    earlier = [
        other
        for other in find_ledgers(session_id, ledger_dir=ledger_dir)
        if safe_name(other) != safe_name(name)
    ]
    with _one_writer(ledger_dir):
        page = read(name)
        if is_there(page["sessions"]):
            return None
        for other in earlier:
            tos = _bullets(read(other)["renamed_to"])
            if name not in tos:
                renamed = {"renamed_to": _one_or_list(tos + [name])}
                _rewrite(other, renamed, ledger_dir=ledger_dir)
        entry = f"{session_id}@{home} as {name}{STAMP_SEP}first seen {at}".rstrip()
        fields: dict = {"sessions": [*_bullets(page["sessions"]), entry]}
        if earlier:
            froms = _bullets(page["renamed_from"])
            fields["renamed_from"] = _one_or_list(
                froms + [o for o in earlier if o not in froms]
            )
        _rewrite(name, fields, ledger_dir=ledger_dir)
    return read_ledger(name, ledger_dir=ledger_dir)


def ledger_conflicts(
    page: dict, *, live_ids: set[str] | frozenset[str] = frozenset()
) -> list[str]:
    """What is wrong with who writes this ledger, one sentence each; ``[]`` when nothing.

    Two conditions, both of which used to be silent: distinct session *names* writing
    one file (:func:`safe_name` maps them to one stem), and more than one of
    ``live_ids`` -- the sessions running now -- writing it (two live sessions sharing a
    name). A ``/clear`` is neither: the old id is no longer live.

    >>> page = {'fields': {'sessions': '- a1@main as cn/xa · first seen t\\n- b2@main as cn:xa · first seen t'}}
    >>> for problem in ledger_conflicts(page, live_ids={'a1', 'b2'}):
    ...     print(problem)
    names cn/xa, cn:xa all map to this one file
    2 live sessions write here: a1@main, b2@main
    """
    entries = session_entries(page["fields"]["sessions"])
    problems = []
    names = sorted({e["name"] for e in entries})
    if len(names) > 1:
        problems.append(f"names {', '.join(names)} all map to this one file")
    live = [f"{e['id']}@{e['home']}" for e in entries if e["id"] in live_ids]
    if len(live) > 1:
        problems.append(f"{len(live)} live sessions write here: {', '.join(live)}")
    return problems
