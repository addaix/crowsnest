"""One inbox across machines: what waits on the owner elsewhere, on the page they open first.

The relations page is drawn from the sessions of the machine that renders it, so a person
who runs sessions on several machines had one inbox per machine (#257). This module is the
piece in between: every machine that publishes writes what its own inbox holds as one small
JSON file (:func:`snapshot`), sent where ``[relations] share`` says, and the machine whose
page the owner opens reads the files the others left (:func:`read`, ``[relations]
inboxes``) and adds them to its own (:func:`elements`, :func:`merged_answers`).

.. code-block:: toml

    # on a laptop
    [relations]
    share = "me@myserver:/srv/crowsnest-inboxes/"   # writes {machine}.json there

    # on the server that renders the page the owner opens
    [relations]
    inboxes = "/srv/crowsnest-inboxes"

**What a snapshot holds**: the sessions that need the owner, with their asks, and the
unread or labelled answers, already sanitised and capped as the page shows them, with how
many questions and unread answers each session has. Of the sessions that do not wait,
only their ids (the live ones', and those the counts are under), and never a machine's
copy of another's sessions:
each machine speaks for its own. It says on this page only what that machine's own page says,
so its folder is as private as that page: readable by the owner alone.

**A machine that went quiet stays in the inbox**, with a line saying when it was last heard
from; so does one whose file cannot be read. Only removing its file takes a machine off
the page: a laptop that is shut for the night still has its questions.

**A snapshot is input.** It came over a network from another process, so everything in it
is sanitised, bounded and checked again here, as if a session had written it.

>>> row = {"session_id": "a1", "label": "parser", "cwd": "/w/x", "status": "idle",
...        "verdict": {"group": "needs_you", "why": "decision", "reason": "Squash or rebase?"}}
>>> made = snapshot([row, {"session_id": "b2", "label": "docs", "status": "busy"}],
...                 machine="laptop", made_at="2026-01-01T12:00:00+00:00")
>>> made["machine"], [a["label"] for a in made["asks"]]
('laptop', ['parser'])
>>> found = checked(made, machine="laptop")
>>> [(n["data"]["label"], n["data"]["machine"]) for n in elements([found])([])
...  if n.get("type") == "session" and "machine" in n["data"]]
[('parser', 'laptop')]
"""

from __future__ import annotations

import json
import os
import stat
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path

from crowsnest.live import publishable_lines
from crowsnest.relations import (
    ASK_LIMIT,
    WHOLE_ASK_LIMIT,
    _entries,
    _iso,
    _mapping,
    _session_id_of,
    _text,
    _web,
    _when,
    from_sessions,
    from_verdicts,
    node,
)

__all__ = [
    "VERSION",
    "Voices",
    "checked",
    "counted_in",
    "elements",
    "merged_answers",
    "merged_marks",
    "needs_owner",
    "notices",
    "read",
    "snapshot",
    "spoken_for",
    "write",
]

#: The snapshot's shape. Stored data that other machines read: add a field only as
#: optional, and raise this with a reader for the old shape when that is not enough.
VERSION = 1

#: How many asks one machine's snapshot carries, and is read for.
MAX_ASKS = 200

#: How many answer rows of one machine are read: what its own page carries at most.
MAX_ANSWERS = 200

#: The largest snapshot file read. The answers are most of it: fifty unread and a hundred
#: labelled ones of three thousand characters each, with room to spare.
MAX_BYTES = 4_000_000

#: How many sessions one machine's answers are counted from.
MAX_SESSIONS = 5000

#: How many machines' files are read from the folder, in name order.
MAX_MACHINES = 20

#: A machine is late after this many of its own publishing intervals, and never sooner
#: than the page itself would be (:data:`crowsnest.relations_page.DFLT_STALE_MINUTES`).
LATE_INTERVALS = 3

_NAME_LIMIT = 80

#: ... and one of a session's node id.
_NODE_LIMIT = 120

#: How much of a field that comes in is sanitised, in multiples of what is kept of it.
_RAW_FACTOR = 8

#: How many of an item's label ids, and of an ask's own asks, are looked at.
_MAX_IDS = 200
_MAX_PARTS = 20

#: How much of all the texts of a file's asks is read: every line and every character is
#: judged, a few milliseconds a line and up to twenty microseconds a character.
_MAX_LINES = 1000
_MAX_CHARACTERS = 300_000

#: The same for a file's answers, which are longer: a full page of them, and then some.
_MAX_ANSWER_LINES = 6000
_MAX_ANSWER_CHARACTERS = 500_000

#: How much of an answer is read, in multiples of what is kept of it: its own machine cut
#: it already.
_ANSWER_FACTOR = 2

#: A text of one line this short is read whatever came before it, up to twice as many of a
#: file as it may have asks: what the inbox shows of an ask is mostly one.
_SHORT = 200

#: What stands for a text that is past them.
_NOT_READ = "[too long to be read here]"

