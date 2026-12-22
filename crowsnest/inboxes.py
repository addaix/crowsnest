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
unread or labelled answers, already sanitised and capped as the page shows them. Of the
sessions that do not wait, only the ids of those whose answers are counted, and never a machine's copy of another's sessions: each
machine speaks for its own. It says on this page only what that machine's own page says,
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
from datetime import datetime, timezone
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
    "checked",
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

#: How many session ids one machine's answers are counted from.
MAX_SESSIONS = 5000

#: How many machines' files are read from the folder, in name order.
MAX_MACHINES = 20

#: A machine is late after this many of its own publishing intervals, and never sooner
#: than the page itself would be (:data:`crowsnest.relations_page.DFLT_STALE_MINUTES`).
LATE_INTERVALS = 3

_NAME_LIMIT = 80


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
    answered_in: Iterable[str] = (),
    marks: Mapping[str, Mapping] | None = None,
    line_of: Callable[[Mapping], str] | None = None,
) -> dict:
    """What this machine's inbox holds, for the other machines' pages.

    ``rows`` are this machine's own triaged roster rows, ``answers`` its inbox's answers
    (:func:`crowsnest.relations_page.inbox_answers`; ``None`` when they were not read,
    which is not the same as none) and ``answered_in`` the ids of the sessions they were
    counted from, so that a page with a synced copy counts them once; ``marks`` what the owner's record needs to label each
    ask, by session node id, and ``line_of(row)`` the generated line an ask leads with.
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
        "answers": None
        if answers is None
        else {**answers, "sessions": sorted(set(answered_in))[:MAX_SESSIONS]},
    }


def _label(row: Mapping) -> str:
    """A session as its own machine names it: with its home, where that machine has several."""
    from crowsnest.lineage import address

    return address(row)


def _ask(found: Mapping) -> dict:
    """One ask of a snapshot, every string sanitised and bounded: used on the way out and
    again on the way in."""
    verdict = _mapping(found.get("verdict"))
    asks = [
        publishable_lines(str(a.get("text") or ""), WHOLE_ASK_LIMIT)
        for a in _entries(verdict.get("asks"))
    ]
    return {
        "session_id": _text(found.get("session_id"), limit=_NAME_LIMIT),
        "label": _text(found.get("label"), limit=_NAME_LIMIT),
        "status": _text(found.get("status"), limit=_NAME_LIMIT),
        "status_since": _text(found.get("status_since"), limit=40),
        "waiting_for": _text(found.get("waiting_for"), limit=ASK_LIMIT),
        "model": _text(found.get("model"), limit=_NAME_LIMIT),
        "project": _text(found.get("project"), limit=_NAME_LIMIT),
        "cwd": _text(found.get("cwd"), limit=400),
        "repo_url": _web(found.get("repo_url")),
        "url": _web(found.get("url")),
        "action": _text(found.get("action"), limit=ASK_LIMIT),
        "verdict": {
            "group": _text(verdict.get("group"), limit=40),
            "why": _text(verdict.get("why"), limit=40),
            "reason": publishable_lines(
                str(verdict.get("reason") or ""), WHOLE_ASK_LIMIT
            ),
            "asks": [{"text": text} for text in asks[:20] if text],
            "source": _text(verdict.get("source"), limit=_NAME_LIMIT),
            "said_at": _text(verdict.get("said_at"), limit=40),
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
        "rev": _text(found.get("rev"), limit=_NAME_LIMIT),
        "said": _text(found.get("said"), limit=40),
    }
    if found.get("at"):
        mark["ids"] = _label_ids(found.get("ids"))
        mark["at"] = _text(found.get("at"), limit=40)
    return mark


def _label_ids(found) -> list[str]:
    """The label ids among ``found``, by the rule a page's own labels are read with."""
    from crowsnest.labels import LABELS_KEY, read_entry

    ids = list(found) if isinstance(found, (list, tuple)) else []
    return (read_entry({"ext": {LABELS_KEY: {"ids": ids}}}) or {}).get("ids") or []


def write(made: Mapping, path: str | Path) -> Path:
    """Keep a snapshot at ``path``, whole or not at all and for its owner's eyes only."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(made, out, ensure_ascii=True, sort_keys=True)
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
    root = Path(folder).expanduser()
    try:
        files = sorted(
            f
            for f in root.iterdir()
            if f.suffix == ".json" and not f.name.startswith(".") and f.stem != me
        )
    except OSError as exc:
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
    asks = found.get("asks")
    asks = [_ask(a) for a in _entries(asks if isinstance(asks, list) else ())]
    return {
        "machine": _text(machine, limit=_NAME_LIMIT),
        "made_at": moment.isoformat(timespec="seconds"),
        "every": float(min(every, 7 * 86400)) if known and 0 < every else None,
        "asks": [a for a in asks if a["session_id"] and needs_owner(a)][:MAX_ASKS],
        "answers": _answers(found.get("answers")),
        "error": "",
    }


def _answers(found) -> dict | None:
    """A snapshot's answers, checked; ``None`` when that machine did not read them."""
    if not isinstance(found, Mapping):
        return None
    rows = found.get("rows")
    rows = [
        _answer(r)
        for r in list(_entries(rows if isinstance(rows, list) else ()))[:MAX_ANSWERS]
    ]
    return {
        "rows": rows,
        "unread": _count(found.get("unread")),
        "asked": _count(found.get("asked")),
        "sessions": _sessions(found.get("sessions")),
    }