#: The time of a label whose own cannot be right: any other label is later.
_LONG_AGO = "1970-01-01T00:00:00Z"


def needs_owner(row: Mapping) -> bool:
    """Whether a triaged roster row is in the inbox's *Asks*, by the page's own rule: the
    verdict says it needs its person, or it is stopped at a prompt.

    >>> needs_owner({"verdict": {"group": "needs_you"}}), needs_owner({"status": "waiting"})
    (True, True)
    >>> needs_owner({"status": "waiting", "verdict": {"group": "assistant"}}), needs_owner({})
    (False, False)
    """
    group = _mapping(row.get("verdict")).get("group")
    if row.get("status") == "exited" or group == "assistant":
        return False
    return group == "needs_you" or row.get("status") == "waiting"


def snapshot(
    rows: Sequence[Mapping],
    *,
    machine: str,
    made_at: str,
    every: float | None = None,
    answers: Mapping | None = None,
    answered_in: Mapping[str, Sequence[int]] | None = None,
    marks: Mapping[str, Mapping] | None = None,
    line_of: Callable[[Mapping], str] | None = None,
) -> dict:
    """What this machine's inbox holds, for the other machines' pages.

    ``rows`` are this machine's own triaged roster rows, ``answers`` its inbox's answers
    (:func:`crowsnest.relations_page.inbox_answers`; ``None`` when they were not read,
    which is not the same as none) and ``answered_in`` how many are unread and how many
    were asked in each session, by its node id: a page may take one session's count and not
    another's. ``marks`` is what the owner's record needs to label each ask, by session
    node id, and ``line_of(row)`` the generated line an ask leads with.
    ``every`` is how many seconds usually pass between two snapshots, when known.
    """
    asks = []
    for row in rows:
        if not needs_owner(row) or not row.get("session_id"):
            continue
        verdict = _mapping(row.get("verdict"))
        ask = {
            **row,
            "label": _label(row),
            "status_since": _iso(row.get("status_since")),
            "url": row.get("session_url"),
            "verdict": verdict,
            "action": line_of(row) if line_of else "",
            "mark": (marks or {}).get(_session_id_of(row)),
        }
        asks.append(_ask(ask))
    return {
        "v": VERSION,
        "machine": _text(machine, limit=_NAME_LIMIT),
        "made_at": made_at,
        "every": round(float(every)) if every and every > 0 else None,
        "asks": asks[:MAX_ASKS],
        # live here and asking nothing: an older file's ask of one of them is over
        "quiet": [
            _session_id_of(row)
            for row in rows
            if row.get("session_id")
            and row.get("status") != "exited"
            and not needs_owner(row)
        ][:MAX_SESSIONS],
        "answers": None
        if answers is None
        else {
            "rows": list(answers.get("rows") or ()),
            "sessions": {
                key: [int(unread), int(asked)]
                for key, (unread, asked) in _at_most(
                    answered_in or {},
                    first={str(r.get("node") or "") for r in answers.get("rows") or ()},
                    sessions=MAX_SESSIONS,
                ).items()
            },
        },
    }


def _at_most(
    counts: Mapping[str, Sequence[int]],
    *,
    first: Collection[str] = (),
    sessions: int = MAX_SESSIONS,
) -> dict[str, Sequence[int]]:
    """``counts`` of at most ``sessions`` sessions, those in ``first`` before any other, and
    the sum of the rest under ``""``, so that nothing is left out of the total without a
    word. A reader cannot tell one of the rest from a session it counts itself, so ``first``
    has those with a row of their own.

    >>> _at_most({"session:a": (1, 2), "session:b": (3, 4), "": (0, 5)}, sessions=2)
    {'session:a': (1, 2), '': (3, 9)}
    >>> _at_most({"session:a": (1, 2), "session:b": (3, 4)}, first=["session:b"], sessions=1)
    {'': (4, 6)}
    >>> _at_most({"session:a": (1, 2)})
    {'session:a': (1, 2)}
    """
    if len(counts) <= sessions:
        return dict(counts)
    named = sorted((key for key in counts if key), key=lambda key: key not in first)
    named = named[: max(0, sessions - 1)]
    others = [counts[key] for key in counts.keys() - set(named)]
    rest = (sum(c[0] for c in others), sum(c[1] for c in others))
    return {**{key: counts[key] for key in named}, "": rest}


def counted_in(
    questions: Iterable[Mapping], *, labels: Mapping[str, Mapping] | None = None
) -> dict[str, tuple[int, int]]:
    """How many answers are unread, and how many questions were asked, in each session, by
    its node id (``""`` for the questions of none): the counts of
    :func:`crowsnest.relations_page.inbox_answers`, session by session.

    >>> counted_in([{"session_id": "a", "unread": True}, {"session_id": "a"}, {}])
    {'session:a': (1, 2), '': (0, 1)}
    """
    from crowsnest.relations_page import inbox_answers

    asked_in: dict[str, list] = {}
    for each in questions:
        key = _session_id_of(each) if each.get("session_id") else ""
        asked_in.setdefault(key, []).append(each)
    found = {
        key: inbox_answers(asked, labels=labels, shown=0, kept=0)
        for key, asked in asked_in.items()
    }
    return {key: (one["unread"], one["asked"]) for key, one in found.items()}


def _field(value, limit: int) -> str:
    """``value`` as text the page may show, at most ``limit`` characters: what is far past
    them is cut first, since the sanitiser reads every character it is given."""
    return _text(str(value or "")[: limit * _RAW_FACTOR], limit=limit)


def _words(value, limit: int, *, factor: int = _RAW_FACTOR) -> str:
    """:func:`_field` with its line breaks."""
    return publishable_lines(str(value or "")[: limit * factor], limit)


def _words_of_a_file(
    *,
    lines: int = _MAX_LINES,
    characters: int = _MAX_CHARACTERS,
    factor: int = _RAW_FACTOR,
) -> Callable[[object, int], str]:
    """:func:`_words` for one file: a text that does not fit in what is left of
    ``lines`` lines and ``characters`` characters is not read, and says so, unless it is
    one short line (:data:`_SHORT`). It is never cut there, nor read as one line: a secret
    that a line break cut is only seen in all its lines."""
    lines_left, left, short_left = lines, characters, 2 * MAX_ASKS

    def words(value, limit: int) -> str:
        nonlocal lines_left, left, short_left
        text = str(value or "")[: limit * factor]
        many = len(text.splitlines())
        if many > lines_left or len(text) > left:
            if many > 1 or len(text) > _SHORT or not short_left:
                return _NOT_READ
            short_left -= 1
            return _words(text, limit)
        lines_left, left = lines_left - many, left - len(text)
        return _words(text, limit)

    return words


def _label(row: Mapping) -> str:
    """A session as its own machine names it: with its home, where that machine has several."""
    from crowsnest.lineage import address

    return address(row)


def _ask(found: Mapping, *, words: Callable[[object, int], str] = _words) -> dict:
    """One ask of a snapshot, every string sanitised and bounded: used on the way out and
    again on the way in, where ``words`` counts the file's lines."""
    verdict = _mapping(found.get("verdict"))
    parts = islice(_entries(verdict.get("asks")), _MAX_PARTS)
    asks = [words(a.get("text"), WHOLE_ASK_LIMIT) for a in parts]
    return {
        "session_id": _field(found.get("session_id"), _NAME_LIMIT),
        "label": _field(found.get("label"), _NAME_LIMIT),
        "status": _field(found.get("status"), _NAME_LIMIT),
        "status_since": _field(found.get("status_since"), 40),
        "waiting_for": _field(found.get("waiting_for"), ASK_LIMIT),
        "model": _field(found.get("model"), _NAME_LIMIT),
        "project": _field(found.get("project"), _NAME_LIMIT),
        "cwd": _field(found.get("cwd"), 400),
        "repo_url": _web(found.get("repo_url")),
        "url": _web(found.get("url")),
        "action": _field(found.get("action"), ASK_LIMIT),
        "verdict": {
            "group": _field(verdict.get("group"), 40),
            "why": _field(verdict.get("why"), 40),
            "reason": words(verdict.get("reason"), WHOLE_ASK_LIMIT),
            "asks": [{"text": text} for text in asks if text],
            "source": _field(verdict.get("source"), _NAME_LIMIT),
            "said_at": _field(verdict.get("said_at"), 40),
        },
        "mark": _mark(found.get("mark")),
    }


def _mark(found) -> dict | None:
    """What labelling an ask needs, checked: an item id that is one, and label ids."""
    from crowsnest.attention import is_item_id

    found = _mapping(found)
    if not is_item_id(found.get("item")):
        return None
    mark = {
        "item": found["item"],
        "rev": _field(found.get("rev"), _NAME_LIMIT),
        "said": _field(found.get("said"), 40),
    }
    if found.get("at"):
        mark["ids"] = _label_ids(found.get("ids"))
        mark["at"] = _field(found.get("at"), 40)
    return mark


def _label_ids(found) -> list[str]:
    """The label ids among ``found``, by the rule a page's own labels are read with."""
    from crowsnest.labels import LABELS_KEY, read_entry

    ids = list(found[:_MAX_IDS]) if isinstance(found, (list, tuple)) else []
    return (read_entry({"ext": {LABELS_KEY: {"ids": ids}}}) or {}).get("ids") or []