def _sessions(found) -> list[str]:
    ids = found[:MAX_SESSIONS] if isinstance(found, list) else ()
    return [i for i in ids if isinstance(i, str) and 0 < len(i) <= _NAME_LIMIT]


def _count(value) -> int:
    """``value`` as a count: a whole number, else 0.

    >>> _count(3), _count(-1), _count("7"), _count(True), _count(None)
    (3, 0, 0, 0, 0)
    """
    if not isinstance(value, int) or isinstance(value, bool):
        return 0
    return max(0, min(value, 1_000_000))


def _answer(row: Mapping) -> dict:
    """One answer row as the page's inbox lists it, checked."""
    from crowsnest.attention import is_item_id
    from crowsnest.relations_page import _STATES, ANSWER_LIMIT, QUESTION_LIMIT

    state = str(row.get("state") or "")
    asked_in = str(row.get("node") or "")
    out = {
        "id": row["id"] if is_item_id(row.get("id")) else "",
        "rev": _text(row.get("rev"), limit=_NAME_LIMIT),
        "q": _text(row.get("q"), limit=QUESTION_LIMIT),
        "gist": _text(row.get("gist"), limit=QUESTION_LIMIT),
        "a": _text(row.get("a"))[:ANSWER_LIMIT],
        "cut": bool(row.get("cut")),
        "state": state if state in _STATES else "",
        "who": _text(row.get("who"), limit=_NAME_LIMIT),
        "node": _text(asked_in, limit=120) if asked_in.startswith("session:") else "",
        "asked": _text(row.get("asked"), limit=40),
        "answered": _text(row.get("answered"), limit=40),
        "by": _text(row.get("by"), limit=_NAME_LIMIT),
        "url": _web(row.get("url")),
    }
    if row.get("labelled"):
        out["labels"] = _label_ids(row.get("labels"))
        out["labelled"] = _text(row.get("labelled"), limit=40)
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


def _by_age(found: Iterable[Mapping]) -> list[Mapping]:
    """The machines' snapshots, the newest first."""
    return sorted(found, key=lambda m: _seconds(m.get("made_at")), reverse=True)


def spoken_for(
    rows: Sequence[Mapping],
    found: Sequence[Mapping],
    *,
    far: Collection[str],
    as_of: str,
) -> tuple[list[dict], list[dict]]:
    """Who speaks for each session: ``rows`` and ``found`` with one voice for each.

    A machine whose Claude home is synced here (``far`` names those homes) has its
    sessions on this roster already, judged without their ledgers, which are not synced.
    Its own snapshot knows better, while it is not late: the row takes its words. When it
    is late the row stands, and the ask is taken out of ``found``, with its action line
    and its mark, which are about other words. So is an ask for a session of *this*
    machine, which nobody else speaks for, and one that a newer snapshot has too (a
    machine that was renamed).
    """
    now = _when(as_of) or datetime.now(timezone.utc)
    here = {str(r.get("session_id") or ""): str(r.get("home") or "") for r in rows}
    told: dict[str, Mapping] = {}
    kept: dict[int, list] = {}
    for machine in _by_age(found):
        made = _when(machine["made_at"])
        # away from now either way: a clock that is ahead cannot say it is fresh
        away = abs((now - made).total_seconds()) / 60 if made else None
        late = away is None or away >= _late_after(machine)
        asks = kept[id(machine)] = []
        for ask in machine["asks"]:
            sid = ask["session_id"]
            if sid in told or (sid in here and (late or here[sid] not in far)):
                continue
            told[sid] = ask
            asks.append(ask)
    out = []
    for row in rows:
        ask = told.get(str(row.get("session_id") or ""))
        if ask is not None:
            row = {**row, "status": ask["status"], "verdict": ask["verdict"]}
            row["waiting_for"] = ask["waiting_for"]
        out.append(row)
    return out, [{**m, "asks": kept[id(m)]} for m in found]