def write(made: Mapping, path: str | Path) -> Path:
    """Keep a snapshot at ``path``, whole or not at all and for its owner's eyes only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as out:
        json.dump(made, out, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------------------------------
# Reading the other machines'
# ---------------------------------------------------------------------------------------


def read(folder: str | Path, *, me: str = "") -> list[dict]:
    """The other machines' snapshots in ``folder``, one per ``<machine>.json``, checked.

    A file that cannot be read is a machine with an ``error`` and nothing else, never one
    left out; a folder that is not there is one such entry with no name, and so are the
    files past :data:`MAX_MACHINES`. ``me`` is this machine's own name: its file, when the
    folder has it too, is not read.

    >>> [(m["machine"], bool(m["error"])) for m in read("/nonexistent-for-doctest")]
    [('', True)]
    """
    try:
        root = Path(folder).expanduser()
        files = sorted(
            f
            for f in root.iterdir()
            if f.suffix == ".json" and not f.name.startswith(".") and f.stem != me
        )
    except (OSError, RuntimeError, ValueError) as exc:  # "~nobody/x", a NUL in the path
        return [_failed("", f"the folder could not be read ({type(exc).__name__})")]
    found = [_read_one(file, me=me) for file in files[:MAX_MACHINES]]
    if left := files[MAX_MACHINES:]:
        found.append(_failed("", f"{len(left)} more files were not read"))
    return found


def _failed(machine: str, why: str) -> dict:
    return {
        "machine": _text(machine, limit=_NAME_LIMIT),
        "made_at": "",
        "every": None,
        "asks": [],
        "quiet": None,
        "answers": None,
        "error": why,
    }


def _read_one(file: Path, *, me: str = "") -> dict:
    """One machine's snapshot; the file's name is the machine's, whatever is inside.
    Nothing in a file may cost the page more than that machine's rows."""
    try:
        if not stat.S_ISREG(file.stat().st_mode):  # a pipe or a device has no end
            return _failed(file.stem, "its file is not a plain file")
        with file.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return _failed(file.stem, "its file is too large to be one")
        found = json.loads(data.decode("utf-8"))
        if me and _mapping(found).get("machine") == me:
            return _failed(file.stem, "its file says it is this machine's own")
        return checked(found, machine=file.stem)
    except OSError:
        return _failed(file.stem, "its file could not be read")
    except Exception:  # noqa: BLE001 -- see above
        return _failed(file.stem, "its file is damaged")


def checked(found, *, machine: str) -> dict:
    """A snapshot as this page may use it: every string sanitised and bounded again, every
    field of the type it should be, and ``error`` saying why there is nothing in it.

    >>> checked({"v": 99}, machine="laptop")["error"]
    'its file was written by a newer crowsnest'
    >>> checked({"v": 1, "made_at": "yesterday"}, machine="laptop")["error"]
    'its file does not say when it was made'
    """
    found = _mapping(found)
    version = found.get("v")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        return _failed(machine, "its file is not an inbox")
    if version > VERSION:
        return _failed(machine, "its file was written by a newer crowsnest")
    made_at = str(found.get("made_at") or "")
    moment = _when(made_at)
    try:
        moment = moment and moment.astimezone(timezone.utc)
    except OverflowError:  # a time zone away from the first or the last day there is
        moment = None
    if moment is None:
        return _failed(machine, "its file does not say when it was made")
    every = found.get("every")
    known = isinstance(every, (int, float)) and not isinstance(every, bool)
    return {
        "machine": _text(machine, limit=_NAME_LIMIT),
        "made_at": moment.isoformat(timespec="seconds"),
        "every": float(min(every, 7 * 86400)) if known and 0 < every else None,
        "asks": _asks(found.get("asks")),
        "quiet": _quiet(found.get("quiet")),
        "answers": _answers(found.get("answers")),
        "error": "",
    }


def _asks(found) -> list[dict]:
    """A snapshot's asks, checked. The cap comes first: checking one takes far longer than
    reading it, and a file has room for a great many."""
    given = _entries(found if isinstance(found, list) else ())
    waiting = (a for a in given if a.get("session_id") and needs_owner(a))
    words = _words_of_a_file()
    asks = [_ask(a, words=words) for a in islice(waiting, MAX_ASKS)]
    return [a for a in asks if a["session_id"] and needs_owner(a)]


def _quiet(found) -> list[str] | None:
    """The sessions a snapshot says ask nothing; ``None`` when it does not say (one that a
    crowsnest older than the field wrote)."""
    if not isinstance(found, list):
        return None
    given = {k for k in found[:MAX_SESSIONS] if isinstance(k, str)}
    return sorted(
        _field(k, _NODE_LIMIT)
        for k in given
        if k.startswith("session:") and len(k) <= _NODE_LIMIT
    )


def _answers(found) -> dict | None:
    """A snapshot's answers, checked; ``None`` when that machine did not read them. A
    session's count is never less than the rows of it that are listed."""
    if not isinstance(found, Mapping):
        return None
    listed, rows = set(), []
    words = _words_of_a_file(
        lines=_MAX_ANSWER_LINES,
        characters=_MAX_ANSWER_CHARACTERS,
        factor=_ANSWER_FACTOR,
    )
    given = found.get("rows")
    for each in list(_entries(given if isinstance(given, list) else ()))[:MAX_ANSWERS]:
        row = _answer(each, words=words)
        if row["id"] and row["id"] in listed:
            continue
        listed.add(row["id"])
        rows.append(row)
    sessions = _sessions(found.get("sessions"))
    least: dict[str, list[int]] = {}
    for row in rows:
        count = least.setdefault(row["node"], [0, 0])
        count[0] += _counted({**row, "labelled": ""})  # as its machine counted it
        count[1] += 1
    for key, (unread, asked) in least.items():
        had = sessions.get(key, [0, 0])
        sessions[key] = [max(unread, had[0]), max(asked, had[1])]
    return {"rows": rows, "sessions": sessions}


def _counted(row: Mapping) -> bool:
    """Whether an answer row is one of the unread count. A label whose time cannot be right
    is older than the answer, so it hides nothing on the page and takes nothing off."""
    from crowsnest.labels import hidden

    lapsed = row.get("answered") and row.get("labelled") == _LONG_AGO
    labels = () if lapsed else row.get("labels") or ()
    return not row.get("read") and not hidden(labels)


def _sessions(found) -> dict[str, list[int]]:
    """How many answers are unread, and how many questions were asked, in each session."""
    found = found if isinstance(found, dict) else {}
    out = {}
    for key, counts in list(found.items())[:MAX_SESSIONS]:
        if key and not key.startswith("session:"):
            continue
        key = _field(key, _NODE_LIMIT)
        if isinstance(counts, list) and len(counts) == 2:
            asked = _count(counts[1])
            out[key] = [min(_count(counts[0]), asked), asked]
    return out


def _count(value) -> int:
    """``value`` as a count: a whole number, else 0.

    >>> _count(3), _count(-1), _count("7"), _count(True), _count(None)
    (3, 0, 0, 0, 0)
    """
    if not isinstance(value, int) or isinstance(value, bool):
        return 0
    return max(0, min(value, 1_000_000))


def _answer(row: Mapping, *, words: Callable[[object, int], str] = _words) -> dict:
    """One answer row as the page's inbox lists it, checked."""
    from crowsnest.attention import is_item_id
    from crowsnest.relations_page import _STATES, ANSWER_LIMIT, QUESTION_LIMIT

    state = str(row.get("state") or "")
    asked_in = str(row.get("node") or "")
    out = {
        "id": row["id"] if is_item_id(row.get("id")) else "",
        "rev": _field(row.get("rev"), _NAME_LIMIT),
        "q": _field(row.get("q"), QUESTION_LIMIT),
        "gist": _field(row.get("gist"), QUESTION_LIMIT),
        "a": words(row.get("a"), ANSWER_LIMIT)[:ANSWER_LIMIT],
        "cut": bool(row.get("cut")),
        "state": state if state in _STATES else "",
        "who": _field(row.get("who"), _NAME_LIMIT),
        "node": _field(asked_in, _NODE_LIMIT) if asked_in.startswith("session:") else "",
        "asked": _field(row.get("asked"), 40),
        "answered": _field(row.get("answered"), 40),
        "by": _field(row.get("by"), _NAME_LIMIT),
        "url": _web(row.get("url")),
    }
    if row.get("labelled"):
        out["labels"] = _label_ids(row.get("labels"))
        out["labelled"] = _field(row.get("labelled"), 40)
    if row.get("read"):
        out["read"] = True
    return out


# ---------------------------------------------------------------------------------------
# Adding them to this machine's page
# ---------------------------------------------------------------------------------------


def _late_after(found: Mapping) -> int:
    """After how many minutes a machine's snapshot is late."""
    from crowsnest.relations_page import DFLT_STALE_MINUTES

    usual = (found.get("every") or 0) * LATE_INTERVALS / 60
    return max(DFLT_STALE_MINUTES, round(usual))


def notices(found: Iterable[Mapping]) -> list[dict]:
    """What the page needs to say that a machine went quiet: its name, when its snapshot
    was made, after how many minutes that is late, and why there is none."""
    return [
        {
            "name": m["machine"],
            "as_of": m["made_at"],
            "late_after": _late_after(m),
            "error": m["error"],
        }
        for m in found
    ]


@dataclass(frozen=True)
class Voices:
    """Who speaks for each session (:func:`spoken_for`)."""

    #: This machine's roster rows, a synced copy's in its own machine's words when those
    #: are fresh.
    rows: list[dict]
    #: The other machines' snapshots, each with only the sessions it speaks for.
    found: list[dict]
    #: The questions this machine counts.
    questions: list[Mapping]
    #: A synced copy's questions of the sessions their own machine speaks for: listed
    #: where the owner labelled them here, never counted.
    copied: list[Mapping]
    #: The machine of each session this one has only as a synced copy, by node id: the
    #: name of the copy's home.
    machine_of: dict[str, str]