def elements(
    found: Sequence[Mapping], *, me: str = "", far: Collection[str] = ()
) -> Callable[[Sequence[Mapping]], Iterable[dict]]:
    """A reader (:mod:`crowsnest.relations`'s ``sources`` seam) of the other machines'
    asks: each waiting session with its machine, folder and repository, and ``machine``
    on every session's node, the ones of this machine too (``me``).

    A folder and a machine are keyed by the machine's name, so ``/w/x`` on two machines is
    two folders, while one repository checked out on both is one repository. A session
    this roster already has keeps its place here and gains its machine's name. ``found``
    is what :func:`spoken_for` left: whoever may not speak for a session is out of it.

    >>> theirs = [{"machine": "laptop", "asks": [_ask({"session_id": "a1", "label": "p",
    ...     "cwd": "/w/x", "verdict": {"group": "needs_you", "reason": "Go?"}})]}]
    >>> read = elements(theirs, me="server")
    >>> [e["id"] for e in read([{"session_id": "b2", "label": "q"}]) if "source" not in e]
    ['session:b2', 'session:a1', 'owner:me', 'session:a1', 'machine:laptop', 'folder:laptop:/w/x', 'session:a1']
    """

    def reader(rows: Sequence[Mapping]) -> Iterable[dict]:
        here = set()
        for row in rows:
            key = _session_id_of(row).split(":", 1)[1]
            here.add(key)
            home = str(row.get("home") or "")
            yield node("session", key, machine=_text(home if home in far else me))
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
        _session_id_of(ask): ask["mark"]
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
    store=None,
    shown: int | None = None,
    kept: int | None = None,
) -> dict:
    """This machine's answers (:func:`crowsnest.relations_page.inbox_answers`) and the
    other machines', as one list in the same order and under the same caps, each row
    naming its ``machine``. The counts are of all of them.

    ``machine_of`` names the machine of the rows of a synced copy, by session node id;
    the others are of ``me``. An answer two machines carry is listed and counted once,
    this machine's row standing, else the newest snapshot's. A label set here on another machine's answer is in this
    machine's record; the later of it and that machine's own counts, and the unread count
    follows what it hides or brings back.

    >>> def row(i, at, **more):
    ...     return {"id": i, "q": i, "answered": at, "asked": at, "rev": "", **more}
    >>> mine = {"rows": [row("m1", "2026-01-02T00:00:00Z")], "unread": 1, "asked": 4}
    >>> theirs = [{"machine": "laptop", "answers": {"unread": 9, "asked": 20, "rows": [
    ...     row("t1", "2026-01-03T00:00:00Z"), row("m1", "2026-01-02T00:00:00Z")]}}]
    >>> out = merged_answers(mine, theirs, me="server", store={})
    >>> [(r["id"], r["machine"]) for r in out["rows"]], out["unread"], out["asked"]
    ([('t1', 'laptop'), ('m1', 'server')], 9, 24)
    """
    from crowsnest import labels as _labels
    from crowsnest.relations_page import ANSWERS_SHOWN, KEPT_SHOWN

    shown = ANSWERS_SHOWN if shown is None else shown
    kept = KEPT_SHOWN if kept is None else kept

    def counted(row) -> bool:
        return not row.get("read") and not _labels.hidden(row.get("labels") or ())

    far = machine_of or {}
    rows = [
        {**r, "machine": far.get(r.get("node")) or me} for r in mine.get("rows") or ()
    ]
    unread, asked = int(mine.get("unread") or 0), int(mine.get("asked") or 0)
    seen = {r["id"] for r in rows if r.get("id")}
    for machine in _by_age(found):
        answers = machine.get("answers")
        if not answers:
            continue
        unread += answers["unread"]
        asked += answers["asked"]
        held = _labels.of_items((r["id"] for r in answers["rows"]), store=store)
        for row in answers["rows"]:
            was = counted(row)
            if row["id"] and row["id"] in seen:
                unread -= was
                continue
            seen.add(row["id"])
            row = {**row, "machine": machine["machine"]}
            mark = {"ids": row.get("labels") or [], "at": row.get("labelled") or ""}
            mark = _later_label(
                mark, held.get(row["id"]), rev=row["rev"], said=row["answered"]
            )
            if mark["at"]:
                row["labels"], row["labelled"] = mark["ids"], mark["at"]
            unread += counted(row) - was
            rows.append(row)

    def when(row) -> float:
        return _seconds(row.get("answered") or row.get("asked"))

    rows.sort(key=when, reverse=True)
    first = [r for r in rows if counted(r)][: max(0, shown)]
    labelled = [r for r in rows if not counted(r) or r.get("labels")]
    taken = {id(r) for r in first}
    labelled = [r for r in labelled if id(r) not in taken][: max(0, kept)]
    return {"rows": [*first, *labelled], "unread": max(0, unread), "asked": asked}