def spoken_for(
    rows: Sequence[Mapping],
    found: Sequence[Mapping],
    *,
    far: Collection[str],
    as_of: str,
    questions: Sequence[Mapping] = (),
    items: Mapping[str, str] | None = None,
) -> Voices:
    """One voice for each session, for what it asks and for its answers.

    - A session of *this* machine (one with a row or a question in a home that is not in
      ``far``) is spoken for by this machine alone.
    - A machine whose Claude home is synced here (``far`` names those homes) has its
      sessions on this roster already, judged without their ledgers, which are not synced.
      Its own snapshot knows better while it is not late; when it is late, the copy
      stands: it may be newer. What the copy asks stands too when that snapshot lists no
      ask of the session: an ask too many is seen, one too few is not.
    - Of several snapshots with one session (a machine that was renamed) the newest that
      is not late speaks, else the newest; one whose clock is ahead comes last. One that
      says a session is live there and asks nothing silences the ask of a late one made
      before it, never that of one that is not late: the session may have moved there.
      (One that does not say which are, as an older crowsnest's, silences those whose
      answers it counts.) A session open on two machines at once, idle on the one, is
      silenced on the other once that one is late.

    ``items`` says which session each item of this machine's record is of, by item id: a
    snapshot that names one for another session, or one that another snapshot named
    before it, has it taken out, since a label on the page is kept by item.
    """
    now = _when(as_of) or datetime.now(timezone.utc)
    homes_of: dict[str, set[str]] = {}
    for each in (*rows, *questions):
        homes_of.setdefault(_session_id_of(each), set()).add(str(each.get("home") or ""))
    copies = {key for key, homes in homes_of.items() if homes <= set(far)}
    machine_of = {key: _text(min(homes_of[key])) for key in copies}
    # what runs here: not the rows of a synced home, whose machine speaks for itself
    here = {_session_id_of(r) for r in rows if str(r.get("home") or "") not in set(far)}
    owner = dict(items or {})

    def mine_to_name(item: str, key: str) -> bool:
        return owner.setdefault(item, key) == key

    asking: dict[str, Mapping] = {}
    answering: set[str] = set()
    quiet: dict[str, datetime] = {}  # when a machine last said a session asks nothing
    always = datetime.max.replace(tzinfo=timezone.utc)
    kept: dict[int, dict] = {}
    for machine in sorted(found, key=lambda m: _standing(m, now)):
        fresh = _standing(machine, now)[0] == 0

        def speaks(key: str, *, fresh=fresh) -> bool:
            return key not in homes_of or (fresh and key in copies)

        def asks_there(key: str, *, fresh=fresh) -> bool:
            # it ran here once and does not now, whatever is known of it from then
            return speaks(key) or (fresh and key not in here)

        made = _when(machine["made_at"]) or now
        latest = min(now, made)
        asks = []
        for ask in machine["asks"]:
            key = _session_id_of(ask)
            silenced = not fresh and key in quiet and quiet[key] >= made
            if key in asking or silenced or not asks_there(key):
                continue
            mark = ask["mark"]
            if mark and not mine_to_name(mark["item"], key):
                mark = None
            if mark and mark.get("at"):
                mark = {**mark, "at": _label_time(mark["at"], machine, now)}
            asking[key] = ask = {**ask, "mark": mark}
            asks.append(ask)
        for key in machine.get("quiet") or ():
            quiet.setdefault(key, made)  # the newest come first
        answers = machine["answers"]
        if answers:
            counts = {
                key: count
                for key, count in answers["sessions"].items()
                # one that counts no question of a copy's session does not know it
                if not key or (key not in answering and speaks(key) and count[1])
            }
            answering.update(filter(None, counts))
            if machine.get("quiet") is None:
                quiet.update(dict.fromkeys(filter(None, counts), always))
            listed = []
            for row in answers["rows"]:
                if row["node"] not in counts:
                    continue
                if row["id"] and not mine_to_name(row["id"], row["node"]):
                    row = {**row, "id": ""}
                times = {
                    k: _by(row[k], latest) for k in ("asked", "answered") if row.get(k)
                }
                if row.get("labelled"):
                    times["labelled"] = _label_time(row["labelled"], machine, now)
                listed.append({**row, **times})
            answers = {"rows": listed, "sessions": counts}
        kept[id(machine)] = {**machine, "asks": asks, "answers": answers}
    out = []
    for row in rows:
        ask = asking.get(_session_id_of(row))
        if ask is not None:
            row = {**row, "status": ask["status"], "verdict": ask["verdict"]}
            row["waiting_for"] = ask["waiting_for"]
            if _when(
                ask["status_since"]
            ):  # since when it has the status its machine says
                row["status_since"] = _seconds(ask["status_since"])
        out.append(row)
    told = [_session_id_of(q) in answering for q in questions]
    return Voices(
        rows=out,
        found=[kept[id(m)] for m in found],
        questions=[q for q, by_it in zip(questions, told) if not by_it],
        copied=[q for q, by_it in zip(questions, told) if by_it],
        machine_of=machine_of,
    )


def _standing(machine: Mapping, now: datetime) -> tuple[int, float]:
    """Where a snapshot stands among others: the fresh ones first, then the late, then
    those whose clock is ahead (it cannot say how old they are); in each, the newest."""
    made = _when(machine["made_at"])
    if made is None:
        return 2, 0.0
    age = (now - made).total_seconds()
    late = _late_after(machine) * 60
    return (2 if age <= -late else 1 if age >= late else 0), age


def _by(at: str, latest: datetime) -> str:
    """``at``, or ``latest`` when it says something later: nothing in a snapshot happened
    after it was made, or has not happened yet."""
    when = _when(at)
    return latest.isoformat(timespec="seconds") if when and when > latest else at


def _label_time(at: str, machine: Mapping, now: datetime) -> str:
    """When a label of a snapshot was set. A clock a little ahead is ``now`` (and a label
    may be set while the snapshot is made, so after its ``made_at``); a time further ahead
    cannot be right, and gives way to a label set here, whose time is known."""
    when = _when(at)
    if when is None or when <= now:
        return at
    ahead = (when - now).total_seconds() > _late_after(machine) * 60
    return _LONG_AGO if ahead else now.isoformat(timespec="seconds")


def elements(
    found: Sequence[Mapping], *, me: str = "", machine_of: Mapping[str, str] | None = None
) -> Callable[[Sequence[Mapping]], Iterable[dict]]:
    """A reader (:mod:`crowsnest.relations`'s ``sources`` seam) of the other machines'
    asks: each waiting session with its machine, folder and repository, and ``machine``
    on every session's node, the ones of this machine too (``me``).

    A folder and a machine are keyed by the machine's name, so ``/w/x`` on two machines is
    two folders, while one repository checked out on both is one repository. A session
    this roster already has keeps its place here and gains its machine's name. ``found``
    and ``machine_of`` are what :func:`spoken_for` left: whoever may not speak for a
    session is out of it, and a session that is only a synced copy has its own machine,
    as has one that ran here once and now asks from another.

    >>> theirs = [{"machine": "laptop", "asks": [_ask({"session_id": "a1", "label": "p",
    ...     "cwd": "/w/x", "verdict": {"group": "needs_you", "reason": "Go?"}})]}]
    >>> read = elements(theirs, me="server")
    >>> [e["id"] for e in read([{"session_id": "b2", "label": "q"}]) if "source" not in e]
    ['session:b2', 'session:a1', 'owner:me', 'session:a1', 'machine:laptop', 'folder:laptop:/w/x', 'session:a1']
    """

    asks_on = {_session_id_of(a): m["machine"] for m in found for a in m["asks"]}
    asks_on.update(machine_of or {})

    def reader(rows: Sequence[Mapping]) -> Iterable[dict]:
        here = set()
        for row in rows:
            full = _session_id_of(row)
            key = full.split(":", 1)[1]
            here.add(key)
            yield node("session", key, machine=asks_on.get(full) or _text(me))
        for machine in found:
            name = machine["machine"]
            for ask in machine["asks"]:
                key = _session_id_of(ask).split(":", 1)[1]
                extra = {"machine": name, "action": ask["action"]}
                if key in here:
                    yield node("session", key, action=ask["action"])
                    continue
                row = {
                    **ask,
                    "home": name,
                    "session_url": ask["url"],
                    "said_at": ask["verdict"]["said_at"],
                    "status_since": None,
                }
                # first, so its own name for itself is the one shown: the machine is
                # said beside it, not in it
                yield node(
                    "session", key, ask["label"], since=ask["status_since"], **extra
                )
                yield from from_sessions([row])
                yield from from_verdicts([row])

    return reader


def merged_marks(
    mine: Mapping[str, Mapping],
    found: Sequence[Mapping],
    *,
    store=None,
) -> dict[str, dict]:
    """What labelling each ask needs, the other machines' asks included.

    A label set on this page is kept in this machine's record, whichever machine the ask
    is from, and one set on that machine's page is in its own: the later of the two is
    the one that counts. ``found`` is what :func:`spoken_for` left.
    """
    from crowsnest import labels as _labels

    out = {key: dict(mark) for key, mark in mine.items()}
    theirs = {
        _session_id_of(ask): {**ask["mark"], "on": machine["machine"]}
        for machine in found
        for ask in machine["asks"]
        if ask["mark"]
    }
    held = _labels.of_items([m["item"] for m in theirs.values()], store=store)
    for key, mark in theirs.items():
        out[key] = _later_label(
            mark, held.get(mark["item"]), rev=mark["rev"], said=mark["said"]
        )
    return out


def _later_label(mark: Mapping, entry: Mapping | None, *, rev: str, said: str) -> dict:
    """``mark`` with this machine's labels ``entry`` when that is the later one."""
    from crowsnest import labels as _labels

    out = dict(mark)
    if entry and _seconds(entry.get("at")) >= _seconds(out.get("at")):
        out["ids"] = _labels.effective(entry, rev=rev, said_at=said)
        out["at"] = str(entry.get("at") or "")
    return out


def _seconds(text) -> float:
    """An ISO time in Unix seconds, 0 for none (:func:`crowsnest.relations_page.moment`)."""
    from crowsnest.relations_page import moment

    return moment(text)


def merged_answers(
    mine: Mapping,
    found: Sequence[Mapping],
    *,
    me: str = "",
    machine_of: Mapping[str, str] | None = None,
    copied: Iterable[Mapping] = (),
    store=None,
    shown: int | None = None,
    kept: int | None = None,
) -> dict:
    """This machine's answers (:func:`crowsnest.relations_page.inbox_answers`) and the
    other machines', as one list in the same order and under the same caps, each row
    naming its ``machine``. The counts are of all of them; ``elsewhere``, when there is
    any, is how many of the unread ones are not in the list, by the machine that has them.

    ``found`` is what :func:`spoken_for` left, so no session is counted twice.
    ``machine_of`` names the machine of the rows of a synced copy, by session node id;
    the others are of ``me``. ``copied`` are rows of such a copy that its own machine
    speaks for: listed when that machine does not list them, never counted. A label set
    here on another machine's answer is in this machine's record; the later of it and that
    machine's own counts, and the unread count follows what it hides or brings back.

    >>> def row(i, at, node, **more):
    ...     return {"id": i, "q": i, "answered": at, "asked": at, "rev": "", "node": node, **more}
    >>> mine = {"rows": [row("m1", "2026-01-02T00:00:00Z", "session:a")], "unread": 1, "asked": 4}
    >>> theirs = [{"machine": "laptop", "answers": {"sessions": {"session:b": [8, 20]},
    ...     "rows": [row("t1", "2026-01-03T00:00:00Z", "session:b")]}}]
    >>> out = merged_answers(mine, theirs, me="server", store={})
    >>> [(r["id"], r["machine"]) for r in out["rows"]], out["unread"], out["asked"]
    ([('t1', 'laptop'), ('m1', 'server')], 9, 24)
    """
    from crowsnest import labels as _labels
    from crowsnest.relations_page import ANSWERS_SHOWN, KEPT_SHOWN

    shown = ANSWERS_SHOWN if shown is None else shown
    kept = KEPT_SHOWN if kept is None else kept

    far = machine_of or {}
    rows = [
        {**r, "machine": far.get(r.get("node")) or me} for r in mine.get("rows") or ()
    ]
    unread, asked = int(mine.get("unread") or 0), int(mine.get("asked") or 0)
    seen = set()
    source: dict[int, int] = {}  # which of `found` a row is from
    unread_in: dict[int, int] = {}
    for nth, machine in enumerate(found):
        answers = machine.get("answers")
        if not answers:
            continue
        before = unread
        unread += sum(count[0] for count in answers["sessions"].values())
        asked += sum(count[1] for count in answers["sessions"].values())
        held = _labels.of_items((r["id"] for r in answers["rows"]), store=store)
        for row in answers["rows"]:
            seen.add(row["id"])
            was = _counted({**row, "labelled": ""})  # as its own machine counted it
            row = {**row, "machine": machine["machine"]}
            mark = {"ids": row.get("labels") or [], "at": row.get("labelled") or ""}
            mark = _later_label(
                mark, held.get(row["id"]), rev=row["rev"], said=row["answered"]
            )
            if mark["at"]:
                row["labels"], row["labelled"] = mark["ids"], mark["at"]
            unread += _counted(row) - was
            source[id(row)] = nth
            rows.append(row)
        unread_in[nth] = unread - before
    rows += [
        {**r, "machine": far.get(r.get("node")) or me, "read": True}
        for r in copied
        if r.get("id") not in seen
    ]

    def when(row) -> float:
        return _seconds(row.get("answered") or row.get("asked"))

    rows.sort(key=when, reverse=True)
    first = [r for r in rows if _counted(r)][: max(0, shown)]
    labelled = [r for r in rows if not _counted(r) or r.get("labels")]
    taken = {id(r) for r in first}
    labelled = [r for r in labelled if id(r) not in taken][: max(0, kept)]
    for row in first:
        if id(row) in source:
            unread_in[source[id(row)]] -= 1
    elsewhere = {found[n]["machine"]: left for n, left in unread_in.items() if left > 0}
    return {
        "rows": [*first, *labelled],
        "unread": max(0, unread),
        "asked": asked,
        **({"elsewhere": elsewhere} if elsewhere else {}),
    }
